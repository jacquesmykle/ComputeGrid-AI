"""OS-user-scoped local user controls (“אני חוזר לעבוד”, pause, cancel/snooze shutdown) with persistence.

Design invariants:
- No administrator privileges or reachable Master/Gateway required to stop local compute or cancel shutdown.
- Persists user choices (pause, consent, cancel/snooze, cooldown) across agent restarts.
- Local IPC uses Unix domain socket (chmod 0600) on Linux/macOS and user-scoped loopback + random token file
  (0600) on Windows, bound strictly to the local OS user.
"""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import logging
import os
import platform
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from endpoint_agent.models import utcnow

logger = logging.getLogger("computegrid.user_control")

RECLAIM_BUTTON_LABEL_HE = "אני חוזר לעבוד"


@dataclass
class UserControlState:
    local_consent: bool = True
    paused_until_utc: datetime | None = None
    cooldown_until_utc: datetime | None = None
    shutdown_cancelled_until_utc: datetime | None = None
    shutdown_snoozed_until_utc: datetime | None = None
    last_user_action: str | None = None
    last_user_action_at_utc: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "local_consent": self.local_consent,
            "paused_until_utc": self.paused_until_utc.isoformat() if self.paused_until_utc else None,
            "cooldown_until_utc": self.cooldown_until_utc.isoformat() if self.cooldown_until_utc else None,
            "shutdown_cancelled_until_utc": (
                self.shutdown_cancelled_until_utc.isoformat() if self.shutdown_cancelled_until_utc else None
            ),
            "shutdown_snoozed_until_utc": (
                self.shutdown_snoozed_until_utc.isoformat() if self.shutdown_snoozed_until_utc else None
            ),
            "last_user_action": self.last_user_action,
            "last_user_action_at_utc": (
                self.last_user_action_at_utc.isoformat() if self.last_user_action_at_utc else None
            ),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> UserControlState:
        def _dt(key: str) -> datetime | None:
            v = raw.get(key)
            if not v:
                return None
            parsed = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed

        return cls(
            local_consent=bool(raw.get("local_consent", True)),
            paused_until_utc=_dt("paused_until_utc"),
            cooldown_until_utc=_dt("cooldown_until_utc"),
            shutdown_cancelled_until_utc=_dt("shutdown_cancelled_until_utc"),
            shutdown_snoozed_until_utc=_dt("shutdown_snoozed_until_utc"),
            last_user_action=raw.get("last_user_action"),
            last_user_action_at_utc=_dt("last_user_action_at_utc"),
        )


