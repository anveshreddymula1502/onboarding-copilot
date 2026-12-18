"""Prometheus metrics for the API and the worker.

Labels are bounded: routes are path templates (IDs replaced), and unknown paths collapse to
"unmatched", so a scan of random URLs cannot explode metric cardinality. Metrics carry
counts and timings only, never request content.
"""

import re

from prometheus_client import Counter, Gauge, Histogram

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
WORKFLOW_PATH = re.compile(r"^/api/v1/workflows/(?P<id>" + _UUID.pattern + r")")

# --- API --------------------------------------------------------------------------------
HTTP_REQUESTS = Counter(
    "onboarding_http_requests_total", "HTTP requests handled", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "onboarding_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
AUTH_FAILURES = Counter("onboarding_auth_failures_total", "Rejected requests", ["code"])
RATE_LIMITED = Counter("onboarding_rate_limited_total", "Requests refused by limits", ["limit"])
TRANSITIONS = Counter(
    "onboarding_workflow_transitions_total",
    "Workflow state transitions (counted when applied; a later rollback is not subtracted)",
    ["event", "to_state"],
)
# Refreshed from the database on every scrape of /metrics.
WORKFLOWS_BY_STATE = Gauge("onboarding_workflows", "Workflows by current state", ["state"])
QUEUE_JOBS = Gauge("onboarding_queue_jobs", "Pipeline jobs by status", ["status"])
QUEUE_OLDEST_PENDING = Gauge(
    "onboarding_queue_oldest_pending_seconds", "Age of the oldest pending job (0 if none)"
)
WORKERS_ONLINE = Gauge("onboarding_workers_online", "Workers with a heartbeat in the last 20 s")

# --- worker -----------------------------------------------------------------------------
STAGE_RUNS = Counter(
    "onboarding_pipeline_stage_runs_total", "Pipeline stage runs by outcome", ["stage", "outcome"]
)
STAGE_DURATION = Histogram(
    "onboarding_pipeline_stage_duration_seconds",
    "Pipeline stage duration",
    ["stage"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
AI_STEPS = Counter("onboarding_ai_steps_total", "AI agent step results", ["step", "status"])
AI_TOKENS = Counter(
    "onboarding_ai_tokens_estimated_total",
    "Estimated tokens (characters / 4)",
    ["step", "direction"],
)
VERIFICATION_FINDINGS = Counter(
    "onboarding_verification_findings_total", "Findings raised against AI output", ["rule"]
)
JOBS_FAILED = Counter(
    "onboarding_jobs_failed_total", "Jobs that raised and were retried", ["stage"]
)


def route_label(path: str, known_routes: set[str]) -> str:
    """Path template for a concrete path: '/api/v1/workflows/{id}/steps', or 'unmatched'."""
    template = _UUID.sub("{id}", path)
    return template if template in known_routes else "unmatched"
