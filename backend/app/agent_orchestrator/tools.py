"""Policy-gated tools exposed to the AI Orchestrator (Ollama tool calling & fallback planner)."""

from __future__ import annotations

import json
from datetime import UTC
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.engines.compute_engine import compute_engine, serialize_job, serialize_node
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import AgentLog, Job, Node, utcnow
from backend.app.schemas import FinalEfficiencyReport, OrgScaleSimulationRequest
from backend.app.ws_hub import ws_hub

OLLAMA_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_cluster_state",
            "description": "Retrieve live status, CPU/RAM/wattage telemetry, efficiency (docs/Wh), critical flags, active jobs, and active power policy across all cluster endpoints.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "estimate_plan",
            "description": "Estimate completion time (sec), cluster power draw (W), energy consumption (Wh), cost (ILS), and SLA/power-cap compliance for running a document batch on a chosen subset of node IDs.",
            "parameters": {
                "type": "object",
                "properties": {
                    "doc_count": {"type": "integer", "description": "Number of documents to embed."},
                    "node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Candidate endpoint IDs (e.g., ['WS-02', 'WS-03', 'WS-01']).",
                    },
                    "deadline_sec": {"type": "integer", "description": "Target deadline in seconds."},
                    "power_cap_watts": {
                        "type": "number",
                        "description": "Optional maximum cluster wattage constraint.",
                    },
                },
                "required": ["doc_count", "node_ids", "deadline_sec"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_compute_job",
            "description": "Start a policy-gated distributed ONNX embedding job on the selected eligible workstations.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Concise Hebrew title for the compute job."},
                    "doc_count": {"type": "integer", "description": "Total synthetic documents to process."},
                    "node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Selected eligible non-critical available node IDs.",
                    },
                    "deadline_sec": {"type": "integer", "description": "Target deadline in seconds."},
                    "priority": {
                        "type": "string",
                        "enum": ["low", "normal", "high", "critical"],
                        "description": "Job scheduling priority.",
                    },
                },
                "required": ["title", "doc_count", "node_ids", "deadline_sec"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reallocate_job",
            "description": "Reallocate a running job to an updated list of eligible nodes after a user return, node crash, or power cap change.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Running job ID."},
                    "node_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Updated list of eligible node IDs.",
                    },
                    "reason": {"type": "string", "description": "Concise Hebrew justification."},
                },
                "required": ["job_id", "node_ids", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_node_power_state",
            "description": "Transition a non-critical, non-user-active endpoint to sleep [simulation] or wake it to available under Policy Engine approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node_id": {
                        "type": "string",
                        "description": "Target node ID (never critical WS-07 or user_active).",
                    },
                    "target_state": {
                        "type": "string",
                        "enum": ["sleep", "wake"],
                        "description": "Desired power state.",
                    },
                    "reason": {"type": "string", "description": "Concise Hebrew justification."},
                },
                "required": ["node_id", "target_state", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "generate_efficiency_report",
            "description": "Compile and broadcast the final Hebrew executive efficiency report for a completed job.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Completed job ID."},
                },
                "required": ["job_id"],
            },
        },
    },
]


def topology_disclosure_text(topology: str) -> str:
    if topology == "esxi_multi_vm":
        return "סביבת מכונות וירטואליות נפרדות (VMware ESXi Multi-VM): כל עמדה פועלת כ-VM עצמאי ברשת המעבדה."
    if topology == "esxi_docker_single_host":
        return (
            "לתשומת לב: הרצת מכולות Docker על מארח פיזי יחיד מדגימה תזמון מבוזר אמיתי, הפסקה מתחת לשנייה "
            "ותזמור אוטונומי — ואינה מכפילה את ליבות ה-CPU הפיזיות של המארח."
        )
    return (
        "לתשומת לב: הרצת תהליכי סוכנים מקומיים על מחשב יחיד מדגימה תזמון מבוזר אמיתי, עיבוד ONNX אמיתי "
        "והפסקה מתחת לשנייה — ואינה מכפילה את ליבות ה-CPU הפיזיות של המחשב."
    )


