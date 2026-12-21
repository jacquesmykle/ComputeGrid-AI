"""Private Prometheus metrics collector for ComputeGrid Master + relayed Site Gateway metrics.

Low-cardinality labels ONLY (`site_id`, `policy_group`, `operational_state`, `scope`, `series`, `direction`, `task_type`).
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
OPERATIONAL_STATE_COUNT = Gauge(
    "cg_operational_state_nodes",
    "Number of endpoints in each disjoint operational state per site",
    ["site_id", "operational_state"],
    registry=REGISTRY,
)
ACTIVE_OFFERS = Gauge(
    "cg_active_offers",
    "Number of fresh, unexpired compute offers per site",
    ["site_id"],
    registry=REGISTRY,
)
OPEN_MAINTENANCE_INCIDENTS = Gauge(
    "cg_open_maintenance_incidents",
    "Number of open deduplicated maintenance incidents per site",
    ["site_id"],
    registry=REGISTRY,
)
RECOVERABLE_CPU_CORES = Gauge(
    "cg_recoverable_cpu_cores",
    "Recoverable CPU core potential pending repair per site (each faulty node counted once)",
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
    "Total unique committed documents/items written to result store",
    ["site_id"],
    registry=REGISTRY,
)
WORKLOAD_ITEMS_COMMITTED_TOTAL = Counter(
    "cg_workload_items_committed_total",
    "Total unique validated workload items committed by site and task type",
    ["site_id", "task_type"],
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
GATEWAY_RELAYED_CONNECTED_AGENTS = Gauge(
    "cg_gateway_relayed_connected_agents",
    "Site Gateway self-reported connected local agents relayed over authenticated WSS",
    ["site_id"],
    registry=REGISTRY,
)
GATEWAY_RELAYED_ACTIVE_OFFERS = Gauge(
    "cg_gateway_relayed_active_offers",
    "Site Gateway self-reported active local offers relayed over authenticated WSS",
    ["site_id"],
    registry=REGISTRY,
)
GATEWAY_RELAYED_BUFFERED_EVENTS = Gauge(
    "cg_gateway_relayed_buffered_events",
    "Site Gateway self-reported buffered upstream events relayed over authenticated WSS",
    ["site_id"],
    registry=REGISTRY,
)
GATEWAY_RELAYED_BYTES = Gauge(
    "cg_gateway_relayed_bytes",
    "Site Gateway self-reported cumulative bytes by direction relayed over authenticated WSS",
    ["site_id", "direction"],
    registry=REGISTRY,
)
GATEWAY_RELAYED_DROPPED_EXPIRED = Gauge(
    "cg_gateway_relayed_dropped_expired",
    "Site Gateway self-reported dropped expired events relayed over authenticated WSS",
    ["site_id"],
    registry=REGISTRY,
)
GATEWAY_RELAYED_PARTITIONED = Gauge(
    "cg_gateway_relayed_partitioned",
    "Whether Site Gateway is in a controlled lab partition (1=partitioned, 0=normal)",
    ["site_id"],
    registry=REGISTRY,
)
SERVER_AGENT_QUEUE_DEPTH = Gauge(
    "cg_server_agent_queue_depth",
    "Application-side source queue depth reported by authenticated Server Agent",
    ["scope"],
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
