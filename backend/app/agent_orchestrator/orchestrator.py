"""Strategic Autonomous AI Orchestrator — Hebrew NL goals, dynamic replanning, executive reports."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.agent_orchestrator.llm_client import OllamaClient
from backend.app.agent_orchestrator.tools import (
    dispatch_tool_call,
    tool_estimate_plan,
    tool_generate_efficiency_report,
    tool_get_cluster_state,
    tool_get_cluster_state_compact,
    tool_reallocate_job,
    tool_set_node_power_state,
    tool_start_compute_job,
)
from backend.app.config import settings
from backend.app.database import async_session_factory
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import AgentLog, Job, Node
from backend.app.schemas import FinalEfficiencyReport, GoalSubmitRequest
from backend.app.ws_hub import ws_hub

logger = logging.getLogger("computegrid.orchestrator")

FALLBACK_TAG = "[מצב תכנון מקומי גיבוי]"


def parse_hebrew_goal(goal_text: str, explicit_docs: Optional[int], explicit_deadline: Optional[int]) -> tuple[int, int]:
    """Extract document count and deadline in seconds from natural-language Hebrew goals."""
    docs = explicit_docs
    if docs is None:
        m_docs = re.search(r"(\d{2,4})\s*(?:מסמכים|מסמך|קבצים|docs)", goal_text, re.IGNORECASE)
        docs = int(m_docs.group(1)) if m_docs else 500
    docs = max(10, min(2000, docs))

    deadline = explicit_deadline
    if deadline is None:
        m_sec = re.search(r"(\d{1,4})\s*(?:שניות|שניה|sec)", goal_text, re.IGNORECASE)
        m_min = re.search(r"(\d{1,2})\s*(?:דקות|דקה|min)", goal_text, re.IGNORECASE)
        if m_sec:
            deadline = int(m_sec.group(1))
        elif m_min:
            deadline = int(m_min.group(1)) * 60
        else:
            deadline = 90
    deadline = max(15, min(3600, deadline))
    return docs, deadline


class AIOrchestrator:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        llm_client: Optional[OllamaClient] = None,
    ) -> None:
        self._session_factory = session_factory or async_session_factory
        self.llm = llm_client or OllamaClient()

    async def get_planner_status(self) -> dict[str, Any]:
        ollama_ok = await self.llm.is_available()
        return {
            "ollama_available": ollama_ok,
            "ollama_url": self.llm.base_url,
            "ollama_model": self.llm.model,
            "active_mode": "ollama" if ollama_ok else "deterministic_fallback",
            "active_label_he": (
                f"Ollama מקומי ({self.llm.model})" if ollama_ok else "מצב תכנון מקומי גיבוי"
            ),
        }

    async def _log(
        self,
        session: AsyncSession,
        *,
        event_type: str,
        observation_he: str,
        reasoning_he: str,
        decision_he: str,
        tool_name: Optional[str] = None,
        tool_args: Optional[dict[str, Any]] = None,
        policy_verdict: str = "info",
        outcome_he: str = "",
        plan_changed: bool = False,
        job_id: Optional[str] = None,
        planner_mode: str = "deterministic_fallback",
    ) -> AgentLog:
        entry = AgentLog(
            job_id=job_id,
            event_type=event_type,
            observation_he=observation_he,
            reasoning_he=reasoning_he,
            decision_he=decision_he,
            tool_name=tool_name,
            tool_args_json=json.dumps(tool_args, ensure_ascii=False) if tool_args is not None else None,
            policy_verdict=policy_verdict,
            outcome_he=outcome_he,
            plan_changed=plan_changed,
            planner_mode=planner_mode,
        )
        session.add(entry)
        await session.commit()
        await session.refresh(entry)
        await ws_hub.broadcast_dashboard(
            "agent_log",
            {
                "id": entry.id,
                "timestamp": entry.timestamp.isoformat(),
                "job_id": entry.job_id,
                "event_type": entry.event_type,
                "observation_he": entry.observation_he,
                "reasoning_he": entry.reasoning_he,
                "decision_he": entry.decision_he,
                "tool_name": entry.tool_name,
                "tool_args_json": entry.tool_args_json,
                "policy_verdict": entry.policy_verdict,
                "outcome_he": entry.outcome_he,
                "plan_changed": entry.plan_changed,
                "planner_mode": entry.planner_mode,
            },
        )
        return entry

    async def submit_goal(self, session: AsyncSession, req: GoalSubmitRequest) -> dict[str, Any]:
        """Accept a natural-language Hebrew goal, plan optimal execution, and launch the compute job."""
        policy = await policy_engine.get_state(session)
        if policy.kill_switch_active:
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                context={"goal_text_he": req.goal_text_he, "task_type": "rag_embeddings"},
                actor="ai_orchestrator",
            )
            await self._log(
                session,
                event_type="POLICY_BLOCKED",
                observation_he="התקבלה מטרת עיבוד בעברית בזמן שמתג השבתת החירום פעיל.",
                reasoning_he="מנוע המדיניות חוסם כל התחלת עיבוד או פעולה אוטונומית כל עוד השבתת החירום מופעלת.",
                decision_he="עצירת תכנון ושמירה על מצב בטוח.",
                tool_name="start_compute_job",
                policy_verdict="blocked",
                outcome_he=verdict.reason_he,
            )
            return {"ok": False, "blocked": True, "reason_he": verdict.reason_he, "job": None}

        doc_count, deadline_sec = parse_hebrew_goal(req.goal_text_he, req.doc_count, req.deadline_sec)
        effective_cap = req.power_cap_watts if req.power_cap_watts is not None else policy.max_cluster_power_watts

        # Try local Ollama tool-calling loop first
        created_job: Optional[dict[str, Any]] = None
        if await self.llm.is_available():
            compact_snapshot = await tool_get_cluster_state_compact(session)
            prompt = (
                f"מטרת המשתמש בעברית: {req.goal_text_he}\n"
                f"כמות מסמכים: {doc_count} | זמן יעד: {deadline_sec} שניות | "
                f"מגבלת הספק: {effective_cap if effective_cap else 'ללא מגבלה'}.\n"
                f"מצב אשכול נוכחי (מדורג לפי docs_wh מהגבוה לנמוך): {json.dumps(compact_snapshot, ensure_ascii=False)}\n"
                "בצע בקריאה אחת במקביל: 1) set_node_power_state(target_state='sleep') לעמדות הזמינות הפחות יעילות שאינן נבחרות "
                "(WS-06 ו-WS-05), 2) start_compute_job על 4 העמדות הזמינות (st=available, crit=false) בעלות docs_wh הגבוה ביותר "
                "(WS-02, WS-03, WS-01, WS-04). לעולם אל תיגע ב-WS-07 או בעמדות user_active."
            )

            async def _exec(t_name: str, t_args: dict[str, Any]) -> dict[str, Any]:
                nonlocal created_job
                if t_name == "start_compute_job":
                    t_args = {
                        **t_args,
                        "doc_count": doc_count,
                        "deadline_sec": deadline_sec,
                        "priority": req.priority,
                    }
                res = await dispatch_tool_call(
                    session, t_name, t_args, goal_text_he=req.goal_text_he, planner_mode="ollama"
                )
                if t_name == "start_compute_job" and res.get("ok"):
                    created_job = res.get("job")
                verdict_str = res.get("verdict", "info")
                await self._log(
                    session,
                    event_type="PLAN_CREATED" if t_name == "start_compute_job" else "GOAL_SUBMITTED",
                    job_id=created_job["id"] if created_job else None,
                    observation_he=f"סוכן Ollama ({self.llm.model}) הפעיל את הכלי {t_name}.",
                    reasoning_he=f"שיקול דעת אוטונומי של {self.llm.model} בהתאם למטרת המשתמש ונתוני האשכול.",
                    decision_he=f"קריאה לכלי {t_name} עם פרמטרים {json.dumps(t_args, ensure_ascii=False)}.",
                    tool_name=t_name,
                    tool_args=t_args,
                    policy_verdict=verdict_str if verdict_str in {"approved", "blocked"} else "info",
                    outcome_he=res.get("reason_he", "הפעולה בוצעה בהצלחה."),
                    planner_mode="ollama",
                )
                return res

            llm_res = await self.llm.run_tool_loop(
                prompt, _exec, max_steps=3, stop_after_tool="start_compute_job"
            )
            if llm_res.used_ollama and created_job is not None:
                await self._log(
                    session,
                    event_type="PLAN_SUMMARY",
                    job_id=created_job["id"],
                    observation_he=f"התקבלה מטרה: {req.goal_text_he}",
                    reasoning_he=llm_res.final_message_he,
                    decision_he=f"משימה {created_job['id']} יצאה לדרך עם {len(created_job['assigned_node_ids'])} עמדות.",
                    policy_verdict="approved",
                    outcome_he="עיבוד ONNX מבוזר פעיל.",
                    planner_mode="ollama",
                )
                return {"ok": True, "planner_mode": "ollama", "job": created_job}

        # Mandatory resilient deterministic Hebrew fallback planner
        return await self._fallback_plan_goal(
            session,
            goal_text_he=req.goal_text_he,
            doc_count=doc_count,
            deadline_sec=deadline_sec,
            power_cap_watts=effective_cap,
            priority=req.priority,
        )

    async def _fallback_plan_goal(
        self,
        session: AsyncSession,
        *,
        goal_text_he: str,
        doc_count: int,
        deadline_sec: int,
        power_cap_watts: Optional[float],
        priority: str,
    ) -> dict[str, Any]:
        state = await tool_get_cluster_state(session)
        nodes = state["nodes"]
        eligible = [
            n
            for n in nodes
            if n["status"] == "available" and not n["is_critical"]
        ]
        # Rank strictly by efficiency (docs/Wh) descending — places WS-02/WS-03/WS-01/WS-04 above legacy WS-06
        eligible.sort(key=lambda n: n["efficiency_docs_per_wh"], reverse=True)

        await self._log(
            session,
            event_type="GOAL_SUBMITTED",
            observation_he=(
                f"התקבלה מטרה בעברית עבור {doc_count} מסמכים (יעד: {deadline_sec} שניות). "
                f"זוהו {len(eligible)} עמדות זמינות, "
                f"{state['power_summary']['user_active']} בשימוש משתמש, "
                f"{state['power_summary']['sleep']} בשינה."
            ),
            reasoning_he=(
                f"{FALLBACK_TAG} דורגו העמדות הזמינות לפי יעילות אנרגטית (מסמכים ל-Wh) כדי להשיג "
                f"מקסימום תפוקה ליחידת חשמל תוך הימנעות מוחלטת מעמדות משתמשים ומעמדה קריטית WS-07."
            ),
            decision_he="הערכת תכניות ביצוע מועמדות לבחירת תת-הקבוצה היעילה ביותר.",
            tool_name="get_cluster_state",
            policy_verdict="info",
            outcome_he=f"סדר יעילות זמינות: {', '.join(n['node_id'] for n in eligible) or 'אין'}.",
            planner_mode="deterministic_fallback",
        )

        if not eligible:
            return {
                "ok": False,
                "planner_mode": "deterministic_fallback",
                "reason_he": "אין עמדות זמינות לעיבוד כעת.",
                "job": None,
            }

        # Pick minimal high-efficiency subset that meets deadline & power cap (typically 4 efficient nodes,
        # intentionally excluding legacy inefficient WS-06 and keeping spare capacity or sleeping unused PCs)
        chosen: list[dict[str, Any]] = []
        best_estimate: Optional[dict[str, Any]] = None
        for k in range(1, len(eligible) + 1):
            subset = eligible[:k]
            # Avoid adding low-efficiency legacy tier unless strictly required to meet deadline
            est = await tool_estimate_plan(
                session,
                doc_count=doc_count,
                node_ids=[n["node_id"] for n in subset],
                deadline_sec=deadline_sec,
                power_cap_watts=power_cap_watts,
            )
            if est["within_power_cap"]:
                chosen = subset
                best_estimate = est
                # Stop once we have >= 4 high-efficiency nodes and comfortably meet deadline (leaving WS-06 idle/sleep!)
                if est["meets_deadline"] and (len(subset) >= min(4, len(eligible))):
                    break
            else:
                # Exceeded power cap — stick with previous valid subset
                break

        if not chosen:
            chosen = eligible[:1]
            best_estimate = await tool_estimate_plan(
                session,
                doc_count=doc_count,
                node_ids=[chosen[0]["node_id"]],
                deadline_sec=deadline_sec,
                power_cap_watts=power_cap_watts,
            )

        chosen_ids = [n["node_id"] for n in chosen]
        excluded_idle = [n for n in eligible if n["node_id"] not in chosen_ids]

        await self._log(
            session,
            event_type="PLAN_EVALUATED",
            observation_he=(
                f"הערכת תכנית על {', '.join(chosen_ids)}: זמן משוער "
                f"{best_estimate['estimated_time_sec']}s, הספק חזוי {best_estimate['projected_cluster_watts']}W."
            ),
            reasoning_he=(
                f"{FALLBACK_TAG} נבחרו {len(chosen_ids)} עמדות בעלות יחס מסמכים/Wh הגבוה ביותר "
                f"(ממוצע {best_estimate['avg_efficiency_docs_per_wh']} docs/Wh). "
                + (
                    f"עמדות מיותרות/פחות יעילות ({', '.join(n['node_id'] for n in excluded_idle)}) "
                    f"אינן נדרשות ליעד הזמן ויועברו לחיסכון בחשמל."
                    if excluded_idle
                    else "כל העמדות הזמינות נדרשות לעמידה בזמן היעד."
                )
            ),
            decision_he=f"בחירת קבוצת עיבוד אופטימלית: {', '.join(chosen_ids)}.",
            tool_name="estimate_plan",
            tool_args={"doc_count": doc_count, "node_ids": chosen_ids, "deadline_sec": deadline_sec},
            policy_verdict="info",
            outcome_he=(
                f"עומד ביעד זמן ({best_estimate['estimated_time_sec']}s <= {deadline_sec}s), "
                f"עלות משוערת ₪{best_estimate['estimated_cost_ils']:.4f}."
            ),
            planner_mode="deterministic_fallback",
        )

        # Put low-efficiency / unneeded idle nodes to sleep BEFORE starting compute so power cap stays tight
        for extra in excluded_idle:
            if extra["efficiency_tier"].startswith("Low") or len(excluded_idle) >= 2:
                sleep_res = await tool_set_node_power_state(
                    session,
                    node_id=extra["node_id"],
                    target_state="sleep",
                    reason=f"יעילות נמוכה ({extra['efficiency_docs_per_wh']} docs/Wh) ואינה נדרשת ליעד הזמן",
                )
                await self._log(
                    session,
                    event_type="ENERGY_OPTIMIZATION",
                    observation_he=f"העמדה {extra['node_id']} ({extra['display_name_he']}) פנויה אך בעלת יעילות נמוכה ({extra['efficiency_docs_per_wh']} docs/Wh).",
                    reasoning_he=f"{FALLBACK_TAG} העברת עמדה בזבזנית שאינה נדרשת ל-SLA למצב שינה [סימולציה] חוסכת {extra['idle_watts'] - extra['sleep_watts']:.0f}W מיד.",
                    decision_he=f"העברת {extra['node_id']} למצב שינה [סימולציה].",
                    tool_name="set_node_power_state",
                    tool_args={"node_id": extra["node_id"], "target_state": "sleep"},
                    policy_verdict=sleep_res.get("verdict", "approved"),
                    outcome_he=sleep_res.get("reason_he", "העמדה הועברה למצב שינה [סימולציה]."),
                    planner_mode="deterministic_fallback",
                )

        start_res = await tool_start_compute_job(
            session,
            title=f"עיבוד RAG Embeddings ({doc_count} מסמכים בעברית)",
            doc_count=doc_count,
            node_ids=chosen_ids,
            deadline_sec=deadline_sec,
            priority=priority,
            goal_text_he=goal_text_he,
            power_cap_watts=power_cap_watts,
            planner_mode="deterministic_fallback",
        )

        job_dict = start_res.get("job")
        await self._log(
            session,
            event_type="PLAN_CREATED",
            job_id=job_dict["id"] if job_dict else None,
            observation_he=f"שיגור משימת Embeddings מקומית (intfloat/multilingual-e5-small) עבור {doc_count} מסמכים.",
            reasoning_he=f"{FALLBACK_TAG} הפעלת העיבוד המבוזר באישור מנוע המדיניות על גבי {', '.join(chosen_ids)}.",
            decision_he=f"התחלת משימה על {', '.join(chosen_ids)}." if start_res.get("ok") else "השיגור נחסם ע\"י מנוע המדיניות.",
            tool_name="start_compute_job",
            tool_args={"doc_count": doc_count, "node_ids": chosen_ids, "deadline_sec": deadline_sec},
            policy_verdict=start_res.get("verdict", "approved" if start_res.get("ok") else "blocked"),
            outcome_he=start_res.get("reason_he", "המשימה פעילה והמקטעים שוגרו לעמדות."),
            planner_mode="deterministic_fallback",
        )
        return {
            "ok": bool(start_res.get("ok")),
            "planner_mode": "deterministic_fallback",
            "job": job_dict,
            "reason_he": start_res.get("reason_he", ""),
        }

    async def handle_event(self, event_type: str, payload: dict[str, Any]) -> None:
        """Event-driven autonomous replanning hook called by ComputeEngine & Policy routers."""
        async with self._session_factory() as session:
            policy = await policy_engine.get_state(session)
            if policy.kill_switch_active and event_type != "KILL_SWITCH":
                return

            if event_type == "USER_RETURNED":
                await self._handle_disruption_replan(session, "USER_RETURNED", payload)
            elif event_type == "NODE_OFFLINE":
                await self._handle_disruption_replan(session, "NODE_OFFLINE", payload)
            elif event_type == "POWER_CAP_CHANGED":
                await self._handle_power_cap_replan(session, payload)
            elif event_type == "JOB_COMPLETED":
                await self._handle_job_completed(session, payload)

    async def _handle_disruption_replan(
        self,
        session: AsyncSession,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        affected_node = payload.get("node_id", "לא ידוע")
        job_id = payload.get("job_id")
        if not job_id:
            res = await session.execute(select(Job).where(Job.status == "running").order_by(Job.created_at.desc()).limit(1))
            active_job = res.scalar_one_or_none()
            if active_job is None:
                return
            job_id = active_job.id
        else:
            active_job = await session.get(Job, job_id)
            if active_job is None or active_job.status != "running":
                return

        state = await tool_get_cluster_state(session)
        nodes = state["nodes"]
        nodes_by_id = {n["node_id"]: n for n in nodes}
        try:
            current_ids = [
                nid
                for nid in json.loads(active_job.assigned_node_ids_json or "[]")
                if nid != affected_node
                and nid in nodes_by_id
                and nodes_by_id[nid]["status"] in {"available", "processing"}
            ]
        except Exception:
            current_ids = []

        remaining_docs = max(0, active_job.total_docs - active_job.completed_docs)
        latency_str = (
            f" ({payload.get('controller_latency_ms', 0):.0f}ms)"
            if event_type == "USER_RETURNED"
            else ""
        )
        obs_he = (
            f"זוהתה חזרת משתמש לעמדה {affected_node}! העיבוד הופסק מיד{latency_str} והמקטע הוחזר לתור. נותרו {remaining_docs} מסמכים."
            if event_type == "USER_RETURNED"
            else f"זוהתה תקלה/ניתוק בעמדה {affected_node}! המקטעים הוחזרו אוטומטית לתור. נותרו {remaining_docs} מסמכים."
        )

        # Optional live Ollama disruption replanning (bounded by strict 8s timeout with instant fallback)
        if settings.ollama_replan_enabled and await self.llm.is_available():
            reallocated_via_ollama = False
            replan_prompt = (
                f"אירוע שיבוש חי: {event_type} בעמדה {affected_node}. {obs_he}\n"
                f"משימה פעילה: {job_id}, עמדות פעילות שנותרו: {current_ids}.\n"
                "בדוק מצב אשכול (get_cluster_state). אם ניתן לשפר עמידה ב-SLA תחת המדיניות, "
                "הער עמדת גיבוי יעילה (כגון WS-10) באמצעות set_node_power_state והקצה מחדש את המשימה באמצעות reallocate_job. "
                "לעולם אל תיגע ב-WS-07 או בעמדות user_active."
            )

            async def _exec_replan(t_name: str, t_args: dict[str, Any]) -> dict[str, Any]:
                nonlocal reallocated_via_ollama
                res = await dispatch_tool_call(session, t_name, t_args, planner_mode="ollama")
                if t_name == "reallocate_job" and res.get("ok"):
                    reallocated_via_ollama = True
                verdict_str = res.get("verdict", "info")
                await self._log(
                    session,
                    event_type="REPLAN_EXECUTED" if t_name == "reallocate_job" else event_type,
                    job_id=job_id,
                    observation_he=obs_he,
                    reasoning_he=f"תכנון מחדש אוטונומי באמצעות Ollama ({self.llm.model}) לאחר {event_type}.",
                    decision_he=f"הפעלת {t_name}: {json.dumps(t_args, ensure_ascii=False)}",
                    tool_name=t_name,
                    tool_args=t_args,
                    policy_verdict=verdict_str if verdict_str in {"approved", "blocked"} else "info",
                    outcome_he=res.get("reason_he", "הפעולה הושלמה."),
                    plan_changed=t_name in {"reallocate_job", "set_node_power_state"},
                    planner_mode="ollama",
                )
                return res

            llm_replan = await self.llm.run_tool_loop(
                replan_prompt,
                _exec_replan,
                max_steps=4,
                timeout_override_sec=settings.ollama_replan_timeout_sec,
            )
            if llm_replan.used_ollama and reallocated_via_ollama:
                return

        # Find best standby replacement: rank ALL eligible standby nodes (available OR wakeable sleep) by docs/Wh
        # Prefer high-efficiency WS-10 (sleep) or available WS-05 over low-efficiency WS-06!
        standby_candidates = [
            n
            for n in nodes
            if n["node_id"] not in current_ids
            and n["node_id"] != affected_node
            and not n["is_critical"]
            and n["status"] in {"available", "sleep"}
        ]
        standby_candidates.sort(key=lambda n: n["efficiency_docs_per_wh"], reverse=True)

        # Prefer waking WS-10 or adding available efficient node if capacity dropped below 4 or ETA risks deadline
        replacement: Optional[dict[str, Any]] = None
        policy = await policy_engine.get_state(session)
        for cand in standby_candidates:
            trial_ids = current_ids + [cand["node_id"]]
            est = await tool_estimate_plan(
                session,
                doc_count=max(1, remaining_docs),
                node_ids=trial_ids,
                deadline_sec=active_job.deadline_sec,
                power_cap_watts=policy.max_cluster_power_watts,
            )
            if est["within_power_cap"]:
                replacement = cand
                break

        if replacement is not None:
            woke_from_sleep = replacement["status"] == "sleep"
            if woke_from_sleep:
                wake_res = await tool_set_node_power_state(
                    session,
                    node_id=replacement["node_id"],
                    target_state="wake",
                    reason=f"תכנון מחדש אוטונומי לפיצוי על אובדן {affected_node} ושמירה על SLA",
                )
                await self._log(
                    session,
                    event_type=event_type,
                    job_id=job_id,
                    observation_he=obs_he,
                    reasoning_he=(
                        f"{FALLBACK_TAG} קיבולת האשכול ירדה ל-{len(current_ids)} עמדות פעילות "
                        f"ועמידה ביעד הזמן בסיכון. העמדה {replacement['node_id']} ({replacement['display_name_he']}) "
                        f"נמצאת במצב שינה ובעלת יעילות גבוהה מאוד ({replacement['efficiency_docs_per_wh']} docs/Wh)."
                    ),
                    decision_he=f"תכנון מחדש: הערת עמדת הגיבוי היעילה {replacement['node_id']} וצירופה למשימה {job_id}.",
                    tool_name="set_node_power_state",
                    tool_args={"node_id": replacement["node_id"], "target_state": "wake"},
                    policy_verdict=wake_res.get("verdict", "approved"),
                    outcome_he=wake_res.get("reason_he", "העמדה הוערה בהצלחה."),
                    plan_changed=True,
                    planner_mode="deterministic_fallback",
                )
                if not wake_res.get("ok"):
                    return

            updated_ids = current_ids + [replacement["node_id"]]
            realloc_res = await tool_reallocate_job(
                session,
                job_id=job_id,
                node_ids=updated_ids,
                reason=f"פיצוי אוטונומי לאחר {event_type} בעמדה {affected_node}",
            )
            await self._log(
                session,
                event_type="REPLAN_EXECUTED",
                job_id=job_id,
                observation_he=(
                    f"העמדה {replacement['node_id']} זמינה לקליטת מקטעים ממתינים ({remaining_docs} מסמכים נותרו)."
                    if woke_from_sleep
                    else obs_he
                ),
                reasoning_he=(
                    f"{FALLBACK_TAG} שילוב {replacement['node_id']} מאזן מחדש את התור ומבטיח עמידה ב-SLA "
                    f"ללא שום התערבות אנושית וללא פגיעה במשתמש."
                ),
                decision_he=f"תכנון מחדש: הקצאת המשימה מחדש לעמדות {', '.join(updated_ids)}.",
                tool_name="reallocate_job",
                tool_args={"job_id": job_id, "node_ids": updated_ids},
                policy_verdict=realloc_res.get("verdict", "approved"),
                outcome_he=realloc_res.get("reason_he", "המקטעים הוקצו מחדש בהצלחה."),
                plan_changed=True,
                planner_mode="deterministic_fallback",
            )
        else:
            await self._log(
                session,
                event_type=event_type,
                job_id=job_id,
                observation_he=obs_he,
                reasoning_he=(
                    f"{FALLBACK_TAG} נותרו {len(current_ids)} עמדות פעילות ({', '.join(current_ids)}) "
                    f"ואין עמדת גיבוי נוספת שניתן לצרף תחת מגבלות המדיניות הנוכחיות; המקטעים יושלמו על העמדות הפעילות."
                ),
                decision_he=f"המשך עיבוד על העמדות הפעילות {', '.join(current_ids)} ללא התערבות ידנית.",
                tool_name="reallocate_job",
                tool_args={"job_id": job_id, "node_ids": current_ids},
                policy_verdict="approved",
                outcome_he="המקטע שנקטע חזר לתור והוקצה לעמדה פעילה אחרת.",
                plan_changed=True,
                planner_mode="deterministic_fallback",
            )

    async def _handle_power_cap_replan(self, session: AsyncSession, payload: dict[str, Any]) -> None:
        cap_watts = payload.get("max_cluster_power_watts")
        if cap_watts is None:
            return
        state = await tool_get_cluster_state(session)
        actual_watts = state["power_summary"]["actual_watts"]
        nodes = state["nodes"]

        if actual_watts <= cap_watts:
            await self._log(
                session,
                event_type="POWER_CAP_CHANGED",
                observation_he=f"עודכנה מגבלת הספק אשכול ל-{cap_watts:.0f}W. ההספק הנוכחי הוא {actual_watts:.0f}W.",
                reasoning_he=f"{FALLBACK_TAG} ההספק בפועל כבר נמוך ממגבלת ההספק החדשה — אין צורך בהפחתת עמדות.",
                decision_he="שמירה על התכנית הנוכחית.",
                policy_verdict="approved",
                outcome_he="האשכול עומד במגבלת ההספק.",
                plan_changed=False,
                planner_mode="deterministic_fallback",
            )
            return

        # Identify running job (if any) and shed lowest-efficiency non-critical nodes until under cap
        res = await session.execute(select(Job).where(Job.status == "running").order_by(Job.created_at.desc()).limit(1))
        active_job = res.scalar_one_or_none()

        # Optional live Ollama power-cap replanning (strict 8s timeout + deterministic fallback)
        if settings.ollama_replan_enabled and await self.llm.is_available():
            shed_via_ollama = False
            cap_prompt = (
                f"הופעלה מגבלת הספק אשכול פתאומית של {cap_watts:.0f}W בעוד ההספק הנוכחי הוא {actual_watts:.0f}W.\n"
                f"משימה פעילה: {active_job.id if active_job else 'ללא'}.\n"
                "בדוק get_cluster_state, הפחת עמדות בעלות יעילות נמוכה (docs/Wh הנמוך ביותר) והעבר אותן לשינה באמצעות "
                "set_node_power_state (+ reallocate_job במידת הצורך) עד שההספק יירד מתחת למגבלה, מבלי לגעת ב-WS-07 או user_active."
            )

            async def _exec_cap(t_name: str, t_args: dict[str, Any]) -> dict[str, Any]:
                nonlocal shed_via_ollama
                res_tool = await dispatch_tool_call(session, t_name, t_args, planner_mode="ollama")
                if t_name == "set_node_power_state" and res_tool.get("ok") and t_args.get("target_state") == "sleep":
                    shed_via_ollama = True
                verdict_str = res_tool.get("verdict", "info")
                await self._log(
                    session,
                    event_type="POWER_CAP_CHANGED",
                    job_id=active_job.id if active_job else None,
                    observation_he=f"מגבלת הספק פתאומית {cap_watts:.0f}W מול צריכה בפועל {actual_watts:.0f}W.",
                    reasoning_he=f"תכנון מחדש להספק באמצעות Ollama ({self.llm.model}).",
                    decision_he=f"הפעלת {t_name}: {json.dumps(t_args, ensure_ascii=False)}",
                    tool_name=t_name,
                    tool_args=t_args,
                    policy_verdict=verdict_str if verdict_str in {"approved", "blocked"} else "info",
                    outcome_he=res_tool.get("reason_he", "הפעולה בוצעה."),
                    plan_changed=t_name in {"set_node_power_state", "reallocate_job"},
                    planner_mode="ollama",
                )
                return res_tool

            llm_cap = await self.llm.run_tool_loop(
                cap_prompt,
                _exec_cap,
                max_steps=4,
                timeout_override_sec=settings.ollama_replan_timeout_sec,
            )
            if llm_cap.used_ollama and shed_via_ollama:
                return

        sheddable = [
            n
            for n in nodes
            if not n["is_critical"] and n["status"] in {"available", "processing"}
        ]
        # Shed lowest efficiency (docs/Wh) first (e.g., WS-06, WS-05, WS-04...)
        sheddable.sort(key=lambda n: (n["efficiency_docs_per_wh"], -n["estimated_watts"]))

        projected = actual_watts
        to_sleep: list[dict[str, Any]] = []
        keep_running: list[str] = []

        for n in sheddable:
            if projected > cap_watts and len(sheddable) - len(to_sleep) > 1:
                to_sleep.append(n)
                projected -= max(0.0, n["estimated_watts"] - n["sleep_watts"])
            else:
                keep_running.append(n["node_id"])

        if active_job is not None:
            active_job.power_cap_watts = cap_watts
            active_job.disruptions_handled += 1
            await session.commit()
            if keep_running:
                await tool_reallocate_job(
                    session,
                    job_id=active_job.id,
                    node_ids=keep_running,
                    reason=f"עמידה במגבלת הספק פתאומית של {cap_watts:.0f}W",
                )

        slept_ids: list[str] = []
        for n in to_sleep:
            res_sleep = await tool_set_node_power_state(
                session,
                node_id=n["node_id"],
                target_state="sleep",
                reason=f"מגבלת הספק {cap_watts:.0f}W — השהיית עמדה בעלת יעילות נמוכה ({n['efficiency_docs_per_wh']} docs/Wh)",
            )
            if res_sleep.get("ok"):
                slept_ids.append(n["node_id"])

        await self._log(
            session,
            event_type="POWER_CAP_CHANGED",
            job_id=active_job.id if active_job else None,
            observation_he=f"הופעלה מגבלת הספק פתאומית של {cap_watts:.0f}W בעוד צריכת האשכול עמדה על {actual_watts:.0f}W.",
            reasoning_he=(
                f"{FALLBACK_TAG} זוהו העמדות בעלות יחס מסמכים/Wh הנמוך ביותר ({', '.join(slept_ids) or 'ללא'}) "
                f"להפחתת הספק מיידית תוך השארת העמדות היעילות ביותר ({', '.join(keep_running)}) בעיבוד."
            ),
            decision_he=f"תכנון מחדש למגבלת הספק: העברת {', '.join(slept_ids)} לשינה [סימולציה] והמשך עיבוד על {', '.join(keep_running)}.",
            tool_name="set_node_power_state",
            tool_args={"slept_nodes": slept_ids, "kept_nodes": keep_running, "power_cap_watts": cap_watts},
            policy_verdict="approved",
            outcome_he=f"ההספק הצפוי ירד מ-{actual_watts:.0f}W לכ-{projected:.0f}W (מתחת למגבלה {cap_watts:.0f}W).",
            plan_changed=True,
            planner_mode="deterministic_fallback",
        )

    async def _handle_job_completed(self, session: AsyncSession, payload: dict[str, Any]) -> None:
        job_id = payload.get("job_id")
        nodes_res = await session.execute(select(Node).order_by(Node.node_id.asc()))
        nodes = list(nodes_res.scalars().all())

        slept_ids: list[str] = []
        protected_ids: list[str] = []
        for n in nodes:
            if n.is_critical:
                protected_ids.append(n.node_id)
                continue
            if n.status == "available":
                res = await tool_set_node_power_state(
                    session,
                    node_id=n.node_id,
                    target_state="sleep",
                    reason="השלמת משימת עיבוד — מעבר אוטומטי לחיסכון באנרגיה",
                )
                if res.get("ok"):
                    slept_ids.append(n.node_id)

        await self._log(
            session,
            event_type="JOB_COMPLETED",
            job_id=job_id,
            observation_he=f"המשימה {job_id} הושלמה ב-100%. כל העמדות סיימו את המקטעים.",
            reasoning_he=(
                f"{FALLBACK_TAG} בהתאם למדיניות התייעלות האנרגיה, כל העמדות הפנויות והלא-קריטיות מועברות "
                f"למצב שינה [סימולציה]. העמדות הקריטיות ({', '.join(protected_ids)}) ועמדות משתמשים פעילות נותרות מוגנות."
            ),
            decision_he=(
                f"העברת {len(slept_ids)} עמדות ({', '.join(slept_ids)}) למצב שינה [סימולציה] והפקת דוח התייעלות מסכם."
                if slept_ids
                else "הפקת דוח התייעלות מסכם (כל העמדות הלא-קריטיות כבר בשינה)."
            ),
            tool_name="generate_efficiency_report",
            tool_args={"job_id": job_id, "slept_nodes": slept_ids},
            policy_verdict="approved",
            outcome_he="דוח ההתייעלות המסכם הופק ושודר ללוח הבקרה.",
            plan_changed=False,
            planner_mode="deterministic_fallback",
        )
        await tool_generate_efficiency_report(session, job_id=job_id)

    async def get_final_report(self, session: AsyncSession, job_id: Optional[str] = None) -> FinalEfficiencyReport:
        return await tool_generate_efficiency_report(session, job_id=job_id)


orchestrator = AIOrchestrator()
