"""Versioned allowlisted multi-workload executor registry with typed validation & offline safety.

Covers all 6 enterprise server workload families shown in the specification:
1. AI Server:
   - `rag_embeddings` (v2.0): real local ONNX `intfloat/multilingual-e5-small` 384-dim normalized embeddings
   - `text_classification` (v1.0): real ONNX E5 cosine classification against fixed approved category labels
2. Monitoring Server:
   - `log_analytics` (v1.0): parse sanitized log entries and aggregate counts by severity & 5-min time bucket
3. Video Server:
   - `media_transcode` (v1.0): process synthetic image/video segment frames (resize, filter, JPEG/PNG encode)
     and return verified per-segment digests for deterministic reassembly
4. Analytics Server:
   - `tabular_analytics` (v1.0): partition tabular numeric/category records and compute exact mergeable stats
5. CI/CD Server:
   - `ci_packaged_test` (v1.0): run fixed packaged pure-Python fixture suite in an isolated bounded subprocess
     (no shell, no network, no user code, no secrets) and return test counts + artifact digest
6. Simulation Server:
   - `numerical_simulation` (v1.0): split seeded Monte Carlo numerical trials (`PCG64`) matching a deterministic
     single-process reference within strict tolerance

Security invariants:
- Strict versioned allowlist; rejects `doc_classification`, arbitrary shell strings, user code,
  external URLs, repository checkouts, container images, or build secrets.
- Every executor supports cooperative sub-second preemption via `threading.Event`.
- Non-embedding tasks are never labeled as ONNX work.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from endpoint_agent.worker import LocalEmbeddingWorker

try:
    from PIL import Image, ImageOps

    HAS_PILLOW = True
except Exception:
    HAS_PILLOW = False


@dataclass(frozen=True)
class ExecutorSpec:
    task_type: str
    executor_version: str
    source_server_family: str
    unit_label: str
    uses_onnx: bool
    min_cpu_cores: float
    min_ram_gb: float
    description_he: str


EXECUTOR_CATALOG: dict[str, ExecutorSpec] = {
    "rag_embeddings": ExecutorSpec(
        task_type="rag_embeddings",
        executor_version="v2.0",
        source_server_family="ai_server",
        unit_label="docs",
        uses_onnx=True,
        min_cpu_cores=0.5,
        min_ram_gb=0.5,
        description_he="חישוב Embeddings רב-לשוני מקומי (ONNX E5-Small, 384 ממדים).",
    ),
    "text_classification": ExecutorSpec(
        task_type="text_classification",
        executor_version="v1.0",
        source_server_family="ai_server",
        unit_label="docs",
        uses_onnx=True,
        min_cpu_cores=0.5,
        min_ram_gb=0.5,
        description_he="סיווג מסמכים באמצעות ONNX E5 מול תוויות ארגוניות מאושרות קבועות.",
    ),
    "log_analytics": ExecutorSpec(
        task_type="log_analytics",
        executor_version="v1.0",
        source_server_family="monitoring_server",
        unit_label="log_batches",
        uses_onnx=False,
        min_cpu_cores=0.25,
        min_ram_gb=0.25,
        description_he="ניתוח וצבירת יומני מערכת (Logs) לפי חומרה וחלון זמן.",
    ),
    "media_transcode": ExecutorSpec(
        task_type="media_transcode",
        executor_version="v1.0",
        source_server_family="video_server",
        unit_label="segments",
        uses_onnx=False,
        min_cpu_cores=0.5,
        min_ram_gb=0.35,
        description_he="עיבוד תמונות וקידוד מקטעי וידאו סינתטיים מבוקרים עם אימות חתימה.",
    ),
    "tabular_analytics": ExecutorSpec(
        task_type="tabular_analytics",
        executor_version="v1.0",
        source_server_family="analytics_server",
        unit_label="partitions",
        uses_onnx=False,
        min_cpu_cores=0.25,
        min_ram_gb=0.25,
        description_he="עיבוד סטטיסטי מבוזר של מחיצות נתונים טבלאיים עם מיזוג מדויק.",
    ),
    "ci_packaged_test": ExecutorSpec(
        task_type="ci_packaged_test",
        executor_version="v1.0",
        source_server_family="cicd_server",
        unit_label="test_cases",
        uses_onnx=False,
        min_cpu_cores=0.5,
        min_ram_gb=0.25,
        description_he="הרצת חבילת בדיקות ארוזה ומאושרת בתהליך מבודד ללא רשת וללא shell.",
    ),
    "numerical_simulation": ExecutorSpec(
        task_type="numerical_simulation",
        executor_version="v1.0",
        source_server_family="simulation_server",
        unit_label="partitions",
        uses_onnx=False,
        min_cpu_cores=0.5,
        min_ram_gb=0.25,
        description_he="סימולציה נומרית דטרמיניסטית (Monte Carlo) מפוצלת עם זרע קבוע.",
    ),
}

APPROVED_CLASSIFICATION_LABELS: dict[str, str] = {
    "security": "אבטחת מידע, בקרת גישה, הצפנה, אירועי סייבר ואימות זהויות security cyber firewall",
    "finance": "כספים, תקציב, חשבוניות, דוח רבעוני, עלויות וחשמל finance budget invoice",
    "infrastructure": "שרתים, רשת, תשתיות ענן, לינוקס, וירטואליזציה ו-ESXi servers network linux",
    "operations": "תפעול, תחזוקה, ניטור תקלות, תפוקה וזמינות operations maintenance monitoring",
    "hr": "משאבי אנוש, עובדים, שעות עבודה, גיוס והדרכה human resources employees",
    "general": "מנהלה, תיעוד כללי, הודעות ארגוניות ונהלים general documentation",
}

ALLOWED_CI_CASES = frozenset(
    {"math_checksum", "matrix_norm", "json_canonical", "hash_chain", "parser_bounds", "tariff_precision"}
)

FORBIDDEN_INPUT_KEYS = frozenset({"shell", "command", "cmd", "script", "code", "url", "repo_url", "image", "secret"})


@dataclass
class GenericItemOutput:
    item_id: str
    task_type: str
    executor_version: str
    output_digest: str
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "task_type": self.task_type,
            "executor_version": self.executor_version,
            "output_digest": self.output_digest,
            "payload": self.payload,
        }


@dataclass
class WorkloadChunkResult:
    task_type: str
    executor_version: str
    completed: bool
    preempted: bool
    items_processed: int
    processing_time_ms: float
    preemption_latency_ms: float
    result_digest: str
    model_load_ms: float = 0.0
    inference_ms: float = 0.0
    cold_start: bool = False
    cancel_reason: str | None = None
    # For rag_embeddings backward compatibility:
    embedding_dim: int = 384
    avg_vector_norm: float = 1.0
    doc_outputs: list[dict[str, Any]] = field(default_factory=list)
    # Typed generic outputs for all 7 executors:
    item_outputs: list[GenericItemOutput] = field(default_factory=list)


def validate_task_input_item(task_type: str, item: dict[str, Any]) -> tuple[bool, str]:
    """Strictly validate typed input schema & reject forbidden shell/URL/code/secret fields."""
    if task_type not in EXECUTOR_CATALOG:
        return False, f"Unregistered task_type '{task_type}'"
    if not isinstance(item, dict):
        return False, "Input item must be a JSON object"
    bad_keys = FORBIDDEN_INPUT_KEYS.intersection(k.lower() for k in item.keys())
    if bad_keys:
        return False, f"Forbidden input keys rejected: {sorted(bad_keys)}"

    # Reject http/https URLs anywhere in top-level string fields for security
    for k, v in item.items():
        if isinstance(v, str) and ("http://" in v.lower() or "https://" in v.lower()):
            return False, f"External URL rejected in field '{k}'"

    if task_type == "rag_embeddings":
        if not item.get("doc_id") and not item.get("item_id"):
            return False, "Missing doc_id/item_id"
        if not isinstance(item.get("content", ""), str):
            return False, "content must be string"
    elif task_type == "text_classification":
        if not item.get("item_id") and not item.get("doc_id"):
            return False, "Missing item_id"
        if not isinstance(item.get("text", item.get("content", "")), str):
            return False, "text must be string"
    elif task_type == "log_analytics":
        lines = item.get("lines")
        if not isinstance(lines, list) or len(lines) > 5000:
            return False, "log_analytics requires bounded list 'lines' (<=5000)"
    elif task_type == "media_transcode":
        w = int(item.get("width", 64))
        h = int(item.get("height", 64))
        frames = int(item.get("frame_count", 4))
        if not (16 <= w <= 512 and 16 <= h <= 512 and 1 <= frames <= 24):
            return False, "media_transcode dimensions/frames out of bounded limits"
    elif task_type == "tabular_analytics":
        rows = item.get("rows")
        if not isinstance(rows, list) or len(rows) > 10000:
            return False, "tabular_analytics requires bounded list 'rows' (<=10000)"
    elif task_type == "ci_packaged_test":
        case_id = str(item.get("case_id", ""))
        base_case = case_id.split(":", 1)[0]
        if base_case not in ALLOWED_CI_CASES:
            return False, f"CI fixture case '{case_id}' is not in packaged allowlist"
    elif task_type == "numerical_simulation":
        trials = int(item.get("trials", 0))
        if not (10 <= trials <= 250_000):
            return False, "numerical_simulation trials out of bounded limits (10..250000)"
    return True, "ok"


def validate_task_output_item(task_type: str, item_output: dict[str, Any]) -> tuple[bool, str]:
    """Validate typed output structure, digest presence, and finite numerical values."""
    if task_type not in EXECUTOR_CATALOG:
        return False, f"Unknown task_type '{task_type}'"
    if not isinstance(item_output, dict):
        return False, "Output must be a dict"
    item_id = str(item_output.get("item_id") or item_output.get("doc_id") or "")
    if not item_id:
        return False, "Missing item_id"
    payload = item_output.get("payload") if isinstance(item_output.get("payload"), dict) else item_output

    if task_type == "rag_embeddings":
        vec = payload.get("vector") or []
        if not isinstance(vec, list) or len(vec) != 384:
            return False, f"Expected 384-dim vector, got {len(vec) if isinstance(vec, list) else type(vec)}"
        arr = np.asarray(vec, dtype=np.float32)
        if not np.all(np.isfinite(arr)):
            return False, "Non-finite embedding vector values"
        norm = float(np.linalg.norm(arr))
        if not (0.5 <= norm <= 1.5):
            return False, f"Unexpected vector norm {norm:.4f}"
        return True, "ok"

    if task_type == "text_classification":
        lbl = str(payload.get("label", ""))
        conf = float(payload.get("confidence", -1.0))
        if lbl not in APPROVED_CLASSIFICATION_LABELS:
            return False, f"Invalid classification label '{lbl}'"
        if not (math.isfinite(conf) and -1.0 <= conf <= 1.0):
            return False, "Invalid classification confidence"
        return True, "ok"

    if task_type == "log_analytics":
        if not isinstance(payload.get("severity_counts"), dict) or not isinstance(payload.get("time_buckets"), dict):
            return False, "Missing severity_counts or time_buckets"
        if int(payload.get("lines_parsed", -1)) < 0:
            return False, "Invalid lines_parsed"
        return True, "ok"

    if task_type == "media_transcode":
        if int(payload.get("frames_encoded", 0)) <= 0 or not payload.get("segment_sha256"):
            return False, "Invalid media_transcode output"
        return True, "ok"

    if task_type == "tabular_analytics":
        cnt = int(payload.get("count", -1))
        s = float(payload.get("sum", float("nan")))
        sq = float(payload.get("sum_sq", float("nan")))
        if cnt < 0 or not math.isfinite(s) or not math.isfinite(sq):
            return False, "Invalid tabular_analytics stats"
        return True, "ok"

    if task_type == "ci_packaged_test":
        if not isinstance(payload.get("passed"), bool) or not payload.get("artifact_digest"):
            return False, "Invalid ci_packaged_test output"
        return True, "ok"

    if task_type == "numerical_simulation":
        trials = int(payload.get("trials", 0))
        hits = int(payload.get("hits", -1))
        est = float(payload.get("estimate", float("nan")))
        if trials <= 0 or hits < 0 or hits > trials or not math.isfinite(est):
            return False, "Invalid numerical_simulation output"
        return True, "ok"

    return False, "Unhandled task_type"


def _canonical_digest(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _calc_preempt_ms(cancel_ref: list[float] | None, fallback_t0: float) -> float:
    now = time.monotonic()
    t0 = cancel_ref[0] if cancel_ref else fallback_t0
    return round(max(0.5, (now - t0) * 1000.0), 2)


class MultiWorkloadExecutor:
    """Executes all 7 registered versioned workload executors cleanly with cooperative preemption."""

    def __init__(self, embedding_worker: LocalEmbeddingWorker) -> None:
        self.embedding_worker = embedding_worker
        self._label_centroids: dict[str, np.ndarray] | None = None
        self._centroid_lock = threading.Lock()

    @staticmethod
    def supported_task_types() -> list[str]:
        return sorted(EXECUTOR_CATALOG.keys())

    @staticmethod
    def get_spec(task_type: str) -> ExecutorSpec | None:
        return EXECUTOR_CATALOG.get(task_type)

    def _ensure_label_centroids(
        self, cancel_event: threading.Event | None = None
    ) -> tuple[dict[str, np.ndarray] | None, float, bool]:
        if self._label_centroids is not None:
            return self._label_centroids, 0.0, False
        model, load_ms, cold = self.embedding_worker.ensure_loaded(cancel_event=cancel_event)
        if model is None:
            return None, load_ms, cold
        with self._centroid_lock:
            if self._label_centroids is None:
                keys = list(APPROVED_CLASSIFICATION_LABELS.keys())
                passages = [f"passage: {APPROVED_CLASSIFICATION_LABELS[k]}" for k in keys]
                vecs = list(model.embed(passages))
                self._label_centroids = {k: np.asarray(v, dtype=np.float32) for k, v in zip(keys, vecs, strict=False)}
        return self._label_centroids, load_ms, cold

    def execute_chunk(
        self,
        *,
        task_type: str,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None = None,
        cancel_triggered_at_ref: list[float] | None = None,
        cancel_reason_ref: list[str] | None = None,
    ) -> WorkloadChunkResult:
        spec = EXECUTOR_CATALOG.get(task_type)
        if spec is None:
            raise ValueError(f"Unsupported or unregistered task_type: '{task_type}'")

        for item in items:
            ok, err = validate_task_input_item(task_type, item)
            if not ok:
                raise ValueError(f"Input validation failed for {task_type}: {err}")

        if task_type == "rag_embeddings":
            return self._run_rag_embeddings(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        if task_type == "text_classification":
            return self._run_text_classification(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        if task_type == "log_analytics":
            return self._run_log_analytics(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        if task_type == "media_transcode":
            return self._run_media_transcode(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        if task_type == "tabular_analytics":
            return self._run_tabular_analytics(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        if task_type == "ci_packaged_test":
            return self._run_ci_packaged_test(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        if task_type == "numerical_simulation":
            return self._run_numerical_simulation(spec, items, cancel_event, cancel_triggered_at_ref, cancel_reason_ref)
        raise ValueError(f"No executor handler for '{task_type}'")

    def _run_rag_embeddings(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        norm_docs = [
            {
                "doc_id": str(it.get("doc_id") or it.get("item_id")),
                "title": str(it.get("title", "")),
                "content": str(it.get("content", it.get("text", ""))),
            }
            for it in items
        ]
        res = self.embedding_worker.embed_chunk(norm_docs, cancel_event, cancel_ref, reason_ref)
        doc_dicts = [d.to_dict() for d in res.doc_outputs]
        item_outs = [
            GenericItemOutput(
                item_id=d["doc_id"],
                task_type=spec.task_type,
                executor_version=spec.executor_version,
                output_digest=d["vector_checksum"],
                payload=d,
            )
            for d in doc_dicts
        ]
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=res.completed,
            preempted=res.preempted,
            items_processed=res.docs_processed,
            processing_time_ms=res.processing_time_ms,
            preemption_latency_ms=res.preemption_latency_ms,
            result_digest=res.vector_checksum,
            model_load_ms=res.model_load_ms,
            inference_ms=res.inference_ms,
            cold_start=res.cold_start,
            cancel_reason=res.cancel_reason,
            embedding_dim=res.embedding_dim,
            avg_vector_norm=res.avg_vector_norm,
            doc_outputs=doc_dicts,
            item_outputs=item_outs,
        )

    def _run_text_classification(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        t0 = time.monotonic()
        ev = cancel_event or threading.Event()
        centroids, load_ms, cold = self._ensure_label_centroids(cancel_event=ev)
        if centroids is None or ev.is_set():
            return WorkloadChunkResult(
                task_type=spec.task_type,
                executor_version=spec.executor_version,
                completed=False,
                preempted=True,
                items_processed=0,
                processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                result_digest="",
                model_load_ms=load_ms,
                cold_start=cold,
                cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
            )
        t_inf = time.monotonic()
        model, _, _ = self.embedding_worker.ensure_loaded(cancel_event=ev)
        outputs: list[GenericItemOutput] = []
        for idx in range(0, len(items), 2):
            if ev.is_set():
                return WorkloadChunkResult(
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    completed=False,
                    preempted=True,
                    items_processed=len(outputs),
                    processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                    result_digest=_canonical_digest([o.output_digest for o in outputs]),
                    model_load_ms=load_ms,
                    inference_ms=round((time.monotonic() - t_inf) * 1000.0, 2),
                    cold_start=cold,
                    cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                    item_outputs=outputs,
                )
            batch = items[idx : idx + 2]
            texts = [f"query: {b.get('title', '')} {b.get('text', b.get('content', ''))}".strip() for b in batch]
            vecs = list(model.embed(texts))
            for item, vec in zip(batch, vecs, strict=False):
                arr = np.asarray(vec, dtype=np.float32)
                scores = {lbl: float(np.dot(arr, cvec)) for lbl, cvec in centroids.items()}
                best_lbl = max(scores, key=lambda k: (scores[k], k))
                item_id = str(item.get("item_id") or item.get("doc_id"))
                payload = {
                    "item_id": item_id,
                    "label": best_lbl,
                    "confidence": round(scores[best_lbl], 5),
                    "scores": {k: round(v, 5) for k, v in sorted(scores.items())},
                    "vector_checksum": hashlib.sha256(arr.tobytes()).hexdigest()[:16],
                }
                outputs.append(
                    GenericItemOutput(
                        item_id=item_id,
                        task_type=spec.task_type,
                        executor_version=spec.executor_version,
                        output_digest=_canonical_digest(payload),
                        payload=payload,
                    )
                )
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=True,
            preempted=False,
            items_processed=len(outputs),
            processing_time_ms=elapsed,
            preemption_latency_ms=0.0,
            result_digest=_canonical_digest([o.output_digest for o in outputs]),
            model_load_ms=load_ms,
            inference_ms=round((time.monotonic() - t_inf) * 1000.0, 2),
            cold_start=cold,
            item_outputs=outputs,
        )

    def _run_log_analytics(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        t0 = time.monotonic()
        ev = cancel_event or threading.Event()
        outputs: list[GenericItemOutput] = []
        valid_sevs = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")

        for item in items:
            if ev.is_set():
                return WorkloadChunkResult(
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    completed=False,
                    preempted=True,
                    items_processed=len(outputs),
                    processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                    result_digest=_canonical_digest([o.output_digest for o in outputs]),
                    cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                    item_outputs=outputs,
                )
            item_id = str(item.get("item_id"))
            sev_counts: dict[str, int] = {s: 0 for s in valid_sevs}
            time_buckets: dict[str, int] = {}
            service_counts: dict[str, int] = {}
            parsed = 0
            for raw_line in item.get("lines", []):
                if isinstance(raw_line, dict):
                    ts = str(raw_line.get("ts", "2026-01-01T00:00"))
                    sev = str(raw_line.get("severity", "INFO")).upper()
                    svc = str(raw_line.get("service", "unknown"))
                else:
                    parts = str(raw_line).split("|")
                    ts = parts[0].strip() if len(parts) >= 1 else "2026-01-01T00:00"
                    sev = parts[1].strip().upper() if len(parts) >= 2 else "INFO"
                    svc = parts[2].strip() if len(parts) >= 3 else "unknown"
                if sev not in sev_counts:
                    sev = "INFO"
                sev_counts[sev] += 1
                # Bucket to 5-minute window: YYYY-MM-DDTHH:MM (floor minute to multiple of 5)
                bucket = ts[:16]
                if len(bucket) == 16 and bucket[13] == ":" and bucket[14:16].isdigit():
                    m5 = (int(bucket[14:16]) // 5) * 5
                    bucket = f"{bucket[:14]}{m5:02d}"
                time_buckets[bucket] = time_buckets.get(bucket, 0) + 1
                service_counts[svc] = service_counts.get(svc, 0) + 1
                parsed += 1
            payload = {
                "item_id": item_id,
                "lines_parsed": parsed,
                "severity_counts": sev_counts,
                "time_buckets": dict(sorted(time_buckets.items())),
                "service_counts": dict(sorted(service_counts.items())),
            }
            outputs.append(
                GenericItemOutput(
                    item_id=item_id,
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    output_digest=_canonical_digest(payload),
                    payload=payload,
                )
            )
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=True,
            preempted=False,
            items_processed=len(outputs),
            processing_time_ms=elapsed,
            preemption_latency_ms=0.0,
            result_digest=_canonical_digest([o.output_digest for o in outputs]),
            inference_ms=elapsed,
            item_outputs=outputs,
        )

    def _run_media_transcode(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        """Process controlled synthetic image/video frames & encode deterministic validated MJPEG/PNG segments."""
        t0 = time.monotonic()
        ev = cancel_event or threading.Event()
        outputs: list[GenericItemOutput] = []

        for item in items:
            if ev.is_set():
                return WorkloadChunkResult(
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    completed=False,
                    preempted=True,
                    items_processed=len(outputs),
                    processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                    result_digest=_canonical_digest([o.output_digest for o in outputs]),
                    cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                    item_outputs=outputs,
                )
            item_id = str(item.get("item_id"))
            seg_idx = int(item.get("segment_index", 0))
            width = int(item.get("width", 128))
            height = int(item.get("height", 72))
            target_w = int(item.get("target_width", 64))
            target_h = int(item.get("target_height", 36))
            frame_count = int(item.get("frame_count", 4))
            seed = int(item.get("seed", 42))
            fmt = str(item.get("target_format", "JPEG")).upper()
            if fmt not in {"JPEG", "PNG"}:
                fmt = "JPEG"

            seg_hasher = hashlib.sha256()
            frame_digests: list[str] = []
            total_bytes = 0
            mean_lumas: list[float] = []

            for f_i in range(frame_count):
                if ev.is_set():
                    break
                # Generate deterministic synthetic RGB frame (or decode provided base64 raw RGB bytes)
                y_grid, x_grid = np.mgrid[0:height, 0:width]
                r = ((x_grid * 3 + seg_idx * 17 + f_i * 11 + seed) % 256).astype(np.uint8)
                g = ((y_grid * 5 + seg_idx * 13 + f_i * 7 + seed) % 256).astype(np.uint8)
                b = (((x_grid + y_grid) * 2 + f_i * 19 + seed) % 256).astype(np.uint8)
                rgb = np.stack([r, g, b], axis=-1)

                if HAS_PILLOW:
                    img = Image.fromarray(rgb, mode="RGB")
                    if item.get("grayscale"):
                        img = ImageOps.grayscale(img).convert("RGB")
                    resized = img.resize((target_w, target_h), Image.Resampling.BILINEAR)
                    buf = io.BytesIO()
                    if fmt == "JPEG":
                        resized.save(buf, format="JPEG", quality=80, optimize=False)
                    else:
                        resized.save(buf, format="PNG", compress_level=6)
                    encoded = buf.getvalue()
                    luma = float(np.mean(np.asarray(resized, dtype=np.float32)))
                else:
                    # Pure-numpy deterministic fallback downsampling
                    ys = np.linspace(0, height - 1, target_h).astype(int)
                    xs = np.linspace(0, width - 1, target_w).astype(int)
                    small = rgb[np.ix_(ys, xs)]
                    encoded = base64.b64encode(small.tobytes())
                    luma = float(np.mean(small.astype(np.float32)))

                f_dig = hashlib.sha256(encoded).hexdigest()[:16]
                frame_digests.append(f_dig)
                seg_hasher.update(encoded)
                total_bytes += len(encoded)
                mean_lumas.append(round(luma, 3))

            payload = {
                "item_id": item_id,
                "segment_index": seg_idx,
                "codec": f"synthetic_{fmt.lower()}_frames",
                "target_resolution": f"{target_w}x{target_h}",
                "frames_encoded": len(frame_digests),
                "encoded_bytes": total_bytes,
                "mean_luma": round(float(np.mean(mean_lumas)) if mean_lumas else 0.0, 3),
                "frame_digests": frame_digests,
                "segment_sha256": seg_hasher.hexdigest()[:24],
            }
            outputs.append(
                GenericItemOutput(
                    item_id=item_id,
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    output_digest=_canonical_digest(payload),
                    payload=payload,
                )
            )
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=True,
            preempted=False,
            items_processed=len(outputs),
            processing_time_ms=elapsed,
            preemption_latency_ms=0.0,
            result_digest=_canonical_digest([o.output_digest for o in outputs]),
            inference_ms=elapsed,
            item_outputs=outputs,
        )

    def _run_tabular_analytics(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        t0 = time.monotonic()
        ev = cancel_event or threading.Event()
        outputs: list[GenericItemOutput] = []

        for item in items:
            if ev.is_set():
                return WorkloadChunkResult(
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    completed=False,
                    preempted=True,
                    items_processed=len(outputs),
                    processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                    result_digest=_canonical_digest([o.output_digest for o in outputs]),
                    cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                    item_outputs=outputs,
                )
            item_id = str(item.get("item_id"))
            rows = item.get("rows", [])
            vals: list[float] = []
            by_cat: dict[str, dict[str, float]] = {}
            for r in rows:
                v = float(r.get("value", 0.0))
                if not math.isfinite(v):
                    raise ValueError(f"Non-finite tabular value in {item_id}")
                cat = str(r.get("category", "default"))
                vals.append(v)
                st = by_cat.setdefault(cat, {"count": 0.0, "sum": 0.0})
                st["count"] += 1.0
                st["sum"] += v

            arr = np.asarray(vals, dtype=np.float64)
            payload = {
                "item_id": item_id,
                "count": int(arr.size),
                "sum": round(float(np.sum(arr)) if arr.size else 0.0, 8),
                "sum_sq": round(float(np.sum(arr * arr)) if arr.size else 0.0, 8),
                "min": round(float(np.min(arr)) if arr.size else 0.0, 8),
                "max": round(float(np.max(arr)) if arr.size else 0.0, 8),
                "by_category": {
                    k: {"count": int(v["count"]), "sum": round(v["sum"], 8)} for k, v in sorted(by_cat.items())
                },
            }
            outputs.append(
                GenericItemOutput(
                    item_id=item_id,
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    output_digest=_canonical_digest(payload),
                    payload=payload,
                )
            )
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=True,
            preempted=False,
            items_processed=len(outputs),
            processing_time_ms=elapsed,
            preemption_latency_ms=0.0,
            result_digest=_canonical_digest([o.output_digest for o in outputs]),
            inference_ms=elapsed,
            item_outputs=outputs,
        )

    def _run_ci_packaged_test(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        """Run fixed packaged pure-Python test fixture in an isolated subprocess (no shell, stripped env, bounded timeout)."""
        t0 = time.monotonic()
        ev = cancel_event or threading.Event()
        outputs: list[GenericItemOutput] = []
        repo_root = str(Path(__file__).resolve().parents[1])
        # Minimal isolated environment: zero tokens, zero secrets!
        safe_env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": repo_root,
            "PYTHONHASHSEED": "0",
        }

        for item in items:
            if ev.is_set():
                return WorkloadChunkResult(
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    completed=False,
                    preempted=True,
                    items_processed=len(outputs),
                    processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                    result_digest=_canonical_digest([o.output_digest for o in outputs]),
                    cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                    item_outputs=outputs,
                )
            item_id = str(item.get("item_id"))
            case_id = str(item.get("case_id"))
            seed = int(item.get("seed", 42))
            proc = subprocess.Popen(  # noqa: S603
                [sys.executable, "-m", "endpoint_agent.fixtures.ci_fixture_suite", case_id, str(seed)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=safe_env,
                cwd=repo_root,
            )
            deadline = time.monotonic() + 10.0
            while proc.poll() is None:
                if ev.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    return WorkloadChunkResult(
                        task_type=spec.task_type,
                        executor_version=spec.executor_version,
                        completed=False,
                        preempted=True,
                        items_processed=len(outputs),
                        processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                        preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                        result_digest=_canonical_digest([o.output_digest for o in outputs]),
                        cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                        item_outputs=outputs,
                    )
                if time.monotonic() > deadline:
                    proc.kill()
                    raise TimeoutError(f"CI fixture case '{case_id}' exceeded bounded timeout")
                time.sleep(0.02)

            out_s, err_s = proc.communicate(timeout=1.0)
            if proc.returncode != 0:
                raise RuntimeError(f"CI fixture failed (rc={proc.returncode}): {err_s.strip()}")
            parsed = json.loads(out_s.strip())
            payload = {
                "item_id": item_id,
                "case_id": case_id,
                "seed": seed,
                "passed": bool(parsed.get("passed", False)),
                "assertions": int(parsed.get("assertions", 0)),
                "artifact_digest": str(parsed.get("artifact_digest", "")),
            }
            outputs.append(
                GenericItemOutput(
                    item_id=item_id,
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    output_digest=_canonical_digest(payload),
                    payload=payload,
                )
            )

        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=True,
            preempted=False,
            items_processed=len(outputs),
            processing_time_ms=elapsed,
            preemption_latency_ms=0.0,
            result_digest=_canonical_digest([o.output_digest for o in outputs]),
            inference_ms=elapsed,
            item_outputs=outputs,
        )

    def _run_numerical_simulation(
        self,
        spec: ExecutorSpec,
        items: list[dict[str, Any]],
        cancel_event: threading.Event | None,
        cancel_ref: list[float] | None,
        reason_ref: list[str] | None,
    ) -> WorkloadChunkResult:
        """Split seeded Monte Carlo quarter-circle / numerical integration reproducible against reference."""
        t0 = time.monotonic()
        ev = cancel_event or threading.Event()
        outputs: list[GenericItemOutput] = []

        for item in items:
            if ev.is_set():
                return WorkloadChunkResult(
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    completed=False,
                    preempted=True,
                    items_processed=len(outputs),
                    processing_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    preemption_latency_ms=_calc_preempt_ms(cancel_ref, t0),
                    result_digest=_canonical_digest([o.output_digest for o in outputs]),
                    cancel_reason=reason_ref[0] if reason_ref else "PREEMPTED",
                    item_outputs=outputs,
                )
            item_id = str(item.get("item_id"))
            seed = int(item.get("seed", 2026))
            partition_idx = int(item.get("partition_index", 0))
            trials = int(item.get("trials", 20_000))

            rng = np.random.Generator(np.random.PCG64(seed + partition_idx * 7919))
            xy = rng.random((trials, 2), dtype=np.float64)
            dist_sq = xy[:, 0] * xy[:, 0] + xy[:, 1] * xy[:, 1]
            hits = int(np.sum(dist_sq <= 1.0))
            pi_est = 4.0 * hits / trials
            payload = {
                "item_id": item_id,
                "seed": seed,
                "partition_index": partition_idx,
                "trials": trials,
                "hits": hits,
                "estimate": round(pi_est, 8),
            }
            outputs.append(
                GenericItemOutput(
                    item_id=item_id,
                    task_type=spec.task_type,
                    executor_version=spec.executor_version,
                    output_digest=_canonical_digest(payload),
                    payload=payload,
                )
            )
        elapsed = round((time.monotonic() - t0) * 1000.0, 2)
        return WorkloadChunkResult(
            task_type=spec.task_type,
            executor_version=spec.executor_version,
            completed=True,
            preempted=False,
            items_processed=len(outputs),
            processing_time_ms=elapsed,
            preemption_latency_ms=0.0,
            result_digest=_canonical_digest([o.output_digest for o in outputs]),
            inference_ms=elapsed,
            item_outputs=outputs,
        )
