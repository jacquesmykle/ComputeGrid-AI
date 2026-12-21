"""Site Gateway core runtime — agent multiplexing, sustained lab partitions, metrics relay & Master WSS uplink."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import websockets
from fastapi import WebSocket

from endpoint_agent.transport import build_ssl_context, to_ws_url
from site_gateway.config import GatewaySettings
from site_gateway.protocol import PROTOCOL_VERSION, is_frame_expired, make_gateway_frame, utcnow

logger = logging.getLogger("computegrid.gateway")


class SiteGatewayService:
    """Authoritative site-edge relay bridging private site agents to the central Master over WSS."""

    def __init__(self, cfg: GatewaySettings) -> None:
        self.cfg = cfg
        self.site_id = cfg.site_id
        self.boot_session_id = f"GWBOOT-{uuid.uuid4().hex[:10].upper()}"
        self.allowed_node_ids: set[str] = self._load_site_node_ids()

        self._lock = asyncio.Lock()
        self._agent_sockets: dict[str, WebSocket] = {}
        self._agent_last_seen: dict[str, float] = {}
        self._pending_agent_commands: dict[str, list[dict[str, Any]]] = {}
        self._active_offers: dict[str, dict[str, Any]] = {}
        self._agent_watts: dict[str, float] = {}

        # Bounded expiring upstream queues: high priority (cancel/stop/withdraw) drained before normal
        self._high_prio_buffer: deque[dict[str, Any]] = deque(maxlen=cfg.max_buffer_events)
        self._normal_buffer: deque[dict[str, Any]] = deque(maxlen=cfg.max_buffer_events)
        self._buffer_event = asyncio.Event()

        self._master_ws: Any = None
        self.master_connected: bool = False
        self.partitioned: bool = False
        self._partition_until_mono: float | None = None
        self._pending_reregister_nodes: set[str] = set()
        self.emergency_stop_active: bool = False
        self.lab_epoch: int = 1
        self._seq: int = 0
        self._stop_event = asyncio.Event()

        # Observability metrics
        self.reconnect_count: int = 0
        self.bytes_sent: int = 0
        self.bytes_received: int = 0
        self.dropped_expired_events: int = 0
        self.last_master_contact_mono: float = 0.0
        self._last_metrics_relay_mono: float = 0.0

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _load_site_node_ids(self) -> set[str]:
        inv_path = self.cfg.resolve_path(self.cfg.site_inventory_path)
        if not inv_path.exists():
            return set()
        try:
            raw = json.loads(inv_path.read_text(encoding="utf-8"))
            nodes = raw.get("nodes", []) if isinstance(raw, dict) else raw
            return {
                str(n["node_id"])
                for n in nodes
                if str(n.get("site_id", self.site_id)) == self.site_id and "node_id" in n
            }
        except Exception as exc:
            logger.warning("Failed loading site inventory %s: %s", inv_path, exc)
            return set()

    def verify_site_membership(self, node_id: str, reported_site_id: str | None = None) -> bool:
        if reported_site_id and reported_site_id != self.site_id:
            return False
        if self.allowed_node_ids and node_id not in self.allowed_node_ids:
            return False
        return True

    def verify_endpoint_token(self, auth_header: str | None) -> bool:
        if self.cfg.auth_mode != "enforced" or not self.cfg.endpoint_token:
            return True
        if not auth_header or not auth_header.startswith("Bearer "):
            return False
        provided = auth_header[len("Bearer ") :].strip()
        return hmac.compare_digest(provided, self.cfg.endpoint_token)

    async def enqueue_upstream(
        self,
        frame_type: str,
        payload: dict[str, Any],
        *,
        node_id: str | None = None,
        ttl_sec: float | None = None,
        priority: str | None = None,
    ) -> dict[str, Any]:
        # While partitioned, drop ordinary upstream traffic so stale heartbeats/offers cannot leak or undo partition!
        if self.partitioned:
            self.dropped_expired_events += 1
            return {}
        eff_ttl = ttl_sec if ttl_sec is not None else self.cfg.event_ttl_sec
        frame = make_gateway_frame(
            frame_type=frame_type,
            site_id=self.site_id,
            boot_session_id=self.boot_session_id,
            seq=self._next_seq(),
            payload=payload,
            node_id=node_id,
            ttl_sec=eff_ttl,
            priority=priority,  # type: ignore[arg-type]
        )
        frame["lab_epoch"] = self.lab_epoch
        async with self._lock:
            if frame["priority"] == "high":
                self._high_prio_buffer.append(frame)
            else:
                self._normal_buffer.append(frame)
            self._buffer_event.set()
        return frame

    async def connect_agent(self, node_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._agent_sockets[node_id] = ws
            self._agent_last_seen[node_id] = time.monotonic()
            queued = self._pending_agent_commands.pop(node_id, [])
        for cmd in queued:
            await self.send_agent_command(node_id, cmd)

    async def disconnect_agent(self, node_id: str, ws: WebSocket) -> None:
        async with self._lock:
            if self._agent_sockets.get(node_id) is ws:
                self._agent_sockets.pop(node_id, None)
            old_offer = self._active_offers.pop(node_id, None)
        if old_offer and not self.partitioned:
            await self.enqueue_upstream(
                "offer_withdraw",
                {"offer_id": old_offer.get("offer_id"), "reason_code": "AGENT_WS_DISCONNECTED"},
                node_id=node_id,
                priority="high",
            )

    async def send_agent_command(self, node_id: str, command: dict[str, Any]) -> bool:
        async with self._lock:
            ws = self._agent_sockets.get(node_id)
        if ws is not None:
            try:
                raw = json.dumps(command, ensure_ascii=False)
                await ws.send_text(raw)
                return True
            except Exception:
                async with self._lock:
                    if self._agent_sockets.get(node_id) is ws:
                        self._agent_sockets.pop(node_id, None)

        async with self._lock:
            q = self._pending_agent_commands.setdefault(node_id, [])
            is_high = command.get("command") in {"EMERGENCY_STOP", "CANCEL_CHUNK", "PREEMPT_CHUNK"}
            if is_high:
                q.insert(0, command)
            else:
                q.append(command)
        return False

    async def drain_agent_commands(self, node_id: str) -> list[dict[str, Any]]:
        async with self._lock:
            return self._pending_agent_commands.pop(node_id, [])

    async def handle_agent_register(self, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = str(payload.get("node_id", ""))
        async with self._lock:
            self._agent_last_seen[node_id] = time.monotonic()
            self._pending_reregister_nodes.discard(node_id)
        if not self.partitioned:
            await self.enqueue_upstream("agent_register", payload, node_id=node_id, ttl_sec=30.0)
        return {
            "ok": True,
            "node_id": node_id,
            "site_id": self.site_id,
            "status": payload.get("initial_state", "available"),
            "lab_epoch": self.lab_epoch,
            "kill_switch_active": self.emergency_stop_active,
        }

    async def handle_agent_heartbeat(self, node_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        now = utcnow()
        offer = payload.get("offer")
        async with self._lock:
            self._agent_last_seen[node_id] = time.monotonic()
            if offer and not self.emergency_stop_active and not self.partitioned:
                self._active_offers[node_id] = {**offer, "received_at_utc": now.isoformat()}
            else:
                self._active_offers.pop(node_id, None)
            if "estimated_watts" in payload:
                self._agent_watts[node_id] = float(payload["estimated_watts"])
            needs_rereg = node_id in self._pending_reregister_nodes and not self.partitioned

        if not self.partitioned:
            await self.enqueue_upstream(
                "agent_heartbeat",
                payload,
                node_id=node_id,
                ttl_sec=self.cfg.offer_ttl_sec,
            )
        pending = await self.drain_agent_commands(node_id)
        return {
            "ok": True,
            "site_id": self.site_id,
            "status": payload.get("status", "available"),
            "lab_epoch": self.lab_epoch,
            "kill_switch_active": self.emergency_stop_active,
            "require_reregister": needs_rereg,
            "pending_commands": pending,
        }

    async def handle_agent_ws_message(self, node_id: str, raw: str) -> None:
        try:
            frame = json.loads(raw)
        except Exception:
            return
        msg_type = str(frame.get("type", ""))
        payload = frame.get("payload") if isinstance(frame.get("payload"), dict) else frame
        if msg_type == "offer_withdraw":
            async with self._lock:
                self._active_offers.pop(node_id, None)
            await self.enqueue_upstream("offer_withdraw", payload, node_id=node_id, priority="high")
        elif msg_type in {"power_event", "emergency_stop_ack", "local_decision", "health_report", "lab_command_ack"}:
            await self.enqueue_upstream(msg_type, payload, node_id=node_id, priority=frame.get("priority"))

    async def handle_chunk_ack(self, job_id: str, chunk_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = str(payload.get("node_id", ""))
        if self.partitioned:
            return {"ok": False, "relayed": False, "reason": "site_partitioned"}
        await self.enqueue_upstream(
            "assignment_ack",
            {"job_id": job_id, "chunk_id": chunk_id, **payload},
            node_id=node_id,
            ttl_sec=60.0,
            priority="high",
        )
        return {"ok": True, "relayed": True}

    async def handle_chunk_complete(self, job_id: str, chunk_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = str(payload.get("node_id", ""))
        if self.partitioned:
            return {"accepted": False, "relayed": False, "reason": "site_partitioned"}
        await self.enqueue_upstream(
            "chunk_complete",
            {"job_id": job_id, "chunk_id": chunk_id, **payload},
            node_id=node_id,
            ttl_sec=120.0,
        )
        return {"accepted": True, "relayed": True}

    async def handle_chunk_preempted(self, job_id: str, chunk_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = str(payload.get("node_id", ""))
        async with self._lock:
            self._active_offers.pop(node_id, None)
        if self.partitioned:
            return {"ok": False, "relayed": False, "reason": "site_partitioned"}
        await self.enqueue_upstream(
            "chunk_preempted",
            {"job_id": job_id, "chunk_id": chunk_id, **payload},
            node_id=node_id,
            ttl_sec=120.0,
            priority="high",
        )
        return {"ok": True, "relayed": True}

    async def set_partitioned(self, partitioned: bool, *, ttl_sec: float = 120.0) -> None:
        """Enter or exit controlled lab partition (blocks ordinary traffic & clears offers while preserving mgmt path)."""
        if partitioned:
            self.partitioned = True
            self.master_connected = False
            self._partition_until_mono = time.monotonic() + max(5.0, min(600.0, float(ttl_sec)))
            async with self._lock:
                self._active_offers.clear()
                self._high_prio_buffer.clear()
                self._normal_buffer.clear()
                all_nodes = set(self._agent_sockets.keys()) | set(self._agent_last_seen.keys()) | self.allowed_node_ids
            # Notify local site agents to stop active work by local safety deadline & withdraw offers
            for nid in sorted(all_nodes):
                await self.send_agent_command(
                    nid,
                    {
                        "command": "PREEMPT_CHUNK",
                        "reason": "SITE_PARTITIONED",
                    },
                )
            logger.warning("[%s] Entered controlled LAB PARTITION (safety timeout %.0fs)", self.site_id, ttl_sec)
        else:
            was_part = self.partitioned
            self.partitioned = False
            self._partition_until_mono = None
            if was_part:
                # Rotate gateway boot session & sequence and force fresh agent re-registration + offers!
                self.boot_session_id = f"GWBOOT-{uuid.uuid4().hex[:10].upper()}"
                self._seq = 0
                async with self._lock:
                    self._active_offers.clear()
                    all_nodes = (
                        set(self._agent_sockets.keys()) | set(self._agent_last_seen.keys()) | self.allowed_node_ids
                    )
                    self._pending_reregister_nodes = set(all_nodes)
                for nid in sorted(all_nodes):
                    await self.send_agent_command(nid, {"command": "FORCE_REREGISTER", "site_id": self.site_id})
                # Re-establish fresh hello handshake on next uplink cycle
                if self._master_ws is not None:
                    try:
                        await self._master_ws.close()
                    except Exception as exc:
                        logger.debug("[%s] Ignoring WS close error on partition lift: %s", self.site_id, exc)
                logger.info(
                    "[%s] Exited LAB PARTITION — rotating session %s and requiring fresh handshake",
                    self.site_id,
                    self.boot_session_id,
                )

    async def _validate_and_relay_master_command(self, frame: dict[str, Any]) -> None:
        """Validate Master command against site membership, fresh offers, partition state, and site budgets."""
        if is_frame_expired(frame):
            self.dropped_expired_events += 1
            return

        payload = frame.get("payload") if isinstance(frame.get("payload"), dict) else frame
        cmd_type = str(payload.get("command") or frame.get("type", ""))
        target_node = frame.get("node_id") or payload.get("node_id")

        # Safe management command: LAB_PARTITION is ALWAYS processed even during an active partition!
        if cmd_type == "LAB_PARTITION":
            if not self.cfg.lab_injectors_enabled:
                return
            active = bool(payload.get("active", True))
            ttl_sec = float(payload.get("ttl_sec", 120.0))
            await self.set_partitioned(active, ttl_sec=ttl_sec)
            return

        if self.partitioned:
            # Reject ordinary work while partitioned
            if cmd_type in {"ASSIGN_CHUNK", "OFFER_ASSIGNMENT"} and target_node:
                logger.info("[%s] Dropping %s during active lab partition", self.site_id, cmd_type)
            return

        if cmd_type == "EMERGENCY_STOP":
            active = bool(payload.get("active", True))
            self.emergency_stop_active = active
            async with self._lock:
                if active:
                    self._active_offers.clear()
                all_nodes = set(self._agent_sockets.keys()) | set(self._agent_last_seen.keys()) | self.allowed_node_ids
            for nid in sorted(all_nodes):
                await self.send_agent_command(nid, {"command": "EMERGENCY_STOP", "active": active, **payload})
            await self.enqueue_upstream(
                "emergency_stop_ack",
                {"site_id": self.site_id, "active": active, "notified_nodes": sorted(all_nodes)},
                priority="high",
            )
            return

        if cmd_type == "MASTER_SYNC":
            if "lab_epoch" in payload:
                self.lab_epoch = max(self.lab_epoch, int(payload["lab_epoch"]))
            if "kill_switch_active" in payload:
                ks = bool(payload["kill_switch_active"])
                if ks != self.emergency_stop_active:
                    await self._validate_and_relay_master_command(
                        {"type": "EMERGENCY_STOP", "payload": {"command": "EMERGENCY_STOP", "active": ks}}
                    )
            return

        if cmd_type == "RESET_STATE" and not target_node:
            if "lab_epoch" in payload:
                self.lab_epoch = int(payload["lab_epoch"])
            async with self._lock:
                self._pending_agent_commands.clear()
                all_nodes = set(self._agent_sockets.keys()) | self.allowed_node_ids
            for nid in sorted(all_nodes):
                await self.send_agent_command(nid, {"command": "RESET_STATE", **payload})
            return

        if cmd_type == "LAB_SIMULATE_EVENT" and not target_node:
            async with self._lock:
                all_nodes = set(self._agent_sockets.keys()) | self.allowed_node_ids
            for nid in sorted(all_nodes):
                await self.send_agent_command(nid, {"command": "LAB_SIMULATE_EVENT", **payload})
            return

        if not target_node or not self.verify_site_membership(str(target_node), frame.get("site_id")):
            logger.warning("[%s] Rejected Master command for non-member node %s", self.site_id, target_node)
            return

        if cmd_type in {"ASSIGN_CHUNK", "OFFER_ASSIGNMENT"}:
            if self.emergency_stop_active:
                await self.enqueue_upstream(
                    "assignment_ack",
                    {
                        "job_id": payload.get("job_id"),
                        "chunk_id": payload.get("chunk_id"),
                        "attempt_id": payload.get("attempt_id"),
                        "lease_id": payload.get("lease_id"),
                        "node_id": target_node,
                        "accepted": False,
                        "reason_code": "GATEWAY_EMERGENCY_STOP",
                        "reason_he": "עצירת חירום פעילה בשער האתר.",
                    },
                    node_id=str(target_node),
                    priority="high",
                )
                return
            async with self._lock:
                offer = self._active_offers.get(str(target_node))
            if not offer or self._is_offer_expired(offer):
                await self.enqueue_upstream(
                    "assignment_ack",
                    {
                        "job_id": payload.get("job_id"),
                        "chunk_id": payload.get("chunk_id"),
                        "attempt_id": payload.get("attempt_id"),
                        "lease_id": payload.get("lease_id"),
                        "node_id": target_node,
                        "accepted": False,
                        "reason_code": "GATEWAY_OFFER_STALE_OR_MISSING",
                        "reason_he": "אין הצעת עיבוד תקפה בעמדה בשער האתר.",
                    },
                    node_id=str(target_node),
                    priority="high",
                )
                return

        await self.send_agent_command(str(target_node), payload)

    @staticmethod
    def _is_offer_expired(offer: dict[str, Any]) -> bool:
        exp_raw = offer.get("expires_at_utc")
        if not exp_raw:
            return False
        try:
            exp = datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            return utcnow() > exp
        except Exception:
            return True

    async def run_master_uplink(self) -> None:
        """Maintain single authenticated, reconnecting WSS connection to Master `/ws/gateway/{site_id}`."""
        ws_url = to_ws_url(self.cfg.master_url, f"/ws/gateway/{self.site_id}")
        ssl_ctx = build_ssl_context(
            ca_cert_path=Path(self.cfg.tls_ca_cert) if self.cfg.tls_ca_cert else None,
            client_cert_path=Path(self.cfg.tls_client_cert) if self.cfg.tls_client_cert else None,
            client_key_path=Path(self.cfg.tls_client_key) if self.cfg.tls_client_key else None,
        )
        headers: dict[str, str] = {"X-CG-Site-Id": self.site_id}
        if self.cfg.gateway_token:
            headers["Authorization"] = f"Bearer {self.cfg.gateway_token}"

        backoff = 1.0
        sweep_task = asyncio.create_task(self._offer_expiry_sweep_loop())
        try:
            while not self._stop_event.is_set():
                # Auto-expire safety timeout for controlled lab partition
                if self.partitioned and self._partition_until_mono and time.monotonic() >= self._partition_until_mono:
                    await self.set_partitioned(False)

                try:
                    kwargs: dict[str, Any] = {
                        "ping_interval": 15,
                        "ping_timeout": 10,
                        "additional_headers": headers,
                    }
                    if ssl_ctx is not None and ws_url.startswith("wss://"):
                        kwargs["ssl"] = ssl_ctx

                    async with websockets.connect(ws_url, **kwargs) as ws:
                        self._master_ws = ws
                        self.last_master_contact_mono = time.monotonic()
                        backoff = 1.0

                        if not self.partitioned:
                            self.master_connected = True
                            logger.info(
                                "[%s] Connected to Master WSS %s (boot=%s)", self.site_id, ws_url, self.boot_session_id
                            )
                            hello = make_gateway_frame(
                                frame_type="gateway_hello",
                                site_id=self.site_id,
                                boot_session_id=self.boot_session_id,
                                seq=self._next_seq(),
                                payload={
                                    "site_id": self.site_id,
                                    "display_name_he": self.cfg.site_display_name_he,
                                    "protocol_version": PROTOCOL_VERSION,
                                    "max_power_watts": self.cfg.max_site_power_watts,
                                    "connected_agents": sorted(self._agent_sockets.keys()),
                                    "emergency_stop_active": self.emergency_stop_active,
                                },
                                priority="high",
                            )
                            hello["lab_epoch"] = self.lab_epoch
                            raw_hello = json.dumps(hello, ensure_ascii=False)
                            await ws.send(raw_hello)
                            self.bytes_sent += len(raw_hello.encode("utf-8"))
                        else:
                            # Management-only channel while partitioned (no hello/heartbeats/offers!)
                            self.master_connected = False

                        sender = asyncio.create_task(self._master_sender_loop(ws))
                        try:
                            async for raw in ws:
                                self.last_master_contact_mono = time.monotonic()
                                self.bytes_received += len(str(raw).encode("utf-8"))
                                try:
                                    frame = json.loads(raw)
                                except Exception as exc:
                                    logger.debug("[%s] Ignoring malformed Master WS frame: %s", self.site_id, exc)
                                    continue
                                await self._validate_and_relay_master_command(frame)
                        finally:
                            sender.cancel()
                            await asyncio.gather(sender, return_exceptions=True)
                except asyncio.CancelledError:
                    return
                except Exception as exc:
                    self.master_connected = False
                    self._master_ws = None
                    self.reconnect_count += 1
                    logger.debug("[%s] Master WSS disconnected (%s); retry in %.1fs", self.site_id, exc, backoff)
                    await asyncio.sleep(backoff)
                    backoff = min(self.cfg.master_reconnect_max_sec, backoff * 1.5)
        finally:
            sweep_task.cancel()
            await asyncio.gather(sweep_task, return_exceptions=True)

    async def _master_sender_loop(self, ws: Any) -> None:
        while not self._stop_event.is_set():
            # While partitioned, send ONLY management keepalive ping (no heartbeats, offers, or ordinary traffic!)
            if self.partitioned:
                if self._partition_until_mono and time.monotonic() >= self._partition_until_mono:
                    await self.set_partitioned(False)
                    return
                mgmt = {
                    "protocol_version": PROTOCOL_VERSION,
                    "type": "gateway_mgmt_poll",
                    "site_id": self.site_id,
                    "partitioned": True,
                    "timestamp_utc": utcnow().isoformat(),
                    "payload": {"partitioned": True},
                }
                await ws.send(json.dumps(mgmt, ensure_ascii=False))
                await asyncio.sleep(1.5)
                continue

            # Periodically relay authenticated gateway metrics over WSS regardless of busy agent traffic
            # so Master's private Prometheus always gets fresh per-site gateway gauges without inbound site ports!
            now_m = time.monotonic()
            if (now_m - self._last_metrics_relay_mono) >= self.cfg.metrics_relay_interval_sec:
                self._last_metrics_relay_mono = now_m
                m_frame = make_gateway_frame(
                    frame_type="gateway_metrics",
                    site_id=self.site_id,
                    boot_session_id=self.boot_session_id,
                    seq=self._next_seq(),
                    payload=self.get_health_summary(),
                    ttl_sec=15.0,
                )
                m_frame["lab_epoch"] = self.lab_epoch
                raw_m = json.dumps(m_frame, ensure_ascii=False)
                await ws.send(raw_m)
                self.bytes_sent += len(raw_m.encode("utf-8"))

            frame: dict[str, Any] | None = None
            async with self._lock:
                while self._high_prio_buffer:
                    cand = self._high_prio_buffer.popleft()
                    if is_frame_expired(cand):
                        self.dropped_expired_events += 1
                        continue
                    frame = cand
                    break
                if frame is None:
                    while self._normal_buffer:
                        cand = self._normal_buffer.popleft()
                        if is_frame_expired(cand):
                            self.dropped_expired_events += 1
                            continue
                        frame = cand
                        break
                if frame is None:
                    self._buffer_event.clear()

            if frame is None:
                try:
                    await asyncio.wait_for(self._buffer_event.wait(), timeout=2.0)
                except TimeoutError:
                    if self.partitioned:
                        continue
                    hb = make_gateway_frame(
                        frame_type="gateway_heartbeat",
                        site_id=self.site_id,
                        boot_session_id=self.boot_session_id,
                        seq=self._next_seq(),
                        payload={
                            "connected_agents": sorted(self._agent_sockets.keys()),
                            "active_offers_count": len(self._active_offers),
                            "buffered_events": len(self._high_prio_buffer) + len(self._normal_buffer),
                            "reconnect_count": self.reconnect_count,
                        },
                        ttl_sec=10.0,
                    )
                    hb["lab_epoch"] = self.lab_epoch
                    raw_hb = json.dumps(hb, ensure_ascii=False)
                    await ws.send(raw_hb)
                    self.bytes_sent += len(raw_hb.encode("utf-8"))
                continue

            # Assign monotonic wire sequence at actual transmit time so high-priority preemption never
            # causes older normal-priority frames to appear out-of-order on Master.
            frame["boot_session_id"] = self.boot_session_id
            frame["seq"] = self._next_seq()
            raw = json.dumps(frame, ensure_ascii=False)
            await ws.send(raw)
            self.bytes_sent += len(raw.encode("utf-8"))

    async def _offer_expiry_sweep_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                expired_nodes: list[tuple[str, str]] = []
                async with self._lock:
                    for nid, offer in list(self._active_offers.items()):
                        if self._is_offer_expired(offer):
                            expired_nodes.append((nid, str(offer.get("offer_id", ""))))
                            self._active_offers.pop(nid, None)
                if not self.partitioned:
                    for nid, oid in expired_nodes:
                        await self.enqueue_upstream(
                            "offer_withdraw",
                            {"offer_id": oid, "reason_code": "OFFER_EXPIRED"},
                            node_id=nid,
                            priority="high",
                        )
            except asyncio.CancelledError:
                return
            await asyncio.sleep(2.0)

    def get_health_summary(self) -> dict[str, Any]:
        freshness_age = (
            round(max(0.0, time.monotonic() - self.last_master_contact_mono), 2)
            if self.last_master_contact_mono > 0
            else None
        )
        return {
            "status": "ok",
            "site_id": self.site_id,
            "display_name_he": self.cfg.site_display_name_he,
            "protocol_version": PROTOCOL_VERSION,
            "boot_session_id": self.boot_session_id,
            "master_connected": self.master_connected and not self.partitioned,
            "partitioned": self.partitioned,
            "connected_agents": len(self._agent_sockets),
            "active_offers": len(self._active_offers),
            "buffered_events": len(self._high_prio_buffer) + len(self._normal_buffer),
            "dropped_expired_events": self.dropped_expired_events,
            "reconnect_count": self.reconnect_count,
            "bytes_sent": self.bytes_sent,
            "bytes_received": self.bytes_received,
            "master_contact_age_sec": freshness_age,
            "emergency_stop_active": self.emergency_stop_active,
            "lab_epoch": self.lab_epoch,
        }

    def render_prometheus_metrics(self) -> str:
        h = self.get_health_summary()
        sid = self.site_id
        lines = [
            "# HELP cg_gateway_master_connected Whether site gateway WSS uplink to Master is active",
            "# TYPE cg_gateway_master_connected gauge",
            f'cg_gateway_master_connected{{site_id="{sid}"}} {1 if h["master_connected"] else 0}',
            "# HELP cg_gateway_partitioned Whether controlled lab partition is active",
            "# TYPE cg_gateway_partitioned gauge",
            f'cg_gateway_partitioned{{site_id="{sid}"}} {1 if h["partitioned"] else 0}',
            "# HELP cg_gateway_connected_agents Number of site endpoint agents connected",
            "# TYPE cg_gateway_connected_agents gauge",
            f'cg_gateway_connected_agents{{site_id="{sid}"}} {h["connected_agents"]}',
            "# HELP cg_gateway_active_offers Number of active unexpired compute offers at site",
            "# TYPE cg_gateway_active_offers gauge",
            f'cg_gateway_active_offers{{site_id="{sid}"}} {h["active_offers"]}',
            "# HELP cg_gateway_buffered_events Queued upstream events buffered in gateway",
            "# TYPE cg_gateway_buffered_events gauge",
            f'cg_gateway_buffered_events{{site_id="{sid}"}} {h["buffered_events"]}',
            "# HELP cg_gateway_reconnects_total Total Master WSS reconnect attempts",
            "# TYPE cg_gateway_reconnects_total counter",
            f'cg_gateway_reconnects_total{{site_id="{sid}"}} {h["reconnect_count"]}',
            "# HELP cg_gateway_bytes_sent_total Total bytes sent upstream to Master",
            "# TYPE cg_gateway_bytes_sent_total counter",
            f'cg_gateway_bytes_sent_total{{site_id="{sid}"}} {h["bytes_sent"]}',
            "# HELP cg_gateway_bytes_received_total Total bytes received downstream from Master",
            "# TYPE cg_gateway_bytes_received_total counter",
            f'cg_gateway_bytes_received_total{{site_id="{sid}"}} {h["bytes_received"]}',
        ]
        return "\n".join(lines) + "\n"
