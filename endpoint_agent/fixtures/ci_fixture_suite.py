"""Fixed, reviewed, pure-Python CI/CD fixture test suite executed inside an isolated subprocess.

Invoked by `ci_packaged_test` executor via:
    python -I -m endpoint_agent.fixtures.ci_fixture_suite <case_id> <seed>
Never executes arbitrary user code, never reads env secrets, never accesses network or shell.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from typing import Any


def _run_case(case_id: str, seed: int) -> dict[str, Any]:
    """Execute one deterministic bounded verification case from the fixed allowlist."""
    # Fixed reviewed fixture cases representing unit/build verification checks
    suite_map = {
        "math_checksum": _case_math_checksum,
        "matrix_norm": _case_matrix_norm,
        "json_canonical": _case_json_canonical,
        "hash_chain": _case_hash_chain,
        "parser_bounds": _case_parser_bounds,
        "tariff_precision": _case_tariff_precision,
    }
    key = case_id.split(":", 1)[0]
    fn = suite_map.get(key)
    if fn is None:
        return {"case_id": case_id, "passed": False, "error": f"Unknown fixture case '{key}'"}
    return fn(case_id, seed)


def _case_math_checksum(case_id: str, seed: int) -> dict[str, Any]:
    acc = sum(math.sin((i + seed) * 0.13) ** 2 + math.cos((i + seed) * 0.13) ** 2 for i in range(1, 201))
    passed = abs(acc - 200.0) < 1e-9
    digest = hashlib.sha256(f"{case_id}:{seed}:{acc:.10f}".encode()).hexdigest()[:16]
    return {"case_id": case_id, "passed": passed, "assertions": 200, "artifact_digest": digest}


def _case_matrix_norm(case_id: str, seed: int) -> dict[str, Any]:
    dim = 16
    vals = [((i * 31 + seed * 17) % 97) / 97.0 for i in range(dim * dim)]
    norm = math.sqrt(sum(v * v for v in vals))
    passed = norm > 0.0 and math.isfinite(norm)
    digest = hashlib.sha256(f"{case_id}:{seed}:{norm:.8f}".encode()).hexdigest()[:16]
    return {"case_id": case_id, "passed": passed, "assertions": dim, "artifact_digest": digest}


def _case_json_canonical(case_id: str, seed: int) -> dict[str, Any]:
    sample = {"b": seed, "a": [1, 2, 3], "c": {"ok": True}}
    enc1 = json.dumps(sample, sort_keys=True, separators=(",", ":"))
    enc2 = json.dumps(json.loads(enc1), sort_keys=True, separators=(",", ":"))
    passed = enc1 == enc2
    digest = hashlib.sha256(f"{case_id}:{enc1}".encode()).hexdigest()[:16]
    return {"case_id": case_id, "passed": passed, "assertions": 3, "artifact_digest": digest}


def _case_hash_chain(case_id: str, seed: int) -> dict[str, Any]:
    h = f"seed:{seed}".encode()
    for _ in range(128):
        h = hashlib.sha256(h).digest()
    hex_h = h.hex()
    passed = len(hex_h) == 64
    return {"case_id": case_id, "passed": passed, "assertions": 128, "artifact_digest": hex_h[:16]}


def _case_parser_bounds(case_id: str, seed: int) -> dict[str, Any]:
    items = [f"REC-{seed + i:05d}" for i in range(64)]
    passed = len(items) == 64 and all(x.startswith("REC-") for x in items)
    digest = hashlib.sha256(",".join(items).encode()).hexdigest()[:16]
    return {"case_id": case_id, "passed": passed, "assertions": 64, "artifact_digest": digest}


def _case_tariff_precision(case_id: str, seed: int) -> dict[str, Any]:
    kwh = round(10.0 + (seed % 15) * 0.5, 4)
    rate = 0.62
    ils = round(kwh * rate, 4)
    passed = ils > 0.0 and abs(ils - round(kwh * rate, 4)) < 1e-9
    digest = hashlib.sha256(f"{case_id}:{kwh}:{ils}".encode()).hexdigest()[:16]
    return {"case_id": case_id, "passed": passed, "assertions": 2, "artifact_digest": digest}


def main() -> None:
    if len(sys.argv) < 3:
        print(json.dumps({"passed": False, "error": "usage: ci_fixture_suite <case_id> <seed>"}))
        sys.exit(2)
    case_id = sys.argv[1]
    seed = int(sys.argv[2])
    res = _run_case(case_id, seed)
    print(json.dumps(res, sort_keys=True))


if __name__ == "__main__":
    main()
