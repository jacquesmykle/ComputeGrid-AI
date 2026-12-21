"""Real local ONNX multilingual embedding worker (fastembed + intfloat/multilingual-e5-small).

Computes genuine 384-dim normalized vectors for Hebrew enterprise documents in
micro-batches of 2 with <1s cooperative preemption via threading.Event,
separate cold-start vs warm timing, strict offline model verification, and
per-document output return so the Master can commit micro-batches durably.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger("computegrid.worker")

MODEL_NAME = "intfloat/multilingual-e5-small"
MICRO_BATCH_SIZE = 2


class OfflineModelMissingError(RuntimeError):
    """Raised when OFFLINE_STRICT=true and cached ONNX weights are absent."""


@dataclass
class DocumentEmbeddingOutput:
    doc_id: str
    embedding_dim: int
    vector_norm: float
    vector_checksum: str
    vector: list[float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "embedding_dim": self.embedding_dim,
            "vector_norm": self.vector_norm,
            "vector_checksum": self.vector_checksum,
            "vector": self.vector,
        }


@dataclass
class ChunkExecutionResult:
    completed: bool
    preempted: bool
    docs_processed: int
    embedding_dim: int
    avg_vector_norm: float
    processing_time_ms: float
    preemption_latency_ms: float
    vector_checksum: str
    model_load_ms: float = 0.0
    inference_ms: float = 0.0
    cold_start: bool = False
    cancel_reason: str | None = None
    doc_outputs: list[DocumentEmbeddingOutput] = field(default_factory=list)


def has_cached_onnx_model(cache_dir: Path) -> bool:
    if not cache_dir.exists():
        return False
    for fp in cache_dir.rglob("*.onnx"):
        if fp.is_file() and fp.stat().st_size > 1024:
            return True
    return False


class LocalEmbeddingWorker:
    """Thread-safe local ONNX embedding engine using fastembed (CPU-optimized, Hebrew-native)."""

    def __init__(
        self,
        cache_dir: str | Path,
        threads: int = 2,
        pacing_delay_ms: int = 0,
        fixture_pacing_enabled: bool = False,
        offline_strict: bool = False,
        preload: bool = False,
        model_load_delay_sec: float = 0.0,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.threads = max(1, int(threads))
        # Fixture pacing is strictly opt-in / labeled and disabled for measured performance trials
        self.pacing_delay_ms = max(0, int(pacing_delay_ms)) if fixture_pacing_enabled else 0
        self.fixture_pacing_enabled = fixture_pacing_enabled
        self.offline_strict = offline_strict
        self.model_load_delay_sec = max(0.0, float(model_load_delay_sec))
        self._model: Any = None
        self._load_lock = threading.Lock()
        if preload:
            self._ensure_model()

    @property
    def is_model_loaded(self) -> bool:
        return self._model is not None

    def ensure_loaded(self, cancel_event: threading.Event | None = None) -> tuple[Any, float, bool]:
        """Public wrapper to load or verify local ONNX model weights."""
        return self._ensure_model(cancel_event=cancel_event)

    def _ensure_model(self, cancel_event: threading.Event | None = None) -> tuple[Any, float, bool]:
        if self._model is not None:
            return self._model, 0.0, False

        t0 = time.monotonic()
        # Optional cancellable pre-load wait (used in delayed-model-load failure & cold-start tests)
        if self.model_load_delay_sec > 0.0:
            ev = cancel_event or threading.Event()
            if ev.wait(timeout=self.model_load_delay_sec):
                return None, round((time.monotonic() - t0) * 1000.0, 2), True

        if cancel_event and cancel_event.is_set():
            return None, round((time.monotonic() - t0) * 1000.0, 2), True

        with self._load_lock:
            if self._model is not None:
                return self._model, 0.0, False

            if self.offline_strict and not has_cached_onnx_model(self.cache_dir):
                raise OfflineModelMissingError(
                    f"OFFLINE_STRICT enabled but cached ONNX model weights not found in {self.cache_dir}. "
                    "Run `python scripts/prepare_offline_bundle.py` while connected first."
                )

            if self.offline_strict:
                os.environ["HF_HUB_OFFLINE"] = "1"
                os.environ["TRANSFORMERS_OFFLINE"] = "1"

            os.environ.setdefault("OMP_NUM_THREADS", str(self.threads))
            os.environ.setdefault("OPENBLAS_NUM_THREADS", str(self.threads))

            from fastembed import TextEmbedding
            from fastembed.common.model_description import ModelSource, PoolingType

            supported_names = {m["model"] for m in TextEmbedding.list_supported_models()}
            if MODEL_NAME not in supported_names:
                TextEmbedding.add_custom_model(
                    model=MODEL_NAME,
                    pooling=PoolingType.MEAN,
                    normalization=True,
                    sources=ModelSource(hf="Xenova/multilingual-e5-small"),
                    dim=384,
                    model_file="onnx/model_quantized.onnx",
                    description="Multilingual E5 Small (quantized ONNX, CPU-optimized, native Hebrew, 384-dim)",
                    license="mit",
                    size_in_gb=0.118,
                )

            logger.info("Loading local ONNX model %s (threads=%d, cache=%s)", MODEL_NAME, self.threads, self.cache_dir)
            self._model = TextEmbedding(
                model_name=MODEL_NAME,
                cache_dir=str(self.cache_dir),
                threads=self.threads,
                local_files_only=self.offline_strict,
            )
            load_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return self._model, load_ms, True

    def embed_chunk(
        self,
        documents: list[dict[str, Any]],
        cancel_event: threading.Event | None = None,
        cancel_triggered_at_ref: list[float] | None = None,
        cancel_reason_ref: list[str] | None = None,
    ) -> ChunkExecutionResult:
        """Compute real 384-dim embeddings in 2-doc micro-batches, checking preemption between batches."""
        t_start = time.monotonic()
        event = cancel_event or threading.Event()
        if event.is_set():
            preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
            return ChunkExecutionResult(
                completed=False,
                preempted=True,
                docs_processed=0,
                embedding_dim=384,
                avg_vector_norm=0.0,
                processing_time_ms=round((time.monotonic() - t_start) * 1000.0, 2),
                preemption_latency_ms=preempt_ms,
                vector_checksum="",
                cancel_reason=cancel_reason_ref[0] if cancel_reason_ref else "CANCELLED_BEFORE_START",
            )

        model, load_ms, cold_start = self._ensure_model(cancel_event=event)
        if model is None or event.is_set():
            preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
            return ChunkExecutionResult(
                completed=False,
                preempted=True,
                docs_processed=0,
                embedding_dim=384,
                avg_vector_norm=0.0,
                processing_time_ms=round((time.monotonic() - t_start) * 1000.0, 2),
                preemption_latency_ms=preempt_ms,
                vector_checksum="",
                model_load_ms=load_ms,
                inference_ms=0.0,
                cold_start=cold_start,
                cancel_reason=cancel_reason_ref[0] if cancel_reason_ref else "CANCELLED_DURING_MODEL_LOAD",
            )

        t_inf_start = time.monotonic()
        all_vectors: list[np.ndarray] = []
        doc_outputs: list[DocumentEmbeddingOutput] = []
        docs_done = 0
        dim = 384

        for start in range(0, len(documents), MICRO_BATCH_SIZE):
            if event.is_set():
                preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
                return self._build_result(
                    completed=False,
                    preempted=True,
                    vectors=all_vectors,
                    doc_outputs=doc_outputs,
                    docs_done=docs_done,
                    dim=dim,
                    t_start=t_start,
                    t_inf_start=t_inf_start,
                    model_load_ms=load_ms,
                    cold_start=cold_start,
                    preemption_latency_ms=preempt_ms,
                    cancel_reason=cancel_reason_ref[0] if cancel_reason_ref else "PREEMPTED",
                )

            batch = documents[start : start + MICRO_BATCH_SIZE]
            passages = [f"passage: {doc.get('title', '')}. {doc.get('content', '')}".strip() for doc in batch]
            embeddings = list(model.embed(passages))
            for doc, vec in zip(batch, embeddings, strict=False):
                arr = np.asarray(vec, dtype=np.float32)
                dim = int(arr.shape[0])
                norm = float(np.linalg.norm(arr))
                doc_chk = hashlib.sha256(arr.tobytes()).hexdigest()[:16]
                all_vectors.append(arr)
                doc_outputs.append(
                    DocumentEmbeddingOutput(
                        doc_id=str(doc.get("doc_id", f"DOC-{docs_done + 1:04d}")),
                        embedding_dim=dim,
                        vector_norm=round(norm, 4),
                        vector_checksum=doc_chk,
                        vector=[round(float(x), 6) for x in arr.tolist()],
                    )
                )
            docs_done += len(embeddings)

            if event.is_set():
                preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
                return self._build_result(
                    completed=False,
                    preempted=True,
                    vectors=all_vectors,
                    doc_outputs=doc_outputs,
                    docs_done=docs_done,
                    dim=dim,
                    t_start=t_start,
                    t_inf_start=t_inf_start,
                    model_load_ms=load_ms,
                    cold_start=cold_start,
                    preemption_latency_ms=preempt_ms,
                    cancel_reason=cancel_reason_ref[0] if cancel_reason_ref else "PREEMPTED",
                )

            if self.pacing_delay_ms > 0:
                if event.wait(timeout=self.pacing_delay_ms / 1000.0):
                    preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
                    return self._build_result(
                        completed=False,
                        preempted=True,
                        vectors=all_vectors,
                        doc_outputs=doc_outputs,
                        docs_done=docs_done,
                        dim=dim,
                        t_start=t_start,
                        t_inf_start=t_inf_start,
                        model_load_ms=load_ms,
                        cold_start=cold_start,
                        preemption_latency_ms=preempt_ms,
                        cancel_reason=cancel_reason_ref[0] if cancel_reason_ref else "PREEMPTED",
                    )

        return self._build_result(
            completed=True,
            preempted=False,
            vectors=all_vectors,
            doc_outputs=doc_outputs,
            docs_done=docs_done,
            dim=dim,
            t_start=t_start,
            t_inf_start=t_inf_start,
            model_load_ms=load_ms,
            cold_start=cold_start,
            preemption_latency_ms=0.0,
            cancel_reason=None,
        )

    @staticmethod
    def _calc_preempt_ms(cancel_triggered_at_ref: list[float] | None, fallback_t0: float) -> float:
        now = time.monotonic()
        t0 = cancel_triggered_at_ref[0] if cancel_triggered_at_ref else fallback_t0
        return round(max(0.5, (now - t0) * 1000.0), 2)

    @staticmethod
    def _build_result(
        *,
        completed: bool,
        preempted: bool,
        vectors: list[np.ndarray],
        doc_outputs: list[DocumentEmbeddingOutput],
        docs_done: int,
        dim: int,
        t_start: float,
        t_inf_start: float,
        model_load_ms: float,
        cold_start: bool,
        preemption_latency_ms: float,
        cancel_reason: str | None,
    ) -> ChunkExecutionResult:
        now = time.monotonic()
        elapsed_ms = round((now - t_start) * 1000.0, 2)
        inf_ms = round((now - t_inf_start) * 1000.0, 2)
        if vectors:
            stacked = np.vstack(vectors)
            norms = np.linalg.norm(stacked, axis=1)
            avg_norm = float(np.mean(norms))
            checksum = hashlib.sha256(stacked.tobytes()).hexdigest()[:16]
        else:
            avg_norm = 0.0
            checksum = ""
        return ChunkExecutionResult(
            completed=completed,
            preempted=preempted,
            docs_processed=docs_done,
            embedding_dim=dim,
            avg_vector_norm=round(avg_norm, 4),
            processing_time_ms=elapsed_ms,
            preemption_latency_ms=preemption_latency_ms,
            vector_checksum=checksum,
            model_load_ms=model_load_ms,
            inference_ms=inf_ms,
            cold_start=cold_start,
            cancel_reason=cancel_reason,
            doc_outputs=doc_outputs,
        )
