"""Central Pydantic Settings configuration for ComputeGrid AI."""

from __future__ import annotations

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8000
    database_url: str = f"sqlite+aiosqlite:///{(PROJECT_ROOT / 'computegrid.db').as_posix()}"

    # Local AI Orchestrator (Ollama)
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_timeout_sec: float = 25.0
    ollama_replan_enabled: bool = True
    ollama_replan_timeout_sec: float = 8.0
    ollama_keep_alive: str = "24h"
    ollama_warmup_on_startup: bool = True

    # CORS allowlist (comma-separated origins; wildcard '*' is rejected to prevent credentialed reflection)
    cors_origins: str = (
        "https://192-168-2-210.sslip.io,"
        "https://192.168.2.210.nip.io,"
        "https://192.168.2.210,"
        "http://127.0.0.1:8000,"
        "http://localhost:8000,"
        "http://127.0.0.1:5173,"
        "http://localhost:5173"
    )

    # Energy & Tariff
    tariff_ils_per_kwh: float = 0.62

    # Deterministic Policy Defaults
    max_cpu_percent: float = 80.0
    max_concurrent_chunks_per_node: int = 1
    max_cluster_power_watts: float | None = None
    allow_real_os_sleep: bool = False

    # Compute & Heartbeat
    chunk_size_docs: int = 15
    heartbeat_interval_sec: float = 2.0
    heartbeat_timeout_sec: float = 6.0

    # Transparency / Topology disclosure
    deployment_topology: str = "local_native"

    # Local paths
    model_cache_dir: str = str(PROJECT_ROOT / "models_cache")
    dataset_path: str = str(PROJECT_ROOT / "data" / "synthetic_docs.json")
    lab_nodes_path: str = str(PROJECT_ROOT / "config" / "lab_nodes.json")
    embeddings_output_dir: str = str(PROJECT_ROOT / "data" / "embeddings_output")
    onnx_intra_op_threads: int = 2

    @field_validator("max_cluster_power_watts", mode="before")
    @classmethod
    def _empty_str_to_none(cls, v: object) -> object:
        if v == "" or v is None:
            return None
        return v

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip() and origin.strip() != "*"]

    def resolve_path(self, raw: str) -> Path:
        p = Path(raw)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p


settings = Settings()
