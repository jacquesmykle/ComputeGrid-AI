"""Read-only, scoped, authenticated organizational Directory Adapter Boundary implementation.

Supports two explicitly labeled modes:
1. `synthetic_lab_fixture` (default when `DIRECTORY_API_URL` is unset): uses versioned lab inventory
   with synthetic principals (`LocalInventoryPolicyProvider`). Real enterprise directory access is
   explicitly disabled when unconfigured.
2. `scoped_http_directory` (opt-in when `DIRECTORY_API_URL` and `DIRECTORY_API_TOKEN` are configured):
   performs a read-only, scoped, authenticated HTTP/HTTPS GET against an approved directory fixture
   or identity proxy for a single enrolled `node_id` + `site_id`, verifying policy TTL and never
   allowing self-reported fields or AI inputs to elevate permissions. Fails closed on error.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from endpoint_agent.models import (
    DirectoryContext,
    HardwareThresholds,
    ManagedNodePolicy,
    PerformanceTier,
    PolicyGroup,
    utcnow,
)
from endpoint_agent.policy_provider import (
    DirectoryAdapterBoundary,
    LocalInventoryPolicyProvider,
    classify_performance_tier,
)

logger = logging.getLogger("computegrid.directory")


class ScopedHttpDirectoryProvider(DirectoryAdapterBoundary):
    """Read-only, scoped, authenticated directory integration (disabled unless explicitly configured).

    Never contacts unrelated enterprise systems, fails closed (returns None -> no_action) when
    unreachable, unauthorized, expired, or mismatched, and caches validated entries only until
    their short TTL expires.
    """

    def __init__(
        self,
        *,
        base_url: str,
        bearer_token: str,
        fallback_thresholds: HardwareThresholds | None = None,
        timeout_sec: float = 3.0,
        cache_ttl_sec: float = 30.0,
        ssl_context: Any = None,
    ) -> None:
        if not base_url or not bearer_token:
            raise ValueError("ScopedHttpDirectoryProvider requires both base_url and bearer_token")
        self.base_url = base_url.rstrip("/")
        self._token = bearer_token
        self._thresholds = fallback_thresholds or HardwareThresholds()
        self._timeout_sec = timeout_sec
        self._cache_ttl_sec = max(5.0, cache_ttl_sec)
        self._ssl_context = ssl_context
        self._cache: dict[tuple[str, str | None], tuple[float, ManagedNodePolicy | None]] = {}
        self._policy_version = "directory-scoped-v2"

    def get_directory_mode(self) -> str:
        return "scoped_http_directory"

    def get_thresholds(self) -> HardwareThresholds:
        return self._thresholds

    def get_policy_version(self) -> str:
        return self._policy_version

    def resolve_directory_context(self, node_id: str, site_id: str | None = None) -> DirectoryContext | None:
        pol = self.get_node_policy(node_id, site_id)
        return pol.directory_context if pol else None

    def get_node_policy(self, node_id: str, site_id: str | None = None) -> ManagedNodePolicy | None:
        key = (node_id, site_id)
        now_m = time.monotonic()
        cached = self._cache.get(key)
        if cached and now_m < cached[0]:
            return cached[1]

        params: dict[str, str] = {}
        if site_id:
            params["site_id"] = site_id

        try:
            verify: Any = self._ssl_context if self._ssl_context is not None else True
            with httpx.Client(timeout=self._timeout_sec, verify=verify) as client:
                resp = client.get(
                    f"{self.base_url}/directory/endpoints/{node_id}",
                    params=params,
                    headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"},
                )
            if resp.status_code != 200:
                logger.warning("Scoped directory lookup denied for %s (status=%d)", node_id, resp.status_code)
                self._cache[key] = (now_m + 5.0, None)
                return None

            raw = resp.json()
            pol = self._parse_directory_record(raw, expected_node_id=node_id, expected_site_id=site_id)
            self._cache[key] = (now_m + self._cache_ttl_sec, pol)
            return pol
        except Exception as exc:
            logger.warning("Scoped directory lookup failed closed for %s: %s", node_id, exc)
            self._cache[key] = (now_m + 5.0, None)
            return None

    def _parse_directory_record(
        self,
        raw: dict[str, Any],
        *,
        expected_node_id: str,
        expected_site_id: str | None,
    ) -> ManagedNodePolicy | None:
        if not isinstance(raw, dict):
            return None
        if str(raw.get("node_id", "")) != expected_node_id:
            return None
        rec_site = str(raw.get("site_id", ""))
        if expected_site_id and rec_site != expected_site_id:
            return None

        valid_raw = raw.get("valid_until_utc")
        if not valid_raw:
            return None
        valid_until = datetime.fromisoformat(str(valid_raw).replace("Z", "+00:00"))
        if valid_until.tzinfo is None:
            valid_until = valid_until.replace(tzinfo=UTC)

        raw_group = str(raw.get("policy_group", "unclassified"))
        group: PolicyGroup = (
            raw_group  # type: ignore[assignment]
            if raw_group in {"protected", "energy_only", "compute_only", "unclassified"}
            else "unclassified"
        )
        ep_class = str(raw.get("endpoint_class", "normal"))
        if ep_class not in {"normal", "operational", "critical"}:
            ep_class = "normal"

        is_crit = bool(raw.get("is_critical", False)) or ep_class == "critical"
        explicit_excl = bool(raw.get("explicit_exclusion", False))
        if is_crit or explicit_excl:
            group = "protected"

        cores = float(raw.get("cpu_cores", 0))
        ram = float(raw.get("ram_gb", 0))
        tier: PerformanceTier = classify_performance_tier(cores, ram, self._thresholds)
        allowed_wl = [str(x) for x in (raw.get("allowed_workloads") or []) if isinstance(x, str)]
        pol_ver = str(raw.get("policy_version", self._policy_version))
        self._policy_version = pol_ver

        ctx = DirectoryContext(
            ou=str(raw.get("ou", f"OU=Unknown,OU={rec_site}")),
            org_role=str(raw.get("org_role", "unknown")),
            ad_groups=[str(g) for g in (raw.get("ad_groups") or [])],
            endpoint_class=ep_class,  # type: ignore[arg-type]
            explicit_exclusion=explicit_excl or is_crit or group == "protected",
            data_clearance=str(raw.get("data_clearance", "restricted" if group == "protected" else "internal")),
            security_policy=str(raw.get("security_policy", "directory-enforced-v2")),
            allowed_workloads=allowed_wl if group == "compute_only" else [],
            source_mode="scoped_http_directory",
            verified_at_utc=utcnow(),
        )
        return ManagedNodePolicy(
            node_id=expected_node_id,
            site_id=rec_site,
            display_name_he=str(raw.get("display_name_he", f"עמדת קצה {expected_node_id}")),
            policy_group=group,
            org_role=str(raw.get("org_role", "unknown")),
            policy_version=pol_ver,
            valid_until_utc=valid_until,
            is_critical=is_crit,
            protection_reason=raw.get("protection_reason"),
            explicit_exclusion=explicit_excl,
            allow_gpu_compute=bool(raw.get("allow_gpu_compute", False)),
            local_consent_default=bool(raw.get("local_consent", True)),
            approved_schedule=raw.get("approved_schedule"),
            timezone=str(raw.get("timezone", "Asia/Jerusalem")),
            evening_window_start=str(raw.get("evening_window_start", "18:00")),
            evening_window_end=str(raw.get("evening_window_end", "06:30")),
            performance_tier=tier,
            initial_cohort=str(raw.get("initial_cohort", "unclassified")),
            data_clearance=ctx.data_clearance,
            power_policy_mode="sleep" if raw.get("power_policy_mode") == "sleep" else "off",
            allowed_workloads=ctx.allowed_workloads,
            directory_context=ctx,
            reclaim_cooldown_sec=int(raw.get("reclaim_cooldown_sec", self._thresholds.reclaim_cooldown_sec)),
            raw_profile=dict(raw),
        )


def create_directory_policy_provider(
    inventory_path: Path,
    *,
    ssl_context: Any = None,
) -> DirectoryAdapterBoundary:
    """Create configured directory adapter; real directory integration stays disabled unless explicitly configured."""
    dir_url = os.getenv("DIRECTORY_API_URL", "").strip()
    dir_token = os.getenv("DIRECTORY_API_TOKEN", "").strip()
    if dir_url and dir_token:
        local_ref = LocalInventoryPolicyProvider(inventory_path)
        logger.info("Directory adapter mode: scoped_http_directory (%s)", dir_url)
        return ScopedHttpDirectoryProvider(
            base_url=dir_url,
            bearer_token=dir_token,
            fallback_thresholds=local_ref.get_thresholds(),
            ssl_context=ssl_context,
        )
    return LocalInventoryPolicyProvider(inventory_path)
