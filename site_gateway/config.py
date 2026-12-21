"""Configuration settings for the ComputeGrid AI Site Gateway."""

from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class GatewaySettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    site_id: str = "SITE-A"
    site_display_name_he: str = "אתר א׳ — מרכז"
    listen_host: str = "0.0.0.0"
    listen_port: int = Field(default=8100, validation_alias=AliasChoices("listen_port", "gateway_port"))

    master_url: str = "http://127.0.0.1:8000"
    gateway_token: str = ""
    endpoint_token: str = ""
    auth_mode: str = "enforced"
    lab_injectors_enabled: bool = False

    site_inventory_path: str = Field(
        default=str(PROJECT_ROOT / "config" / "two_site_inventory.json"),
        validation_alias=AliasChoices("site_inventory_path", "inventory_path"),
    )
    max_site_power_watts: float = 800.0
    max_buffer_events: int = 500
    event_ttl_sec: float = 30.0
    offer_ttl_sec: float = 12.0
    master_reconnect_max_sec: float = 10.0
    metrics_relay_interval_sec: float = 5.0

    tls_ca_cert: str = ""
    tls_client_cert: str = ""
    tls_client_key: str = ""

    @field_validator("max_site_power_watts", mode="before")
    @classmethod
    def _default_power_if_empty(cls, v: object) -> object:
        if v == "" or v is None:
            return 800.0
        return v

    def resolve_path(self, raw: str) -> Path:
        p = Path(raw)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p


gateway_settings = GatewaySettings()
