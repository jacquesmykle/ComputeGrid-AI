"""Authentication & RBAC router (login, current user, config, logout)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.auth import (
    AuthPrincipal,
    authenticate_user_credentials,
    issue_session_token,
    require_viewer,
)
from backend.app.config import settings
from backend.app.database import get_db
from backend.app.engines.policy_engine import policy_engine
from backend.app.schemas import AuthUserOut, LoginRequest, LoginResponse

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/config")
async def get_auth_config() -> dict[str, Any]:
    return {
        "auth_mode": settings.auth_mode,
        "lab_injectors_enabled": settings.lab_injectors_enabled,
        "deployment_topology": settings.deployment_topology,
    }


@router.post("/login", response_model=LoginResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)) -> LoginResponse:
    principal = authenticate_user_credentials(req.username, req.password)
    if principal is None or principal.role not in {"viewer", "operator", "admin"}:
        await policy_engine._record_audit(
            db,
            actor=req.username[:64],
            actor_role="anonymous",
            action="auth_login",
            target_node_id=None,
            approved=False,
            rule_name="AUTH_INVALID_CREDENTIALS",
            reason_he=f"ניסיון התחברות נכשל עבור המשתמש '{req.username[:32]}'.",
            context={"username": req.username[:32]},
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="שם משתמש או סיסמה שגויים.")

    token, exp = issue_session_token(username=principal.username, role=principal.role)  # type: ignore[arg-type]
    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        action="auth_login",
        target_node_id=None,
        approved=True,
        rule_name="AUTH_LOGIN_SUCCESS",
        reason_he=f"התחברות מאומתת של {principal.username} בתפקיד {principal.role}.",
        context={"role": principal.role},
    )
    await db.commit()
    return LoginResponse(
        access_token=token,
        expires_at=exp,
        user=AuthUserOut(
            username=principal.username,
            role=principal.role,  # type: ignore[arg-type]
            auth_mode=settings.auth_mode,
            lab_injectors_enabled=settings.lab_injectors_enabled,
        ),
    )


@router.get("/me", response_model=AuthUserOut)
async def get_me(principal: AuthPrincipal = Depends(require_viewer)) -> AuthUserOut:
    role = principal.role if principal.role in {"viewer", "operator", "admin"} else "viewer"
    return AuthUserOut(
        username=principal.username,
        role=role,  # type: ignore[arg-type]
        auth_mode=settings.auth_mode,
        lab_injectors_enabled=settings.lab_injectors_enabled,
    )


@router.post("/logout")
async def logout(
    principal: AuthPrincipal = Depends(require_viewer),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await policy_engine._record_audit(
        db,
        actor=principal.username,
        actor_role=principal.role,
        action="auth_logout",
        target_node_id=None,
        approved=True,
        rule_name="AUTH_LOGOUT",
        reason_he=f"התנתקות של {principal.username}.",
    )
    await db.commit()
    return {"ok": True}
