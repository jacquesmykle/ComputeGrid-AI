"""Validate 20-PC two-site inventory and verify 100% parity with Docker Compose site & demo manifests."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def validate_all() -> None:
    inv_path = PROJECT_ROOT / "config" / "two_site_inventory.json"
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    nodes = inv["nodes"]
    sites = {s["site_id"] for s in inv["sites"]}
    if sites != {"SITE-A", "SITE-B"}:
        raise AssertionError(f"Expected SITE-A & SITE-B, got {sites}")
    if len(nodes) != 20:
        raise AssertionError(f"Expected 20 nodes in two_site_inventory.json, got {len(nodes)}")

    by_site = {
        "SITE-A": {n["node_id"] for n in nodes if n["site_id"] == "SITE-A"},
        "SITE-B": {n["node_id"] for n in nodes if n["site_id"] == "SITE-B"},
    }
    if len(by_site["SITE-A"]) != 10 or len(by_site["SITE-B"]) != 10:
        raise AssertionError(f"Expected 10+10 site split, got A={len(by_site['SITE-A'])}, B={len(by_site['SITE-B'])}")

    cohorts: dict[str, int] = {}
    for n in nodes:
        c = n["initial_cohort"]
        cohorts[c] = cohorts.get(c, 0) + 1
    expected_cohorts = {"healthy_strong": 8, "healthy_medium": 4, "weak": 3, "protected": 2, "faulty": 3}
    if cohorts != expected_cohorts:
        raise AssertionError(f"Cohort mismatch: expected {expected_cohorts}, got {cohorts}")

    # Verify Compose parity across docker-compose.site.yml & docker-compose.two-site-demo.yml
    expected_all = {n["node_id"] for n in nodes}
    for fname in ("docker-compose.site.yml", "docker-compose.two-site-demo.yml"):
        text = (PROJECT_ROOT / fname).read_text(encoding="utf-8")
        found = set(re.findall(r"NODE_ID:\s*(WS-\d+)", text))
        if found != expected_all:
            missing = sorted(expected_all - found)
            extra = sorted(found - expected_all)
            raise AssertionError(f"{fname} node mismatch: missing={missing}, extra={extra}")

    print(f"OK: 20-PC inventory (10 SITE-A + 10 SITE-B, cohorts={cohorts}) matches all Compose manifests.")


if __name__ == "__main__":
    try:
        validate_all()
    except Exception as exc:
        print(f"INVENTORY VALIDATION FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