async def tool_get_cluster_state(session: AsyncSession) -> dict[str, Any]:
    nodes_res = await session.execute(select(Node).order_by(Node.node_id.asc()))
    nodes = list(nodes_res.scalars().all())
    jobs_res = await session.execute(
        select(Job).where(Job.status.in_(["running", "queued"])).order_by(Job.created_at.desc())
    )
    active_jobs = list(jobs_res.scalars().all())
    policy = await policy_engine.get_state(session)
    power_summary = energy_engine.compute_cluster_power_summary(nodes)

    return {
        "power_summary": power_summary,
        "policy": {
            "kill_switch_active": policy.kill_switch_active,
            "max_cpu_percent": policy.max_cpu_percent,
            "max_cluster_power_watts": policy.max_cluster_power_watts,
            "tariff_ils_per_kwh": policy.tariff_ils_per_kwh,
            "allow_real_os_sleep": policy.allow_real_os_sleep,
        },
        "nodes": [serialize_node(n) for n in nodes],
        "active_jobs": [serialize_job(j) for j in active_jobs],
    }


async def tool_estimate_plan(
    session: AsyncSession,
    *,
    doc_count: int,
    node_ids: list[str],
    deadline_sec: int,
    power_cap_watts: float | None = None,
) -> dict[str, Any]:
    nodes_res = await session.execute(select(Node))
    all_nodes = {n.node_id: n for n in nodes_res.scalars().all()}
    policy = await policy_engine.get_state(session)
    effective_cap = power_cap_watts if power_cap_watts is not None else policy.max_cluster_power_watts

    selected = [all_nodes[nid] for nid in node_ids if nid in all_nodes]
    if not selected:
        return {
            "feasible": False,
            "reason_he": "לא נבחרו עמדות תקינות לתכנית.",
            "estimated_time_sec": 9999.0,
            "projected_cluster_watts": 0.0,
        }

    # On single-host local mode, scale parallel throughput mildly to reflect shared CPU contention
    parallel_scale = 0.78 if len(selected) > 2 else 1.0
    combined_dps = sum((n.measured_docs_per_sec or n.estimated_docs_per_sec) for n in selected) * parallel_scale
    est_time_sec = round(doc_count / max(combined_dps, 0.5), 1)

    selected_set = set(node_ids)
    projected_watts = 0.0
    compute_watts = 0.0
    for nid, n in all_nodes.items():
        if n.status in {"offline", "error"}:
            continue
        if nid in selected_set:
            w = n.idle_watts + (n.load_watts - n.idle_watts) * 0.78
            projected_watts += w
            compute_watts += w
        else:
            projected_watts += n.estimated_watts

    est_energy_wh = round(compute_watts * (est_time_sec / 3600.0), 4)
    est_cost_ils = round((est_energy_wh / 1000.0) * policy.tariff_ils_per_kwh, 5)
    avg_eff = round(sum(n.efficiency_docs_per_wh for n in selected) / len(selected), 1)
    meets_deadline = est_time_sec <= deadline_sec
    within_cap = effective_cap is None or projected_watts <= effective_cap

    return {
        "node_ids": [n.node_id for n in selected],
        "doc_count": doc_count,
        "deadline_sec": deadline_sec,
        "estimated_time_sec": est_time_sec,
        "combined_docs_per_sec": round(combined_dps, 2),
        "projected_cluster_watts": round(projected_watts, 1),
        "projected_compute_watts": round(compute_watts, 1),
        "estimated_energy_wh": est_energy_wh,
        "estimated_cost_ils": est_cost_ils,
        "avg_efficiency_docs_per_wh": avg_eff,
        "meets_deadline": meets_deadline,
        "within_power_cap": within_cap,
        "feasible": meets_deadline and within_cap,
    }


