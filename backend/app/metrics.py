"""Private Prometheus metrics collector for ComputeGrid Master.

Low-cardinality labels ONLY (`site_id`, `policy_group`, `scope`, `series`, `direction`).
NEVER includes user identifiers, raw goals, or high-cardinality job IDs.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

REGISTRY = CollectorRegistry()

SITE_GATEWAY_UP = Gauge(
    "cg_site_gateway_up",
    "Whether a site gateway WSS uplink is connected (1=up, 0=down)",
    ["site_id"],
    registry=REGISTRY,
)
SITE_FRESHNESS_SECONDS = Gauge(
    "cg_site_freshness_seconds",
    "Seconds since last valid contact from site gateway",
    ["site_id"],
    registry=REGISTRY,
)
AGENTS_CONNECTED = Gauge(
    "cg_agents_connected",
    "Number of connected endpoint agents by site and policy group",
    ["site_id", "policy_group"],
    registry=REGISTRY,
)
ACTIVE_OFFERS = Gauge(
    "cg_active_offers",
    "Number of fresh, unexpired compute offers per site",
    ["site_id"],
    registry=REGISTRY,
)
QUEUE_DEPTH_CHUNKS = Gauge(
    "cg_queue_depth_chunks",
    "Number of pending chunks awaiting dispatch",
    ["site_id"],
    registry=REGISTRY,
)
DOCS_COMMITTED_TOTAL = Counter(
    "cg_docs_committed_total",
    "Total unique committed documents written to result store",
    ["site_id"],
    registry=REGISTRY,
)
DOCS_REPEATED_TOTAL = Counter(
    "cg_docs_repeated_total",
    "Total duplicate or recomputed documents reported separately",
    ["site_id"],
    registry=REGISTRY,
)
CHUNK_RETRIES_TOTAL = Counter(
    "cg_chunk_retries_total",
    "Total chunk retry attempts due to stop, timeout, or site loss",
    ["site_id"],
    registry=REGISTRY,
)
STOP_LATENCY_MS = Histogram(
    "cg_stop_latency_ms",
    "Measured stop latency in milliseconds (worker_local vs end_to_end)",
    ["scope"],
    buckets=(5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000),
    registry=REGISTRY,
)
GATEWAY_RECONNECTS_TOTAL = Counter(
    "cg_gateway_reconnects_total",
    "Total gateway reconnect events per site",
    ["site_id"],
    registry=REGISTRY,
)
GATEWAY_BYTES_TOTAL = Counter(
    "cg_gateway_bytes_total",
    "Total bytes exchanged over gateway WSS links",
    ["site_id", "direction"],
    registry=REGISTRY,
)
MODELED_POWER_WATTS = Gauge(
    "cg_modeled_power_watts",
    "Modeled instantaneous power draw in watts by site and series",
    ["site_id", "series"],
    registry=REGISTRY,
)
ACCOUNTING_COVERAGE_PCT = Gauge(
    "cg_accounting_coverage_pct",
    "Percentage of fleet telemetry covered in latest energy accounting interval",
    ["site_id"],
    registry=REGISTRY,
)


def render_metrics_text() -> bytes:
    return generate_latest(REGISTRY)
