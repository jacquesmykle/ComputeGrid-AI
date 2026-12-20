"""WebSocket Hub managing live Dashboard clients (/ws) and Worker Agents (/ws/agent/{node_id})."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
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
        self._pending_agent_commands: dict[str, list[dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    async def connect_dashboard(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._dashboard_clients.add(ws)

    async def disconnect_dashboard(self, ws: WebSocket) -> None:
        async with self._lock:
            self._dashboard_clients.discard(ws)

    async def broadcast_dashboard(self, event_type: str, payload: Any) -> None:
        message = json.dumps(
            {
                "type": event_type,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "payload": payload,
            },
            ensure_ascii=False,
            default=_json_default,
        )
        async with self._lock:
            clients = list(self._dashboard_clients)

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

    async def send_agent_command(self, node_id: str, command: dict[str, Any]) -> bool:
        """Push an immediate command over WS; if worker WS is offline, queue for next heartbeat."""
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
            self._pending_agent_commands.setdefault(node_id, []).append(command)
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
