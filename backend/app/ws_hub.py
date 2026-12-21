"""WebSocket Hub managing Dashboard clients (/ws), Site Gateways (/ws/gateway/{site_id}), and Legacy Agents (/ws/agent/{node_id})."""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("computegrid.ws")


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    return str(obj)


class WebSocketHub:
    def __init__(self) -> None:
        self._dashboard_clients: set[WebSocket] = set()
        self._agent_sockets: dict[str, WebSocket] = {}
        self._gateway_sockets: dict[str, WebSocket] = {}
        self._pending_agent_commands: dict[str, list[dict[str, Any]]] = {}
        self._dashboard_seq: int = 0
        self._recent_events: deque[dict[str, Any]] = deque(maxlen=200)
        self._lock = asyncio.Lock()

    @property
    def dashboard_seq(self) -> int:
        return self._dashboard_seq

    async def connect_dashboard(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._dashboard_clients.add(ws)

    async def disconnect_dashboard(self, ws: WebSocket) -> None:
        async with self._lock:
            self._dashboard_clients.discard(ws)

    async def broadcast_dashboard(self, event_type: str, payload: Any) -> int:
        async with self._lock:
            self._dashboard_seq += 1
            seq = self._dashboard_seq
            envelope = {
                "seq": seq,
                "type": event_type,
                "timestamp": datetime.now(UTC).isoformat(),
                "payload": payload,
            }
            self._recent_events.append(envelope)
            clients = list(self._dashboard_clients)

        message = json.dumps(envelope, ensure_ascii=False, default=_json_default)
        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_text(message)
            except Exception:
                stale.append(ws)

        if stale:
            async with self._lock:
                for ws in stale:
                    self._dashboard_clients.discard(ws)
        return seq

    # ------------------------------------------------------------------
    # Site Gateway multiplexing sockets (`/ws/gateway/{site_id}`)
    # ------------------------------------------------------------------
    async def connect_gateway(self, site_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._gateway_sockets[site_id] = ws

    async def disconnect_gateway(self, site_id: str, ws: WebSocket) -> None:
        async with self._lock:
            if self._gateway_sockets.get(site_id) is ws:
                self._gateway_sockets.pop(site_id, None)

    def is_gateway_connected(self, site_id: str) -> bool:
        return site_id in self._gateway_sockets

    def connected_gateway_sites(self) -> list[str]:
        return sorted(self._gateway_sockets.keys())

    async def send_gateway_frame(self, site_id: str, frame: dict[str, Any]) -> bool:
        async with self._lock:
            ws = self._gateway_sockets.get(site_id)
        if ws is None:
            return False
        try:
            await ws.send_text(json.dumps(frame, ensure_ascii=False, default=_json_default))
            return True
        except Exception:
            async with self._lock:
                if self._gateway_sockets.get(site_id) is ws:
                    self._gateway_sockets.pop(site_id, None)
            return False

    async def broadcast_all_gateways(self, frame: dict[str, Any]) -> dict[str, bool]:
        async with self._lock:
            sites = list(self._gateway_sockets.keys())
        results: dict[str, bool] = {}
        for sid in sites:
            results[sid] = await self.send_gateway_frame(sid, frame)
        return results

    # ------------------------------------------------------------------
    # Direct legacy agent sockets (`/ws/agent/{node_id}`) + gateway routing
    # ------------------------------------------------------------------
    async def connect_agent(self, node_id: str, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._agent_sockets[node_id] = ws
            queued = self._pending_agent_commands.pop(node_id, [])
        for cmd in queued:
            await self.send_agent_command(node_id, cmd)

    async def disconnect_agent(self, node_id: str, ws: WebSocket) -> None:
        async with self._lock:
            if self._agent_sockets.get(node_id) is ws:
                self._agent_sockets.pop(node_id, None)

    def is_agent_ws_connected(self, node_id: str) -> bool:
        return node_id in self._agent_sockets

    async def send_agent_command(
        self,
        node_id: str,
        command: dict[str, Any],
        *,
        site_id: str | None = None,
        prefer_gateway: bool = False,
    ) -> bool:
        """Push command via Site Gateway (when site gateway is connected) or direct legacy agent WS."""
        if site_id and (prefer_gateway or self.is_gateway_connected(site_id)):
            frame = {
                "protocol_version": "2.0",
                "type": str(command.get("command", "COMMAND")),
                "site_id": site_id,
                "node_id": node_id,
                "timestamp_utc": datetime.now(UTC).isoformat(),
                "payload": command,
            }
            sent = await self.send_gateway_frame(site_id, frame)
            if sent or prefer_gateway:
                return sent

        async with self._lock:
            ws = self._agent_sockets.get(node_id)

        if ws is not None:
            try:
                await ws.send_text(json.dumps(command, ensure_ascii=False, default=_json_default))
                return True
            except Exception:
                async with self._lock:
                    if self._agent_sockets.get(node_id) is ws:
                        self._agent_sockets.pop(node_id, None)

        async with self._lock:
            q = self._pending_agent_commands.setdefault(node_id, [])
            if command.get("command") in {"EMERGENCY_STOP", "CANCEL_CHUNK", "PREEMPT_CHUNK"}:
                q.insert(0, command)
            else:
                q.append(command)
        return False

    async def drain_pending_commands(self, node_id: str) -> list[dict[str, Any]]:
        async with self._lock:
            return self._pending_agent_commands.pop(node_id, [])

    async def clear_pending_commands(self, node_id: str | None = None) -> None:
        async with self._lock:
            if node_id is None:
                self._pending_agent_commands.clear()
            else:
                self._pending_agent_commands.pop(node_id, None)


ws_hub = WebSocketHub()
