"""SQLAlchemy 2.0 ORM models for ComputeGrid AI."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Node(Base):
    __tablename__ = "nodes"

    node_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    display_name_he: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="available")
    initial_state: Mapped[str] = mapped_column(String(32), nullable=False, default="available")

    cpu_cores: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    ram_gb: Mapped[int] = mapped_column(Integer, nullable=False, default=16)
    gpu_profile: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)

    idle_watts: Mapped[float] = mapped_column(Float, nullable=False, default=35.0)
    load_watts: Mapped[float] = mapped_column(Float, nullable=False, default=95.0)
    sleep_watts: Mapped[float] = mapped_column(Float, nullable=False, default=4.0)

    efficiency_tier: Mapped[str] = mapped_column(String(64), nullable=False, default="Standard")
    estimated_docs_per_sec: Mapped[float] = mapped_column(Float, nullable=False, default=8.0)
    efficiency_docs_per_wh: Mapped[float] = mapped_column(Float, nullable=False, default=250.0)
    is_critical: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    power_mode_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # Live telemetry
    cpu_percent: Mapped[float] = mapped_column(Float, nullable=False, default=8.0)
    ram_percent: Mapped[float] = mapped_column(Float, nullable=False, default=24.0)
    estimated_watts: Mapped[float] = mapped_column(Float, nullable=False, default=35.0)
    temperature_c: Mapped[float] = mapped_column(Float, nullable=False, default=38.0)
    active_chunk_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    active_job_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    # Cumulative stats
    total_docs_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    measured_docs_per_sec: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    connected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    goal_text_he: Mapped[str] = mapped_column(Text, nullable=False, default="")
    task_type: Mapped[str] = mapped_column(String(64), nullable=False, default="rag_embeddings")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    priority: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")

    total_docs: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    completed_docs: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_chunks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    deadline_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    power_cap_watts: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    assigned_node_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    disruptions_handled: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    preemptions_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_preemption_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    human_interventions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    energy_consumed_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    baseline_energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    energy_saved_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cost_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    savings_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    throughput_docs_per_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    planner_mode: Mapped[str] = mapped_column(String(64), nullable=False, default="deterministic_fallback")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(64), ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_start_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_end_idx: Mapped[int] = mapped_column(Integer, nullable=False)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False)
    completed_docs_in_chunk: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    assigned_node_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True, index=True)
    embedding_dim: Mapped[int] = mapped_column(Integer, nullable=False, default=384)
    avg_vector_norm: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    processing_time_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    energy_wh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    preemption_latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    assigned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentLog(Base):
    __tablename__ = "agent_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    job_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    observation_he: Mapped[str] = mapped_column(Text, nullable=False)
    reasoning_he: Mapped[str] = mapped_column(Text, nullable=False)
    decision_he: Mapped[str] = mapped_column(Text, nullable=False)
    tool_name: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tool_args_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    policy_verdict: Mapped[str] = mapped_column(String(32), nullable=False, default="info")
    outcome_he: Mapped[str] = mapped_column(Text, nullable=False, default="")
    plan_changed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    planner_mode: Mapped[str] = mapped_column(String(64), nullable=False, default="deterministic_fallback")


class PolicyAudit(Base):
    __tablename__ = "policy_audits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="ai_orchestrator")
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target_node_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    verdict: Mapped[str] = mapped_column(String(32), nullable=False)  # approved | blocked
    rule_name: Mapped[str] = mapped_column(String(64), nullable=False)
    reason_he: Mapped[str] = mapped_column(Text, nullable=False)
    context_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class EnergySnapshot(Base):
    __tablename__ = "energy_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    actual_watts: Mapped[float] = mapped_column(Float, nullable=False)
    baseline_watts: Mapped[float] = mapped_column(Float, nullable=False)
    active_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processing_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    available_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    user_active_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sleep_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    offline_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cumulative_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cumulative_saved_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cumulative_savings_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False, default=500)
    deadline_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    tariff_ils: Mapped[float] = mapped_column(Float, nullable=False, default=0.62)
    results_json: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="measured_and_calibrated")


class SystemPolicyState(Base):
    __tablename__ = "system_policy_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    kill_switch_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    max_cpu_percent: Mapped[float] = mapped_column(Float, nullable=False, default=80.0)
    max_cluster_power_watts: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    max_concurrent_chunks_per_node: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    tariff_ils_per_kwh: Mapped[float] = mapped_column(Float, nullable=False, default=0.62)
    allow_real_os_sleep: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
