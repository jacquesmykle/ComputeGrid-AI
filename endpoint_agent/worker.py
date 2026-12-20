"""Real local ONNX multilingual embedding worker (fastembed + intfloat/multilingual-e5-small).

Computes genuine 384-dim normalized vectors for Hebrew enterprise documents in
micro-batches of 2 with <1s cooperative preemption via threading.Event.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import numpy as np

logger = logging.getLogger("computegrid.worker")

MODEL_NAME = "intfloat/multilingual-e5-small"
MICRO_BATCH_SIZE = 2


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


class LocalEmbeddingWorker:
    """Thread-safe local ONNX embedding engine using fastembed (CPU-optimized, Hebrew-native)."""

    def __init__(
        self,
        cache_dir: str | Path,
        threads: int = 2,
        pacing_delay_ms: int = 0,
        preload: bool = False,
    ) -> None:
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.threads = max(1, int(threads))
        self.pacing_delay_ms = max(0, int(pacing_delay_ms))
        self._model: Any = None
        self._load_lock = threading.Lock()
        if preload:
            self._ensure_model()

    def _ensure_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            # Prevent ONNX Runtime / OpenMP thread oversubscription on single-host multi-worker runs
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
            )
            return self._model

    def embed_chunk(
        self,
        documents: list[dict[str, Any]],
        cancel_event: Optional[threading.Event] = None,
        cancel_triggered_at_ref: Optional[list[float]] = None,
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
            )

        model = self._ensure_model()
        all_vectors: list[np.ndarray] = []
        docs_done = 0
        dim = 384

        for start in range(0, len(documents), MICRO_BATCH_SIZE):
            if event.is_set():
                preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
                return self._build_result(
                    completed=False,
                    preempted=True,
                    vectors=all_vectors,
                    docs_done=docs_done,
                    dim=dim,
                    t_start=t_start,
                    preemption_latency_ms=preempt_ms,
                )

            batch = documents[start : start + MICRO_BATCH_SIZE]
            # E5 models expect the "passage: " prefix for document corpus embeddings
            passages = [
                f"passage: {doc.get('title', '')}. {doc.get('content', '')}".strip()
                for doc in batch
            ]
            embeddings = list(model.embed(passages))
            for vec in embeddings:
                arr = np.asarray(vec, dtype=np.float32)
                dim = int(arr.shape[0])
                all_vectors.append(arr)
            docs_done += len(embeddings)

            if event.is_set():
                preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
                return self._build_result(
                    completed=False,
                    preempted=True,
                    vectors=all_vectors,
                    docs_done=docs_done,
                    dim=dim,
                    t_start=t_start,
                    preemption_latency_ms=preempt_ms,
                )

            # Hardware profile pacing (e.g., older legacy CPU WS-06) using interruptible wait
            if self.pacing_delay_ms > 0:
                if event.wait(timeout=self.pacing_delay_ms / 1000.0):
                    preempt_ms = self._calc_preempt_ms(cancel_triggered_at_ref, t_start)
                    return self._build_result(
                        completed=False,
                        preempted=True,
                        vectors=all_vectors,
                        docs_done=docs_done,
                        dim=dim,
                        t_start=t_start,
                        preemption_latency_ms=preempt_ms,
                    )

        return self._build_result(
            completed=True,
            preempted=False,
            vectors=all_vectors,
            docs_done=docs_done,
            dim=dim,
            t_start=t_start,
            preemption_latency_ms=0.0,
        )

    @staticmethod
    def _calc_preempt_ms(cancel_triggered_at_ref: Optional[list[float]], fallback_t0: float) -> float:
        now = time.monotonic()
        t0 = cancel_triggered_at_ref[0] if cancel_triggered_at_ref else fallback_t0
        return round(max(1.0, (now - t0) * 1000.0), 2)

    @staticmethod
    def _build_result(
        *,
        completed: bool,
        preempted: bool,
        vectors: list[np.ndarray],
        docs_done: int,
        dim: int,
        t_start: float,
        preemption_latency_ms: float,
    ) -> ChunkExecutionResult:
        elapsed_ms = round((time.monotonic() - t_start) * 1000.0, 2)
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
        )
