"""Configuration settings for the separately runnable ComputeGrid Server Agent."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ServerAgentSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    server_agent_id: str = "SRV-AGENT-01"
    source_app_id: str = "DC-APP-01"
    listen_host: str = "0.0.0.0"
    listen_port: int = Field(default=8202, validation_alias=AliasChoices("LISTEN_PORT", "SERVER_AGENT_PORT"))

    master_url: str = "http://backend:8000"
    source_app_url: str = "http://source-app:8201"
    server_agent_token: str = ""
    source_app_token: str = ""
    tls_ca_cert: str = ""

    state_db_path: str = Field(
        default=str(PROJECT_ROOT / "db" / "server_agent.db"),
        validation_alias=AliasChoices("STATE_DB_PATH", "SERVER_AGENT_STATE_DB"),
    )
    poll_interval_sec: float = Field(
        default=2.0, validation_alias=AliasChoices("POLL_INTERVAL_SEC", "SERVER_AGENT_POLL_SEC")
    )
    max_input_batch_items: int = 100

    # Source-side permission envelope (Server Agent may ONLY narrow permissions, NEVER expand!)
    allowed_sites_csv: str = Field(
        default="SITE-A,SITE-B",
        validation_alias=AliasChoices("ALLOWED_SITES_CSV", "SERVER_AGENT_ALLOWED_SITES"),
    )
    max_offload_clearance: str = "confidential"  # public < internal < confidential < restricted
    min_items_to_offload: int = 2

    @property
    def allowed_sites_list(self) -> list[str]:
        return [s.strip() for s in self.allowed_sites_csv.split(",") if s.strip()]


server_agent_settings = ServerAgentSettings()
