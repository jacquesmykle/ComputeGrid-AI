"""Offline & Air-Gapped Bundle Preparation and Verification Script for ComputeGrid AI.

Clearly separates:
  1. Connected preparation (default): pre-downloads `intfloat/multilingual-e5-small` into `models_cache/`,
     generates 500 synthetic Hebrew docs, builds the React RTL dashboard, and audits `backend/static/` for zero CDNs.
  2. Strict offline cold-start verification (`--verify-offline-only`): refuses all network/HuggingFace downloads
     (`OFFLINE_STRICT=true`, `HF_HUB_OFFLINE=1`) and verifies cached ONNX 384-dim inference + dataset + static assets.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

FORBIDDEN_CDN_PATTERNS = [
    r"fonts\.googleapis\.com",
    r"fonts\.gstatic\.com",
    r"cdn\.jsdelivr\.net",
    r"unpkg\.com",
    r"cdnjs\.cloudflare\.com",
    r"cdn\.tailwindcss\.com",
]


def step_cache_onnx_model(cache_dir: Path, offline_strict: bool = False) -> None:
    mode_label = "strict offline verification" if offline_strict else "pre-caching"
    print(f"[1/4] ONNX model ({mode_label}) intfloat/multilingual-e5-small -> {cache_dir}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    if offline_strict:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from endpoint_agent.worker import LocalEmbeddingWorker

    worker = LocalEmbeddingWorker(
        cache_dir=cache_dir,
        threads=2,
        preload=True,
        offline_strict=offline_strict,
    )
    res = worker.embed_chunk(
        [
            {
                "doc_id": "CHECK-0001",
                "title": "בדיקת מודל מקומי",
                "content": "מערכת ComputeGrid AI מבצעת חישוב Embeddings מקומי מלא בעברית ללא ענן.",
            }
        ]
    )
    if not (res.completed and res.embedding_dim == 384 and res.avg_vector_norm > 0.5 and len(res.doc_outputs) == 1):
        raise RuntimeError(f"Unexpected ONNX verification result: {res}")
    print(
        f"      OK: verified real {res.embedding_dim}-dim vector "
        f"(norm={res.avg_vector_norm:.4f}, load={res.model_load_ms:.0f}ms, infer={res.inference_ms:.0f}ms)"
    )


def step_generate_dataset(doc_count: int) -> None:
    print(f"[2/4] Generating {doc_count} synthetic Hebrew enterprise documents...")
    import json

    from data.generate_dataset import generate_documents

    out_path = PROJECT_ROOT / "data" / "synthetic_docs.json"
    docs = generate_documents(count=doc_count, seed=42)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(docs, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"      OK: wrote {len(docs)} synthetic documents -> {out_path}")


def step_build_frontend(skip_build: bool = False) -> None:
    frontend_dir = PROJECT_ROOT / "frontend"
    static_dir = PROJECT_ROOT / "backend" / "static"
    if skip_build and (static_dir / "index.html").exists():
        print("[3/4] Skipping frontend rebuild (--skip-frontend-build)")
        return

    print("[3/4] Building Hebrew (RTL) frontend bundle -> backend/static/...")
    npm_exe = "npm.cmd" if os.name == "nt" else "npm"
    if not (frontend_dir / "node_modules").exists():
        subprocess.run([npm_exe, "install", "--no-audit", "--no-fund"], cwd=frontend_dir, check=True)
    subprocess.run([npm_exe, "run", "build"], cwd=frontend_dir, check=True)
    if not (static_dir / "index.html").exists():
        raise RuntimeError("backend/static/index.html missing after build!")
    print(f"      OK: built static bundle -> {static_dir}")


def step_audit_airgap() -> None:
    print("[4/4] Auditing backend/static/ for zero external CDN URLs...")
    static_dir = PROJECT_ROOT / "backend" / "static"
    violations: list[str] = []
    for file_path in static_dir.rglob("*"):
        if file_path.suffix.lower() not in {".html", ".css", ".js"}:
            continue
        text = file_path.read_text(encoding="utf-8", errors="ignore")
        for pat in FORBIDDEN_CDN_PATTERNS:
            if re.search(pat, text, re.IGNORECASE):
                violations.append(f"{file_path.relative_to(PROJECT_ROOT)} matches {pat}")
    if violations:
        raise RuntimeError(f"Air-gap CDN audit failed: {violations}")
    print("      OK: 0 external CDN/font/script references found (100% air-gapped ready).")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare or verify ComputeGrid AI offline bundle.")
    parser.add_argument("--doc-count", type=int, default=500, help="Synthetic Hebrew doc count.")
    parser.add_argument(
        "--model-cache",
        type=Path,
        default=PROJECT_ROOT / "models_cache",
        help="Local ONNX model cache directory.",
    )
    parser.add_argument("--skip-frontend-build", action="store_true")
    parser.add_argument(
        "--verify-offline-only",
        action="store_true",
        help="Verify pre-cached ONNX weights, dataset, and static assets strictly offline (no downloads).",
    )
    args = parser.parse_args()

    if args.verify_offline_only:
        step_cache_onnx_model(args.model_cache, offline_strict=True)
        if not (PROJECT_ROOT / "data" / "synthetic_docs.json").exists():
            raise FileNotFoundError("data/synthetic_docs.json missing in offline bundle")
        if not (PROJECT_ROOT / "backend" / "static" / "index.html").exists():
            raise FileNotFoundError("backend/static/index.html missing in offline bundle")
        step_audit_airgap()
        print("\nStrict offline cold-start verification PASSED!")
        return

    step_cache_onnx_model(args.model_cache, offline_strict=False)
    step_generate_dataset(args.doc_count)
    step_build_frontend(skip_build=args.skip_frontend_build)
    step_audit_airgap()
    print("\nComputeGrid AI offline bundle is ready!")


if __name__ == "__main__":
    main()
