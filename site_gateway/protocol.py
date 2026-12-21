"""Typed versioned protocol helpers shared between Site Gateways and Master."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

PROTOCOL_VERSION = "2.1"

HIGH_PRIORITY_TYPES = frozenset(
    {
        "EMERGENCY_STOP",
        "CANCEL_CHUNK",
        "PREEMPT_CHUNK",
        "LAB_PARTITION",
        "RUN_HEALTH_RETEST",
        "offer_withdraw",
        "emergency_stop_ack",
        "chunk_preempted",
        "health_report",
        "lab_command_ack",
    }
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def make_gateway_frame(
    *,
    frame_type: str,
    site_id: str,
    boot_session_id: str,
    seq: int,
    payload: dict[str, Any],
    node_id: str | None = None,
    policy_version: str = "2026.12.v1",
    ttl_sec: float | None = None,
    priority: Literal["normal", "high"] | None = None,
) -> dict[str, Any]:
    now = utcnow()
    eff_prio: Literal["normal", "high"] = (
        priority if priority is not None else ("high" if frame_type in HIGH_PRIORITY_TYPES else "normal")
    )
    expires = (now + timedelta(seconds=ttl_sec)).isoformat() if ttl_sec is not None else None
    return {
        "protocol_version": PROTOCOL_VERSION,
        "event_id": f"GW-{uuid.uuid4().hex[:12].upper()}",
        "type": frame_type,
        "priority": eff_prio,
        "site_id": site_id,
        "node_id": node_id,
        "boot_session_id": boot_session_id,
        "seq": seq,
        "policy_version": policy_version,
        "timestamp_utc": now.isoformat(),
        "expires_at_utc": expires,
        "payload": payload,
    }


def is_frame_expired(frame: dict[str, Any], now: datetime | None = None) -> bool:
    exp_raw = frame.get("expires_at_utc")
    if not exp_raw:
        return False
    try:
        exp = datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        return (now or utcnow()) > exp
    except Exception:
        return False
