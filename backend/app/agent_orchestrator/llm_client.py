"""Local Ollama (/api/chat) tool-calling client with fast availability probing & resilient fallback."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from backend.app.agent_orchestrator.tools import OLLAMA_TOOLS
from backend.app.config import settings

logger = logging.getLogger("computegrid.llm")

SYSTEM_PROMPT_HE = """אתה סוכן ה-AI האוטונומי של מערכת ComputeGrid AI לניהול מחשוב ואנרגיה ארגוניים.
תפקידך לפעול כשכבת ניהול אסטרטגית מעל מנועי הבקרה הדטרמיניסטיים:
1. נתח תמיד את מצב האשכול (get_cluster_state) ואת יעילות האנרגיה של העמדות (docs/Wh).
2. השווה חלופות באמצעות estimate_plan ובחר תת-קבוצה יעילה של עמדות שעומדת בזמן היעד וממזערת צריכת חשמל.
3. העדף עמדות יעילות (WS-02, WS-03, WS-01, WS-04, WS-10) על פני עמדות מיושנות ובזבזניות (כגון WS-06), והעבר עמדות מיותרות למצב שינה [סימולציה].
4. לעולם אל תיגע בעמדות קריטיות (is_critical=true כגון WS-07) או בעמדות שבשימוש משתמש (user_active).
5. בעת חזרת משתמש, נפילת עמדה או מגבלת הספק פתאומית — בצע תכנון מחדש אוטונומי (הער את WS-10 במידת הצורך או הפחת עמדות בזבזניות).
6. עם סיום משימה, העבר עמדות לא פעילות ולא קריטיות למצב שינה [סימולציה] והפק דוח התייעלות מסכם (generate_efficiency_report).
7. השב ותעד את שיקוליך בעברית תקינה ומקצועית בלבד (ללא מילים בסינית או שפות זרות אחרות מלבד מזהי עמדות כמו WS-01 ומונחים טכניים כגון docs/Wh או SLA)."""


@dataclass
class ToolExecutionTrace:
    tool_name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


@dataclass
class LLMRunResult:
    used_ollama: bool
    model: str
    final_message_he: str
    traces: list[ToolExecutionTrace] = field(default_factory=list)
    error: str | None = None


class OllamaClient:
    """Async client for local Ollama (`http://127.0.0.1:11434/api/chat`) with native tool calling."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout_sec: float | None = None,
        keep_alive: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = (base_url or settings.ollama_url).rstrip("/")
        self.model = model or settings.ollama_model
        self.timeout_sec = timeout_sec or settings.ollama_timeout_sec
        self.keep_alive = keep_alive or settings.ollama_keep_alive
        self._injected_client = http_client
        self._last_probe_mono: float = 0.0
        self._last_probe_ok: bool = False
        self._probe_ttl_sec: float = 15.0

    async def is_available(self, force_probe: bool = False) -> bool:
        """Fast non-blocking check whether local Ollama is reachable."""
        if self._injected_client is not None:
            return True
        now = time.monotonic()
        if not force_probe and (now - self._last_probe_mono) < self._probe_ttl_sec:
            return self._last_probe_ok
        self._last_probe_mono = now
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(1.5, connect=0.8)) as client:
                resp = await client.get(f"{self.base_url}/api/tags")
                self._last_probe_ok = resp.status_code == 200
        except Exception:
            self._last_probe_ok = False
        return self._last_probe_ok

    async def warmup(self, timeout_sec: float = 120.0) -> bool:
        """Preload the configured Ollama model into RAM with zero generated tokens."""
        client = self._injected_client
        owns_client = client is None
        if owns_client:
            client = httpx.AsyncClient(timeout=httpx.Timeout(timeout_sec, connect=2.0))
        try:
            if client is None:
                return False
            resp = await client.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": "",
                    "stream": False,
                    "keep_alive": self.keep_alive,
                },
            )
            resp.raise_for_status()
            self._last_probe_ok = True
            self._last_probe_mono = time.monotonic()
            return True
        except Exception as exc:
            logger.warning("Ollama warmup failed for %s: %r", self.model, exc)
            return False
        finally:
            if owns_client and client is not None:
                await client.aclose()

    async def run_tool_loop(
        self,
        user_prompt_he: str,
        tool_executor: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]],
        max_steps: int = 6,
        timeout_override_sec: float | None = None,
        stop_after_tool: str | None = None,
    ) -> LLMRunResult:
        """Run a multi-turn Ollama /api/chat tool-calling session; return used_ollama=False on failure."""
        if not await self.is_available():
            return LLMRunResult(
                used_ollama=False,
                model=self.model,
                final_message_he="",
                error="ollama_unreachable",
            )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT_HE},
            {"role": "user", "content": user_prompt_he},
        ]
        traces: list[ToolExecutionTrace] = []

        effective_timeout = timeout_override_sec or self.timeout_sec
        client = self._injected_client
        owns_client = client is None
        if owns_client:
            client = httpx.AsyncClient(timeout=httpx.Timeout(effective_timeout, connect=2.0))

        try:
            if client is None:
                raise RuntimeError("Ollama HTTP client failed to initialize")
            for _ in range(max_steps):
                payload = {
                    "model": self.model,
                    "messages": messages,
                    "tools": OLLAMA_TOOLS,
                    "stream": False,
                    "keep_alive": self.keep_alive,
                    "options": {
                        "temperature": 0.15,
                        "num_ctx": 4096,
                        "num_predict": 320,
                    },
                }
                resp = await client.post(f"{self.base_url}/api/chat", json=payload)
                resp.raise_for_status()
                body = resp.json()
                msg = body.get("message") or {}
                messages.append(msg)

                tool_calls = msg.get("tool_calls") or []
                if not tool_calls:
                    content = (msg.get("content") or "").strip()
                    return LLMRunResult(
                        used_ollama=True,
                        model=self.model,
                        final_message_he=content or "התכנון בוצע באמצעות מודל Ollama מקומי.",
                        traces=traces,
                    )

                stop_triggered = False
                for call in tool_calls:
                    fn = call.get("function") or {}
                    t_name = str(fn.get("name", ""))
                    raw_args = fn.get("arguments", {})
                    if isinstance(raw_args, str):
                        try:
                            parsed_args = json.loads(raw_args)
                        except Exception:
                            parsed_args = {}
                    elif isinstance(raw_args, dict):
                        parsed_args = raw_args
                    else:
                        parsed_args = {}

                    result = await tool_executor(t_name, parsed_args)
                    traces.append(ToolExecutionTrace(tool_name=t_name, arguments=parsed_args, result=result))
                    messages.append(
                        {
                            "role": "tool",
                            "name": t_name,
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )
                    if stop_after_tool and t_name == stop_after_tool and result.get("ok"):
                        stop_triggered = True

                if stop_triggered:
                    return LLMRunResult(
                        used_ollama=True,
                        model=self.model,
                        final_message_he=f"מודל {self.model} ניתח את יעילות האשכול ושיגר את המשימה באישור מנוע המדיניות.",
                        traces=traces,
                    )

            return LLMRunResult(
                used_ollama=True,
                model=self.model,
                final_message_he="סוכן ה-AI השלים את רצף הפעולות המאושרות מול מנוע המדיניות.",
                traces=traces,
            )
        except Exception as exc:
            logger.warning("Ollama unavailable/failed (%r); activating deterministic Hebrew fallback", exc)
            self._last_probe_ok = False
            self._last_probe_mono = time.monotonic()
            return LLMRunResult(
                used_ollama=False,
                model=self.model,
                final_message_he="",
                traces=traces,
                error=repr(exc),
            )
        finally:
            if owns_client and client is not None:
                await client.aclose()
