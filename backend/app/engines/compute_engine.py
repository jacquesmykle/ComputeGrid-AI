"""Deterministic Compute Engine — chunk splitter, dispatcher, <1s preemption, heartbeat monitor."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.config import settings
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.models import Chunk, Job, Node, SystemPolicyState, utcnow
from backend.app.ws_hub import ws_hub

logger = logging.getLogger("computegrid.compute")

OrchestratorEventCallback = Callable[[str, dict[str, Any]], Awaitable[None]]

PRIORITY_RANK = {"critical": 0, "high": 1, "normal": 2, "low": 3}


def serialize_node(node: Node) -> dict[str, Any]:
    return {
        "node_id": node.node_id,
        "display_name_he": node.display_name_he,
        "status": node.status,
        "initial_state": node.initial_state,
        "cpu_cores": node.cpu_cores,
        "ram_gb": node.ram_gb,
        "gpu_profile": node.gpu_profile,
        "idle_watts": node.idle_watts,
        "load_watts": node.load_watts,
        "sleep_watts": node.sleep_watts,
        "efficiency_tier": node.efficiency_tier,
        "estimated_docs_per_sec": node.estimated_docs_per_sec,
        "efficiency_docs_per_wh": node.efficiency_docs_per_wh,
        "is_critical": node.is_critical,
        "power_mode_simulated": node.power_mode_simulated,
        "cpu_percent": round(node.cpu_percent, 1),
        "ram_percent": round(node.ram_percent, 1),
        "estimated_watts": round(node.estimated_watts, 1),
        "temperature_c": round(node.temperature_c, 1),
        "active_chunk_id": node.active_chunk_id,
        "active_job_id": node.active_job_id,
        "total_docs_processed": node.total_docs_processed,
        "total_energy_wh": round(node.total_energy_wh, 4),
        "measured_docs_per_sec": round(node.measured_docs_per_sec, 2) if node.measured_docs_per_sec else None,
        "connected": node.connected,
        "last_heartbeat_at": node.last_heartbeat_at.isoformat() if node.last_heartbeat_at else None,
        "updated_at": node.updated_at.isoformat() if node.updated_at else utcnow().isoformat(),
    }


def serialize_job(job: Job) -> dict[str, Any]:
    try:
        assigned_ids = json.loads(job.assigned_node_ids_json or "[]")
    except Exception:
        assigned_ids = []
    progress = round((job.completed_docs / job.total_docs) * 100.0, 1) if job.total_docs > 0 else 0.0
    remaining_docs = max(0, job.total_docs - job.completed_docs)
    eta_sec: Optional[float] = None
    if job.status == "running":
        if job.throughput_docs_per_sec > 0.1:
            eta_sec = round(remaining_docs / job.throughput_docs_per_sec, 1)
        else:
            eta_sec = float(job.deadline_sec)
    elif job.status == "completed":
        eta_sec = 0.0

    return {
        "id": job.id,
        "title": job.title,
        "goal_text_he": job.goal_text_he,
        "task_type": job.task_type,
        "status": job.status,
        "priority": job.priority,
        "total_docs": job.total_docs,
        "completed_docs": job.completed_docs,
        "total_chunks": job.total_chunks,
        "completed_chunks": job.completed_chunks,
        "deadline_sec": job.deadline_sec,
        "power_cap_watts": job.power_cap_watts,
        "assigned_node_ids": assigned_ids,
        "progress_percent": progress,
        "eta_sec": eta_sec,
        "disruptions_handled": job.disruptions_handled,
        "preemptions_count": job.preemptions_count,
        "last_preemption_ms": round(job.last_preemption_ms, 1) if job.last_preemption_ms is not None else None,
        "human_interventions": job.human_interventions,
        "energy_consumed_wh": round(job.energy_consumed_wh, 4),
        "baseline_energy_wh": round(job.baseline_energy_wh, 4),
        "energy_saved_wh": round(job.energy_saved_wh, 4),
        "cost_ils": round(job.cost_ils, 5),
        "savings_ils": round(job.savings_ils, 5),
        "throughput_docs_per_sec": round(job.throughput_docs_per_sec, 2),
        "planner_mode": job.planner_mode,
        "created_at": job.created_at.isoformat() if job.created_at else utcnow().isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


class ComputeEngine:
    def __init__(self) -> None:
        self._event_callback: Optional[OrchestratorEventCallback] = None
        self._preempt_started_mono: dict[str, float] = {}
        self._dispatch_lock = asyncio.Lock()
        self._dataset_cache: list[dict[str, Any]] | None = None
        self.lab_epoch: int = 1

    def set_orchestrator_callback(self, callback: Optional[OrchestratorEventCallback]) -> None:
        self._event_callback = callback

    def load_dataset(self) -> list[dict[str, Any]]:
        if self._dataset_cache is not None:
            return self._dataset_cache
        path = settings.resolve_path(settings.dataset_path)
        if not path.exists():
            from data.generate_dataset import generate_documents

            docs = generate_documents(count=500, seed=42)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8")
            self._dataset_cache = docs
            return docs
        self._dataset_cache = json.loads(path.read_text(encoding="utf-8"))
        return self._dataset_cache

    def get_chunk_documents(self, doc_start_idx: int, doc_end_idx: int) -> list[dict[str, Any]]:
        docs = self.load_dataset()
        if not docs:
            return []
        selected: list[dict[str, Any]] = []
        n = len(docs)
        for idx in range(doc_start_idx, doc_end_idx):
            src = docs[idx % n]
            selected.append(
                {
                    "doc_id": f"DOC-{idx + 1:04d}",
                    "title": src["title"],
                    "content": src["content"],
                }
            )
        return selected

    async def seed_lab_nodes(self, session: AsyncSession, force_reset: bool = False) -> list[Node]:
        """Load 10 heterogeneous lab node definitions from config/lab_nodes.json."""
        cfg_path = settings.resolve_path(settings.lab_nodes_path)
        profiles: list[dict[str, Any]] = json.loads(cfg_path.read_text(encoding="utf-8"))

        nodes: list[Node] = []
        for prof in profiles:
            nid = prof["node_id"]
            existing = await session.get(Node, nid)
            init_state = prof["initial_state"]
            eff_score = energy_engine.calculate_efficiency_docs_per_wh(
                prof["estimated_docs_per_sec"], prof["load_watts"]
            )
            init_cpu = 28.0 if init_state == "user_active" else (0.0 if init_state == "sleep" else 7.0)
            init_ram = 46.0 if init_state == "user_active" else (12.0 if init_state == "sleep" else 22.0)
            init_watts = energy_engine.calculate_node_watts(
                init_state, prof["idle_watts"], prof["load_watts"], prof["sleep_watts"], init_cpu
            )
            init_temp = 44.0 if init_state == "user_active" else (28.0 if init_state == "sleep" else 36.0)

            if existing is None:
                node = Node(
                    node_id=nid,
                    display_name_he=prof["display_name_he"],
                    status=init_state,
                    initial_state=init_state,
                    cpu_cores=prof["cpu_cores"],
                    ram_gb=prof["ram_gb"],
                    gpu_profile=prof.get("gpu_profile"),
                    idle_watts=prof["idle_watts"],
                    load_watts=prof["load_watts"],
                    sleep_watts=prof["sleep_watts"],
                    efficiency_tier=prof["efficiency_tier"],
                    estimated_docs_per_sec=prof["estimated_docs_per_sec"],
                    efficiency_docs_per_wh=eff_score,
                    is_critical=bool(prof.get("is_critical", False)),
                    power_mode_simulated=True,
                    cpu_percent=init_cpu,
                    ram_percent=init_ram,
                    estimated_watts=init_watts,
                    temperature_c=init_temp,
                    connected=False,
                )
                session.add(node)
                nodes.append(node)
            else:
                if force_reset:
                    existing.status = init_state
                    existing.initial_state = init_state
                    existing.cpu_percent = init_cpu
                    existing.ram_percent = init_ram
                    existing.estimated_watts = init_watts
                    existing.temperature_c = init_temp
                    existing.active_chunk_id = None
                    existing.active_job_id = None
                    existing.total_docs_processed = 0
                    existing.total_energy_wh = 0.0
                    existing.measured_docs_per_sec = None
                    existing.efficiency_docs_per_wh = eff_score
                    existing.updated_at = utcnow()
                nodes.append(existing)

        await session.commit()
        return nodes

    async def create_job(
        self,
        session: AsyncSession,
        *,
        title: str,
        goal_text_he: str,
        task_type: str = "rag_embeddings",
        doc_count: int = 500,
        node_ids: Optional[list[str]] = None,
        deadline_sec: int = 90,
        priority: str = "normal",
        power_cap_watts: Optional[float] = None,
        planner_mode: str = "deterministic_fallback",
        actor: str = "ai_orchestrator",
        chunk_size: Optional[int] = None,
    ) -> tuple[Optional[Job], dict[str, Any]]:
        """Validate via PolicyEngine, split into chunks, persist Job, and dispatch immediately."""
        all_nodes_res = await session.execute(select(Node))
        all_nodes = list(all_nodes_res.scalars().all())
        nodes_by_id = {n.node_id: n for n in all_nodes}

        if not node_ids:
            eligible = [
                n
                for n in all_nodes
                if n.status == "available" and not n.is_critical
            ]
            eligible.sort(key=lambda n: n.efficiency_docs_per_wh, reverse=True)
            node_ids = [n.node_id for n in eligible]

        verdict = await policy_engine.evaluate(
            session,
            action="start_job",
            target_node_id=None,
            context={
                "task_type": task_type,
                "node_ids": node_ids,
                "doc_count": doc_count,
                "deadline_sec": deadline_sec,
                "power_cap_watts": power_cap_watts,
            },
            actor=actor,
        )
        if not verdict.approved:
            return None, verdict.to_dict()

        if not node_ids:
            return None, {
                "approved": False,
                "verdict": "blocked",
                "rule_name": "NO_ELIGIBLE_NODES",
                "reason_he": "אין עמדות זמינות לביצוע המשימה בהתאם למדיניות הארגון.",
            }

        job_id = f"JOB-{uuid.uuid4().hex[:8].upper()}"
        effective_chunk_size = chunk_size or settings.chunk_size_docs
        total_chunks = max(1, math.ceil(doc_count / effective_chunk_size))

        job = Job(
            id=job_id,
            title=title,
            goal_text_he=goal_text_he,
            task_type=task_type,
            status="running",
            priority=priority,
            total_docs=doc_count,
            completed_docs=0,
            total_chunks=total_chunks,
            completed_chunks=0,
            deadline_sec=deadline_sec,
            power_cap_watts=power_cap_watts,
            assigned_node_ids_json=json.dumps(node_ids),
            planner_mode=planner_mode,
            started_at=utcnow(),
        )
        session.add(job)
        await session.flush()

        for idx in range(total_chunks):
            start_i = idx * effective_chunk_size
            end_i = min(doc_count, start_i + effective_chunk_size)
            chunk = Chunk(
                id=f"{job_id}-C{idx + 1:03d}",
                job_id=job_id,
                chunk_index=idx,
                doc_start_idx=start_i,
                doc_end_idx=end_i,
                doc_count=end_i - start_i,
                status="pending",
            )
            session.add(chunk)

        await session.commit()
        await session.refresh(job)
        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        # Immediately dispatch pending chunks to assigned eligible nodes
        await self.dispatch_pending_chunks(session)
        await session.refresh(job)
        return job, verdict.to_dict()

    async def dispatch_pending_chunks(self, session: AsyncSession) -> int:
        """Assign pending chunks to eligible available nodes respecting policy & efficiency ranking."""
        async with self._dispatch_lock:
            policy = await policy_engine.get_state(session)
            if policy.kill_switch_active:
                return 0

            jobs_res = await session.execute(select(Job).where(Job.status == "running"))
            running_jobs = list(jobs_res.scalars().all())
            if not running_jobs:
                return 0
            running_jobs.sort(key=lambda j: (PRIORITY_RANK.get(j.priority, 2), j.created_at))

            nodes_res = await session.execute(select(Node))
            nodes_by_id = {n.node_id: n for n in nodes_res.scalars().all()}

            dispatched = 0
            for job in running_jobs:
                try:
                    assigned_ids = json.loads(job.assigned_node_ids_json or "[]")
                except Exception:
                    assigned_ids = []

                candidates = [
                    nodes_by_id[nid]
                    for nid in assigned_ids
                    if nid in nodes_by_id
                    and nodes_by_id[nid].status == "available"
                    and nodes_by_id[nid].active_chunk_id is None
                    and not nodes_by_id[nid].is_critical
                ]
                candidates.sort(key=lambda n: n.efficiency_docs_per_wh, reverse=True)
                if not candidates:
                    continue

                chunks_res = await session.execute(
                    select(Chunk)
                    .where(Chunk.job_id == job.id, Chunk.status == "pending")
                    .order_by(Chunk.chunk_index.asc())
                )
                pending_chunks = list(chunks_res.scalars().all())
                if not pending_chunks:
                    continue

                for node, chunk in zip(candidates, pending_chunks):
                    verdict = await policy_engine.evaluate(
                        session,
                        action="dispatch_chunk",
                        target_node_id=node.node_id,
                        context={
                            "job_id": job.id,
                            "chunk_id": chunk.id,
                            "task_type": job.task_type,
                            "power_cap_watts": job.power_cap_watts,
                        },
                        actor="system",
                    )
                    if not verdict.approved:
                        continue

                    now = utcnow()
                    chunk.status = "assigned"
                    chunk.assigned_node_id = node.node_id
                    chunk.assigned_at = now
                    chunk.attempts += 1

                    node.status = "processing"
                    node.active_chunk_id = chunk.id
                    node.active_job_id = job.id
                    node.cpu_percent = min(policy.max_cpu_percent, 74.0)
                    node.estimated_watts = energy_engine.calculate_node_watts(
                        "processing",
                        node.idle_watts,
                        node.load_watts,
                        node.sleep_watts,
                        node.cpu_percent,
                    )
                    node.temperature_c = round(42.0 + node.cpu_percent * 0.32, 1)
                    node.updated_at = now
                    dispatched += 1

                    await session.commit()
                    await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

                    docs = self.get_chunk_documents(chunk.doc_start_idx, chunk.doc_end_idx)
                    await ws_hub.send_agent_command(
                        node.node_id,
                        {
                            "command": "ASSIGN_CHUNK",
                            "job_id": job.id,
                            "chunk_id": chunk.id,
                            "task_type": job.task_type,
                            "doc_start_idx": chunk.doc_start_idx,
                            "doc_end_idx": chunk.doc_end_idx,
                            "documents": docs,
                        },
                    )
            return dispatched

    async def complete_chunk(
        self,
        session: AsyncSession,
        job_id: str,
        chunk_id: str,
        *,
        node_id: str,
        docs_processed: int,
        embedding_dim: int,
        avg_vector_norm: float,
        processing_time_ms: float,
    ) -> dict[str, Any]:
        """Mark an assigned chunk completed, update job/node metrics, dispatch next chunk, or complete job."""
        chunk = await session.get(Chunk, chunk_id)
        job = await session.get(Job, job_id)
        node = await session.get(Node, node_id)
        if chunk is None or job is None or node is None:
            return {"accepted": False, "reason": "not_found"}

        # Guard against stale completions from a previously preempted worker
        if chunk.status != "assigned" or chunk.assigned_node_id != node_id or job.status != "running":
            if node.active_chunk_id == chunk_id:
                node.active_chunk_id = None
                node.active_job_id = None
                if node.status == "processing":
                    node.status = "available"
                await session.commit()
            return {"accepted": False, "reason": "stale_or_preempted"}

        now = utcnow()
        elapsed_hours = max(processing_time_ms, 50.0) / 3_600_000.0
        chunk_watts = energy_engine.calculate_node_watts(
            "processing", node.idle_watts, node.load_watts, node.sleep_watts, max(node.cpu_percent, 70.0)
        )
        chunk_wh = round(chunk_watts * elapsed_hours, 6)

        chunk.status = "completed"
        chunk.completed_docs_in_chunk = chunk.doc_count
        chunk.embedding_dim = embedding_dim
        chunk.avg_vector_norm = round(avg_vector_norm, 4)
        chunk.processing_time_ms = round(processing_time_ms, 2)
        chunk.energy_wh = chunk_wh
        chunk.completed_at = now

        # Update node stats & measured docs/Wh
        node.active_chunk_id = None
        node.active_job_id = None
        node.total_docs_processed += chunk.doc_count
        node.total_energy_wh = round(node.total_energy_wh + chunk_wh, 6)
        chunk_dps = chunk.doc_count / max(processing_time_ms / 1000.0, 0.05)
        node.measured_docs_per_sec = (
            round(chunk_dps, 2)
            if node.measured_docs_per_sec is None
            else round(node.measured_docs_per_sec * 0.6 + chunk_dps * 0.4, 2)
        )
        node.efficiency_docs_per_wh = energy_engine.calculate_efficiency_docs_per_wh(
            node.measured_docs_per_sec, node.load_watts
        )
        if node.status == "processing":
            node.status = "available"
            node.cpu_percent = 8.0
            node.estimated_watts = energy_engine.calculate_node_watts(
                "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
            )
            node.temperature_c = 37.0
        node.updated_at = now

        # Recompute job aggregate progress from chunks (authoritative, zero double-count)
        chunks_res = await session.execute(select(Chunk).where(Chunk.job_id == job_id))
        all_chunks = list(chunks_res.scalars().all())
        completed_chunks = [c for c in all_chunks if c.status == "completed"]
        job.completed_chunks = len(completed_chunks)
        job.completed_docs = sum(c.doc_count for c in completed_chunks)
        job.energy_consumed_wh = round(sum(c.energy_wh for c in completed_chunks), 5)

        elapsed_sec = max(
            0.5,
            (now - (job.started_at.replace(tzinfo=timezone.utc) if job.started_at and job.started_at.tzinfo is None else (job.started_at or now))).total_seconds(),
        )
        job.throughput_docs_per_sec = round(job.completed_docs / elapsed_sec, 2)

        # Compare against unmanaged single-node baseline + idle fleet waste for same job duration
        policy = await policy_engine.get_state(session)
        nodes_res = await session.execute(select(Node))
        all_nodes = list(nodes_res.scalars().all())
        total_idle_fleet_watts = sum(n.idle_watts for n in all_nodes if n.status != "offline")
        # Unmanaged single workstation speed ~9 docs/s, while other 9 sit idle wasting idle watts
        unmanaged_duration_sec = max(elapsed_sec * 2.6, job.completed_docs / 9.0)
        unmanaged_wh = ((total_idle_fleet_watts + 65.0) * (unmanaged_duration_sec / 3600.0))
        # Managed total cluster compute + active delta over same elapsed time
        managed_total_wh = max(
            job.energy_consumed_wh,
            sum(n.estimated_watts for n in all_nodes if n.status != "offline") * (elapsed_sec / 3600.0),
        )
        job.energy_consumed_wh = round(managed_total_wh, 5)
        job.baseline_energy_wh = round(max(unmanaged_wh, managed_total_wh * 1.15), 5)
        job.energy_saved_wh = round(max(0.0, job.baseline_energy_wh - job.energy_consumed_wh), 5)
        job.cost_ils = round((job.energy_consumed_wh / 1000.0) * policy.tariff_ils_per_kwh, 5)
        job.savings_ils = round((job.energy_saved_wh / 1000.0) * policy.tariff_ils_per_kwh, 5)

        job_finished = job.completed_chunks >= job.total_chunks and job.total_chunks > 0
        if job_finished:
            job.status = "completed"
            job.completed_docs = job.total_docs
            job.completed_at = now

        await session.commit()
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))
        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        if job_finished:
            await self._emit_orchestrator_event("JOB_COMPLETED", {"job_id": job.id})
        else:
            await self.dispatch_pending_chunks(session)

        return {"accepted": True, "job_completed": job_finished}

    async def handle_user_return(self, session: AsyncSession, node_id: str) -> dict[str, Any]:
        """Sub-second preemption when a user returns to a workstation."""
        t0 = time.monotonic()
        node = await session.get(Node, node_id)
        if node is None:
            return {"ok": False, "error": "node_not_found"}

        preempted_chunk_id = node.active_chunk_id
        preempted_job_id = node.active_job_id

        node.status = "user_active"
        node.active_chunk_id = None
        node.active_job_id = None
        node.cpu_percent = 28.0
        node.ram_percent = max(node.ram_percent, 42.0)
        node.estimated_watts = energy_engine.calculate_node_watts(
            "user_active", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
        )
        node.temperature_c = 44.0
        node.updated_at = utcnow()

        requeued = False
        if preempted_chunk_id:
            self._preempt_started_mono[preempted_chunk_id] = t0
            chunk = await session.get(Chunk, preempted_chunk_id)
            if chunk and chunk.status == "assigned":
                chunk.status = "pending"
                chunk.assigned_node_id = None
                chunk.assigned_at = None
                chunk.preemption_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
                requeued = True

            if preempted_job_id:
                job = await session.get(Job, preempted_job_id)
                if job:
                    job.preemptions_count += 1
                    job.disruptions_handled += 1
                    job.last_preemption_ms = round((time.monotonic() - t0) * 1000.0, 2)
                    # Remove preempted node from job's assigned list
                    try:
                        nids = json.loads(job.assigned_node_ids_json or "[]")
                    except Exception:
                        nids = []
                    if node_id in nids:
                        nids = [x for x in nids if x != node_id]
                        job.assigned_node_ids_json = json.dumps(nids)

        await session.commit()

        # Instant WebSocket preemption push (<50ms)
        await ws_hub.send_agent_command(
            node_id,
            {
                "command": "PREEMPT_CHUNK",
                "chunk_id": preempted_chunk_id,
                "reason": "USER_RETURNED",
                "new_status": "user_active",
            },
        )
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        controller_latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if requeued:
            await self.dispatch_pending_chunks(session)

        if preempted_job_id:
            job = await session.get(Job, preempted_job_id)
            if job:
                await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        await self._emit_orchestrator_event(
            "USER_RETURNED",
            {
                "node_id": node_id,
                "job_id": preempted_job_id,
                "chunk_id": preempted_chunk_id,
                "requeued": requeued,
                "controller_latency_ms": controller_latency_ms,
            },
        )
        return {
            "ok": True,
            "node_id": node_id,
            "status": "user_active",
            "preempted_chunk_id": preempted_chunk_id,
            "requeued": requeued,
            "preemption_latency_ms": controller_latency_ms,
        }

    async def acknowledge_chunk_preemption(
        self,
        session: AsyncSession,
        job_id: str,
        chunk_id: str,
        *,
        node_id: str,
        preemption_latency_ms: float,
    ) -> dict[str, Any]:
        """Record real end-to-end preemption latency reported back by the halted ONNX worker."""
        t0 = self._preempt_started_mono.pop(chunk_id, None)
        measured_ms = round((time.monotonic() - t0) * 1000.0, 2) if t0 is not None else round(preemption_latency_ms, 2)
        measured_ms = max(measured_ms, round(preemption_latency_ms, 2))

        chunk = await session.get(Chunk, chunk_id)
        if chunk:
            chunk.preemption_latency_ms = measured_ms
        job = await session.get(Job, job_id)
        if job:
            job.last_preemption_ms = measured_ms
            await session.commit()
            await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))
        else:
            await session.commit()
        return {"ok": True, "measured_preemption_ms": measured_ms}

    async def handle_node_offline(
        self,
        session: AsyncSession,
        node_id: str,
        *,
        notify_agent_crash: bool = False,
        reason: str = "איבוד פעימת לב / נפילת עמדה",
    ) -> dict[str, Any]:
        """Transition node to offline (red), requeue any assigned chunk, and trigger AI replanning."""
        node = await session.get(Node, node_id)
        if node is None:
            return {"ok": False, "error": "node_not_found"}

        lost_chunk_id = node.active_chunk_id
        lost_job_id = node.active_job_id

        node.status = "offline"
        node.connected = False
        node.active_chunk_id = None
        node.active_job_id = None
        node.cpu_percent = 0.0
        node.estimated_watts = 0.0
        node.temperature_c = 25.0
        node.updated_at = utcnow()

        requeued = False
        if lost_chunk_id:
            chunk = await session.get(Chunk, lost_chunk_id)
            if chunk and chunk.status == "assigned":
                chunk.status = "pending"
                chunk.assigned_node_id = None
                chunk.assigned_at = None
                requeued = True

        # Also clean up any other chunks still assigned to this offline node
        stale_res = await session.execute(
            select(Chunk).where(Chunk.assigned_node_id == node_id, Chunk.status == "assigned")
        )
        for c in stale_res.scalars().all():
            c.status = "pending"
            c.assigned_node_id = None
            c.assigned_at = None
            requeued = True
            lost_job_id = lost_job_id or c.job_id

        if lost_job_id:
            job = await session.get(Job, lost_job_id)
            if job:
                job.disruptions_handled += 1
                try:
                    nids = json.loads(job.assigned_node_ids_json or "[]")
                except Exception:
                    nids = []
                if node_id in nids:
                    nids = [x for x in nids if x != node_id]
                    job.assigned_node_ids_json = json.dumps(nids)

        await session.commit()

        if notify_agent_crash:
            await ws_hub.send_agent_command(node_id, {"command": "SIMULATE_CRASH", "reason": reason})

        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        if requeued:
            await self.dispatch_pending_chunks(session)

        if lost_job_id:
            job = await session.get(Job, lost_job_id)
            if job:
                await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        await self._emit_orchestrator_event(
            "NODE_OFFLINE",
            {
                "node_id": node_id,
                "job_id": lost_job_id,
                "chunk_id": lost_chunk_id,
                "requeued": requeued,
                "reason": reason,
            },
        )
        return {
            "ok": True,
            "node_id": node_id,
            "status": "offline",
            "requeued": requeued,
        }

    async def check_heartbeats(self, session: AsyncSession) -> list[str]:
        """Detect connected nodes that missed heartbeats beyond HEARTBEAT_TIMEOUT_SEC."""
        cutoff = utcnow() - timedelta(seconds=settings.heartbeat_timeout_sec)
        res = await session.execute(
            select(Node).where(Node.connected == True, Node.status != "offline")  # noqa: E712
        )
        timed_out: list[str] = []
        for node in res.scalars().all():
            if node.last_heartbeat_at is None:
                continue
            hb = node.last_heartbeat_at
            if hb.tzinfo is None:
                hb = hb.replace(tzinfo=timezone.utc)
            if hb < cutoff:
                timed_out.append(node.node_id)

        for nid in timed_out:
            await self.handle_node_offline(
                session,
                nid,
                notify_agent_crash=False,
                reason=f"לא התקבלה פעימת לב מעל {settings.heartbeat_timeout_sec:.0f} שניות",
            )
        return timed_out

    async def set_node_power_state(
        self,
        session: AsyncSession,
        node_id: str,
        target_state: str,
        reason: str = "",
        actor: str = "ai_orchestrator",
    ) -> dict[str, Any]:
        """Transition node to sleep [סימולציה] or wake/available under PolicyEngine."""
        action = "sleep_node" if target_state == "sleep" else "wake_node"
        verdict = await policy_engine.evaluate(
            session,
            action=action,
            target_node_id=node_id,
            context={"target_state": target_state, "reason": reason},
            actor=actor,
        )
        if not verdict.approved:
            return {"ok": False, **verdict.to_dict()}

        node = await session.get(Node, node_id)
        if node is None:
            return {"ok": False, "reason_he": f"העמדה {node_id} לא נמצאה."}

        # If sleeping a node that currently holds an active chunk, cleanly requeue its chunk first
        requeued_chunk_id = None
        if target_state == "sleep" and node.active_chunk_id:
            requeued_chunk_id = node.active_chunk_id
            chunk = await session.get(Chunk, requeued_chunk_id)
            if chunk and chunk.status == "assigned":
                chunk.status = "pending"
                chunk.assigned_node_id = None
                chunk.assigned_at = None
            node.active_chunk_id = None
            node.active_job_id = None
            await ws_hub.send_agent_command(
                node_id,
                {"command": "PREEMPT_CHUNK", "chunk_id": requeued_chunk_id, "reason": "POWER_SAVE"},
            )

        policy = await policy_engine.get_state(session)
        new_status = "sleep" if target_state == "sleep" else "available"
        node.status = new_status
        node.power_mode_simulated = not policy.allow_real_os_sleep
        node.cpu_percent = 0.0 if new_status == "sleep" else 7.0
        node.estimated_watts = energy_engine.calculate_node_watts(
            new_status, node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
        )
        node.temperature_c = 28.0 if new_status == "sleep" else 36.0
        node.updated_at = utcnow()
        await session.commit()

        await ws_hub.send_agent_command(
            node_id,
            {
                "command": "SET_POWER_STATE",
                "target_state": new_status,
                "allow_real_os_sleep": policy.allow_real_os_sleep,
                "reason": reason,
            },
        )
        await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        if requeued_chunk_id or new_status == "available":
            await self.dispatch_pending_chunks(session)

        return {
            "ok": True,
            "node_id": node_id,
            "status": new_status,
            "power_mode_simulated": node.power_mode_simulated,
            **verdict.to_dict(),
        }

    async def reallocate_job(
        self,
        session: AsyncSession,
        job_id: str,
        node_ids: list[str],
        reason: str = "",
        actor: str = "ai_orchestrator",
    ) -> dict[str, Any]:
        """Update target worker set for a running job, shedding removed nodes & dispatching to added ones."""
        job = await session.get(Job, job_id)
        if job is None or job.status != "running":
            return {"ok": False, "verdict": "blocked", "reason_he": "המשימה אינה פעילה."}

        verdict = await policy_engine.evaluate(
            session,
            action="reallocate_job",
            target_node_id=None,
            context={"job_id": job_id, "node_ids": node_ids, "reason": reason},
            actor=actor,
        )
        if not verdict.approved:
            return {"ok": False, **verdict.to_dict()}

        try:
            old_ids = set(json.loads(job.assigned_node_ids_json or "[]"))
        except Exception:
            old_ids = set()
        new_ids = set(node_ids)
        removed = old_ids - new_ids

        # Preempt chunks currently running on removed nodes so wattage/load drops immediately
        for nid in removed:
            node = await session.get(Node, nid)
            if node and node.active_job_id == job_id and node.active_chunk_id:
                chunk_id = node.active_chunk_id
                chunk = await session.get(Chunk, chunk_id)
                if chunk and chunk.status == "assigned":
                    chunk.status = "pending"
                    chunk.assigned_node_id = None
                    chunk.assigned_at = None
                node.active_chunk_id = None
                node.active_job_id = None
                if node.status == "processing":
                    node.status = "available"
                    node.cpu_percent = 7.0
                    node.estimated_watts = energy_engine.calculate_node_watts(
                        "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
                    )
                await ws_hub.send_agent_command(
                    nid,
                    {"command": "PREEMPT_CHUNK", "chunk_id": chunk_id, "reason": "REALLOCATED"},
                )
                await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        job.assigned_node_ids_json = json.dumps(node_ids)
        await session.commit()
        await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))

        await self.dispatch_pending_chunks(session)
        return {"ok": True, "job_id": job_id, "assigned_node_ids": node_ids, **verdict.to_dict()}

    async def cancel_all_active_jobs(self, session: AsyncSession, reason: str = "Kill Switch") -> int:
        """Immediately abort all running/queued jobs and release all processing nodes."""
        jobs_res = await session.execute(select(Job).where(Job.status.in_(["running", "queued"])))
        jobs = list(jobs_res.scalars().all())
        now = utcnow()
        for job in jobs:
            job.status = "cancelled"
            job.completed_at = now

        chunks_res = await session.execute(select(Chunk).where(Chunk.status.in_(["pending", "assigned"])))
        for chunk in chunks_res.scalars().all():
            chunk.status = "preempted"
            chunk.error_message = reason

        nodes_res = await session.execute(select(Node).where(Node.status == "processing"))
        for node in nodes_res.scalars().all():
            chunk_id = node.active_chunk_id
            node.status = "available"
            node.active_chunk_id = None
            node.active_job_id = None
            node.cpu_percent = 7.0
            node.estimated_watts = energy_engine.calculate_node_watts(
                "available", node.idle_watts, node.load_watts, node.sleep_watts, node.cpu_percent
            )
            node.temperature_c = 36.0
            node.updated_at = now
            await ws_hub.send_agent_command(
                node.node_id,
                {"command": "PREEMPT_CHUNK", "chunk_id": chunk_id, "reason": "KILL_SWITCH"},
            )
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        await session.commit()
        for job in jobs:
            await ws_hub.broadcast_dashboard("job_updated", serialize_job(job))
        return len(jobs)

    async def reset_lab_to_baseline(self, session: AsyncSession) -> list[Node]:
        """Restore exact 6/3/1 baseline state across DB, policy settings, and live endpoint agents."""
        await self.cancel_all_active_jobs(session, reason="איפוס מעבדה לבסיס")
        await ws_hub.clear_pending_commands()

        # Reset policy kill switch & power cap to clean defaults
        policy = await policy_engine.get_state(session)
        policy.kill_switch_active = False
        policy.max_cluster_power_watts = None
        policy.updated_at = utcnow()
        await session.commit()

        nodes = await self.seed_lab_nodes(session, force_reset=True)
        energy_engine.reset_counters()
        self.lab_epoch += 1

        for node in nodes:
            await ws_hub.send_agent_command(
                node.node_id,
                {"command": "RESET_STATE", "status": node.initial_state},
            )
            await ws_hub.broadcast_dashboard("node_updated", serialize_node(node))

        await ws_hub.broadcast_dashboard(
            "policy_updated",
            {
                "kill_switch_active": policy.kill_switch_active,
                "max_cpu_percent": policy.max_cpu_percent,
                "max_cluster_power_watts": policy.max_cluster_power_watts,
                "max_concurrent_chunks_per_node": policy.max_concurrent_chunks_per_node,
                "tariff_ils_per_kwh": policy.tariff_ils_per_kwh,
                "allow_real_os_sleep": policy.allow_real_os_sleep,
                "updated_at": policy.updated_at.isoformat(),
            },
        )
        return nodes

    async def _emit_orchestrator_event(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._event_callback is not None:
            asyncio.create_task(self._safe_callback(event_type, payload))

    async def _safe_callback(self, event_type: str, payload: dict[str, Any]) -> None:
        try:
            assert self._event_callback is not None
            await self._event_callback(event_type, payload)
        except Exception as exc:
            logger.exception("Orchestrator event callback failed (%s): %s", event_type, exc)


compute_engine = ComputeEngine()
