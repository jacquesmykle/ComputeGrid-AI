"""Persistent Health & Potential Engine — 8-check ingestion, deduplicated incidents, repair ranking & capacity accounting."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.engines.policy_engine import policy_engine
from backend.app.metrics import (
    OPEN_MAINTENANCE_INCIDENTS,
    OPERATIONAL_STATE_COUNT,
    RECOVERABLE_CPU_CORES,
)
from backend.app.models import (
    Job,
    MaintenanceIncident,
    Node,
    NodeHealthCheck,
    WorkloadOutput,
    utcnow,
)

SEVERITY_URGENCY: dict[str, float] = {
    "critical": 4.0,
    "high": 3.0,
    "medium": 2.0,
    "low": 1.0,
    "info": 0.5,
}


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _parse_iso(raw: str | None, fallback: datetime) -> datetime:
    if not raw:
        return fallback
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except Exception:
        return fallback


def serialize_health_check(chk: NodeHealthCheck) -> dict[str, Any]:
    try:
        metrics = json.loads(chk.metrics_json) if chk.metrics_json else {}
    except Exception:
        metrics = {}
    return {
        "check_name": chk.check_name,
        "status": chk.status,
        "severity": chk.severity,
        "reason_code": chk.reason_code,
        "reason_he": chk.reason_he,
        "evidence_source": chk.evidence_source,
        "safe_remediation_he": chk.safe_remediation_he,
        "metrics": metrics,
        "observed_at": chk.observed_at.isoformat() if chk.observed_at else None,
        "expires_at": chk.expires_at.isoformat() if chk.expires_at else None,
    }


def serialize_incident(inc: MaintenanceIncident) -> dict[str, Any]:
    return {
        "incident_id": inc.incident_id,
        "node_id": inc.node_id,
        "site_id": inc.site_id,
        "check_name": inc.check_name,
        "reason_code": inc.reason_code,
        "reason_he": inc.reason_he,
        "severity": inc.severity,
        "status": inc.status,
        "priority_score": round(inc.priority_score, 2),
        "recommended_action_he": inc.recommended_action_he,
        "recoverable_cpu_cores": round(inc.recoverable_cpu_cores, 2),
        "recoverable_ram_gb": round(inc.recoverable_ram_gb, 2),
        "occurrence_count": inc.occurrence_count,
        "first_observed_at": inc.first_observed_at.isoformat() if inc.first_observed_at else None,
        "last_observed_at": inc.last_observed_at.isoformat() if inc.last_observed_at else None,
        "acknowledged_by": inc.acknowledged_by,
        "acknowledged_at": inc.acknowledged_at.isoformat() if inc.acknowledged_at else None,
        "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None,
        "resolution_note_he": inc.resolution_note_he,
    }


class HealthPotentialEngine:
    """Tracks endpoint health checks, deduplicates maintenance incidents, ranks repairs & quantifies capacity potential."""

    @staticmethod
    def _estimate_forecast_idle_factor(node: Node) -> float:
        """Estimate likely idle hours factor (0.5 .. 2.0) from coarse schedule forecast, deferring to insufficient data."""
        if not node.forecast_window_json:
            return 1.0
        try:
            fw = json.loads(node.forecast_window_json)
            horizon = fw.get("expected_idle_horizon_hours")
            conf = fw.get("confidence_band", "insufficient")
            if conf == "insufficient" or horizon is None:
                return 1.0
            return round(max(0.5, min(2.0, 0.8 + float(horizon) / 12.0)), 2)
        except Exception:
            return 1.0

    @classmethod
    def compute_repair_priority(cls, node: Node, severity: str) -> float:
        """Rank repairs by urgency × expected usable capacity × likely idle time."""
        urgency = SEVERITY_URGENCY.get(severity, 2.0)
        usable_cap = max(1.0, node.enforceable_cpu_cores) * 10.0 + max(1.0, node.enforceable_ram_gb) * 2.0
        tier_boost = 1.3 if node.performance_tier == "strong" else (1.0 if node.performance_tier == "medium" else 0.4)
        idle_factor = cls._estimate_forecast_idle_factor(node)
        return round(urgency * usable_cap * tier_boost * idle_factor, 2)

    async def ingest_health_report(
        self,
        session: AsyncSession,
        node: Node,
        report: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist 8-check health report, deduplicate open incidents, and auto-resolve ONLY on confirmed fresh pass."""
        now = utcnow()
        overall = str(report.get("overall_status", "unknown"))
        checks = report.get("checks") or []
        is_retest = bool(report.get("is_retest_result", False))

        # Protected nodes never open maintenance compute-recovery incidents
        is_protected = node.policy_group == "protected" or node.is_critical or bool(node.protection_reason)

        existing_checks_res = await session.execute(
            select(NodeHealthCheck).where(NodeHealthCheck.node_id == node.node_id)
        )
        existing_checks = {c.check_name: c for c in existing_checks_res.scalars().all()}

        open_inc_res = await session.execute(
            select(MaintenanceIncident).where(
                MaintenanceIncident.node_id == node.node_id,
                MaintenanceIncident.status.in_(["open", "acknowledged", "retesting"]),
            )
        )
        open_incidents = {inc.check_name: inc for inc in open_inc_res.scalars().all()}

        active_faults = 0
        opened_ids: list[str] = []
        resolved_ids: list[str] = []

        for item in checks:
            if not isinstance(item, dict):
                continue
            cname = str(item.get("check_name", ""))
            if not cname:
                continue
            cstatus = str(item.get("status", "unknown"))
            csev = str(item.get("severity", "info"))
            rcode = str(item.get("reason_code", "UNKNOWN"))
            rhe = str(item.get("reason_he", ""))
            src = str(item.get("evidence_source", "agent_probe"))
            remed = item.get("safe_remediation_he")
            metrics_s = json.dumps(item.get("metrics") or {}, ensure_ascii=False)
            obs_at = _parse_iso(item.get("observed_at_utc"), now)
            exp_at = _parse_iso(item.get("expires_at_utc"), now + timedelta(seconds=60))

            row = existing_checks.get(cname)
            if row is None:
                row = NodeHealthCheck(
                    node_id=node.node_id,
                    site_id=node.site_id,
                    check_name=cname,
                    status=cstatus,
                    severity=csev,
                    reason_code=rcode,
                    reason_he=rhe,
                    evidence_source=src,
                    safe_remediation_he=remed,
                    metrics_json=metrics_s,
                    observed_at=obs_at,
                    expires_at=exp_at,
                )
                session.add(row)
                existing_checks[cname] = row
            else:
                row.site_id = node.site_id
                row.status = cstatus
                row.severity = csev
                row.reason_code = rcode
                row.reason_he = rhe
                row.evidence_source = src
                row.safe_remediation_he = remed
                row.metrics_json = metrics_s
                row.observed_at = obs_at
                row.expires_at = exp_at
                row.updated_at = now

            if is_protected:
                continue

            if cstatus == "fail":
                active_faults += 1
                inc = open_incidents.get(cname)
                prio = self.compute_repair_priority(node, csev)
                if inc is None:
                    inc_id = f"INC-{node.node_id}-{uuid.uuid4().hex[:6].upper()}"
                    inc = MaintenanceIncident(
                        incident_id=inc_id,
                        node_id=node.node_id,
                        site_id=node.site_id,
                        check_name=cname,
                        reason_code=rcode,
                        reason_he=rhe,
                        severity=csev,
                        status="open",
                        priority_score=prio,
                        recommended_action_he=str(remed or "בדוק את העמדה והפעל בדיקת תקינות מחדש."),
                        recoverable_cpu_cores=round(node.enforceable_cpu_cores, 2),
                        recoverable_ram_gb=round(node.enforceable_ram_gb, 2),
                        occurrence_count=1,
                        first_observed_at=obs_at,
                        last_observed_at=obs_at,
                    )
                    session.add(inc)
                    open_incidents[cname] = inc
                    opened_ids.append(inc_id)
                else:
                    # Deduplicate: update existing active incident instead of inserting duplicates!
                    inc.reason_code = rcode
                    inc.reason_he = rhe
                    inc.severity = csev
                    inc.priority_score = prio
                    inc.recommended_action_he = str(remed or inc.recommended_action_he)
                    inc.recoverable_cpu_cores = round(node.enforceable_cpu_cores, 2)
                    inc.recoverable_ram_gb = round(node.enforceable_ram_gb, 2)
                    inc.last_observed_at = obs_at
                    inc.occurrence_count += 1
                    if inc.status == "retesting":
                        inc.status = "open"
            elif cstatus in {"pass", "not_applicable"}:
                inc = open_incidents.get(cname)
                if inc is not None:
                    inc.status = "resolved"
                    inc.resolved_at = now
                    inc.resolution_note_he = (
                        "נפתר אוטומטית לאחר בדיקת תקינות מחודשת שעברה בהצלחה."
                        if is_retest
                        else "נפתר אוטומטית לאחר אימות תקינות עדכני מהסוכן."
                    )
                    resolved_ids.append(inc.incident_id)

        node.health_status = overall
        node.active_faults_count = active_faults
        node.health_summary_json = json.dumps(
            {
                "overall_status": overall,
                "active_fault_codes": list(report.get("active_fault_codes") or []),
                "observed_at_utc": report.get("observed_at_utc") or now.isoformat(),
                "is_retest_result": is_retest,
            },
            ensure_ascii=False,
        )
        if is_retest:
            node.last_retest_at = now
        if active_faults > 0:
            # Ensure failed health withdraws any active offer on Master immediately
            node.offer_active = False
            node.offer_id = None
            node.offered_cpu_cores = 0.0
            node.offered_ram_gb = 0.0

        await session.flush()
        return {
            "overall_status": overall,
            "active_faults": active_faults,
            "opened_incidents": opened_ids,
            "resolved_incidents": resolved_ids,
        }

    async def acknowledge_incident(
        self,
        session: AsyncSession,
        *,
        incident_id: str,
        actor: str,
        actor_role: str,
        note_he: str = "",
    ) -> dict[str, Any] | None:
        """Auditable operator acknowledge — NEVER forces health to pass or clears faults!"""
        inc = await session.get(MaintenanceIncident, incident_id)
        if inc is None:
            return None
        now = utcnow()
        if inc.status == "open":
            inc.status = "acknowledged"
        inc.acknowledged_by = actor
        inc.acknowledged_at = now
        if note_he:
            inc.resolution_note_he = note_he
        await policy_engine._record_audit(
            session,
            actor=actor,
            actor_role=actor_role,
            site_id=inc.site_id,
            action="acknowledge_maintenance_incident",
            target_node_id=inc.node_id,
            approved=True,
            rule_name="INCIDENT_ACKNOWLEDGED_HEALTH_UNCHANGED",
            reason_he=f"תקלת תחזוקה {incident_id} בעמדה {inc.node_id} אושרה לטיפול (אינה משחררת הצעות עד לבדיקה תקינה מחדש).",
            context={"incident_id": incident_id, "check_name": inc.check_name, "note_he": note_he},
        )
        await session.commit()
        await session.refresh(inc)
        return serialize_incident(inc)

    async def mark_node_retesting(
        self,
        session: AsyncSession,
        *,
        node_id: str,
        actor: str,
        actor_role: str,
    ) -> list[str]:
        res = await session.execute(
            select(MaintenanceIncident).where(
                MaintenanceIncident.node_id == node_id,
                MaintenanceIncident.status.in_(["open", "acknowledged"]),
            )
        )
        inc_ids: list[str] = []
        for inc in res.scalars().all():
            inc.status = "retesting"
            inc_ids.append(inc.incident_id)
        await policy_engine._record_audit(
            session,
            actor=actor,
            actor_role=actor_role,
            action="request_health_retest",
            target_node_id=node_id,
            approved=True,
            rule_name="HEALTH_RETEST_REQUESTED",
            reason_he=f"התבקשה בדיקת תקינות מחודשת בעמדה {node_id} (ממתין לאימות סוכן).",
            context={"incident_ids": inc_ids},
        )
        await session.commit()
        return inc_ids

    async def get_node_health_detail(self, session: AsyncSession, node_id: str) -> dict[str, Any] | None:
        node = await session.get(Node, node_id)
        if node is None:
            return None
        checks = list(
            (
                await session.execute(
                    select(NodeHealthCheck)
                    .where(NodeHealthCheck.node_id == node_id)
                    .order_by(NodeHealthCheck.check_name.asc())
                )
            )
            .scalars()
            .all()
        )
        incidents = list(
            (
                await session.execute(
                    select(MaintenanceIncident)
                    .where(MaintenanceIncident.node_id == node_id)
                    .order_by(MaintenanceIncident.last_observed_at.desc())
                    .limit(20)
                )
            )
            .scalars()
            .all()
        )
        try:
            hw_inv = json.loads(node.hardware_inventory_json) if node.hardware_inventory_json else {}
        except Exception:
            hw_inv = {}
        try:
            dir_ctx = json.loads(node.directory_context_json) if node.directory_context_json else {}
        except Exception:
            dir_ctx = {}
        try:
            fw = json.loads(node.forecast_window_json) if node.forecast_window_json else None
        except Exception:
            fw = None

        return {
            "node_id": node.node_id,
            "site_id": node.site_id,
            "display_name_he": node.display_name_he,
            "policy_group": node.policy_group,
            "performance_tier": node.performance_tier,
            "initial_cohort": node.initial_cohort,
            "operational_state": node.operational_state,
            "energy_saving_substate": node.energy_saving_substate,
            "health_status": node.health_status,
            "active_faults_count": node.active_faults_count,
            "connected": node.connected,
            "offer_active": node.offer_active,
            "offer_id": node.offer_id,
            "last_retest_at": node.last_retest_at.isoformat() if node.last_retest_at else None,
            "availability_forecast": fw
            or {
                "confidence_band": "insufficient",
                "expected_idle_horizon_hours": None,
                "outcome": "insufficient_data",
            },
            "hardware_inventory": hw_inv,
            "directory_context": dir_ctx,
            "checks": [serialize_health_check(c) for c in checks],
            "incidents": [serialize_incident(i) for i in incidents],
        }

    async def get_fleet_summary(self, session: AsyncSession, site_id: str = "ALL") -> dict[str, Any]:
        """Compute authoritative disjoint cohort counts, operational states, maintenance backlog & potential metrics."""
        nodes_q = select(Node).order_by(Node.node_id.asc())
        if site_id and site_id != "ALL":
            nodes_q = nodes_q.where(Node.site_id == site_id)
        nodes = list((await session.execute(nodes_q)).scalars().all())

        inc_q = select(MaintenanceIncident).order_by(MaintenanceIncident.priority_score.desc())
        if site_id and site_id != "ALL":
            inc_q = inc_q.where(MaintenanceIncident.site_id == site_id)
        incidents = list((await session.execute(inc_q)).scalars().all())

        # Disjoint initial cohort counts (8 strong, 4 medium, 3 weak, 2 protected, 3 faulty = 20)
        cohort_counts: dict[str, int] = {
            "healthy_strong": 0,
            "healthy_medium": 0,
            "weak": 0,
            "protected": 0,
            "faulty": 0,
            "unclassified": 0,
        }
        # Disjoint current operational state counts (each PC counted ONCE!)
        op_counts: dict[str, int] = {
            "protected": 0,
            "energy_saving": 0,
            "unhealthy": 0,
            "temporarily_busy": 0,
            "compute_ready": 0,
            "computing": 0,
            "unknown": 0,
        }
        energy_substates: dict[str, int] = {"eligible": 0, "countdown": 0, "asleep": 0, "off": 0}
        per_site_op: dict[tuple[str, str], int] = {}

        usable_ram_gb = 0.0
        usable_scratch_gb = 0.0
        usable_bandwidth_mbps = 0.0
        offered_cpu_cores = 0.0

        # Count multi-fault nodes ONCE in recoverable capacity!
        unhealthy_compute_nodes: dict[str, Node] = {}
        for n in nodes:
            coh = n.initial_cohort if n.initial_cohort in cohort_counts else "unclassified"
            cohort_counts[coh] += 1

            op = n.operational_state if n.operational_state in op_counts else "unknown"
            op_counts[op] += 1
            per_site_op[(n.site_id, op)] = per_site_op.get((n.site_id, op), 0) + 1

            if op == "energy_saving" and n.energy_saving_substate in energy_substates:
                energy_substates[n.energy_saving_substate] += 1

            if op in {"compute_ready", "computing"}:
                usable_ram_gb += max(0.0, n.offered_ram_gb if n.offer_active else n.enforceable_ram_gb)
                usable_scratch_gb += max(0.0, n.scratch_free_gb)
                usable_bandwidth_mbps += max(0.0, n.network_speed_mbps)
                offered_cpu_cores += max(0.0, n.offered_cpu_cores if n.offer_active else 0.0)

            if op == "unhealthy" and n.policy_group == "compute_only":
                unhealthy_compute_nodes[n.node_id] = n

        open_incidents = [i for i in incidents if i.status in {"open", "acknowledged", "retesting"}]
        resolved_incidents = [i for i in incidents if i.status == "resolved"]

        # Potential LOST (currently open unhealthy nodes, counted ONCE per node even with multiple faults!)
        lost_cpu_cores = round(sum(n.enforceable_cpu_cores for n in unhealthy_compute_nodes.values()), 2)
        lost_ram_gb = round(sum(n.enforceable_ram_gb for n in unhealthy_compute_nodes.values()), 2)

        # Potential RESTORED (unique nodes that had a resolved incident and are no longer unhealthy)
        restored_node_ids = {i.node_id for i in resolved_incidents if i.node_id not in unhealthy_compute_nodes}
        nodes_by_id = {n.node_id: n for n in nodes}
        restored_cpu_cores = round(
            sum(nodes_by_id[nid].enforceable_cpu_cores for nid in restored_node_ids if nid in nodes_by_id), 2
        )
        restored_ram_gb = round(
            sum(nodes_by_id[nid].enforceable_ram_gb for nid in restored_node_ids if nid in nodes_by_id), 2
        )

        # Completed work by task type & actual useful compute core-hours
        jobs_rows = list((await session.execute(select(Job))).scalars().all())
        completed_by_type: dict[str, dict[str, Any]] = {}
        useful_cpu_core_hours = 0.0
        for j in jobs_rows:
            entry = completed_by_type.setdefault(
                j.task_type,
                {"jobs_total": 0, "jobs_completed": 0, "items_completed": 0, "unit_label": j.unit_label},
            )
            entry["jobs_total"] += 1
            if j.status == "completed":
                entry["jobs_completed"] += 1
            entry["items_completed"] += int(j.completed_docs)
            if j.started_at and j.completed_at:
                s_ts = _ensure_utc(j.started_at)
                e_ts = _ensure_utc(j.completed_at)
                if s_ts and e_ts:
                    dur_h = max(0.0, (e_ts - s_ts).total_seconds() / 3600.0)
                    try:
                        n_used = max(1, len(json.loads(j.assigned_node_ids_json or "[]")))
                    except Exception:
                        n_used = 1
                    useful_cpu_core_hours += dur_h * n_used * max(1.0, j.required_cpu_cores)

        # Outputs attributed specifically to restored nodes (proves repaired workers processed real work!)
        restored_outputs_count = 0
        if restored_node_ids:
            restored_outputs_count = int(
                (
                    await session.execute(
                        select(func.count(WorkloadOutput.id)).where(WorkloadOutput.node_id.in_(restored_node_ids))
                    )
                ).scalar_one()
            )

        # Update low-cardinality Prometheus gauges
        if site_id == "ALL":
            for (sid, op), cnt in per_site_op.items():
                OPERATIONAL_STATE_COUNT.labels(site_id=sid, operational_state=op).set(cnt)
            site_open_cnt: dict[str, int] = {}
            site_rec_cores: dict[str, float] = {}
            for inc in open_incidents:
                site_open_cnt[inc.site_id] = site_open_cnt.get(inc.site_id, 0) + 1
            for n in unhealthy_compute_nodes.values():
                site_rec_cores[n.site_id] = site_rec_cores.get(n.site_id, 0.0) + n.enforceable_cpu_cores
            for sid in sorted({n.site_id for n in nodes}):
                OPEN_MAINTENANCE_INCIDENTS.labels(site_id=sid).set(site_open_cnt.get(sid, 0))
                RECOVERABLE_CPU_CORES.labels(site_id=sid).set(round(site_rec_cores.get(sid, 0.0), 2))

        qualified_now = op_counts["compute_ready"] + op_counts["computing"]
        return {
            "site_scope": site_id,
            "total_nodes": len(nodes),
            "connected_nodes": sum(1 for n in nodes if n.connected),
            "initial_cohort_counts": cohort_counts,
            "operational_state_counts": op_counts,
            "qualified_compute_now": qualified_now,
            "energy_saving_substates": energy_substates,
            "capacity": {
                "offered_cpu_cores_now": round(offered_cpu_cores, 2),
                "usable_ram_gb_now": round(usable_ram_gb, 2),
                "usable_scratch_gb_now": round(usable_scratch_gb, 2),
                "usable_bandwidth_mbps_now": round(usable_bandwidth_mbps, 2),
                "verified_gpu_hours": 0.0,
                "useful_cpu_core_hours_observed": round(useful_cpu_core_hours, 4),
            },
            "potential": {
                "faulty_compute_nodes_count": len(unhealthy_compute_nodes),
                "lost_potential_cpu_cores": lost_cpu_cores,
                "lost_potential_ram_gb": lost_ram_gb,
                "restored_nodes": sorted(restored_node_ids),
                "restored_potential_cpu_cores": restored_cpu_cores,
                "restored_potential_ram_gb": restored_ram_gb,
                "repaired_nodes_committed_outputs": restored_outputs_count,
            },
            "maintenance_backlog_count": len(open_incidents),
            "maintenance_backlog": [serialize_incident(i) for i in open_incidents],
            "resolved_incidents_count": len(resolved_incidents),
            "completed_work_by_type": completed_by_type,
        }


health_engine = HealthPotentialEngine()
