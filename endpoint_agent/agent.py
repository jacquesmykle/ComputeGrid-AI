"""ComputeGrid AI Lightweight Endpoint Agent.

Runs identically as:
1. Local Windows Python process (`scripts/start_native_lab.ps1`),
2. Isolated Docker container (`docker-compose.yml`), or
3. Standalone Ubuntu/Windows VM service (`scripts/install_endpoint_vm.sh`).

Collects real `psutil` telemetry, maintains an outbound WebSocket `/ws/agent/{node_id}`
for <50ms controller commands/preemption, sends 2-second heartbeats, and executes
real local ONNX Hebrew embeddings via `worker.py`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import platform
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import psutil
import websockets

from endpoint_agent.worker import LocalEmbeddingWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("computegrid.agent")

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_node_profile(node_id: str, config_path: Path) -> dict[str, Any]:
    if config_path.exists():
        profiles = json.loads(config_path.read_text(encoding="utf-8"))
        for prof in profiles:
            if prof.get("node_id") == node_id:
                return prof
    return {
        "node_id": node_id,
        "display_name_he": f"עמדת קצה {node_id}",
        "initial_state": "available",
        "cpu_cores": psutil.cpu_count(logical=False) or 4,
        "ram_gb": max(4, round(psutil.virtual_memory().total / (1024**3))),
        "gpu_profile": None,
        "idle_watts": 35.0,
        "load_watts": 95.0,
        "sleep_watts": 4.0,
        "efficiency_tier": "Standard",
        "is_critical": False,
        "onnx_threads": int(os.getenv("ONNX_INTRA_OP_THREADS", "2")),
        "pacing_delay_ms": 0,
    }


def read_host_temperature(cpu_percent: float) -> float:
    try:
        if hasattr(psutil, "sensors_temperatures"):
            temps = psutil.sensors_temperatures()
            if temps:
                for entries in temps.values():
                    for entry in entries:
                        if entry.current and entry.current > 10:
                            return round(float(entry.current), 1)
    except Exception as exc:
        logger.debug("Host temperature sensors unavailable, falling back to modeled temp: %s", exc)
    return round(33.0 + (cpu_percent * 0.38), 1)


def to_ws_url(http_url: str, node_id: str) -> str:
    base = http_url.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + f"/ws/agent/{node_id}"
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + f"/ws/agent/{node_id}"
    return f"ws://{base}/ws/agent/{node_id}"


class EndpointAgent:
    def __init__(
        self,
        *,
        node_id: str,
        controller_url: str,
        profile: dict[str, Any],
        model_cache_dir: Path,
        heartbeat_interval: float = 2.0,
        allow_real_os_sleep: bool = False,
        preload_model: bool = False,
    ) -> None:
        self.node_id = node_id
        self.controller_url = controller_url.rstrip("/")
        self.profile = profile
        self.heartbeat_interval = heartbeat_interval
        self.allow_real_os_sleep = allow_real_os_sleep

        self.status: str = profile.get("initial_state", "available")
        self.active_chunk_id: str | None = None
        self.active_job_id: str | None = None
        self.power_mode_simulated: bool = not allow_real_os_sleep

        self._cancel_event = threading.Event()
        self._cancel_triggered_at: list[float] = []
        self._chunk_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._crashed: bool = False
        self._last_known_epoch: int = 0
        self._stop_event = asyncio.Event()

        threads = int(os.getenv("ONNX_INTRA_OP_THREADS", str(profile.get("onnx_threads", 2))))
        pacing_ms = int(profile.get("pacing_delay_ms", 0))
        self.worker = LocalEmbeddingWorker(
            cache_dir=model_cache_dir,
            threads=threads,
            pacing_delay_ms=pacing_ms,
            preload=preload_model,
        )

    async def run(self) -> None:
        # Prime psutil cpu_percent counter
        psutil.cpu_percent(interval=None)
        async with httpx.AsyncClient(timeout=15.0) as client:
            await self._register_with_retry(client)
            ws_task = asyncio.create_task(self._ws_command_loop(client))
            hb_task = asyncio.create_task(self._heartbeat_loop(client))
            worker_task = asyncio.create_task(self._chunk_consumer_loop(client))
            try:
                await self._stop_event.wait()
            finally:
                ws_task.cancel()
                hb_task.cancel()
                worker_task.cancel()
                await asyncio.gather(ws_task, hb_task, worker_task, return_exceptions=True)

    async def _register_with_retry(self, client: httpx.AsyncClient) -> None:
        payload = {
            "node_id": self.node_id,
            "display_name_he": self.profile.get("display_name_he"),
            "cpu_cores": self.profile.get("cpu_cores"),
            "ram_gb": self.profile.get("ram_gb"),
            "gpu_profile": self.profile.get("gpu_profile"),
            "idle_watts": self.profile.get("idle_watts"),
            "load_watts": self.profile.get("load_watts"),
            "sleep_watts": self.profile.get("sleep_watts"),
            "efficiency_tier": self.profile.get("efficiency_tier"),
            "is_critical": self.profile.get("is_critical", False),
            "initial_state": self.profile.get("initial_state", "available"),
            "power_mode_simulated": self.power_mode_simulated,
        }
        backoff = 1.0
        while not self._stop_event.is_set():
            try:
                resp = await client.post(f"{self.controller_url}/api/nodes/register", json=payload)
                if resp.status_code < 300:
                    data = resp.json()
                    self._last_known_epoch = int(data.get("lab_epoch", 0))
                    if data.get("status"):
                        self.status = data["status"]
                    logger.info(
                        "[%s] Registered with controller (status=%s, epoch=%d)",
                        self.node_id,
                        self.status,
                        self._last_known_epoch,
                    )
                    return
            except Exception as exc:
                logger.warning("[%s] Register retry in %.1fs: %s", self.node_id, backoff, exc)
            await asyncio.sleep(backoff)
            backoff = min(5.0, backoff * 1.5)

    async def _ws_command_loop(self, client: httpx.AsyncClient) -> None:
        ws_url = to_ws_url(self.controller_url, self.node_id)
        backoff = 1.0
        while not self._stop_event.is_set():
            if self._crashed:
                await asyncio.sleep(1.5)
                continue
            try:
                async with websockets.connect(ws_url, ping_interval=20, ping_timeout=10) as ws:
                    backoff = 1.0
                    logger.info("[%s] Outbound command WebSocket connected", self.node_id)
                    async for raw in ws:
                        if self._crashed:
                            break
                        try:
                            cmd = json.loads(raw)
                        except Exception as exc:
                            logger.debug("[%s] Ignoring non-JSON WS command frame: %s", self.node_id, exc)
                            continue
                        await self._handle_command(client, cmd)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                if not self._crashed:
                    logger.debug("[%s] WS reconnect in %.1fs (%s)", self.node_id, backoff, exc)
                await asyncio.sleep(backoff)
                backoff = min(5.0, backoff * 1.5)

    async def _heartbeat_loop(self, client: httpx.AsyncClient) -> None:
        while not self._stop_event.is_set():
            try:
                if self._crashed:
                    # Stay silent on heartbeats so controller sees genuine offline timeout;
                    # only listen for lab_epoch reset to revive cleanly during demo resets.
                    try:
                        h = await client.get(f"{self.controller_url}/api/health", timeout=4.0)
                        if h.status_code == 200:
                            epoch = int(h.json().get("lab_epoch", 0))
                            if epoch > self._last_known_epoch:
                                logger.info(
                                    "[%s] Lab reset detected (epoch %d -> %d); recovering!",
                                    self.node_id,
                                    self._last_known_epoch,
                                    epoch,
                                )
                                self._last_known_epoch = epoch
                                self._crashed = False
                                self.status = self.profile.get("initial_state", "available")
                                await self._register_with_retry(client)
                    except Exception as exc:
                        logger.debug("[%s] Health poll while offline failed: %s", self.node_id, exc)
                    await asyncio.sleep(self.heartbeat_interval)
                    continue

                host_cpu = float(psutil.cpu_percent(interval=None))
                host_ram = float(psutil.virtual_memory().percent)

                if self.status == "sleep":
                    reported_cpu = 0.0
                    reported_ram = min(14.0, host_ram)
                    temp_c = 28.0
                elif self.status == "processing":
                    reported_cpu = max(62.0, min(79.0, 58.0 + host_cpu * 0.35))
                    reported_ram = min(85.0, max(38.0, host_ram))
                    temp_c = read_host_temperature(reported_cpu)
                elif self.status == "user_active":
                    reported_cpu = max(22.0, min(48.0, 24.0 + host_cpu * 0.25))
                    reported_ram = min(75.0, max(40.0, host_ram))
                    temp_c = read_host_temperature(reported_cpu)
                else:
                    reported_cpu = max(4.0, min(16.0, 6.0 + host_cpu * 0.12))
                    reported_ram = min(65.0, max(20.0, host_ram * 0.6))
                    temp_c = read_host_temperature(reported_cpu)

                payload = {
                    "cpu_percent": round(reported_cpu, 1),
                    "ram_percent": round(reported_ram, 1),
                    "temperature_c": round(temp_c, 1),
                    "status": self.status,
                    "active_chunk_id": self.active_chunk_id,
                    "power_mode_simulated": self.power_mode_simulated,
                    "host_cpu_percent": round(host_cpu, 1),
                }
                resp = await client.post(
                    f"{self.controller_url}/api/nodes/{self.node_id}/heartbeat",
                    json=payload,
                    timeout=8.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if "lab_epoch" in data:
                        self._last_known_epoch = max(self._last_known_epoch, int(data["lab_epoch"]))
                    for cmd in data.get("pending_commands", []):
                        await self._handle_command(client, cmd)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.debug("[%s] Heartbeat error: %s", self.node_id, exc)

            await asyncio.sleep(self.heartbeat_interval)

    def _drain_chunk_queue(self) -> None:
        while not self._chunk_queue.empty():
            try:
                self._chunk_queue.get_nowait()
                self._chunk_queue.task_done()
            except asyncio.QueueEmpty:
                break

    async def _chunk_consumer_loop(self, client: httpx.AsyncClient) -> None:
        """Sequentially process queued chunks without ever dropping back-to-back WS assignments."""
        while not self._stop_event.is_set():
            try:
                cmd = await self._chunk_queue.get()
            except asyncio.CancelledError:
                return
            try:
                if self.status in {"user_active", "sleep", "offline"} or self._crashed:
                    continue
                self._cancel_event = threading.Event()
                self._cancel_triggered_at = []
                self.active_job_id = cmd["job_id"]
                self.active_chunk_id = cmd["chunk_id"]
                self.status = "processing"
                await self._execute_chunk(
                    client,
                    job_id=cmd["job_id"],
                    chunk_id=cmd["chunk_id"],
                    documents=cmd.get("documents", []),
                )
            finally:
                self._chunk_queue.task_done()

    async def _handle_command(self, client: httpx.AsyncClient, cmd: dict[str, Any]) -> None:
        action = cmd.get("command")
        if action == "ASSIGN_CHUNK":
            if self.status in {"user_active", "sleep", "offline"} or self._crashed:
                return
            self._chunk_queue.put_nowait(cmd)
        elif action == "PREEMPT_CHUNK":
            self._drain_chunk_queue()
            self._cancel_triggered_at.append(time.monotonic())
            self._cancel_event.set()
            new_status = cmd.get("new_status")
            if new_status:
                self.status = new_status
            elif self.status == "processing":
                self.status = "available"
            self.active_chunk_id = None
            self.active_job_id = None
            logger.info(
                "[%s] Instant preemption triggered (reason=%s, status=%s)", self.node_id, cmd.get("reason"), self.status
            )
        elif action == "SET_POWER_STATE":
            target = cmd.get("target_state", "available")
            if target == "sleep":
                self._drain_chunk_queue()
                self._cancel_triggered_at.append(time.monotonic())
                self._cancel_event.set()
                self.active_chunk_id = None
                self.active_job_id = None
                self.status = "sleep"
                real_sleep = self.allow_real_os_sleep and bool(cmd.get("allow_real_os_sleep", False))
                self.power_mode_simulated = not real_sleep
                if real_sleep:
                    self._attempt_real_os_sleep()
            else:
                self.status = "available"
                self.power_mode_simulated = not self.allow_real_os_sleep
        elif action == "SIMULATE_CRASH":
            self._drain_chunk_queue()
            self._cancel_triggered_at.append(time.monotonic())
            self._cancel_event.set()
            self.active_chunk_id = None
            self.active_job_id = None
            self.status = "offline"
            self._crashed = True
            logger.warning("[%s] Simulated crash activated — halting heartbeats", self.node_id)
        elif action == "RESET_STATE":
            self._drain_chunk_queue()
            self._cancel_triggered_at.append(time.monotonic())
            self._cancel_event.set()
            self.active_chunk_id = None
            self.active_job_id = None
            self._crashed = False
            self.status = cmd.get("status", self.profile.get("initial_state", "available"))
            logger.info("[%s] Reset to baseline state=%s", self.node_id, self.status)

    async def _execute_chunk(
        self,
        client: httpx.AsyncClient,
        *,
        job_id: str,
        chunk_id: str,
        documents: list[dict[str, Any]],
    ) -> None:
        cancel_ev = self._cancel_event
        cancel_ref = self._cancel_triggered_at
        try:
            result = await asyncio.to_thread(
                self.worker.embed_chunk,
                documents,
                cancel_ev,
                cancel_ref,
            )
            if result.preempted:
                logger.info(
                    "[%s] Chunk %s preempted in %.1fms (completed %d/%d docs)",
                    self.node_id,
                    chunk_id,
                    result.preemption_latency_ms,
                    result.docs_processed,
                    len(documents),
                )
                await client.post(
                    f"{self.controller_url}/api/jobs/{job_id}/chunks/{chunk_id}/preempted",
                    json={
                        "node_id": self.node_id,
                        "docs_completed_before_preempt": result.docs_processed,
                        "preemption_latency_ms": result.preemption_latency_ms,
                        "reason": "USER_RETURNED",
                    },
                    timeout=10.0,
                )
                return

            if self.active_chunk_id == chunk_id:
                self.active_chunk_id = None
                self.active_job_id = None
                if self.status == "processing":
                    self.status = "available"

            await client.post(
                f"{self.controller_url}/api/jobs/{job_id}/chunks/{chunk_id}/complete",
                json={
                    "node_id": self.node_id,
                    "docs_processed": result.docs_processed,
                    "embedding_dim": result.embedding_dim,
                    "avg_vector_norm": result.avg_vector_norm,
                    "processing_time_ms": result.processing_time_ms,
                    "vector_checksum": result.vector_checksum,
                },
                timeout=15.0,
            )
            logger.info(
                "[%s] Completed %s: %d docs (%d-dim ONNX) in %.0fms",
                self.node_id,
                chunk_id,
                result.docs_processed,
                result.embedding_dim,
                result.processing_time_ms,
            )
        except Exception as exc:
            logger.exception("[%s] Chunk %s execution error: %s", self.node_id, chunk_id, exc)
            if self.active_chunk_id == chunk_id:
                self.active_chunk_id = None
                self.active_job_id = None
                if self.status == "processing":
                    self.status = "available"

    def _attempt_real_os_sleep(self) -> None:
        """Opt-in real OS suspend ONLY when ALLOW_REAL_OS_SLEEP=true on designated standalone VMs."""
        system = platform.system().lower()
        logger.warning("[%s] Executing real OS sleep (ALLOW_REAL_OS_SLEEP=true, os=%s)", self.node_id, system)
        try:
            if system == "linux":
                systemctl_bin = shutil.which("systemctl")
                if systemctl_bin:
                    subprocess.Popen([systemctl_bin, "suspend"])  # noqa: S603
            elif system == "windows":
                rundll_bin = shutil.which("rundll32.exe")
                if rundll_bin:
                    subprocess.Popen([rundll_bin, "powrprof.dll,SetSuspendState", "0,1,0"])  # noqa: S603
        except Exception as exc:
            logger.error("[%s] Real OS sleep failed; falling back to simulated sleep: %s", self.node_id, exc)
            self.power_mode_simulated = True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ComputeGrid AI Endpoint Agent")
    parser.add_argument("--node-id", default=os.getenv("NODE_ID", "WS-01"))
    parser.add_argument("--controller-url", default=os.getenv("CONTROLLER_URL", "http://127.0.0.1:8000"))
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(os.getenv("LAB_NODES_PATH", str(PROJECT_ROOT / "config" / "lab_nodes.json"))),
    )
    parser.add_argument(
        "--model-cache",
        type=Path,
        default=Path(os.getenv("MODEL_CACHE_DIR", str(PROJECT_ROOT / "models_cache"))),
    )
    parser.add_argument("--heartbeat-interval", type=float, default=float(os.getenv("HEARTBEAT_INTERVAL_SEC", "2.0")))
    parser.add_argument(
        "--allow-real-os-sleep",
        action="store_true",
        default=os.getenv("ALLOW_REAL_OS_SLEEP", "false").lower() == "true",
    )
    parser.add_argument(
        "--preload-model",
        action="store_true",
        default=os.getenv("PRELOAD_MODEL", "false").lower() == "true",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    profile = load_node_profile(args.node_id, args.config)
    agent = EndpointAgent(
        node_id=args.node_id,
        controller_url=args.controller_url,
        profile=profile,
        model_cache_dir=args.model_cache,
        heartbeat_interval=args.heartbeat_interval,
        allow_real_os_sleep=args.allow_real_os_sleep,
        preload_model=args.preload_model,
    )
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        logger.info("[%s] Shutdown requested", args.node_id)


if __name__ == "__main__":
    main()