async def tool_start_compute_job(
    session: AsyncSession,
    *,
    title: str,
    doc_count: int,
    node_ids: list[str],
    deadline_sec: int,
    priority: str = "normal",
    goal_text_he: str = "",
    power_cap_watts: float | None = None,
    planner_mode: str = "deterministic_fallback",
) -> dict[str, Any]:
    job, verdict = await compute_engine.create_job(
        session,
        title=title,
        goal_text_he=goal_text_he or title,
        task_type="rag_embeddings",
        doc_count=doc_count,
        node_ids=node_ids,
        deadline_sec=deadline_sec,
        priority=priority,
        power_cap_watts=power_cap_watts,
        planner_mode=planner_mode,
        actor="ai_orchestrator",
    )
    if job is None:
        return {"ok": False, **verdict}
    return {"ok": True, "job": serialize_job(job), **verdict}


async def tool_reallocate_job(
    session: AsyncSession,
    *,
    job_id: str,
    node_ids: list[str],
    reason: str,
) -> dict[str, Any]:
    return await compute_engine.reallocate_job(
        session,
        job_id=job_id,
        node_ids=node_ids,
        reason=reason,
        actor="ai_orchestrator",
    )


async def tool_set_node_power_state(
    session: AsyncSession,
    *,
    node_id: str,
    target_state: str,
    reason: str,
) -> dict[str, Any]:
    return await compute_engine.set_node_power_state(
        session,
        node_id=node_id,
        target_state=target_state,
        reason=reason,
        actor="ai_orchestrator",
    )


