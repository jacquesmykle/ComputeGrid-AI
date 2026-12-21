"""Deterministic Policy Engine — mandatory guardrail gate, latched emergency stop & immutable audit trail."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.engines.scheduler import (
    compute_strictest_power_cap,
    estimate_node_compute_watts,
    evaluate_node_eligibility,
    is_task_type_executable,
)
from backend.app.models import Node, PolicyAudit, Site, SystemPolicyState, utcnow
from backend.app.ws_hub import ws_hub

KILL_SWITCH_BLOCKED_ACTIONS = frozenset({"start_job", "dispatch_chunk", "reallocate_job", "sleep_node", "wake_node"})


@dataclass
class PolicyVerdict:
    approved: bool
    rule_name: str
    reason_he: str
    audit_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "verdict": "approved" if self.approved else "blocked",
            "rule_name": self.rule_name,
            "reason_he": self.reason_he,
            "audit_id": self.audit_id,
        }


def serialize_policy_state(state: SystemPolicyState) -> dict[str, Any]:
    try:
        acks = json.loads(state.emergency_stop_acks_json or "{}")
    except Exception:
        acks = {}
    return {
        "kill_switch_active": state.kill_switch_active,
        "kill_switch_latched_at": state.kill_switch_latched_at.isoformat() if state.kill_switch_latched_at else None,
        "kill_switch_latched_by": state.kill_switch_latched_by,
        "emergency_stop_acks": acks,
        "lab_epoch": state.lab_epoch,
        "policy_version": state.policy_version,
        "max_cpu_percent": state.max_cpu_percent,
        "max_cluster_power_watts": state.max_cluster_power_watts,
        "max_concurrent_chunks_per_node": state.max_concurrent_chunks_per_node,
        "tariff_ils_per_kwh": state.tariff_ils_per_kwh,
        "allow_real_os_sleep": state.allow_real_os_sleep,
        "allow_real_os_shutdown": state.allow_real_os_shutdown,
        "updated_at": state.updated_at.isoformat(),
    }


class PolicyEngine:
    """100% deterministic policy gate sharing the single scheduler eligibility function."""

    async def get_state(self, session: AsyncSession) -> SystemPolicyState:
        state = await session.get(SystemPolicyState, 1)
        if state is None:
            state = SystemPolicyState(
                id=1,
                kill_switch_active=False,
                lab_epoch=1,
                policy_version="2026.12.v1",
                max_cpu_percent=settings.max_cpu_percent,
                max_cluster_power_watts=settings.max_cluster_power_watts,
                max_concurrent_chunks_per_node=settings.max_concurrent_chunks_per_node,
                tariff_ils_per_kwh=settings.tariff_ils_per_kwh,
                allow_real_os_sleep=False,
                allow_real_os_shutdown=False,
            )
            session.add(state)
            await session.commit()
            await session.refresh(state)
        return state

    async def update_settings(
        self,
        session: AsyncSession,
        *,
        max_cpu_percent: float | None = None,
        max_cluster_power_watts: float | None = None,
        clear_power_cap: bool = False,
        max_concurrent_chunks_per_node: int | None = None,
        tariff_ils_per_kwh: float | None = None,
        allow_real_os_sleep: bool | None = None,
        actor: str = "api_user",
        actor_role: str = "admin",
    ) -> SystemPolicyState:
        state = await self.get_state(session)
        if max_cpu_percent is not None:
            state.max_cpu_percent = max_cpu_percent
        if clear_power_cap:
            state.max_cluster_power_watts = None
        elif max_cluster_power_watts is not None:
            state.max_cluster_power_watts = max_cluster_power_watts
        if max_concurrent_chunks_per_node is not None:
            state.max_concurrent_chunks_per_node = max_concurrent_chunks_per_node
        if tariff_ils_per_kwh is not None:
            state.tariff_ils_per_kwh = tariff_ils_per_kwh
        # Physical OS sleep/shutdown remain strictly disabled in lab/Docker/CI regardless of API call
        if allow_real_os_sleep is not None:
            state.allow_real_os_sleep = False
        state.allow_real_os_shutdown = False
        state.updated_at = utcnow()

        await self._record_audit(
            session,
            actor=actor,
            actor_role=actor_role,
            action="update_policy_settings",
            target_node_id=None,
            approved=True,
            rule_name="POLICY_SETTINGS_UPDATED",
            reason_he=(
                f"עודכנו הגדרות מדיניות: מגבלת הספק="
                f"{f'{state.max_cluster_power_watts:.0f}W' if state.max_cluster_power_watts else 'ללא מגבלה'}, "
                f"תעריף=₪{state.tariff_ils_per_kwh:.2f}/kWh, סף CPU={state.max_cpu_percent:.0f}%."
            ),
            context={
                "max_cpu_percent": state.max_cpu_percent,
                "max_cluster_power_watts": state.max_cluster_power_watts,
                "tariff_ils_per_kwh": state.tariff_ils_per_kwh,
            },
        )
        await session.commit()
        await session.refresh(state)
        await ws_hub.broadcast_dashboard("policy_updated", serialize_policy_state(state))
        return state

    async def set_kill_switch(
        self,
        session: AsyncSession,
        active: bool,
        reason: str = "",
        actor: str = "api_user",
        actor_role: str = "admin",
        site_acks: dict[str, Any] | None = None,
    ) -> SystemPolicyState:
        state = await self.get_state(session)
        now = utcnow()
        state.kill_switch_active = active
        if active:
            state.kill_switch_latched_at = now
            state.kill_switch_latched_by = actor
            state.emergency_stop_acks_json = json.dumps(site_acks or {}, ensure_ascii=False)
        else:
            state.kill_switch_latched_at = None
            state.kill_switch_latched_by = None
            state.emergency_stop_acks_json = "{}"
        state.updated_at = now
        reason_he = (
            f"הופעלה עצירת חירום ננעלת (Latched Emergency Stop) — כל ההצעות בוטלו והעיבוד נעצר. {reason}".strip()
            if active
            else f"שוחררה עצירת חירום באישור מנהל מאומת מחדש ({actor}). {reason}".strip()
        )
        await self._record_audit(
            session,
            actor=actor,
            actor_role=actor_role,
            action="activate_kill_switch" if active else "deactivate_kill_switch",
            target_node_id=None,
            approved=True,
            rule_name="GLOBAL_KILL_SWITCH",
            reason_he=reason_he,
            context={"active": active, "reason": reason, "latched_by": actor},
        )
        await session.commit()
        await session.refresh(state)
        await ws_hub.broadcast_dashboard("policy_updated", serialize_policy_state(state))
        await ws_hub.broadcast_dashboard("emergency_stop_updated", serialize_policy_state(state))
        return state

    async def record_emergency_stop_ack(
        self,
        session: AsyncSession,
        *,
        site_id: str,
        node_id: str | None = None,
        status: str = "acknowledged",
    ) -> SystemPolicyState:
        state = await self.get_state(session)
        try:
            acks = json.loads(state.emergency_stop_acks_json or "{}")
        except Exception:
            acks = {}
        key = f"{site_id}:{node_id}" if node_id else site_id
        acks[key] = {"status": status, "at_utc": utcnow().isoformat()}
        state.emergency_stop_acks_json = json.dumps(acks, ensure_ascii=False)
        state.updated_at = utcnow()
        await session.commit()
        await session.refresh(state)
        await ws_hub.broadcast_dashboard("emergency_stop_updated", serialize_policy_state(state))
        return state

    async def evaluate(
        self,
        session: AsyncSession,
        action: str,
        target_node_id: str | None = None,
        context: dict[str, Any] | None = None,
        actor: str = "ai_orchestrator",
        actor_role: str = "system",
    ) -> PolicyVerdict:
        """Evaluate an action deterministically via shared eligibility rules & write immutable PolicyAudit."""
        ctx = context or {}
        state = await self.get_state(session)
        job_id = ctx.get("job_id")

        if state.kill_switch_active and action in KILL_SWITCH_BLOCKED_ACTIONS:
            return await self._finish(
                session,
                actor=actor,
                actor_role=actor_role,
                job_id=job_id,
                action=action,
                target_node_id=target_node_id,
                approved=False,
                rule_name="KILL_SWITCH_ACTIVE",
                reason_he="הפעולה נחסמה: עצירת החירום הגלובלית הננעלת (Kill Switch) פעילה.",
                context=ctx,
            )

        if action in {"start_job", "dispatch_chunk", "reallocate_job"}:
            allowed_sites_check = ctx.get("allowed_sites")
            if allowed_sites_check is not None and len(allowed_sites_check) == 0:
                return await self._finish(
                    session,
                    actor=actor,
                    actor_role=actor_role,
                    job_id=job_id,
                    action=action,
                    target_node_id=target_node_id,
                    approved=False,
                    rule_name="EMPTY_SITE_POLICY_INTERSECTION",
                    reason_he="מדיניות האתרים המורשים ריקה (חיתוך ריק) — ההרצה נדחית.",
                    context=ctx,
                )
            data_label_check = str(ctx.get("data_label", "internal"))
            if data_label_check == "restricted":
                return await self._finish(
                    session,
                    actor=actor,
                    actor_role=actor_role,
                    job_id=job_id,
                    action=action,
                    target_node_id=target_node_id,
                    approved=False,
                    rule_name="DATA_CLEARANCE_DENIED",
                    reason_he="סיווג המידע 'restricted' אסור להעברה לעמדות קצה.",
                    context=ctx,
                )
            if action in {"start_job", "dispatch_chunk"}:
                task_type = str(ctx.get("task_type", "rag_embeddings"))
                ok_task, task_code, task_he = is_task_type_executable(task_type)
                if not ok_task:
                    return await self._finish(
                        session,
                        actor=actor,
                        actor_role=actor_role,
                        job_id=job_id,
                        action=action,
                        target_node_id=target_node_id,
                        approved=False,
                        rule_name=task_code,
                        reason_he=task_he,
                        context=ctx,
                    )

        # In gateway/two-site mode, remote power commands are disabled (endpoint owns power)
        if settings.is_gateway_topology and action in {"sleep_node", "wake_node", "shutdown_node"}:
            return await self._finish(
                session,
                actor=actor,
                actor_role=actor_role,
                job_id=job_id,
                action=action,
                target_node_id=target_node_id,
                approved=False,
                rule_name="REMOTE_POWER_CONTROL_DISABLED",
                reason_he="שליטה מרחוק בחשמל מושבתת בטופולוגיית שערים: כל עמדת קצה מנהלת מקומית את הכיבוי והנוכחות.",
                context=ctx,
            )

        nodes_result = await session.execute(select(Node))
        all_nodes = {n.node_id: n for n in nodes_result.scalars().all()}
        sites_result = await session.execute(select(Site))
        sites_by_id = {s.site_id: s for s in sites_result.scalars().all()}

        target_ids: list[str] = []
        if target_node_id:
            target_ids.append(target_node_id)
        for nid in ctx.get("node_ids", []) or []:
            if nid not in target_ids:
                target_ids.append(nid)

        allowed_sites = ctx.get("allowed_sites")
        require_fresh_offer = ctx.get("require_fresh_offer")
        require_connected = ctx.get("require_connected")

        for nid in target_ids:
            node = all_nodes.get(nid)
            if node is None:
                return await self._finish(
                    session,
                    actor=actor,
                    actor_role=actor_role,
                    job_id=job_id,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name="NODE_NOT_FOUND",
                    reason_he=f"הפעולה נחסמה: העמדה {nid} אינה רשומה באשכול.",
                    context=ctx,
                )

            # Protected / critical check applies to ALL mutating actions
            if node.is_critical:
                return await self._finish(
                    session,
                    actor=actor,
                    actor_role=actor_role,
                    site_id=node.site_id,
                    job_id=job_id,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name="CRITICAL_NODE_PROTECTED",
                    reason_he=f"הפעולה נחסמה: העמדה {nid} ({node.display_name_he}) מסומנת כקריטית מוגנת.",
                    context=ctx,
                )
            if node.policy_group == "protected" or node.protection_reason:
                return await self._finish(
                    session,
                    actor=actor,
                    actor_role=actor_role,
                    site_id=node.site_id,
                    job_id=job_id,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name=node.protection_reason or "PROTECTED_WORKSTATION",
                    reason_he=f"הפעולה נחסמה: העמדה {nid} מוגנת במדיניות ({node.protection_reason or 'protected'}).",
                    context=ctx,
                )

            if action in {"start_job", "dispatch_chunk", "reallocate_job"}:
                elig = evaluate_node_eligibility(
                    node=node,
                    site=sites_by_id.get(node.site_id),
                    policy=state,
                    task_type=str(ctx.get("task_type", "rag_embeddings")),
                    allowed_sites=allowed_sites,
                    data_label=str(ctx.get("data_label", "internal")),
                    required_cpu_cores=float(ctx.get("required_cpu_cores", 0.25)),
                    required_ram_gb=float(ctx.get("required_ram_gb", 0.25)),
                    required_gpu_count=int(ctx.get("required_gpu_count", 0)),
                    required_scratch_gb=float(ctx.get("required_scratch_gb", 0.1)),
                    required_bandwidth_mbps=float(ctx.get("required_bandwidth_mbps", 1.0)),
                    require_fresh_offer=require_fresh_offer,
                    require_connected=require_connected,
                )
                if not elig.eligible and not (
                    action == "reallocate_job"
                    and elig.reason_code == "CONCURRENCY_CAP_EXCEEDED"
                    and job_id is not None
                    and node.active_job_id == job_id
                ):
                    return await self._finish(
                        session,
                        actor=actor,
                        actor_role=actor_role,
                        site_id=node.site_id,
                        job_id=job_id,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name=elig.reason_code,
                        reason_he=elig.reason_he,
                        context=ctx,
                    )
            else:
                # Legacy sleep/wake guards (non-gateway mode only)
                if node.policy_group == "compute_only" and action in {"sleep_node", "shutdown_node"}:
                    return await self._finish(
                        session,
                        actor=actor,
                        actor_role=actor_role,
                        site_id=node.site_id,
                        job_id=job_id,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name="COMPUTE_ONLY_NO_AUTO_POWER_OFF",
                        reason_he=f"הפעולה נחסמה: העמדה {nid} מוגדרת compute_only ואסורה לכיבוי או שינה אוטומטית.",
                        context=ctx,
                    )
                if node.status == "user_active":
                    return await self._finish(
                        session,
                        actor=actor,
                        actor_role=actor_role,
                        site_id=node.site_id,
                        job_id=job_id,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name="USER_PRIORITY_PROTECTED",
                        reason_he=f"הפעולה נחסמה: העמדה {nid} בשימוש משתמש פעיל.",
                        context=ctx,
                    )
                if node.status in {"offline", "error"}:
                    return await self._finish(
                        session,
                        actor=actor,
                        actor_role=actor_role,
                        site_id=node.site_id,
                        job_id=job_id,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name="NODE_UNAVAILABLE",
                        reason_he=f"הפעולה נחסמה: העמדה {nid} מנותקת.",
                        context=ctx,
                    )

        # Strictest applicable power cap check (job vs site vs fleet)
        # Note: transparently queueing a job with 0 dispatched nodes (`queued=True`) does not add wattage yet!
        effective_power_cap = compute_strictest_power_cap(
            policy_cap=state.max_cluster_power_watts,
            job_cap=ctx.get("power_cap_watts"),
        )
        if (
            effective_power_cap is not None
            and action in {"dispatch_chunk", "start_job", "wake_node"}
            and not (action == "start_job" and ctx.get("queued") and not target_ids)
        ):
            projected_watts = self._estimate_projected_cluster_watts(all_nodes, action, target_ids)
            if projected_watts > effective_power_cap + 1e-6:
                return await self._finish(
                    session,
                    actor=actor,
                    actor_role=actor_role,
                    job_id=job_id,
                    action=action,
                    target_node_id=target_node_id or (target_ids[0] if target_ids else None),
                    approved=False,
                    rule_name="CLUSTER_POWER_CAP_EXCEEDED",
                    reason_he=(
                        f"הפעולה נחסמה: ההספק החזוי ({projected_watts:.0f}W) חורג ממגבלת ההספק "
                        f"המחמירה הפעילה ({effective_power_cap:.0f}W)."
                    ),
                    context={
                        **ctx,
                        "projected_watts": round(projected_watts, 1),
                        "power_cap_watts": effective_power_cap,
                    },
                )

        # Site-level cap check
        if action in {"dispatch_chunk", "start_job"} and target_ids:
            by_site: dict[str, list[str]] = {}
            for nid in target_ids:
                by_site.setdefault(all_nodes[nid].site_id, []).append(nid)
            for sid, site_target_ids in by_site.items():
                site_obj = sites_by_id.get(sid)
                if site_obj and site_obj.max_power_watts is not None:
                    site_nodes = {nid: n for nid, n in all_nodes.items() if n.site_id == sid}
                    site_proj = self._estimate_projected_cluster_watts(site_nodes, action, site_target_ids)
                    if site_proj > site_obj.max_power_watts + 1e-6:
                        return await self._finish(
                            session,
                            actor=actor,
                            actor_role=actor_role,
                            site_id=sid,
                            job_id=job_id,
                            action=action,
                            target_node_id=site_target_ids[0],
                            approved=False,
                            rule_name="SITE_POWER_CAP_EXCEEDED",
                            reason_he=(
                                f"הפעולה נחסמה: ההספק החזוי באתר {sid} ({site_proj:.0f}W) "
                                f"חורג מתקציב האתר ({site_obj.max_power_watts:.0f}W)."
                            ),
                            context={**ctx, "site_projected_watts": round(site_proj, 1)},
                        )

        target_label = target_node_id or (", ".join(target_ids) if target_ids else "כלל האשכול")
        first_site = all_nodes[target_ids[0]].site_id if target_ids and target_ids[0] in all_nodes else None
        return await self._finish(
            session,
            actor=actor,
            actor_role=actor_role,
            site_id=first_site,
            job_id=job_id,
            action=action,
            target_node_id=target_node_id,
            approved=True,
            rule_name="POLICY_COMPLIANT",
            reason_he=f"הפעולה '{action}' אושרה במלואה בהתאם למדיניות הארגונית עבור {target_label}.",
            context=ctx,
        )

    def _estimate_projected_cluster_watts(
        self,
        nodes_map: dict[str, Node],
        action: str,
        target_ids: list[str],
    ) -> float:
        total = 0.0
        target_set = set(target_ids)
        for nid, node in nodes_map.items():
            if node.status in {"offline", "error"} or node.connection_state == "offline":
                continue
            if nid in target_set:
                if action == "wake_node":
                    total += node.idle_watts
                elif action in {"dispatch_chunk", "start_job"}:
                    total += estimate_node_compute_watts(node)
                else:
                    total += node.estimated_watts
            else:
                total += node.estimated_watts
        return total

    async def _record_audit(
        self,
        session: AsyncSession,
        *,
        actor: str,
        action: str,
        target_node_id: str | None,
        approved: bool,
        rule_name: str,
        reason_he: str,
        actor_role: str = "system",
        site_id: str | None = None,
        job_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> PolicyAudit:
        # Strip raw document text or user activity history from audit context
        safe_ctx = {k: v for k, v in (context or {}).items() if k not in {"documents", "goal_text_he", "raw_text"}}
        audit = PolicyAudit(
            actor=actor,
            actor_role=actor_role,
            site_id=site_id,
            job_id=job_id,
            action=action,
            target_node_id=target_node_id,
            verdict="approved" if approved else "blocked",
            rule_name=rule_name,
            reason_he=reason_he,
            context_json=json.dumps(safe_ctx, ensure_ascii=False),
        )
        session.add(audit)
        await session.flush()
        return audit

    async def _finish(
        self,
        session: AsyncSession,
        *,
        actor: str,
        action: str,
        target_node_id: str | None,
        approved: bool,
        rule_name: str,
        reason_he: str,
        actor_role: str = "system",
        site_id: str | None = None,
        job_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> PolicyVerdict:
        audit = await self._record_audit(
            session,
            actor=actor,
            actor_role=actor_role,
            site_id=site_id,
            job_id=job_id,
            action=action,
            target_node_id=target_node_id,
            approved=approved,
            rule_name=rule_name,
            reason_he=reason_he,
            context=context,
        )
        await session.commit()
        await ws_hub.broadcast_dashboard(
            "policy_audit",
            {
                "id": audit.id,
                "timestamp": audit.timestamp.isoformat(),
                "actor": audit.actor,
                "actor_role": audit.actor_role,
                "site_id": audit.site_id,
                "job_id": audit.job_id,
                "action": audit.action,
                "target_node_id": audit.target_node_id,
                "verdict": audit.verdict,
                "rule_name": audit.rule_name,
                "reason_he": audit.reason_he,
                "context_json": audit.context_json,
            },
        )
        return PolicyVerdict(
            approved=approved,
            rule_name=rule_name,
            reason_he=reason_he,
            audit_id=audit.id,
        )


policy_engine = PolicyEngine()
