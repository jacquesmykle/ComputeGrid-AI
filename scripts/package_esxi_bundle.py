"""Build a single-file air-gapped transfer archive for VMware ESXi deployment.

Packages source code, pre-built `backend/static/` RTL dashboard, `data/synthetic_docs.json`,
and pre-cached ONNX weights (`models_cache/`) into `dist/computegrid_esxi_bundle.tar.gz`.
Normalizes shell scripts (`scripts/*.sh`) to LF line endings so they execute cleanly on Ubuntu,
and strictly excludes `.env`, `.venv/`, `node_modules/`, `*.db*`, `logs/`, and caches.
"""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIST_DIR = PROJECT_ROOT / "dist"
ARCHIVE_PATH = DIST_DIR / "computegrid_esxi_bundle.tar.gz"

INCLUDE_ROOT_FILES = [
    ".dockerignore",
    ".env.example",
    ".gitignore",
    "Caddyfile",
    "DEPLOY_ESXI_GUIDE.md",
    "Dockerfile.agent",
    "Dockerfile.backend",
    "README.md",
    "docker-compose.prod.yml",
    "docker-compose.yml",
    "pyproject.toml",
]

INCLUDE_DIRS = [
    "backend",
    "endpoint_agent",
    "config",
    "data",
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
}

EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".db", ".db-shm", ".db-wal"}


def _should_skip(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDE_DIR_NAMES:
            return True
    if path.name == ".env" or path.name == ".lab_pids.json":
        return True
    if path.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    return False


def build_bundle() -> Path:
    required = [
        PROJECT_ROOT / "backend" / "static" / "index.html",
        PROJECT_ROOT / "data" / "synthetic_docs.json",
        PROJECT_ROOT / "models_cache",
    ]
    for req in required:
        if not req.exists():
            raise FileNotFoundError(
                f"Required offline artifact missing: {req}. Run `python scripts/prepare_offline_bundle.py` first."
            )

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    file_count = 0

    with tarfile.open(ARCHIVE_PATH, "w:gz", compresslevel=6) as tar:
        # Root files
        for name in INCLUDE_ROOT_FILES:
            fp = PROJECT_ROOT / name
            if fp.is_file():
                tar.add(fp, arcname=f"ComputeGrid/{name}")
                file_count += 1

        # Directories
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
                    # Normalize CRLF -> LF and set executable bit for Ubuntu
                    raw_bytes = fp.read_bytes().replace(b"\r\n", b"\n")
                    info = tarfile.TarInfo(name=arcname)
                    info.size = len(raw_bytes)
                    info.mode = 0o755
                    tar.addfile(info, io.BytesIO(raw_bytes))
                else:
                    tar.add(fp, arcname=arcname)
                file_count += 1

    size_mb = ARCHIVE_PATH.stat().st_size / (1024 * 1024)
    print(f"Created air-gapped ESXi bundle: {ARCHIVE_PATH} ({file_count} files, {size_mb:.2f} MB)")
    print("\nDeploy to your ESXi Ubuntu VM in 2 commands:")
    print(f"  scp {ARCHIVE_PATH} <user>@<vm-ip>:~/")
    print(
        "  ssh <user>@<vm-ip> 'tar -xzf computegrid_esxi_bundle.tar.gz && cd ComputeGrid && bash scripts/start_vm_docker.sh'"
    )
    return ARCHIVE_PATH


if __name__ == "__main__":
    build_bundle()
