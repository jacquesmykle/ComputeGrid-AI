"""Configuration settings for the separately runnable ComputeGrid Server Agent."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ServerAgentSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    server_agent_id: str = "SRV-AGENT-01"
    source_app_id: str = "DC-APP-01"
    listen_host: str = "0.0.0.0"
    listen_port: int = 8202

    master_url: str = "http://backend:8000"
    source_app_url: str = "http://source-app:8201"
    server_agent_token: str = ""
    source_app_token: str = ""
    tls_ca_cert: str = ""

    state_db_path: str = "/app/server_agent_state/server_agent.db"
    poll_interval_sec: float = 2.0
    max_input_batch_items: int = 100

    # Source-side permission envelope (Server Agent may ONLY narrow permissions, NEVER expand!)
    allowed_sites_csv: str = "SITE-A,SITE-B"
    max_offload_clearance: str = "confidential"  # public < internal < confidential < restricted
    min_items_to_offload: int = 1

    @property
    def allowed_sites_list(self) -> list[str]:
        return [s.strip() for s in self.allowed_sites_csv.split(",") if s.strip()]


server_agent_settings = ServerAgentSettings()
