"""Central Pydantic Settings configuration for ComputeGrid AI Master."""

from __future__ import annotations

import json
import secrets
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
GATEWAY_TOPOLOGIES = frozenset({"esxi_two_site", "two_site_demo"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8000
    database_url: str = f"sqlite+aiosqlite:///{(PROJECT_ROOT / 'computegrid.db').as_posix()}"
    redis_url: str | None = None

    # Local AI Orchestrator (Ollama)
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_timeout_sec: float = 25.0
    ollama_replan_enabled: bool = True
    ollama_replan_timeout_sec: float = 8.0
    ollama_keep_alive: str = "24h"
    ollama_warmup_on_startup: bool = True

    # Authentication & RBAC
    # Allowed: enforced (production & live ESXi default) | lab_demo (isolated local dev ONLY)
    auth_mode: str = "enforced"
    auth_secret_key: str = Field(default_factory=lambda: secrets.token_hex(32))
    auth_session_ttl_sec: int = 28800
    viewer_username: str = "viewer"
    viewer_password: str = ""
    viewer_token: str = ""
    operator_username: str = "operator"
    operator_password: str = ""
    operator_token: str = ""
    admin_username: str = "admin"
    admin_password: str = ""
    admin_token: str = ""
    # Independent scoped machine credentials (strictly separated from browser user accounts)
    # JSON mapping of site_id -> shared gateway token (e.g., {"SITE-A": "...", "SITE-B": "..."})
    gateway_tokens_json: str = "{}"
    endpoint_token: str = ""
    # JSON mapping of server_agent_id -> scoped Server Agent token (e.g., {"SRV-AGENT-01": "..."})
    server_agent_tokens_json: str = "{}"
    server_agent_token: str = ""
    # Only trust x-client-cert-cn when an internal reverse proxy proves mTLS via a configured shared secret
    trusted_mtls_proxy_secret: str = ""
    # Disabled by default outside explicitly configured lab deployments!
    lab_injectors_enabled: bool = False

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

    # Energy & Tariff (editable example default, never claimed verified)
    tariff_ils_per_kwh: float = 0.62

    # Deterministic Policy Defaults
    max_cpu_percent: float = 80.0
    max_concurrent_chunks_per_node: int = 1
    max_cluster_power_watts: float | None = None
    reclaim_cooldown_sec: int = 300
    # Physical power flags kept strictly separate and HARD-DISABLED in lab/Docker/ESXi/dev/CI
    allow_real_os_sleep: bool = False
    allow_real_os_shutdown: bool = False

    # Compute, Leases, Two-Phase Handshake & Heartbeat Tuning
    chunk_size_docs: int = 15
    heartbeat_interval_sec: float = 2.0
    heartbeat_timeout_sec: float = 6.0
    gateway_timeout_sec: float = 10.0
    chunk_ack_timeout_sec: float = 8.0
    chunk_lease_ttl_sec: float = 45.0
    offer_ttl_sec: float = 12.0
    partial_reconcile_grace_sec: float = 1.5
    lab_partition_max_sec: int = 600
    health_check_ttl_sec: int = 60

    # Transparency / Topology disclosure
    # Allowed: local_native | esxi_docker_single_host | esxi_multi_vm | esxi_two_site | two_site_demo
    deployment_topology: str = "local_native"
    offline_strict: bool = False
    prometheus_enabled: bool = True

    # Local paths
    model_cache_dir: str = str(PROJECT_ROOT / "models_cache")
    dataset_path: str = str(PROJECT_ROOT / "data" / "synthetic_docs.json")
    lab_nodes_path: str = str(PROJECT_ROOT / "config" / "lab_nodes.json")
    two_site_inventory_path: str = str(PROJECT_ROOT / "config" / "two_site_inventory.json")
    embeddings_output_dir: str = str(PROJECT_ROOT / "data" / "embeddings_output")
    onnx_intra_op_threads: int = 2

    @field_validator("max_cluster_power_watts", "redis_url", mode="before")
    @classmethod
    def _empty_str_to_none(cls, v: object) -> object:
        if v == "" or v is None:
            return None
        return v

    @field_validator("allow_real_os_sleep", "allow_real_os_shutdown", mode="before")
    @classmethod
    def _hard_disable_physical_power(cls, _v: object) -> bool:
        # Binding safety guardrail: physical OS sleep & shutdown stay hard-disabled even if requested via env!
        return False

    @property
    def is_gateway_topology(self) -> bool:
        return self.deployment_topology in GATEWAY_TOPOLOGIES

    @property
    def active_inventory_path(self) -> Path:
        if self.is_gateway_topology:
            return self.resolve_path(self.two_site_inventory_path)
        return self.resolve_path(self.lab_nodes_path)

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip() and origin.strip() != "*"]

    @property
    def gateway_tokens(self) -> dict[str, str]:
        try:
            parsed = json.loads(self.gateway_tokens_json or "{}")
            return {str(k): str(v) for k, v in parsed.items()} if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    @property
    def server_agent_tokens(self) -> dict[str, str]:
        tokens: dict[str, str] = {}
        try:
            parsed = json.loads(self.server_agent_tokens_json or "{}")
            if isinstance(parsed, dict):
                tokens.update({str(k): str(v) for k, v in parsed.items() if str(v)})
        except Exception:
            tokens = dict(tokens)
        if self.server_agent_token:
            tokens.setdefault("default", self.server_agent_token)
        return tokens

    def resolve_path(self, raw: str) -> Path:
        p = Path(raw)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p


settings = Settings()
