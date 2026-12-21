"""Endpoint agent transport layer supporting Gateway WSS mode and legacy direct compatibility mode."""

from __future__ import annotations

import logging
import ssl
from pathlib import Path

import httpx

logger = logging.getLogger("computegrid.transport")


def to_ws_url(base_url: str, path: str) -> str:
    base = base_url.rstrip("/")
    clean_path = path if path.startswith("/") else f"/{path}"
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + clean_path
    if base.startswith("http://"):
        return "ws://" + base[len("http://") :] + clean_path
    if base.startswith("wss://") or base.startswith("ws://"):
        return base + clean_path
    return f"ws://{base}{clean_path}"


def build_ssl_context(
    *,
    ca_cert_path: Path | None = None,
    client_cert_path: Path | None = None,
    client_key_path: Path | None = None,
) -> ssl.SSLContext | None:
    """Build strict TLS/mTLS SSLContext when HTTPS/WSS certificates are configured."""
    if not ca_cert_path and not client_cert_path:
        return None
    ctx = ssl.create_default_context(
        purpose=ssl.Purpose.SERVER_AUTH,
        cafile=str(ca_cert_path) if ca_cert_path and ca_cert_path.exists() else None,
    )
    if client_cert_path and client_cert_path.exists():
        ctx.load_cert_chain(
            certfile=str(client_cert_path),
            keyfile=str(client_key_path) if client_key_path and client_key_path.exists() else None,
        )
    return ctx


def build_auth_headers(
    *,
    endpoint_token: str | None = None,
    site_id: str | None = None,
    node_id: str | None = None,
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if endpoint_token:
        headers["Authorization"] = f"Bearer {endpoint_token}"
    if site_id:
        headers["X-CG-Site-Id"] = site_id
    if node_id:
        headers["X-CG-Node-Id"] = node_id
    return headers


def create_http_client(
    *,
    endpoint_token: str | None = None,
    site_id: str | None = None,
    node_id: str | None = None,
    ssl_context: ssl.SSLContext | None = None,
    timeout: float = 15.0,
) -> httpx.AsyncClient:
    headers = build_auth_headers(endpoint_token=endpoint_token, site_id=site_id, node_id=node_id)
    verify: bool | ssl.SSLContext = ssl_context if ssl_context is not None else True
    return httpx.AsyncClient(timeout=timeout, headers=headers, verify=verify)