async def tool_generate_efficiency_report(
    session: AsyncSession,
    *,
    job_id: str | None = None,
) -> FinalEfficiencyReport:
    if job_id:
        job = await session.get(Job, job_id)
    else:
        res = await session.execute(select(Job).order_by(Job.created_at.desc()).limit(1))
        job = res.scalar_one_or_none()

    nodes_res = await session.execute(select(Node).order_by(Node.node_id.asc()))
    nodes = list(nodes_res.scalars().all())
    policy = await policy_engine.get_state(session)

    critical_nodes = [n.node_id for n in nodes if n.is_critical]
    slept_nodes = [n.node_id for n in nodes if n.status == "sleep"]

    if job is None:
        # Synthesize current cluster state report if requested before any job ran
        org_proj = energy_engine.simulate_enterprise_scale(
            OrgScaleSimulationRequest(tariff_ils_per_kwh=policy.tariff_ils_per_kwh)
        )
        return FinalEfficiencyReport(
            job_id="N/A",
            title="דוח מצב מעבדה נוכחי",
            goal_text_he="טרם הורצה משימת עיבוד במחזור הנוכחי.",
            generated_at=utcnow(),
            status="idle",
            planner_mode="deterministic_fallback",
            planner_label_he="מצב תכנון מקומי גיבוי",
            deployment_topology=settings.deployment_topology,
            topology_disclosure_he=topology_disclosure_text(settings.deployment_topology),
            sleep_simulation_disclosure_he=(
                "פעולות שינה והתעוררות במעבדה הווירטואלית מסומנות [סימולציה] לצורך הדגמה בטוחה "
                "(ניתן להפעיל שינה אמיתית במערכת הפעלה ייעודית דרך ALLOW_REAL_OS_SLEEP=true)."
            ),
            total_docs=0,
            completed_docs=0,
            duration_sec=0.0,
            throughput_docs_per_sec=0.0,
            nodes_used=[],
            nodes_slept_after_job=slept_nodes,
            critical_nodes_protected=critical_nodes,
            disruptions_handled=0,
            preemptions_count=0,
            last_preemption_ms=None,
            human_interventions=0,
            energy_consumed_wh=0.0,
            baseline_energy_wh=0.0,
            energy_saved_wh=0.0,
            energy_savings_pct=0.0,
            cost_ils=0.0,
            savings_ils=0.0,
            tariff_ils_per_kwh=policy.tariff_ils_per_kwh,
            enterprise_projection=org_proj,
            executive_summary_he="המערכת מוכנה להרצת משימת עיבוד מבוזר בעברית.",
            key_events=[],
        )

    started = job.started_at or job.created_at
    ended = job.completed_at or utcnow()
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    if ended.tzinfo is None:
        ended = ended.replace(tzinfo=UTC)
    duration_sec = round(max(0.5, (ended - started).total_seconds()), 2)

    try:
        nodes_used = json.loads(job.assigned_node_ids_json or "[]")
    except Exception:
        nodes_used = []
    # Include any node that processed docs during this run
    for n in nodes:
        if n.total_docs_processed > 0 and n.node_id not in nodes_used:
            nodes_used.append(n.node_id)

    savings_pct = (
        round((job.energy_saved_wh / job.baseline_energy_wh) * 100.0, 1) if job.baseline_energy_wh > 0 else 0.0
    )

    logs_res = await session.execute(
        select(AgentLog).where(AgentLog.job_id == job.id).order_by(AgentLog.timestamp.asc()).limit(25)
    )
    key_events = [
        {
            "timestamp": log.timestamp.isoformat(),
            "event_type": log.event_type,
            "decision_he": log.decision_he,
            "policy_verdict": log.policy_verdict,
            "plan_changed": log.plan_changed,
        }
        for log in logs_res.scalars().all()
    ]

    org_proj = energy_engine.simulate_enterprise_scale(
        OrgScaleSimulationRequest(tariff_ils_per_kwh=policy.tariff_ils_per_kwh)
    )

    planner_label = (
        f"Ollama מקומי ({settings.ollama_model})" if job.planner_mode == "ollama" else "מצב תכנון מקומי גיבוי"
    )
    exec_summary = (
        f"הושלם עיבוד מבוזר אמיתי (ONNX multilingual-e5-small) של {job.completed_docs}/{job.total_docs} "
        f"מסמכים תוך {duration_sec:.1f} שניות בקצב ממוצע של {job.throughput_docs_per_sec:.1f} מסמכים/שנייה. "
        f"הסוכן טיפל אוטונומית ב-{job.disruptions_handled} אירועי שיבוש עם {job.human_interventions} "
        f"התערבויות ידניות, חסך {savings_pct:.1f}% באנרגיה לעומת מצב ללא ניהול, "
        f"העביר {len(slept_nodes)} עמדות לא נחוצות למצב שינה [סימולציה] ושמר על הגנה מלאה על "
        f"עמדות קריטיות ({', '.join(critical_nodes)}) ועל קדימות המשתמשים."
    )

    report = FinalEfficiencyReport(
        job_id=job.id,
        title=job.title,
        goal_text_he=job.goal_text_he,
        generated_at=utcnow(),
        status=job.status,
        planner_mode=job.planner_mode,
        planner_label_he=planner_label,
        deployment_topology=settings.deployment_topology,
        topology_disclosure_he=topology_disclosure_text(settings.deployment_topology),
        sleep_simulation_disclosure_he=(
            "מצבי שינה במעבדה זו מסומנים במפורש [סימולציה] לצורך הדגמה בטוחה ומתועדת "
            "(ללא כיבוי אמיתי של מחשב הפיתוח; קיים דגל ALLOW_REAL_OS_SLEEP=true למכונות ייעודיות)."
        ),
        total_docs=job.total_docs,
        completed_docs=job.completed_docs,
        duration_sec=duration_sec,
        throughput_docs_per_sec=round(job.throughput_docs_per_sec, 2),
        nodes_used=sorted(set(nodes_used)),
        nodes_slept_after_job=slept_nodes,
        critical_nodes_protected=critical_nodes,
        disruptions_handled=job.disruptions_handled,
        preemptions_count=job.preemptions_count,
        last_preemption_ms=round(job.last_preemption_ms, 1) if job.last_preemption_ms is not None else None,
        human_interventions=job.human_interventions,
        energy_consumed_wh=round(job.energy_consumed_wh, 4),
        baseline_energy_wh=round(job.baseline_energy_wh, 4),
        energy_saved_wh=round(job.energy_saved_wh, 4),
        energy_savings_pct=savings_pct,
        cost_ils=round(job.cost_ils, 5),
        savings_ils=round(job.savings_ils, 5),
        tariff_ils_per_kwh=policy.tariff_ils_per_kwh,
        enterprise_projection=org_proj,
        executive_summary_he=exec_summary,
        key_events=key_events,
    )

    await ws_hub.broadcast_dashboard("final_report", report.model_dump(mode="json"))
    return report