class LocalUserControlStore:
    """Durable user preference & override state surviving agent restarts."""

    def __init__(self, state_path: Path | None = None, default_consent: bool = True) -> None:
        self.state_path = state_path
        self.state = UserControlState(local_consent=default_consent)
        self.load()

    def load(self) -> UserControlState:
        if self.state_path and self.state_path.exists():
            try:
                raw = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.state = UserControlState.from_dict(raw)
            except Exception as exc:
                logger.warning("Failed to load user control state %s: %s", self.state_path, exc)
        return self.state

    def save(self) -> None:
        if not self.state_path:
            return
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(self.state.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to save user control state %s: %s", self.state_path, exc)

    def apply_reclaim(self, *, cooldown_sec: int = 300, now: datetime | None = None) -> UserControlState:
        ts = now or utcnow()
        self.state.cooldown_until_utc = ts + timedelta(seconds=max(0, cooldown_sec))
        self.state.last_user_action = "LOCAL_USER_RECLAIM"
        self.state.last_user_action_at_utc = ts
        self.save()
        return self.state

    def apply_pause(self, *, minutes: int = 60, now: datetime | None = None) -> UserControlState:
        ts = now or utcnow()
        self.state.paused_until_utc = ts + timedelta(minutes=max(1, minutes))
        self.state.last_user_action = "LOCAL_USER_PAUSE"
        self.state.last_user_action_at_utc = ts
        self.save()
        return self.state

    def apply_opt_out(self, *, consent: bool, now: datetime | None = None) -> UserControlState:
        ts = now or utcnow()
        self.state.local_consent = consent
        self.state.last_user_action = "LOCAL_CONSENT_GRANTED" if consent else "LOCAL_OPT_OUT"
        self.state.last_user_action_at_utc = ts
        self.save()
        return self.state

    def apply_cancel_shutdown(self, *, hours: int = 12, now: datetime | None = None) -> UserControlState:
        ts = now or utcnow()
        self.state.shutdown_cancelled_until_utc = ts + timedelta(hours=max(1, hours))
        self.state.shutdown_snoozed_until_utc = None
        self.state.last_user_action = "SHUTDOWN_CANCELLED_BY_USER"
        self.state.last_user_action_at_utc = ts
        self.save()
        return self.state

    def apply_snooze_shutdown(self, *, minutes: int = 60, now: datetime | None = None) -> UserControlState:
        ts = now or utcnow()
        self.state.shutdown_snoozed_until_utc = ts + timedelta(minutes=max(5, minutes))
        self.state.last_user_action = "SHUTDOWN_SNOOZED_BY_USER"
        self.state.last_user_action_at_utc = ts
        self.save()
        return self.state

    def clear_overrides(self, *, consent: bool = True) -> UserControlState:
        self.state = UserControlState(local_consent=consent)
        self.save()
        return self.state

    def is_compute_blocked(self, now: datetime | None = None) -> tuple[bool, str | None, str]:
        ts = now or utcnow()
        if not self.state.local_consent:
            return True, "LOCAL_USER_OPT_OUT", "המשתמש ביטל הסכמה מקומית לשיתוף משאבי עיבוד."
        if self.state.paused_until_utc and ts < self.state.paused_until_utc:
            return True, "LOCAL_USER_PAUSED", "המשתמש השהה זמנית תרומת עיבוד בעמדה."
        if self.state.cooldown_until_utc and ts < self.state.cooldown_until_utc:
            return True, "POST_RETURN_COOLDOWN", "תקופת צינון לאחר חזרת משתמש — ממתין לאימות חוסר פעילות מחודש."
        return False, None, ""

    def is_shutdown_blocked(self, now: datetime | None = None) -> tuple[bool, str | None, str]:
        ts = now or utcnow()
        if self.state.shutdown_cancelled_until_utc and ts < self.state.shutdown_cancelled_until_utc:
            return True, "SHUTDOWN_CANCELLED_BY_USER", "המשתמש ביטל את הכיבוי המתוכנן להערב."
        if self.state.shutdown_snoozed_until_utc and ts < self.state.shutdown_snoozed_until_utc:
            return True, "SHUTDOWN_SNOOZED_BY_USER", "המשתמש דחה (Snooze) את הכיבוי המתוכנן."
        return False, None, ""


IPCHandler = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class LocalUserControlIPC:
    """User-scoped local IPC server allowing unprivileged local commands without Master/Gateway connectivity."""

    def __init__(self, *, node_id: str, control_dir: Path, handler: IPCHandler) -> None:
        self.node_id = node_id
        self.control_dir = control_dir
        self.handler = handler
        self._server: asyncio.AbstractServer | None = None
        self._token = secrets.token_hex(24)
        self.endpoint_info_path = control_dir / f"{node_id}_ipc.json"
        self.socket_path = control_dir / f"{node_id}.sock"

    async def start(self) -> dict[str, Any]:
        self.control_dir.mkdir(parents=True, exist_ok=True)
        is_unix = platform.system().lower() != "windows" and hasattr(asyncio, "start_unix_server")
        if is_unix:
            if self.socket_path.exists():
                self.socket_path.unlink(missing_ok=True)
            self._server = await asyncio.start_unix_server(self._handle_client, path=str(self.socket_path))
            os.chmod(self.socket_path, 0o600)
            meta = {"transport": "unix", "socket_path": str(self.socket_path), "token": self._token}
        else:
            self._server = await asyncio.start_server(self._handle_client, host="127.0.0.1", port=0)
            sock = self._server.sockets[0]
            port = int(sock.getsockname()[1])
            meta = {"transport": "tcp_loopback", "host": "127.0.0.1", "port": port, "token": self._token}

        self.endpoint_info_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        try:
            os.chmod(self.endpoint_info_path, 0o600)
        except OSError:
            pass
        return meta

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self.socket_path.unlink(missing_ok=True)
        self.endpoint_info_path.unlink(missing_ok=True)

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=3.0)
            req = json.loads(raw.decode("utf-8"))
            if not hmac.compare_digest(str(req.get("token", "")), self._token):
                resp = {"ok": False, "error": "unauthorized_local_ipc"}
            else:
                action = str(req.get("action", "status"))
                args = req.get("args") if isinstance(req.get("args"), dict) else {}
                resp = await self.handler(action, args)
            writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            await writer.drain()
        except Exception as exc:
            try:
                writer.write((json.dumps({"ok": False, "error": str(exc)}) + "\n").encode("utf-8"))
                await writer.drain()
            except Exception as write_exc:
                logger.debug("Failed to write local IPC error response: %s", write_exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception as close_exc:
                logger.debug("Local IPC writer close error: %s", close_exc)


async def send_local_ipc_command(
    endpoint_info_path: Path, action: str, args: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Client helper invoked by local tray/CLI tool (“אני חוזר לעבוד”) with zero admin rights."""
    meta = json.loads(endpoint_info_path.read_text(encoding="utf-8"))
    if meta.get("transport") == "unix":
        reader, writer = await asyncio.open_unix_connection(meta["socket_path"])
    else:
        reader, writer = await asyncio.open_connection(meta["host"], int(meta["port"]))
    try:
        payload = {"token": meta["token"], "action": action, "args": args or {}}
        writer.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await writer.drain()
        raw = await asyncio.wait_for(reader.readline(), timeout=3.0)
        return json.loads(raw.decode("utf-8"))
    finally:
        writer.close()
        await writer.wait_closed()


def _cli_main() -> None:
    parser = argparse.ArgumentParser(description=f"ComputeGrid Local User Control ({RECLAIM_BUTTON_LABEL_HE})")
    parser.add_argument("action", choices=["reclaim", "pause", "cancel-shutdown", "snooze", "status"])
    parser.add_argument("--node-id", default=os.getenv("NODE_ID", "WS-01"))
    parser.add_argument("--control-dir", type=Path, default=Path(os.getenv("CG_CONTROL_DIR", "./.cg_local_ipc")))
    parser.add_argument("--minutes", type=int, default=60)
    args = parser.parse_args()
    action_map = {"cancel-shutdown": "cancel_shutdown", "snooze": "snooze_shutdown"}
    mapped = action_map.get(args.action, args.action)
    info_path = args.control_dir / f"{args.node_id}_ipc.json"
    result = asyncio.run(send_local_ipc_command(info_path, mapped, {"minutes": args.minutes}))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _cli_main()
