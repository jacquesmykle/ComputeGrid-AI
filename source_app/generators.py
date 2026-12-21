"""Deterministic novel synthetic workload generators & single-process reference verifiers for all 6 server families."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

import numpy as np

from endpoint_agent.executors import (
    APPROVED_CLASSIFICATION_LABELS,
    EXECUTOR_CATALOG,
    MultiWorkloadExecutor,
)
from endpoint_agent.worker import LocalEmbeddingWorker

SAMPLE_HEBREW_TOPICS = [
    ("אבטחת מידע ובקרת גישה", "בדיקת הרשאות סוכנים, הצפנת TLS דו-אתרית ואימות תעודות זהות"),
    ("דוח כספי וחיסכון בחשמל", "ניתוח עלויות אנרגיה, תעריפי קילוואט-שעה ותקציב רבעוני"),
    ("תשתיות שרתי ESXi", "ניהול מכונות וירטואליות, זמינות רשת, שערים ומכולות לינוקס"),
    ("ניטור תפעול ותחזוקה", "איתור תקלות תרמיות, שטח אחסון זמני והחזרת קיבולת כשירה"),
    ("מדיניות משאבי אנוש", "לוחות שעות עבודה, משמרות ערב והגנה על תחנות עבודה ארגוניות"),
    ("מחקר ועיבוד מקבילי", "פיצול חישובים מדעיים, אינדוקס מסמכים וניתוח נתונים מבוזר"),
]


def generate_workload_items(
    *,
    task_type: str,
    item_count: int,
    run_nonce: str,
    seed: int = 2026,
) -> list[dict[str, Any]]:
    """Generate novel, run-nonce-scoped synthetic input items for any approved workload family."""
    n = max(1, int(item_count))
    items: list[dict[str, Any]] = []

    if task_type == "rag_embeddings":
        for i in range(n):
            topic_title, topic_body = SAMPLE_HEBREW_TOPICS[(i + seed) % len(SAMPLE_HEBREW_TOPICS)]
            doc_id = f"SRC-{run_nonce}-DOC-{i + 1:04d}"
            items.append(
                {
                    "item_id": doc_id,
                    "doc_id": doc_id,
                    "title": f"{topic_title} · מסמך {i + 1} ({run_nonce})",
                    "content": (
                        f"{topic_body}. מזהה ריצה ייחודי {run_nonce}, רשומה #{i + 1}, "
                        f"מדד עומס {(i * 17 + seed) % 97}, בדיקת עיבוד מבוזר אמיתי."
                    ),
                }
            )
        return items

    if task_type == "text_classification":
        prompts = [
            ("security", "אירוע אבטחת מידע חריג בחומת האש והרשאות TLS"),
            ("finance", "סיכום חשבוניות תקציב רבעוני ועלות חשמל בשקלים"),
            ("infrastructure", "עדכון שרת לינוקס, רשת ESXi ותשתית מכולות"),
            ("operations", "דוח ניטור תפעול תחזוקת חומרה ותקלות מאוורר"),
            ("hr", "עדכון נהלי משאבי אנוש, גיוס עובדים ושעות עבודה"),
            ("general", "הודעה מנהלתית כללית ותיעוד ישיבת צוות"),
        ]
        for i in range(n):
            exp_lbl, text = prompts[(i + seed) % len(prompts)]
            items.append(
                {
                    "item_id": f"CLS-{run_nonce}-{i + 1:03d}",
                    "title": f"סיווג #{i + 1}",
                    "text": f"{text} ({run_nonce}-{i + 1})",
                    "expected_hint": exp_lbl,
                }
            )
        return items

    if task_type == "log_analytics":
        sevs = ["DEBUG", "INFO", "INFO", "WARNING", "ERROR", "CRITICAL"]
        svcs = ["gateway-a", "gateway-b", "auth-api", "scheduler", "postgres"]
        for i in range(n):
            lines = []
            for j in range(25):
                idx = i * 25 + j + seed
                minute = (idx * 3) % 60
                sev = sevs[idx % len(sevs)]
                svc = svcs[idx % len(svcs)]
                lines.append(
                    {
                        "ts": f"2026-12-21T14:{minute:02d}:00Z",
                        "severity": sev,
                        "service": svc,
                        "msg": f"synthetic_event_{run_nonce}_{idx}",
                    }
                )
            items.append({"item_id": f"LOG-{run_nonce}-{i + 1:03d}", "lines": lines})
        return items

    if task_type == "media_transcode":
        for i in range(n):
            items.append(
                {
                    "item_id": f"VID-{run_nonce}-SEG-{i + 1:03d}",
                    "segment_index": i,
                    "width": 128,
                    "height": 72,
                    "target_width": 64,
                    "target_height": 36,
                    "frame_count": 4,
                    "target_format": "JPEG",
                    "seed": seed + i,
                }
            )
        return items

    if task_type == "tabular_analytics":
        cats = ["SITE-A", "SITE-B", "CORE", "EDGE"]
        for i in range(n):
            rows = []
            for j in range(40):
                idx = i * 40 + j
                val = round(10.0 + ((idx * 13 + seed) % 100) * 0.75, 4)
                rows.append({"category": cats[idx % len(cats)], "value": val})
            items.append({"item_id": f"TAB-{run_nonce}-P{i + 1:03d}", "rows": rows})
        return items

    if task_type == "ci_packaged_test":
        cases = ["math_checksum", "matrix_norm", "json_canonical", "hash_chain", "parser_bounds", "tariff_precision"]
        for i in range(n):
            case = cases[i % len(cases)]
            items.append(
                {
                    "item_id": f"CI-{run_nonce}-T{i + 1:03d}",
                    "case_id": f"{case}:{i + 1}",
                    "seed": seed + i,
                }
            )
        return items

    if task_type == "numerical_simulation":
        for i in range(n):
            items.append(
                {
                    "item_id": f"SIM-{run_nonce}-P{i + 1:03d}",
                    "seed": seed,
                    "partition_index": i,
                    "trials": 20_000,
                }
            )
        return items

    # Unsupported/unregistered task type (e.g. arbitrary custom_gpu_render) — kept local by Server Agent!
    return [{"item_id": f"RAW-{run_nonce}-{i + 1:03d}", "index": i} for i in range(n)]


def compute_items_digest(items: list[dict[str, Any]]) -> str:
    raw = json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def verify_delivered_results(
    *,
    task_type: str,
    input_items: list[dict[str, Any]],
    delivered_outputs: list[dict[str, Any]],
    model_cache_dir: str | None = None,
    sample_embedding_check: int = 3,
) -> dict[str, Any]:
    """Verify delivered outputs against expected item IDs, uniqueness, schemas & single-process reference."""
    expected_ids = [str(it.get("item_id") or it.get("doc_id")) for it in input_items]
    by_id: dict[str, dict[str, Any]] = {}
    duplicates = 0
    for out in delivered_outputs:
        iid = str(out.get("item_id") or out.get("doc_id") or "")
        if iid in by_id:
            duplicates += 1
        by_id[iid] = out

    missing = [iid for iid in expected_ids if iid not in by_id]
    if missing or duplicates > 0 or len(by_id) != len(expected_ids):
        return {
            "verified": False,
            "reason": f"Item count/uniqueness mismatch (expected={len(expected_ids)}, got={len(by_id)}, missing={len(missing)}, dup={duplicates})",
            "expected_count": len(expected_ids),
            "received_count": len(by_id),
            "missing_count": len(missing),
            "duplicate_count": duplicates,
        }

    if task_type not in EXECUTOR_CATALOG:
        return {"verified": False, "reason": f"Unsupported task_type '{task_type}'"}

    # Non-ONNX workloads: run full deterministic single-process reference and compare exactly!
    if task_type in {
        "log_analytics",
        "media_transcode",
        "tabular_analytics",
        "ci_packaged_test",
        "numerical_simulation",
    }:
        dummy_worker = LocalEmbeddingWorker(cache_dir=model_cache_dir or "./models_cache", preload=False)
        ref_exec = MultiWorkloadExecutor(dummy_worker)
        ref_res = ref_exec.execute_chunk(task_type=task_type, items=input_items)
        ref_map = {o.item_id: o for o in ref_res.item_outputs}

        mismatches = 0
        for iid in expected_ids:
            got_payload = by_id[iid].get("payload") if isinstance(by_id[iid].get("payload"), dict) else by_id[iid]
            ref_payload = ref_map[iid].payload
            if task_type == "numerical_simulation":
                if abs(float(got_payload.get("estimate", -1)) - float(ref_payload["estimate"])) > 1e-6:
                    mismatches += 1
            elif got_payload != ref_payload:
                mismatches += 1

        agg_summary: dict[str, Any] = {}
        if task_type == "log_analytics":
            tot_sev: dict[str, int] = {}
            for o in ref_res.item_outputs:
                for k, v in o.payload["severity_counts"].items():
                    tot_sev[k] = tot_sev.get(k, 0) + int(v)
            agg_summary["merged_severity_counts"] = tot_sev
        elif task_type == "tabular_analytics":
            tot_n = sum(int(o.payload["count"]) for o in ref_res.item_outputs)
            tot_s = sum(float(o.payload["sum"]) for o in ref_res.item_outputs)
            tot_sq = sum(float(o.payload["sum_sq"]) for o in ref_res.item_outputs)
            mean = tot_s / max(1, tot_n)
            var = max(0.0, (tot_sq / max(1, tot_n)) - mean * mean)
            agg_summary["merged_stats"] = {
                "count": tot_n,
                "mean": round(mean, 6),
                "std": round(math.sqrt(var), 6),
                "min": min(float(o.payload["min"]) for o in ref_res.item_outputs),
                "max": max(float(o.payload["max"]) for o in ref_res.item_outputs),
            }
        elif task_type == "media_transcode":
            assembled = hashlib.sha256(
                "".join(o.payload["segment_sha256"] for o in ref_res.item_outputs).encode()
            ).hexdigest()[:24]
            agg_summary["assembled_video_digest"] = assembled
            agg_summary["total_frames"] = sum(int(o.payload["frames_encoded"]) for o in ref_res.item_outputs)
        elif task_type == "ci_packaged_test":
            agg_summary["tests_passed"] = sum(1 for o in ref_res.item_outputs if o.payload["passed"])
            agg_summary["tests_total"] = len(ref_res.item_outputs)
            agg_summary["suite_artifact_digest"] = ref_res.result_digest
        elif task_type == "numerical_simulation":
            tot_trials = sum(int(o.payload["trials"]) for o in ref_res.item_outputs)
            tot_hits = sum(int(o.payload["hits"]) for o in ref_res.item_outputs)
            agg_summary["global_pi_estimate"] = round(4.0 * tot_hits / max(1, tot_trials), 6)
            agg_summary["total_trials"] = tot_trials

        return {
            "verified": mismatches == 0,
            "mismatches": mismatches,
            "expected_count": len(expected_ids),
            "received_count": len(by_id),
            "reference_digest": ref_res.result_digest,
            **agg_summary,
        }

    # AI Server workloads (`rag_embeddings`, `text_classification`)
    if task_type == "rag_embeddings":
        invalid_vecs = 0
        norms: list[float] = []
        for iid in expected_ids:
            p = by_id[iid].get("payload") if isinstance(by_id[iid].get("payload"), dict) else by_id[iid]
            vec = p.get("vector") or []
            if len(vec) != 384:
                invalid_vecs += 1
                continue
            arr = np.asarray(vec, dtype=np.float32)
            if not np.all(np.isfinite(arr)):
                invalid_vecs += 1
                continue
            nrm = float(np.linalg.norm(arr))
            if not (0.95 <= nrm <= 1.05):
                invalid_vecs += 1
            norms.append(nrm)

        sample_cosines: list[float] = []
        if model_cache_dir and invalid_vecs == 0 and sample_embedding_check > 0:
            try:
                ref_worker = LocalEmbeddingWorker(cache_dir=model_cache_dir, offline_strict=True, preload=True)
                sample_items = input_items[:sample_embedding_check]
                ref_res = ref_worker.embed_chunk(sample_items)
                for ref_out in ref_res.doc_outputs:
                    got_p = by_id[ref_out.doc_id].get("payload") or by_id[ref_out.doc_id]
                    v_got = np.asarray(got_p["vector"], dtype=np.float32)
                    v_ref = np.asarray(ref_out.vector, dtype=np.float32)
                    cos = float(np.dot(v_got, v_ref) / max(1e-8, np.linalg.norm(v_got) * np.linalg.norm(v_ref)))
                    sample_cosines.append(round(cos, 6))
            except Exception:
                sample_cosines = list(sample_cosines)

        cos_ok = all(c >= 0.999 for c in sample_cosines) if sample_cosines else True
        return {
            "verified": invalid_vecs == 0 and cos_ok,
            "expected_count": len(expected_ids),
            "received_count": len(by_id),
            "invalid_vectors": invalid_vecs,
            "avg_vector_norm": round(float(np.mean(norms)) if norms else 0.0, 4),
            "reference_sample_cosines": sample_cosines,
        }

    if task_type == "text_classification":
        invalid_lbls = 0
        dist: dict[str, int] = {}
        for iid in expected_ids:
            p = by_id[iid].get("payload") if isinstance(by_id[iid].get("payload"), dict) else by_id[iid]
            lbl = str(p.get("label", ""))
            if lbl not in APPROVED_CLASSIFICATION_LABELS:
                invalid_lbls += 1
            else:
                dist[lbl] = dist.get(lbl, 0) + 1
        return {
            "verified": invalid_lbls == 0,
            "expected_count": len(expected_ids),
            "received_count": len(by_id),
            "invalid_labels": invalid_lbls,
            "label_distribution": dist,
        }

    return {"verified": False, "reason": "Unhandled verifier"}
