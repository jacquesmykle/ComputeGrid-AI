"""Shared pytest fixtures providing isolated SQLite WAL databases and deterministic test settings."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.config import settings
from backend.app.database import create_engine_for_url, init_db
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.energy_engine import energy_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.ws_hub import ws_hub


@pytest_asyncio.fixture
async def db_session_factory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    db_file = tmp_path / "test_computegrid.db"
    embed_dir = tmp_path / "embeddings_output"
    monkeypatch.setattr(settings, "embeddings_output_dir", str(embed_dir))
    monkeypatch.setattr(settings, "deployment_topology", "local_native")
    monkeypatch.setattr(settings, "allow_real_os_sleep", False)
    monkeypatch.setattr(settings, "allow_real_os_shutdown", False)

    eng = create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await init_db(eng)
    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)

    energy_engine.reset_counters()
    compute_engine.set_orchestrator_callback(None)
    await ws_hub.clear_pending_commands()

    async with factory() as session:
        await policy_engine.get_state(session)
        await compute_engine.seed_lab_nodes(session, force_reset=True)

    yield factory

    compute_engine.set_orchestrator_callback(None)
    await ws_hub.clear_pending_commands()
    await eng.dispose()


@pytest_asyncio.fixture
async def db_session(db_session_factory: async_sessionmaker[AsyncSession]) -> AsyncGenerator[AsyncSession, None]:
    async with db_session_factory() as session:
        yield session
