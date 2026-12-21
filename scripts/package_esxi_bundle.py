"""Build an integrity-verified air-gapped transfer archive for VMware ESXi deployment.

Packages source code (Master, Site Gateway, Endpoint Agent, migrations), pre-built `backend/static/`
RTL dashboard, `data/synthetic_docs.json`, `monitoring/prometheus.yml`, all Compose manifests &
`.env.*.example` templates, and pre-cached ONNX weights (`models_cache/`) into
`dist/computegrid_esxi_bundle.tar.gz` plus `dist/SHA256SUMS.txt`.

Strictly excludes `.env`, `.env.master`, `.env.site-*`, `certs/`, `backups/`, `.venv/`,
`node_modules/`, `*.db*`, `logs/`, and runtime caches so zero secrets ever enter the archive.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIST_DIR = PROJECT_ROOT / "dist"
ARCHIVE_PATH = DIST_DIR / "computegrid_esxi_bundle.tar.gz"
CHECKSUMS_PATH = DIST_DIR / "SHA256SUMS.txt"

INCLUDE_ROOT_FILES = [
    ".dockerignore",
    ".env.example",
    ".env.master.example",
    ".env.site-a.example",
    ".env.site-b.example",
    ".gitignore",
    "Caddyfile",
    "DEPLOY_ESXI_GUIDE.md",
    "SYSTEM_OVERVIEW.md",
    "Dockerfile.agent",
    "Dockerfile.backend",
    "Dockerfile.gateway",
    "Dockerfile.server-agent",
    "Dockerfile.source-app",
    "README.md",
    "docker-compose.yml",
    "docker-compose.prod.yml",
    "docker-compose.two-site-demo.yml",
    "docker-compose.master.yml",
    "docker-compose.site.yml",
    "pyproject.toml",
]

INCLUDE_DIRS = [
    "backend",
    "endpoint_agent",
    "site_gateway",
    "server_agent",
    "source_app",
    "config",
    "data",
    "monitoring",
    "scripts",
    "tests",
    "models_cache",
]

EXCLUDE_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "node_modules",
    ".locks",
    "embeddings_output",
    "certs",
    "backups",
    ".cg_local_ipc",
    "agent_state",
    "source_state",
    "server_agent_state",
    "logs",
}

EXCLUDE_EXACT_NAMES = {".env", ".env.master", ".env.site-a", ".env.site-b", ".lab_pids.json"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".db", ".db-shm", ".db-wal", ".key", ".pem"}


def _should_skip(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDE_DIR_NAMES:
            return True
    if path.name in EXCLUDE_EXACT_NAMES:
        return True
    if path.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    return False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_bundle() -> Path:
    required = [
        PROJECT_ROOT / "backend" / "static" / "index.html",
        PROJECT_ROOT / "data" / "synthetic_docs.json",
        PROJECT_ROOT / "models_cache",
        PROJECT_ROOT / "config" / "two_site_inventory.json",
    ]
    for req in required:
        if not req.exists():
            raise FileNotFoundError(
                f"Required offline artifact missing: {req}. Run `python scripts/prepare_offline_bundle.py` first."
            )

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    file_count = 0

    with tarfile.open(ARCHIVE_PATH, "w:gz", compresslevel=6) as tar:
        for name in INCLUDE_ROOT_FILES:
            fp = PROJECT_ROOT / name
            if fp.is_file():
                tar.add(fp, arcname=f"ComputeGrid/{name}")
                file_count += 1

        for dname in INCLUDE_DIRS:
            root_dir = PROJECT_ROOT / dname
            if not root_dir.exists():
                continue
            for fp in sorted(root_dir.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(PROJECT_ROOT)
                if _should_skip(rel):
                    continue

                arcname = f"ComputeGrid/{rel.as_posix()}"
                if fp.suffix == ".sh":
                    raw_bytes = fp.read_bytes().replace(b"\r\n", b"\n")
                    info = tarfile.TarInfo(name=arcname)
                    info.size = len(raw_bytes)
                    info.mode = 0o755
                    tar.addfile(info, io.BytesIO(raw_bytes))
                else:
                    tar.add(fp, arcname=arcname)
                file_count += 1

    digest = _sha256_file(ARCHIVE_PATH)
    CHECKSUMS_PATH.write_text(f"{digest}  {ARCHIVE_PATH.name}\n", encoding="utf-8")

    size_mb = ARCHIVE_PATH.stat().st_size / (1024 * 1024)
    print(f"Created air-gapped ESXi bundle: {ARCHIVE_PATH} ({file_count} files, {size_mb:.2f} MB)")
    print(f"SHA-256: {digest} (saved to {CHECKSUMS_PATH})")
    return ARCHIVE_PATH


if __name__ == "__main__":
    build_bundle()