async def tool_get_cluster_state_compact(session: AsyncSession) -> dict[str, Any]:
    """Compact ~200-token cluster view optimized for fast CPU-only local Ollama tool calling."""
    nodes_res = await session.execute(select(Node).order_by(Node.efficiency_docs_per_wh.desc()))
    nodes = list(nodes_res.scalars().all())
    jobs_res = await session.execute(select(Job).where(Job.status.in_(["running", "queued"])))
    active_jobs = list(jobs_res.scalars().all())
    policy = await policy_engine.get_state(session)
    power_summary = energy_engine.compute_cluster_power_summary(nodes)
    return {
        "watts": round(power_summary["actual_watts"]),
        "cap_w": policy.max_cluster_power_watts,
        "nodes": [
            {
                "id": n.node_id,
                "st": n.status,
                "docs_wh": round(n.efficiency_docs_per_wh),
                "idle_w": round(n.idle_watts),
                "load_w": round(n.load_watts),
                "crit": n.is_critical,
            }
            for n in nodes
        ],
        "running_jobs": [
            {
                "id": j.id,
                "done": j.completed_docs,
                "total": j.total_docs,
                "nodes": json.loads(j.assigned_node_ids_json or "[]"),
            }
            for j in active_jobs
        ],
    }


async def dispatch_tool_call(
    session: AsyncSession,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    goal_text_he: str = "",
    planner_mode: str = "ollama",
) -> dict[str, Any]:
    """Execute a named tool call from Ollama through strict PolicyEngine guardrails."""
    if tool_name == "get_cluster_state":
        return await tool_get_cluster_state_compact(session)
    if tool_name == "estimate_plan":
        return await tool_estimate_plan(
            session,
            doc_count=int(arguments.get("doc_count", 500)),
            node_ids=list(arguments.get("node_ids", [])),
            deadline_sec=int(arguments.get("deadline_sec", 90)),
            power_cap_watts=arguments.get("power_cap_watts"),
        )
    if tool_name == "start_compute_job":
        return await tool_start_compute_job(
            session,
            title=str(arguments.get("title", "עיבוד מסמכים מבוזר")),
            doc_count=int(arguments.get("doc_count", 500)),
            node_ids=list(arguments.get("node_ids", [])),
            deadline_sec=int(arguments.get("deadline_sec", 90)),
            priority=str(arguments.get("priority", "normal")),
            goal_text_he=goal_text_he,
            planner_mode=planner_mode,
        )
    if tool_name == "reallocate_job":
        return await tool_reallocate_job(
            session,
            job_id=str(arguments["job_id"]),
            node_ids=list(arguments.get("node_ids", [])),
            reason=str(arguments.get("reason", "תכנון מחדש אוטונומי")),
        )
    if tool_name == "set_node_power_state":
        return await tool_set_node_power_state(
            session,
            node_id=str(arguments["node_id"]),
            target_state=str(arguments.get("target_state", "sleep")),
            reason=str(arguments.get("reason", "אופטימיזציית אנרגיה אוטונומית")),
        )
    if tool_name == "generate_efficiency_report":
        report = await tool_generate_efficiency_report(session, job_id=arguments.get("job_id"))
        return report.model_dump(mode="json")
    return {"ok": False, "error": f"Unknown tool: {tool_name}"}
