"""Constrained Strategic AI Orchestrator — Hebrew NL goal parsing, shared scheduler, zero remote power control.

Control-boundary invariants (Section 4.8):
- ZERO hardcoded workstation selections (`WS-01`..`WS-10`) anywhere in prompts or fallback logic.
- ZERO remote sleep/wake/shutdown calls — endpoint agents own presence, withdrawal, and shutdown.
- Prevents duplicate job creation if Ollama already called `start_compute_job` before timing out/erroring.
- Under unavoidable power-cap shortfall, pauses compute and reports shortfall transparently; NEVER sleeps a PC.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.agent_orchestrator.llm_client import OllamaClient
from backend.app.agent_orchestrator.tools import (
    dispatch_tool_call,
    tool_estimate_plan,
    tool_generate_efficiency_report,
    tool_get_cluster_state_compact,
    tool_reallocate_job,
    tool_start_compute_job,
)
from backend.app.database import async_session_factory
from backend.app.engines.compute_engine import compute_engine, serialize_job
from backend.app.engines.policy_engine import policy_engine
from backend.app.engines.scheduler import select_and_rank_targets
from backend.app.models import AgentLog, Job, Node, Site
from backend.app.schemas import FinalEfficiencyReport, GoalSubmitRequest
from backend.app.ws_hub import ws_hub

logger = logging.getLogger("computegrid.orchestrator")

FALLBACK_TAG = "[מצב תכנון מקומי גיבוי]"


def parse_hebrew_goal(
    goal_text: str,
    explicit_docs: int | None,
    explicit_deadline: int | None,
    explicit_sites: list[str] | None = None,
) -> tuple[int, int, list[str] | None]:
    """Extract document count, deadline in seconds, and optional site restriction from Hebrew goals."""
    docs = explicit_docs
    if docs is None:
        m_docs = re.search(r"(\d{1,4})\s*(?:מסמכים|מסמך|קבצים|docs)", goal_text, re.IGNORECASE)
        docs = int(m_docs.group(1)) if m_docs else 500
    docs = max(10, min(2000, docs))

    deadline = explicit_deadline
    if deadline is None:
        m_sec = re.search(r"(\d{1,4})\s*(?:שניות|שניה|שנייה|sec)", goal_text, re.IGNORECASE)
        m_min = re.search(r"(\d{1,2})\s*(?:דקות|דקה|min)", goal_text, re.IGNORECASE)
        if m_sec:
            deadline = int(m_sec.group(1))
        elif m_min:
            deadline = int(m_min.group(1)) * 60
        else:
            deadline = 90
    deadline = max(15, min(3600, deadline))

    sites = list(explicit_sites) if explicit_sites else None
    if sites is None:
        detected: list[str] = []
        if re.search(r"(?:SITE-A|אתר\s*א['׳]?)", goal_text, re.IGNORECASE):
            detected.append("SITE-A")
        if re.search(r"(?:SITE-B|אתר\s*ב['׳]?)", goal_text, re.IGNORECASE):
            detected.append("SITE-B")
        if len(detected) == 1 and re.search(r"(?:בלבד|רק\s+ב|מוגבל\s+ל)", goal_text):
            sites = detected
    return docs, deadline, sites


class AIOrchestrator:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        llm_client: OllamaClient | None = None,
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
            "active_label_he": (f"Ollama מקומי ({self.llm.model})" if ollama_ok else "מצב תכנון מקומי גיבוי"),
        }

    async def _log(
        self,
        session: AsyncSession,
        *,
        event_type: str,
        observation_he: str,
        reasoning_he: str,
        decision_he: str,
        tool_name: str | None = None,
        tool_args: dict[str, Any] | None = None,
        policy_verdict: str = "info",
        outcome_he: str = "",
        plan_changed: bool = False,
        job_id: str | None = None,
        site_id: str | None = None,
        node_id: str | None = None,
        actor: str = "ai_orchestrator",
        actor_role: str = "system",
        reason_code: str | None = None,
        planner_mode: str = "deterministic_fallback",
    ) -> AgentLog:
        entry = AgentLog(
            job_id=job_id,
            site_id=site_id,
            node_id=node_id,
            actor=actor,
            actor_role=actor_role,
            reason_code=reason_code,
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
                "site_id": entry.site_id,
                "node_id": entry.node_id,
                "actor": entry.actor,
                "actor_role": entry.actor_role,
                "reason_code": entry.reason_code,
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

    async def submit_goal(
        self,
        session: AsyncSession,
        req: GoalSubmitRequest,
        *,
        actor: str = "operator",
        actor_role: str = "operator",
    ) -> dict[str, Any]:
        policy = await policy_engine.get_state(session)
        if policy.kill_switch_active:
            verdict = await policy_engine.evaluate(
                session,
                action="start_job",
                context={"task_type": "rag_embeddings"},
                actor=actor,
                actor_role=actor_role,
            )
            await self._log(
                session,
                event_type="POLICY_BLOCKED",
                actor=actor,
                actor_role=actor_role,
                reason_code="KILL_SWITCH_ACTIVE",
                observation_he="התקבלה מטרת עיבוד בזמן שעצירת החירום הננעלת פעילה.",
                reasoning_he="מנוע המדיניות חוסם כל שיגור משימה עד לשחרור עצירת החירום באישור מנהל.",
                decision_he="הבקשה נדחתה ללא שיגור.",
                tool_name="start_compute_job",
                policy_verdict="blocked",
                outcome_he=verdict.reason_he,
            )
            return {"ok": False, "blocked": True, "reason_he": verdict.reason_he, "job": None}

        doc_count, deadline_sec, allowed_sites = parse_hebrew_goal(
            req.goal_text_he, req.doc_count, req.deadline_sec, req.allowed_sites
        )
        effective_cap = req.power_cap_watts if req.power_cap_watts is not None else policy.max_cluster_power_watts

        # Try local Ollama first; NEVER duplicate job if start_compute_job already succeeded!
        created_job: dict[str, Any] | None = None
        if await self.llm.is_available():
            compact_snapshot = await tool_get_cluster_state_compact(session)
            prompt = (
                f"מטרת העיבוד: {req.goal_text_he}\n"
                f"פרמטרים שפוענחו: {doc_count} מסמכים | יעד {deadline_sec} שניות | "
                f"אתרים מורשים: {allowed_sites or 'כל האתרים הכשירים'} | "
                f"מגבלת הספק: {effective_cap if effective_cap else 'ללא מגבלה'}.\n"
                f"מצב עמדות compute_only והאתרים: {json.dumps(compact_snapshot, ensure_ascii=False)}\n"
                "הפעל את start_compute_job דרך המתזמן המאושר (אל תיגע בחשמל של אף עמדה)."
            )

            async def _exec(t_name: str, t_args: dict[str, Any]) -> dict[str, Any]:
                nonlocal created_job
                if t_name == "start_compute_job":
                    if created_job is not None:
                        return {"ok": True, "job": created_job, "reason_he": "המשימה כבר שוגרה (מניעת כפילות)."}
                    t_args = {
                        **t_args,
                        "doc_count": doc_count,
                        "deadline_sec": deadline_sec,
                        "priority": req.priority,
                        "allowed_sites": allowed_sites,
                    }
                res = await dispatch_tool_call(
                    session,
                    t_name,
                    t_args,
                    goal_text_he=req.goal_text_he,
                    planner_mode="ollama",
                    allowed_sites=allowed_sites,
                )
                if t_name == "start_compute_job" and res.get("ok"):
                    created_job = res.get("job")
                verdict_str = res.get("verdict", "info")
                await self._log(
                    session,
                    event_type="PLAN_CREATED" if t_name == "start_compute_job" else "GOAL_SUBMITTED",
                    job_id=created_job["id"] if created_job else None,
                    site_id=(allowed_sites[0] if allowed_sites and len(allowed_sites) == 1 else None),
                    actor=actor,
                    actor_role=actor_role,
                    reason_code=res.get("rule_name"),
                    observation_he=f"סוכן Ollama ({self.llm.model}) הפעיל את הכלי {t_name}.",
                    reasoning_he=f"תכנון באמצעות {self.llm.model} בכפוף לגבולות המתזמן הדטרמיניסטי.",
                    decision_he=f"קריאה ל-{t_name} ({doc_count} מסמכים, יעד {deadline_sec}s).",
                    tool_name=t_name,
                    tool_args=t_args,
                    policy_verdict=verdict_str if verdict_str in {"approved", "blocked"} else "info",
                    outcome_he=res.get("reason_he", "הפעולה הושלמה."),
                    planner_mode="ollama",
                )
                return res

            llm_res = await self.llm.run_tool_loop(prompt, _exec, max_steps=3, stop_after_tool="start_compute_job")
            # Guard against duplicate job creation even if Ollama errored/timed out AFTER creating the job!
            if created_job is not None:
                await self._log(
                    session,
                    event_type="PLAN_SUMMARY",
                    job_id=created_job["id"],
                    actor=actor,
                    actor_role=actor_role,
                    reason_code="OLLAMA_PLAN_LAUNCHED",
                    observation_he=f"מטרה: {doc_count} מסמכים תוך {deadline_sec} שניות.",
                    reasoning_he=llm_res.final_message_he or "המשימה שוגרה דרך המתזמן המאומת.",
                    decision_he=f"משימה {created_job['id']} שוגרה על {len(created_job.get('assigned_node_ids', []))} עמדות.",
                    policy_verdict="approved",
                    outcome_he="עיבוד ONNX מבוזר פעיל.",
                    planner_mode="ollama",
                )
                return {"ok": True, "planner_mode": "ollama", "job": created_job}

        # Deterministic validated scheduler fallback (zero hardcoded nodes, zero power commands)
        return await self._fallback_plan_goal(
            session,
            goal_text_he=req.goal_text_he,
            doc_count=doc_count,
            deadline_sec=deadline_sec,
            allowed_sites=allowed_sites,
            power_cap_watts=effective_cap,
            priority=req.priority,
            actor=actor,
            actor_role=actor_role,
        )

    async def _fallback_plan_goal(
        self,
        session: AsyncSession,
        *,
        goal_text_he: str,
        doc_count: int,
        deadline_sec: int,
        allowed_sites: list[str] | None,
        power_cap_watts: float | None,
        priority: str,
        actor: str,
        actor_role: str,
    ) -> dict[str, Any]:
        est = await tool_estimate_plan(
            session,
            doc_count=doc_count,
            allowed_sites=allowed_sites,
            deadline_sec=deadline_sec,
            power_cap_watts=power_cap_watts,
        )
        chosen_ids = list(est.get("node_ids", []))
        selected_sites = list(est.get("selected_sites", []))

        await self._log(
            session,
            event_type="PLAN_EVALUATED",
            site_id=(selected_sites[0] if len(selected_sites) == 1 else None),
            actor=actor,
            actor_role=actor_role,
            reason_code=est.get("waiting_reason_code") or "SCHEDULER_PLAN_READY",
            observation_he=(
                f"התקבלה מטרה עבור {doc_count} מסמכים (יעד {deadline_sec} שניות). "
                f"נמצאו {len(chosen_ids)} עמדות compute_only כשירות."
            ),
            reasoning_he=(
                f"{FALLBACK_TAG} המתזמן הדטרמיניסטי דירג הצעות עדכניות לפי אתר מותר, קיבולת פנויה, "
                f"יעילות אנרגטית (docs/Wh) ומגבלת הספק — ללא נגיעה בעמדות מוגנות או energy_only."
            ),
            decision_he=(
                f"הקצאה ל-{len(chosen_ids)} עמדות ({', '.join(chosen_ids)}) באתרים {', '.join(selected_sites)}."
                if chosen_ids
                else f"המשימה תיכנס לתור המתנה: {est.get('reason_he', '')}"
            ),
            tool_name="estimate_plan",
            tool_args={"doc_count": doc_count, "deadline_sec": deadline_sec, "allowed_sites": allowed_sites},
            policy_verdict="info",
            outcome_he=est.get("reason_he") or f"זמן משוער {est.get('estimated_time_sec')}s.",
            planner_mode="deterministic_fallback",
        )

        start_res = await tool_start_compute_job(
            session,
            title=f"עיבוד RAG Embeddings ({doc_count} מסמכים בעברית)",
            doc_count=doc_count,
            node_ids=chosen_ids or None,
            allowed_sites=allowed_sites,
            deadline_sec=deadline_sec,
            priority=priority,
            goal_text_he=goal_text_he,
            power_cap_watts=power_cap_watts,
            planner_mode="deterministic_fallback",
            allow_queue_when_waiting=True,
        )
        job_dict = start_res.get("job")
        await self._log(
            session,
            event_type="PLAN_CREATED",
            job_id=job_dict["id"] if job_dict else None,
            site_id=(selected_sites[0] if len(selected_sites) == 1 else None),
            actor=actor,
            actor_role=actor_role,
            reason_code=start_res.get("rule_name") or (job_dict.get("waiting_reason_code") if job_dict else None),
            observation_he=f"שיגור משימת ONNX ({doc_count} מסמכים).",
            reasoning_he=f"{FALLBACK_TAG} המשימה עברה את שער המדיניות והמתזמן המאוחד.",
            decision_he=(
                f"משימה {job_dict['id']} ({job_dict['status']}) נוצרה." if job_dict else "השיגור נחסם במנוע המדיניות."
            ),
            tool_name="start_compute_job",
            tool_args={"doc_count": doc_count, "allowed_sites": allowed_sites, "deadline_sec": deadline_sec},
            policy_verdict=start_res.get("verdict", "approved" if start_res.get("ok") else "blocked"),
            outcome_he=start_res.get("reason_he", ""),
            planner_mode="deterministic_fallback",
        )
        return {
            "ok": bool(start_res.get("ok")),
            "planner_mode": "deterministic_fallback",
            "job": job_dict,
            "reason_he": start_res.get("reason_he", ""),
        }

    async def handle_event(self, event_type: str, payload: dict[str, Any]) -> None:
        async with self._session_factory() as session:
            policy = await policy_engine.get_state(session)
            if policy.kill_switch_active and event_type != "KILL_SWITCH":
                return

            if event_type in {"USER_RETURNED", "NODE_OFFLINE"}:
                await self._handle_disruption_replan(session, event_type, payload)
            elif event_type == "SITE_OFFLINE":
                await self._handle_site_offline_log(session, payload)
            elif event_type == "POWER_CAP_CHANGED":
                await self._handle_power_cap_replan(session, payload)
            elif event_type == "JOB_COMPLETED":
                await self._handle_job_completed(session, payload)

    async def _handle_disruption_replan(self, session: AsyncSession, event_type: str, payload: dict[str, Any]) -> None:
        affected_node = str(payload.get("node_id", ""))
        affected_site = payload.get("site_id")
        job_id = payload.get("job_id")
        if not job_id:
            active_job = (
                await session.execute(
                    select(Job).where(Job.status == "running").order_by(Job.created_at.desc()).limit(1)
                )
            ).scalar_one_or_none()
            if active_job is None:
                return
            job_id = active_job.id
        else:
            active_job = await session.get(Job, job_id)
            if active_job is None or active_job.status not in {"running", "queued"}:
                return

        policy = await policy_engine.get_state(session)
        all_nodes = list((await session.execute(select(Node))).scalars().all())
        sites_by_id = {s.site_id: s for s in (await session.execute(select(Site))).scalars().all()}
        allowed_sites = json.loads(active_job.allowed_sites_json or "[]") or None

        plan = select_and_rank_targets(
            all_nodes=all_nodes,
            sites_by_id=sites_by_id,
            policy=policy,
            task_type=active_job.task_type,
            allowed_sites=allowed_sites,
            job_power_cap_watts=active_job.power_cap_watts,
        )
        # Preserve healthy nodes still executing THIS job and add newly ranked eligible donors; ALWAYS remove affected_node!
        still_running_ids = [
            n.node_id
            for n in all_nodes
            if n.active_job_id == job_id
            and n.node_id != affected_node
            and n.status == "processing"
            and n.connection_state != "offline"
        ]
        new_ids = list(
            dict.fromkeys([*still_running_ids, *(n.node_id for n in plan.selected_nodes if n.node_id != affected_node)])
        )
        if not new_ids:
            try:
                prev_ids = json.loads(active_job.assigned_node_ids_json or "[]")
            except Exception:
                prev_ids = []
            cleaned_prev = [nid for nid in prev_ids if nid != affected_node]
            active_job.assigned_node_ids_json = json.dumps(cleaned_prev)

        if new_ids:
            await tool_reallocate_job(
                session,
                job_id=job_id,
                node_ids=new_ids,
                reason=f"הקצאה מחדש לעמדות עם הצעה תקפה לאחר {event_type}",
            )
            await self._log(
                session,
                event_type="REPLAN_EXECUTED",
                job_id=job_id,
                site_id=affected_site,
                node_id=affected_node,
                reason_code=payload.get("reason_code") or event_type,
                observation_he=f"אירוע {event_type} בעמדה {affected_node} — המקטע הלא-גמור הוחזר לתור.",
                reasoning_he=f"{FALLBACK_TAG} הקצאה מחדש לעמדות compute_only עם הצעה תקפה בלבד (ללא הערה אוטומטית מרחוק).",
                decision_he=f"המשך עיבוד על {', '.join(new_ids)}.",
                tool_name="reallocate_job",
                tool_args={"job_id": job_id, "node_ids": new_ids},
                policy_verdict="approved",
                outcome_he="העבודה חודשה על עמדות כשירות ללא אובדן מסמכים.",
                plan_changed=True,
                planner_mode="deterministic_fallback",
            )
        else:
            active_job.waiting_reason_code = plan.waiting_reason_code or "NO_ELIGIBLE_NODES"
            active_job.waiting_reason_he = plan.waiting_reason_he or "ממתין להצעות עיבוד תקפות."
            await session.commit()
            await ws_hub.broadcast_dashboard("job_updated", serialize_job(active_job))
            await self._log(
                session,
                event_type=event_type,
                job_id=job_id,
                site_id=affected_site,
                node_id=affected_node,
                reason_code=active_job.waiting_reason_code,
                observation_he=f"אירוע {event_type} בעמדה {affected_node}.",
                reasoning_he=active_job.waiting_reason_he or "אין עמדות כשירות כעת.",
                decision_he="המשימה ממתינה לעמדות זמינות בעלות הצעה תקפה.",
                policy_verdict="info",
                outcome_he="ללא הערה מרחוק — נשמרות גבולות מדיניות ומיקום מידע.",
                plan_changed=True,
                planner_mode="deterministic_fallback",
            )

    async def _handle_site_offline_log(self, session: AsyncSession, payload: dict[str, Any]) -> None:
        sid = str(payload.get("site_id", ""))
        requeued = int(payload.get("requeued_chunks", 0))
        affected_jobs = payload.get("affected_jobs") or []
        await self._log(
            session,
            event_type="SITE_OFFLINE",
            site_id=sid,
            job_id=affected_jobs[0] if affected_jobs else None,
            reason_code="SITE_GATEWAY_LOST",
            observation_he=f"הקשר עם שער האתר {sid} נותק ({requeued} מקטעים הוחזרו לתור).",
            reasoning_he="ההצעות באתר שנותק בוטלו; מקטעים ממשימות לא-מוגבלות ימשיכו באתר הכשיר הנותר, ומשימות מוגבלות אתר ימתינו.",
            decision_he=f"מעבר כשל (Failover) והשהיה מבוקרת עבור אתר {sid}.",
            policy_verdict="info",
            outcome_he=f"טופלו {len(affected_jobs)} משימות מושפעות.",
            plan_changed=requeued > 0,
            planner_mode="deterministic_fallback",
        )

    async def _handle_power_cap_replan(self, session: AsyncSession, payload: dict[str, Any]) -> None:
        cap_watts = payload.get("max_cluster_power_watts")
        if cap_watts is None:
            return
        all_nodes = list((await session.execute(select(Node))).scalars().all())
        sites_by_id = {s.site_id: s for s in (await session.execute(select(Site))).scalars().all()}
        policy = await policy_engine.get_state(session)

        # NEVER sleep a workstation to meet a power cap! Only shed active compute or pause compute on shortfall!
        active_job = (
            await session.execute(select(Job).where(Job.status == "running").order_by(Job.created_at.desc()).limit(1))
        ).scalar_one_or_none()

        processing_nodes = [n for n in all_nodes if n.status == "processing"]
        current_watts = sum(
            n.estimated_watts
            for n in all_nodes
            if n.status not in {"offline", "error"} and n.connection_state != "offline"
        )
        baseline_if_compute_paused = sum(
            (n.idle_watts if n.status == "processing" else n.estimated_watts)
            for n in all_nodes
            if n.status not in {"offline", "error"} and n.connection_state != "offline"
        )

        if baseline_if_compute_paused > cap_watts + 1e-6:
            # Unavoidable baseline exceeds cap -> pause compute and report shortfall transparently!
            if active_job:
                await tool_reallocate_job(
                    session,
                    job_id=active_job.id,
                    node_ids=[],
                    reason=f"השהיית עיבוד: הספק בסיס בלתי-נמנע ({baseline_if_compute_paused:.0f}W) חורג ממגבלת {cap_watts:.0f}W",
                )
                active_job.status = "queued"
                active_job.waiting_reason_code = "BASELINE_EXCEEDS_POWER_CAP"
                active_job.waiting_reason_he = (
                    f"הספק הבסיס הבלתי-נמנע ({baseline_if_compute_paused:.0f}W) חורג ממגבלת ההספק ({cap_watts:.0f}W). "
                    "העיבוד הושהה — אף עמדה לא הועברה לשינה כדי להתאים לגרף."
                )
                await session.commit()
                await ws_hub.broadcast_dashboard("job_updated", serialize_job(active_job))
            await self._log(
                session,
                event_type="POWER_CAP_SHORTFALL",
                job_id=active_job.id if active_job else None,
                reason_code="BASELINE_EXCEEDS_POWER_CAP",
                observation_he=f"מגבלת הספק {cap_watts:.0f}W נמוכה מהספק הבסיס הבלתי-נמנע ({baseline_if_compute_paused:.0f}W).",
                reasoning_he="בהתאם לכללי הבקרה, המערכת משהה עיבוד ומדווחת על פער ההספק — לעולם אינה מרדימה עמדות מרחוק כדי לעמוד במגבלה.",
                decision_he="השהיית עיבוד מבוזר ודיווח על פער הספק.",
                policy_verdict="blocked",
                outcome_he=f"פער בלתי-נמנע של {baseline_if_compute_paused - cap_watts:.0f}W מעל המגבלה.",
                plan_changed=True,
                planner_mode="deterministic_fallback",
            )
            return

        if current_watts > cap_watts + 1e-6 and active_job and processing_nodes:
            # Shed lowest-efficiency processing nodes from the job (without sleeping them!)
            processing_nodes.sort(key=lambda n: n.efficiency_docs_per_wh)
            projected = current_watts
            keep_ids = [n.node_id for n in processing_nodes]
            shed_ids: list[str] = []
            for n in processing_nodes:
                if projected <= cap_watts:
                    break
                delta = max(0.0, n.estimated_watts - n.idle_watts)
                projected -= delta
                shed_ids.append(n.node_id)
                keep_ids.remove(n.node_id)
            await tool_reallocate_job(
                session,
                job_id=active_job.id,
                node_ids=keep_ids,
                reason=f"הפחתת עמדות עיבוד לעמידה במגבלת הספק {cap_watts:.0f}W",
            )
            await self._log(
                session,
                event_type="POWER_CAP_CHANGED",
                job_id=active_job.id,
                reason_code="POWER_CAP_SHED_COMPUTE",
                observation_he=f"מגבלת הספק {cap_watts:.0f}W מול צריכה בפועל {current_watts:.0f}W.",
                reasoning_he="צומצמו עמדות עיבוד פחות יעילות ללא שליחת פקודות שינה מרחוק.",
                decision_he=f"הופחתו {', '.join(shed_ids) or 'ללא'}; ממשיכות: {', '.join(keep_ids) or 'מושהה'}.",
                tool_name="reallocate_job",
                tool_args={"job_id": active_job.id, "node_ids": keep_ids},
                policy_verdict="approved",
                outcome_he=f"הספק צפוי לאחר הפחתת עיבוד: {projected:.0f}W.",
                plan_changed=True,
                planner_mode="deterministic_fallback",
            )
        else:
            # Re-evaluate waiting jobs in case cap was relaxed
            _ = select_and_rank_targets(all_nodes=all_nodes, sites_by_id=sites_by_id, policy=policy)
            await compute_engine.dispatch_pending_chunks(session)

    async def _handle_job_completed(self, session: AsyncSession, payload: dict[str, Any]) -> None:
        job_id = payload.get("job_id")
        nodes = list((await session.execute(select(Node).order_by(Node.node_id.asc()))).scalars().all())
        protected_ids = [n.node_id for n in nodes if n.policy_group == "protected" or n.is_critical]

        # NEVER sleep compute donors on job completion! Endpoints own local power & return to idle/offering.
        await self._log(
            session,
            event_type="JOB_COMPLETED",
            job_id=job_id,
            reason_code="JOB_COMPLETED",
            observation_he=f"המשימה {job_id} הושלמה ב-100% עם תוצרים שמורים ייחודית.",
            reasoning_he=(
                f"{FALLBACK_TAG} עמדות העיבוד שוחררו חזרה למצב המתנה (ללא כיבוי/שינה מרחוק). "
                f"עמדות מוגנות ({', '.join(protected_ids)}) נותרו ללא כל התערבות."
            ),
            decision_he="הפקת דוח יעילות מסכם ושחרור עמדות עיבוד.",
            tool_name="generate_efficiency_report",
            tool_args={"job_id": job_id},
            policy_verdict="approved",
            outcome_he="דוח ההתייעלות המסכם הופק ושודר ללוח הבקרה.",
            plan_changed=False,
            planner_mode="deterministic_fallback",
        )
        await tool_generate_efficiency_report(session, job_id=job_id, broadcast=True)

    async def get_final_report(
        self, session: AsyncSession, job_id: str | None = None, site_scope: str = "ALL"
    ) -> FinalEfficiencyReport:
        """Read-only report retrieval — NEVER broadcasts a new completion event to browsers."""
        return await tool_generate_efficiency_report(session, job_id=job_id, site_scope=site_scope, broadcast=False)


orchestrator = AIOrchestrator()
