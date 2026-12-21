"""Role-based authentication & authorization (viewer, operator, admin, gateway, endpoint, server_agent).

Security invariants:
- `AUTH_MODE=enforced` (production / ESXi default) requires authenticated session or bearer credentials
  for all API and WebSocket routes. There is NO unrestricted role switcher.
- `AUTH_MODE=lab_demo` is permitted ONLY for isolated local development/testing.
- Releasing a latched Emergency Stop ALWAYS requires fresh administrator re-authentication.
- Machine credentials (gateway, endpoint, server_agent) are strictly separated from browser user accounts.
  Browser user tokens CANNOT invoke machine transport or Server Agent routes.
- Untrusted identity headers (`x-client-cert-cn`) are NEVER trusted unless verified via a configured
  internal mTLS proxy shared secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from typing import Literal

from fastapi import Depends, Header, HTTPException, WebSocket

from backend.app.config import settings

UserRole = Literal["viewer", "operator", "admin"]
PrincipalRole = Literal["viewer", "operator", "admin", "gateway", "endpoint", "server_agent"]

ROLE_RANK: dict[str, int] = {
    "viewer": 1,
    "operator": 2,
    "admin": 3,
}


@dataclass(frozen=True)
class AuthPrincipal:
    username: str
    role: PrincipalRole
    auth_method: str
    site_id: str | None = None
    node_id: str | None = None
    agent_id: str | None = None


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    pad = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + pad)


def issue_session_token(*, username: str, role: UserRole, ttl_sec: int | None = None) -> tuple[str, int]:
    """Mint an HMAC-SHA256 signed session token (`cg1.<payload>.<sig>`)."""
    now = int(time.time())
    exp = now + (ttl_sec if ttl_sec is not None else settings.auth_session_ttl_sec)
    body = json.dumps({"sub": username, "role": role, "iat": now, "exp": exp}, separators=(",", ":")).encode("utf-8")
    b64 = _b64url_encode(body)
    sig = hmac.new(settings.auth_secret_key.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"cg1.{b64}.{sig}", exp


def verify_session_token(token: str) -> AuthPrincipal | None:
    if not token:
        return None
    # Check static role tokens first
    if settings.admin_token and hmac.compare_digest(token, settings.admin_token):
        return AuthPrincipal(username=settings.admin_username, role="admin", auth_method="static_token")
    if settings.operator_token and hmac.compare_digest(token, settings.operator_token):
        return AuthPrincipal(username=settings.operator_username, role="operator", auth_method="static_token")
    if settings.viewer_token and hmac.compare_digest(token, settings.viewer_token):
        return AuthPrincipal(username=settings.viewer_username, role="viewer", auth_method="static_token")

    parts = token.split(".")
    if len(parts) != 3 or parts[0] != "cg1":
        return None
    _, b64, sig = parts
    expected = hmac.new(settings.auth_secret_key.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(_b64url_decode(b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        role = str(payload.get("role", ""))
        if role not in {"viewer", "operator", "admin"}:
            return None
        return AuthPrincipal(
            username=str(payload.get("sub", role)),
            role=role,  # type: ignore[arg-type]
            auth_method="session_token",
        )
    except Exception:
        return None


def authenticate_user_credentials(username: str, password: str) -> AuthPrincipal | None:
    """Validate interactive login credentials against configured viewer/operator/admin accounts."""
    u = username.strip()
    accounts: list[tuple[str, str, UserRole]] = [
        (settings.admin_username, settings.admin_password, "admin"),
        (settings.operator_username, settings.operator_password, "operator"),
        (settings.viewer_username, settings.viewer_password, "viewer"),
    ]
    for acc_user, acc_pass, role in accounts:
        if not acc_user or not acc_pass:
            continue
        if hmac.compare_digest(u, acc_user) and hmac.compare_digest(password, acc_pass):
            return AuthPrincipal(username=acc_user, role=role, auth_method="password")
    return None


def verify_admin_reauthentication(
    *,
    username: str | None = None,
    password: str | None = None,
    admin_token: str | None = None,
) -> AuthPrincipal | None:
    """Mandatory fresh administrator re-authentication before releasing Emergency Stop."""
    if admin_token and settings.admin_token and hmac.compare_digest(admin_token, settings.admin_token):
        return AuthPrincipal(username=settings.admin_username, role="admin", auth_method="admin_token_reauth")
    if username and password:
        principal = authenticate_user_credentials(username, password)
        if principal and principal.role == "admin":
            return AuthPrincipal(username=principal.username, role="admin", auth_method="admin_password_reauth")
    return None


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def resolve_user_principal(authorization: str | None) -> AuthPrincipal | None:
    token = _extract_bearer(authorization)
    if token:
        return verify_session_token(token)
    if settings.auth_mode == "lab_demo":
        return AuthPrincipal(username="local-lab-dev", role="admin", auth_method="lab_demo_local")
    return None


def require_role(min_role: UserRole):
    async def _dep(authorization: str | None = Header(default=None)) -> AuthPrincipal:
        principal = resolve_user_principal(authorization)
        if principal is None:
            raise HTTPException(
                status_code=401,
                detail="נדרשת הזדהות במערכת (AUTH_MODE=enforced).",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if ROLE_RANK.get(principal.role, 0) < ROLE_RANK[min_role]:
            raise HTTPException(
                status_code=403,
                detail=f"הרשאה חסרה: פעולה זו דורשת תפקיד {min_role} (מחובר כ-{principal.role}).",
            )
        return principal

    return _dep


require_viewer = require_role("viewer")
require_operator = require_role("operator")
require_admin = require_role("admin")


async def require_lab_operator(principal: AuthPrincipal = Depends(require_operator)) -> AuthPrincipal:
    if not settings.lab_injectors_enabled:
        raise HTTPException(status_code=403, detail="פקדי סימולציית מעבדה מושבתים מחוץ לסביבת המעבדה.")
    return principal


async def require_endpoint_or_gateway(
    authorization: str | None = Header(default=None),
    x_cg_site_id: str | None = Header(default=None),
    x_cg_node_id: str | None = Header(default=None),
    x_client_cert_cn: str | None = Header(default=None),
    x_cg_proxy_secret: str | None = Header(default=None),
) -> AuthPrincipal:
    """Strictly isolated machine identity guard for endpoint/gateway HTTP transport routes.

    Browser credentials (viewer/operator/admin) are NEVER accepted here.
    Untrusted `X-Client-Cert-CN` headers are rejected unless `TRUSTED_MTLS_PROXY_SECRET` is configured
    and matches `X-CG-Proxy-Secret`.
    """
    if settings.auth_mode == "lab_demo":
        return AuthPrincipal(
            username=x_cg_node_id or "lab-endpoint",
            role="endpoint",
            auth_method="lab_demo_local",
            site_id=x_cg_site_id,
            node_id=x_cg_node_id,
        )
    if (
        x_client_cert_cn
        and settings.trusted_mtls_proxy_secret
        and x_cg_proxy_secret
        and hmac.compare_digest(x_cg_proxy_secret, settings.trusted_mtls_proxy_secret)
    ):
        if x_client_cert_cn.startswith("gateway-"):
            cn_site = x_client_cert_cn.removeprefix("gateway-")
            if not x_cg_site_id or x_cg_site_id == cn_site:
                return AuthPrincipal(
                    username=x_client_cert_cn,
                    role="gateway",
                    auth_method="mtls_cn",
                    site_id=cn_site,
                )
        elif x_client_cert_cn.startswith("endpoint-"):
            cn_node = x_client_cert_cn.removeprefix("endpoint-")
            if not x_cg_node_id or x_cg_node_id == cn_node:
                return AuthPrincipal(
                    username=x_client_cert_cn,
                    role="endpoint",
                    auth_method="mtls_cn",
                    site_id=x_cg_site_id,
                    node_id=cn_node,
                )
    token = _extract_bearer(authorization)
    if token:
        if settings.endpoint_token and hmac.compare_digest(token, settings.endpoint_token):
            return AuthPrincipal(
                username=x_cg_node_id or "endpoint",
                role="endpoint",
                auth_method="endpoint_token",
                site_id=x_cg_site_id,
                node_id=x_cg_node_id,
            )
        gw_tokens = settings.gateway_tokens
        if x_cg_site_id and x_cg_site_id in gw_tokens and hmac.compare_digest(token, gw_tokens[x_cg_site_id]):
            return AuthPrincipal(
                username=f"gateway-{x_cg_site_id}",
                role="gateway",
                auth_method="gateway_token",
                site_id=x_cg_site_id,
            )

    raise HTTPException(status_code=401, detail="אימות מכונה (עמדה/שער) נדרש — אסימוני דפדפן אינם מורשים.")


async def require_server_agent(
    authorization: str | None = Header(default=None),
    x_cg_agent_id: str | None = Header(default=None),
) -> AuthPrincipal:
    """Strictly isolated machine identity guard for application-side Server Agent routes.

    Browser, gateway, and endpoint credentials are NEVER accepted here.
    """
    agent_id = (x_cg_agent_id or "SRV-AGENT-01").strip()
    if settings.auth_mode == "lab_demo":
        return AuthPrincipal(
            username=agent_id,
            role="server_agent",
            auth_method="lab_demo_local",
            agent_id=agent_id,
        )
    token = _extract_bearer(authorization)
    tokens = settings.server_agent_tokens
    if not token or not tokens:
        raise HTTPException(status_code=401, detail="אימות Server Agent נדרש (fail-closed).")

    if agent_id in tokens and hmac.compare_digest(token, tokens[agent_id]):
        return AuthPrincipal(
            username=agent_id,
            role="server_agent",
            auth_method="server_agent_token",
            agent_id=agent_id,
        )
    if "default" in tokens and hmac.compare_digest(token, tokens["default"]):
        return AuthPrincipal(
            username=agent_id,
            role="server_agent",
            auth_method="server_agent_default_token",
            agent_id=agent_id,
        )
    raise HTTPException(status_code=401, detail="אסימון Server Agent לא תקף.")


def verify_gateway_ws(ws: WebSocket, site_id: str) -> AuthPrincipal | None:
    """Authenticate Site Gateway WebSocket via per-site token or verified internal mTLS proxy assertion.

    Untrusted `x-client-cert-cn` headers are rejected unless `TRUSTED_MTLS_PROXY_SECRET` is configured
    and matches the `x-cg-proxy-secret` header.
    """
    client_cn = ws.headers.get("x-client-cert-cn")
    proxy_secret = ws.headers.get("x-cg-proxy-secret")
    if (
        client_cn
        and client_cn == f"gateway-{site_id}"
        and settings.trusted_mtls_proxy_secret
        and proxy_secret
        and hmac.compare_digest(proxy_secret, settings.trusted_mtls_proxy_secret)
    ):
        return AuthPrincipal(username=client_cn, role="gateway", auth_method="mtls_cn", site_id=site_id)

    auth = ws.headers.get("authorization")
    token = _extract_bearer(auth) or ws.query_params.get("token")
    gw_tokens = settings.gateway_tokens
    if site_id in gw_tokens:
        if token and hmac.compare_digest(token, gw_tokens[site_id]):
            return AuthPrincipal(
                username=f"gateway-{site_id}", role="gateway", auth_method="gateway_token", site_id=site_id
            )
        return None

    if settings.auth_mode == "lab_demo":
        return AuthPrincipal(username=f"gateway-{site_id}", role="gateway", auth_method="lab_local", site_id=site_id)
    return None


def verify_dashboard_ws(ws: WebSocket) -> AuthPrincipal | None:
    token = _extract_bearer(ws.headers.get("authorization")) or ws.query_params.get("token")
    if token:
        return verify_session_token(token)
    if settings.auth_mode == "lab_demo":
        return AuthPrincipal(username="local-lab-dev", role="admin", auth_method="lab_demo_local")
    return None
