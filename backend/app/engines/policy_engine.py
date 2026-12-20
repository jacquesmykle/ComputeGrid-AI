"""Deterministic Policy Engine — mandatory guardrail gate & immutable audit trail."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.models import Node, PolicyAudit, SystemPolicyState, utcnow
from backend.app.ws_hub import ws_hub

WHITELISTED_TASK_TYPES = frozenset({"rag_embeddings", "doc_classification"})
KILL_SWITCH_BLOCKED_ACTIONS = frozenset(
    {"start_job", "dispatch_chunk", "reallocate_job", "sleep_node", "wake_node"}
)


@dataclass
class PolicyVerdict:
    approved: bool
    rule_name: str
    reason_he: str
    audit_id: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "verdict": "approved" if self.approved else "blocked",
            "rule_name": self.rule_name,
            "reason_he": self.reason_he,
            "audit_id": self.audit_id,
        }


class PolicyEngine:
    """100% deterministic policy gate evaluated on every mutating AI or API action."""

    async def get_state(self, session: AsyncSession) -> SystemPolicyState:
        state = await session.get(SystemPolicyState, 1)
        if state is None:
            state = SystemPolicyState(
                id=1,
                kill_switch_active=False,
                max_cpu_percent=settings.max_cpu_percent,
                max_cluster_power_watts=settings.max_cluster_power_watts,
                max_concurrent_chunks_per_node=settings.max_concurrent_chunks_per_node,
                tariff_ils_per_kwh=settings.tariff_ils_per_kwh,
                allow_real_os_sleep=settings.allow_real_os_sleep,
            )
            session.add(state)
            await session.commit()
            await session.refresh(state)
        return state

    async def update_settings(
        self,
        session: AsyncSession,
        *,
        max_cpu_percent: Optional[float] = None,
        max_cluster_power_watts: Optional[float] = None,
        clear_power_cap: bool = False,
        max_concurrent_chunks_per_node: Optional[int] = None,
        tariff_ils_per_kwh: Optional[float] = None,
        allow_real_os_sleep: Optional[bool] = None,
        actor: str = "api_user",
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
        if allow_real_os_sleep is not None:
            state.allow_real_os_sleep = allow_real_os_sleep
        state.updated_at = utcnow()

        await self._record_audit(
            session,
            actor=actor,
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
                "allow_real_os_sleep": state.allow_real_os_sleep,
            },
        )
        await session.commit()
        await session.refresh(state)
        await ws_hub.broadcast_dashboard(
            "policy_updated",
            {
                "kill_switch_active": state.kill_switch_active,
                "max_cpu_percent": state.max_cpu_percent,
                "max_cluster_power_watts": state.max_cluster_power_watts,
                "max_concurrent_chunks_per_node": state.max_concurrent_chunks_per_node,
                "tariff_ils_per_kwh": state.tariff_ils_per_kwh,
                "allow_real_os_sleep": state.allow_real_os_sleep,
                "updated_at": state.updated_at.isoformat(),
            },
        )
        return state

    async def set_kill_switch(
        self,
        session: AsyncSession,
        active: bool,
        reason: str = "",
        actor: str = "api_user",
    ) -> SystemPolicyState:
        state = await self.get_state(session)
        state.kill_switch_active = active
        state.updated_at = utcnow()
        reason_he = (
            f"הופעלה השבתת חירום גלובלית — כל פעולות העיבוד והסוכן נחסמו מיד. {reason}".strip()
            if active
            else f"בוטלה השבתת חירום גלובלית — המערכת חזרה למצב כשיר. {reason}".strip()
        )
        await self._record_audit(
            session,
            actor=actor,
            action="activate_kill_switch" if active else "deactivate_kill_switch",
            target_node_id=None,
            approved=True,
            rule_name="GLOBAL_KILL_SWITCH",
            reason_he=reason_he,
            context={"active": active, "reason": reason},
        )
        await session.commit()
        await session.refresh(state)
        await ws_hub.broadcast_dashboard(
            "policy_updated",
            {
                "kill_switch_active": state.kill_switch_active,
                "max_cpu_percent": state.max_cpu_percent,
                "max_cluster_power_watts": state.max_cluster_power_watts,
                "max_concurrent_chunks_per_node": state.max_concurrent_chunks_per_node,
                "tariff_ils_per_kwh": state.tariff_ils_per_kwh,
                "allow_real_os_sleep": state.allow_real_os_sleep,
                "updated_at": state.updated_at.isoformat(),
            },
        )
        return state

    async def evaluate(
        self,
        session: AsyncSession,
        action: str,
        target_node_id: Optional[str] = None,
        context: Optional[dict[str, Any]] = None,
        actor: str = "ai_orchestrator",
    ) -> PolicyVerdict:
        """Evaluate an action deterministically and persist an immutable PolicyAudit entry."""
        ctx = context or {}
        state = await self.get_state(session)

        # 1. Global Kill Switch check
        if state.kill_switch_active and action in KILL_SWITCH_BLOCKED_ACTIONS:
            return await self._finish(
                session,
                actor=actor,
                action=action,
                target_node_id=target_node_id,
                approved=False,
                rule_name="KILL_SWITCH_ACTIVE",
                reason_he="הפעולה נחסמה: מתג השבתת החירום הגלובלי (Kill Switch) פעיל.",
                context=ctx,
            )

        # 2. Whitelisted task types check
        if action in {"start_job", "dispatch_chunk"}:
            task_type = str(ctx.get("task_type", "rag_embeddings"))
            if task_type not in WHITELISTED_TASK_TYPES:
                return await self._finish(
                    session,
                    actor=actor,
                    action=action,
                    target_node_id=target_node_id,
                    approved=False,
                    rule_name="WHITELISTED_TASK_TYPE",
                    reason_he=(
                        f"הפעולה נחסמה: סוג העבודה '{task_type}' אינו מורשה. "
                        f"מותרים רק: {', '.join(sorted(WHITELISTED_TASK_TYPES))}."
                    ),
                    context=ctx,
                )

        # Collect target node(s)
        nodes_result = await session.execute(select(Node))
        all_nodes = {n.node_id: n for n in nodes_result.scalars().all()}

        target_ids: list[str] = []
        if target_node_id:
            target_ids.append(target_node_id)
        for nid in ctx.get("node_ids", []) or []:
            if nid not in target_ids:
                target_ids.append(nid)

        for nid in target_ids:
            node = all_nodes.get(nid)
            if node is None:
                return await self._finish(
                    session,
                    actor=actor,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name="NODE_NOT_FOUND",
                    reason_he=f"הפעולה נחסמה: העמדה {nid} אינה רשומה באשכול.",
                    context=ctx,
                )

            # 3. Critical Node Protection (WS-07)
            if node.is_critical and action in {
                "sleep_node",
                "shutdown_node",
                "dispatch_chunk",
                "start_job",
                "reallocate_job",
            }:
                return await self._finish(
                    session,
                    actor=actor,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name="CRITICAL_NODE_PROTECTED",
                    reason_he=(
                        f"הפעולה נחסמה: העמדה {nid} ({node.display_name_he}) מסומנת כעמדה קריטית מוגנת "
                        f"ואסורה לשינה, כיבוי או העמסת עיבוד."
                    ),
                    context=ctx,
                )

            # 4. Absolute User Priority
            if node.status == "user_active" and action in {
                "sleep_node",
                "shutdown_node",
                "dispatch_chunk",
                "start_job",
                "reallocate_job",
            }:
                return await self._finish(
                    session,
                    actor=actor,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name="USER_PRIORITY_PROTECTED",
                    reason_he=(
                        f"הפעולה נחסמה: העמדה {nid} נמצאת כעת בשימוש משתמש פעיל. "
                        f"מדיניות הארגון מעניקה קדימות מוחלטת למשתמש."
                    ),
                    context=ctx,
                )

            # 5. Offline / Error protection
            if node.status in {"offline", "error"} and action in {
                "dispatch_chunk",
                "sleep_node",
                "wake_node",
            }:
                return await self._finish(
                    session,
                    actor=actor,
                    action=action,
                    target_node_id=nid,
                    approved=False,
                    rule_name="NODE_UNAVAILABLE",
                    reason_he=f"הפעולה נחסמה: העמדה {nid} במצב {node.status} ואינה זמינה.",
                    context=ctx,
                )

            # 6. Per-node resource & concurrency caps on dispatch
            if action == "dispatch_chunk":
                if node.status == "sleep":
                    return await self._finish(
                        session,
                        actor=actor,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name="NODE_IN_SLEEP",
                        reason_he=f"הפעולה נחסמה: העמדה {nid} במצב שינה ויש להעיר אותה תחילה.",
                        context=ctx,
                    )
                if node.active_chunk_id is not None and state.max_concurrent_chunks_per_node <= 1:
                    return await self._finish(
                        session,
                        actor=actor,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name="CONCURRENCY_CAP_EXCEEDED",
                        reason_he=(
                            f"הפעולה נחסמה: העמדה {nid} כבר מבצעת מקטע פעיל "
                            f"(מגבלה: {state.max_concurrent_chunks_per_node} מקטעים במקביל)."
                        ),
                        context=ctx,
                    )
                if node.status != "processing" and node.cpu_percent > state.max_cpu_percent:
                    return await self._finish(
                        session,
                        actor=actor,
                        action=action,
                        target_node_id=nid,
                        approved=False,
                        rule_name="CPU_CAP_EXCEEDED",
                        reason_he=(
                            f"הפעולה נחסמה: ניצולת המעבד בעמדה {nid} ({node.cpu_percent:.0f}%) "
                            f"חוצה את הסף המותר ({state.max_cpu_percent:.0f}%)."
                        ),
                        context=ctx,
                    )

        # 7. Cluster Power Cap enforcement
        effective_power_cap = ctx.get("power_cap_watts")
        if effective_power_cap is None:
            effective_power_cap = state.max_cluster_power_watts

        if effective_power_cap is not None and action in {"dispatch_chunk", "start_job", "wake_node"}:
            projected_watts = self._estimate_projected_cluster_watts(all_nodes, action, target_ids)
            if projected_watts > effective_power_cap + 1e-6:
                return await self._finish(
                    session,
                    actor=actor,
                    action=action,
                    target_node_id=target_node_id or (target_ids[0] if target_ids else None),
                    approved=False,
                    rule_name="CLUSTER_POWER_CAP_EXCEEDED",
                    reason_he=(
                        f"הפעולה נחסמה: ההספק החזוי של האשכול ({projected_watts:.0f}W) "
                        f"חורג ממגבלת ההספק הפעילה ({effective_power_cap:.0f}W)."
                    ),
                    context={
                        **ctx,
                        "projected_watts": round(projected_watts, 1),
                        "power_cap_watts": effective_power_cap,
                    },
                )

        # Approved
        target_label = target_node_id or (", ".join(target_ids) if target_ids else "כלל האשכול")
        return await self._finish(
            session,
            actor=actor,
            action=action,
            target_node_id=target_node_id,
            approved=True,
            rule_name="POLICY_COMPLIANT",
            reason_he=f"הפעולה '{action}' אושרה במלואה בהתאם למדיניות הארגונית עבור {target_label}.",
            context=ctx,
        )

    def _estimate_projected_cluster_watts(
        self,
        all_nodes: dict[str, Node],
        action: str,
        target_ids: list[str],
    ) -> float:
        total = 0.0
        target_set = set(target_ids)
        for nid, node in all_nodes.items():
            if node.status in {"offline", "error"}:
                continue
            if nid in target_set:
                if action == "wake_node":
                    total += node.idle_watts
                elif action in {"dispatch_chunk", "start_job"}:
                    # Expected processing wattage under max_cpu_percent (~80% load)
                    total += node.idle_watts + (node.load_watts - node.idle_watts) * 0.78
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
        target_node_id: Optional[str],
        approved: bool,
        rule_name: str,
        reason_he: str,
        context: Optional[dict[str, Any]] = None,
    ) -> PolicyAudit:
        audit = PolicyAudit(
            actor=actor,
            action=action,
            target_node_id=target_node_id,
            verdict="approved" if approved else "blocked",
            rule_name=rule_name,
            reason_he=reason_he,
            context_json=json.dumps(context or {}, ensure_ascii=False),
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
        target_node_id: Optional[str],
        approved: bool,
        rule_name: str,
        reason_he: str,
        context: Optional[dict[str, Any]] = None,
    ) -> PolicyVerdict:
        audit = await self._record_audit(
            session,
            actor=actor,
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
