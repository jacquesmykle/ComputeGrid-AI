"""End-to-end tests for all 6 workload families, unsafe/unsupported rejections, two-phase handshake & Server Agent."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app import database
from backend.app.config import PROJECT_ROOT, settings
from backend.app.engines.compute_engine import compute_engine
from backend.app.engines.policy_engine import policy_engine
from backend.app.main import app as master_app
from backend.app.models import Chunk, Node, Site, WorkloadDemand, WorkloadInput, WorkloadOutput, utcnow
from backend.app.ws_hub import ws_hub
from endpoint_agent.executors import MultiWorkloadExecutor, validate_task_input_item
from endpoint_agent.worker import LocalEmbeddingWorker
from server_agent.config import ServerAgentSettings
from server_agent.service import ServerAgentService
from source_app.app import create_source_app
from source_app.generators import generate_workload_items, verify_delivered_results

MODEL_CACHE = PROJECT_ROOT / "models_cache"


def test_all_six_workload_families_execute_and_match_reference_verifier() -> None:
    """Run all 7 registered executors (all 6 families) with novel run-nonce inputs & verify against reference."""
    emb_worker = LocalEmbeddingWorker(cache_dir=MODEL_CACHE, threads=2, preload=False)
    executor = MultiWorkloadExecutor(emb_worker)

    families = [
        ("rag_embeddings", 2),
        ("text_classification", 5),
        ("log_analytics", 4),
        ("media_transcode", 3),
        ("tabular_analytics", 4),
        ("ci_packaged_test", 2),
        ("numerical_simulation", 3),
    ]
    for task_type, cnt in families:
        items = generate_workload_items(task_type=task_type, item_count=cnt, run_nonce=f"TEST-NONCE-{task_type}")
        res = executor.execute_chunk(task_type=task_type, items=items)
        assert res.completed is True, f"{task_type} failed to complete"
        assert res.items_processed == cnt
        assert len(res.item_outputs) == cnt

        outputs_for_verify = [o.to_dict() for o in res.item_outputs]
        ver = verify_delivered_results(
            task_type=task_type,
            input_items=items,
            delivered_outputs=outputs_for_verify,
            model_cache_dir=str(MODEL_CACHE),
        )
        assert ver["verified"] is True, f"Reference verification failed for {task_type}: {ver}"

    # Verify strict input validator rejects doc_classification, shell injection, URLs, and arbitrary code!
    assert validate_task_input_item("doc_classification", {"item_id": "X"})[0] is False
    assert (
        validate_task_input_item("ci_packaged_test", {"item_id": "X", "suite": "math_suite", "shell": "ls"})[0] is False
    )
    assert (
        validate_task_input_item("media_transcode", {"item_id": "X", "image_b64": "a", "url": "https://evil.example"})[
            0
        ]
        is False
    )
    assert (
        validate_task_input_item("text_classification", {"item_id": "X", "text": "ok", "code": "import os"})[0] is False
    )


@pytest_asyncio.fixture
async def full_pipeline_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncGenerator[dict[str, Any], None]:
    monkeypatch.setattr(settings, "auth_mode", "enforced")
    monkeypatch.setattr(settings, "deployment_topology", "two_site_demo")
    monkeypatch.setattr(settings, "viewer_password", "v-pw")
    monkeypatch.setattr(settings, "operator_password", "o-pw")
    monkeypatch.setattr(settings, "admin_password", "a-pw")
    monkeypatch.setattr(settings, "endpoint_token", "ep-tok-secret")
    monkeypatch.setattr(settings, "gateway_tokens_json", json.dumps({"SITE-A": "gw-a-tok", "SITE-B": "gw-b-tok"}))
    monkeypatch.setattr(settings, "server_agent_tokens_json", json.dumps({"srv-agent-01": "sa-tok-secret"}))
    monkeypatch.setattr(settings, "lab_injectors_enabled", True)
    monkeypatch.setattr(settings, "embeddings_output_dir", str(tmp_path / "embeddings"))

    db_file = tmp_path / "master.db"
    eng = database.create_engine_for_url(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await database.init_db(eng)
    factory = async_sessionmaker(eng, expire_on_commit=False, class_=AsyncSession)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        async with factory() as s:
            yield s

    await ws_hub.clear_pending_commands()
    async with factory() as s:
        await policy_engine.get_state(s)
        await compute_engine.seed_lab_nodes(s, force_reset=True)
        now = utcnow()
        for sid in ("SITE-A", "SITE-B"):
            site = await s.get(Site, sid)
            if site:
                site.gateway_connected = True
                site.gateway_last_seen_at = now
                site.status = "connected"
        for n in (await s.execute(select(Node))).scalars().all():
            n.connected = True
            n.connection_state = "connected"
            n.last_heartbeat_at = now
            if n.active_faults_count == 0 and n.health_status != "unhealthy":
                n.health_status = "healthy"
            if n.policy_group == "compute_only" and n.health_status == "healthy":
                n.offer_active = True
                n.offer_expires_at = now + timedelta(seconds=120)
                n.offered_cpu_cores = n.enforceable_cpu_cores
                n.offered_ram_gb = 1.5
                n.operational_state = "compute_ready"
        await s.commit()

    master_app.dependency_overrides[database.get_db] = _override_db
    source_db = tmp_path / "source_app.db"
    src_app = create_source_app(db_path=source_db, source_token="src-tok-secret", model_cache_dir=str(MODEL_CACHE))

    master_client = httpx.AsyncClient(transport=httpx.ASGITransport(app=master_app), base_url="http://master")
    source_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=src_app),
        base_url="http://source",
        headers={"Authorization": "Bearer src-tok-secret"},
    )
    sa_cfg = ServerAgentSettings(
        server_agent_id="srv-agent-01",
        source_app_id="enterprise-batch-app-01",
        master_url="http://master",
        server_agent_token="sa-tok-secret",
        source_app_url="http://source",
        source_app_token="src-tok-secret",
        state_db_path=str(tmp_path / "server_agent.db"),
        allowed_sites="SITE-A,SITE-B",
        min_items_to_offload=2,
    )
    sa_svc = ServerAgentService(sa_cfg)

    yield {
        "factory": factory,
        "master_client": master_client,
        "source_client": source_client,
        "sa_svc": sa_svc,
        "source_db": source_db,
    }

    await master_client.aclose()
    await source_client.aclose()
    master_app.dependency_overrides.clear()
    await eng.dispose()


@pytest.mark.asyncio
async def test_two_phase_assignment_handshake_and_no_summary_compat_placeholder(
    full_pipeline_env: dict[str, Any],
) -> None:
    factory = full_pipeline_env["factory"]
    async with factory() as s:
        items = generate_workload_items(task_type="tabular_analytics", item_count=4, run_nonce="TWOPHASE-1")
        job, verdict = await compute_engine.create_job(
            s,
            title="בדיקת Two-Phase",
            goal_text_he="עיבוד טבלאי",
            task_type="tabular_analytics",
            doc_count=4,
            custom_items=items,
            chunk_size=4,
            deadline_sec=60,
        )
        assert job is not None and verdict["approved"] is True
        chunk = (await s.execute(select(Chunk).where(Chunk.job_id == job.id))).scalar_one()
        assert chunk.status == "assigned"
        # Phase 1: input_released_at MUST be None until verified acceptance ACK arrives!
        assert chunk.input_released_at is None

        # Summary-only completion with empty item_outputs MUST be rejected (no summary_compat fallback!)
        bad_comp = await compute_engine.complete_chunk(
            s,
            job.id,
            chunk.id,
            node_id=chunk.assigned_node_id or "",
            attempt_id=chunk.current_attempt_id,
            lease_id=chunk.lease_id,
            docs_processed=4,
            embedding_dim=0,
            avg_vector_norm=0.0,
            processing_time_ms=50.0,
            doc_outputs=[],
            item_outputs=[],
        )
        assert bad_comp["accepted"] is False
        assert bad_comp["reason"] == "invalid_or_missing_item_outputs"

        # Phase 2: send verified ACK -> input_released_at populated!
        ack_res = await compute_engine.acknowledge_assignment(
            s,
            job.id,
            chunk.id,
            node_id=chunk.assigned_node_id or "",
            attempt_id=chunk.current_attempt_id,
            lease_id=chunk.lease_id,
            accepted=True,
        )
        assert ack_res["ok"] is True and ack_res["accepted"] is True
        await s.refresh(chunk)
        assert chunk.input_released_at is not None


@pytest.mark.asyncio
async def test_server_agent_end_to_end_offload_idempotent_delivery_and_retention_purge(
    full_pipeline_env: dict[str, Any],
) -> None:
    factory = full_pipeline_env["factory"]
    master_client: httpx.AsyncClient = full_pipeline_env["master_client"]
    source_client: httpx.AsyncClient = full_pipeline_env["source_client"]
    sa_svc: ServerAgentService = full_pipeline_env["sa_svc"]
    source_db: Path = full_pipeline_env["source_db"]

    sa_master_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=master_app),
        base_url="http://master",
        headers={"Authorization": "Bearer sa-tok-secret", "X-CG-Agent-Id": "srv-agent-01"},
    )
    try:
        # 1. Enqueue 3 jobs on isolated source_app: eligible offload, restricted reject, tiny local-keep
        r_ok = await source_client.post(
            "/api/source/jobs",
            json={
                "title": "Tabular Batch",
                "task_type": "tabular_analytics",
                "item_count": 4,
                "data_label": "internal",
                "permitted_sites": ["SITE-A"],
            },
        )
        assert r_ok.status_code == 200
        ext_ok = r_ok.json()["job"]["external_job_id"]

        r_restr = await source_client.post(
            "/api/source/jobs",
            json={
                "title": "Restricted Batch",
                "task_type": "text_classification",
                "item_count": 4,
                "data_label": "restricted",
                "permitted_sites": ["SITE-A"],
            },
        )
        ext_restr = r_restr.json()["job"]["external_job_id"]

        r_tiny = await source_client.post(
            "/api/source/jobs",
            json={
                "title": "Tiny Batch",
                "task_type": "text_classification",
                "item_count": 1,
                "data_label": "internal",
                "permitted_sites": ["SITE-A"],
            },
        )
        ext_tiny = r_tiny.json()["job"]["external_job_id"]

        r_empty = await source_client.post(
            "/api/source/jobs",
            json={
                "title": "Empty Site Intersection Batch",
                "task_type": "text_classification",
                "item_count": 4,
                "data_label": "internal",
                "permitted_sites": ["SITE-NONEXISTENT"],
            },
        )
        ext_empty = r_empty.json()["job"]["external_job_id"]

        # 2. First Server Agent poll -> discovers, offloads eligible, keeps restricted & tiny local, rejects empty intersection!
        s1 = await sa_svc.poll_once(sa_master_client, source_client)
        assert s1["offloaded"] == 1

        restr_job = (await source_client.get(f"/api/source/jobs/{ext_restr}")).json()
        assert restr_job["status"] == "kept_local"
        assert restr_job["decision_reason_code"] == "DATA_CLASSIFICATION_RESTRICTED_LOCAL_ONLY"
        assert (await source_client.get(f"/api/source/jobs/{ext_empty}")).json()["status"] == "rejected"
        assert (await source_client.get(f"/api/source/jobs/{ext_tiny}")).json()["status"] == "kept_local"
        ok_state = (await source_client.get(f"/api/source/jobs/{ext_ok}")).json()
        assert ok_state["status"] == "offloaded"
        demand_id = ok_state["demand_id"]
        job_id = ok_state["master_job_id"]

        # 3. Execute real chunk with MultiWorkloadExecutor & submit via complete_chunk
        executor = MultiWorkloadExecutor(LocalEmbeddingWorker(cache_dir=MODEL_CACHE, preload=False))
        async with factory() as sess:
            chunks = list((await sess.execute(select(Chunk).where(Chunk.job_id == job_id))).scalars().all())
            assert len(chunks) >= 1
            for ch in chunks:
                assert ch.assigned_site_id == "SITE-A"
                job_row = await sess.get(database.Base.metadata.tables["jobs"] if False else WorkloadDemand, demand_id)
                assert job_row is not None
                inp_rows = list(
                    (
                        await sess.execute(
                            select(WorkloadInput)
                            .where(WorkloadInput.job_id == job_id)
                            .order_by(WorkloadInput.item_index.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                chunk_items = [json.loads(r.payload_json) for r in inp_rows]
                res = executor.execute_chunk(task_type="tabular_analytics", items=chunk_items)
                comp = await compute_engine.complete_chunk(
                    sess,
                    job_id,
                    ch.id,
                    node_id=ch.assigned_node_id or "WS-01",
                    attempt_id=ch.current_attempt_id,
                    lease_id=ch.lease_id,
                    task_type="tabular_analytics",
                    executor_version=res.executor_version,
                    docs_processed=res.items_processed,
                    embedding_dim=0,
                    avg_vector_norm=0.0,
                    processing_time_ms=res.processing_time_ms,
                    item_outputs=[o.to_dict() for o in res.item_outputs],
                )
                assert comp["accepted"] is True

        # 4. Second Server Agent poll -> delivers outputs to source_app AND sends ACK to Master!
        s2 = await sa_svc.poll_once(sa_master_client, source_client)
        assert s2["delivered"] == 1
        assert s2["acked"] == 1

        # 5. Simulate source_app restart (fresh app instance over same durable SQLite DB) + duplicate delivery replay!
        restarted_src_app = create_source_app(
            db_path=source_db, source_token="src-tok-secret", model_cache_dir=str(MODEL_CACHE)
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=restarted_src_app),
            base_url="http://source",
            headers={"Authorization": "Bearer src-tok-secret"},
        ) as src2:
            final_src = (await src2.get(f"/api/source/jobs/{ext_ok}")).json()
            assert final_src["status"] == "completed"
            assert (final_src.get("verification") or {}).get("verified") is True
            assert final_src["integration_count"] == 1

            # Replay exact same delivery key -> idempotent single logical integration (count MUST stay 1!)
            replay = await src2.post(
                f"/api/source/jobs/{ext_ok}/results",
                json={
                    "delivery_idempotency_key": final_src["last_delivery_key"],
                    "demand_id": demand_id,
                    "master_job_id": job_id,
                    "result_digest": final_src["result_digest"],
                    "outputs": [],
                },
            )
            assert replay.status_code == 200
            assert replay.json()["duplicate_delivery_ignored"] is True
            assert replay.json()["integration_count"] == 1

        # 6. Verify Master acknowledged demand & purged transient WorkloadInput rows per retention_policy!
        async with factory() as sess:
            dem = await sess.get(WorkloadDemand, demand_id)
            assert dem is not None and dem.status == "acknowledged"
            rem_inputs = list(
                (await sess.execute(select(WorkloadInput).where(WorkloadInput.job_id == job_id))).scalars().all()
            )
            assert len(rem_inputs) == 0
            outs = list(
                (await sess.execute(select(WorkloadOutput).where(WorkloadOutput.job_id == job_id))).scalars().all()
            )
            assert len(outs) == 4
    finally:
        await sa_master_client.aclose()
        _ = master_client
