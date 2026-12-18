"""AI operations metrics, computed from the system's own records (pure functions).

Inputs are step results, audit events, workflow states, job counts and worker heartbeats
for a time window. Every metric is derived from data the pipeline already stores, so the
numbers are reproducible.

On "hallucination": without human-labelled ground truth (Phase 6) we cannot measure
factual accuracy directly. We report measurable proxies instead:
- grounded_claim_rate: share of AI claims whose citations all refer to passages that were
  actually retrieved for that request;
- fabricated_citation_rate: verification runs that caught a citation to evidence the model
  was never given (VER-001);
- unsupported_task_rate: runs with an uncited task not marked as a proposal (VER-002);
- hallucination_proxy_rate: runs with either of the above.
"""

import math
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel

AI_FAILURES = {"invalid_output", "timed_out", "unavailable"}
GUARD_FAILURES = {"incomplete"}
ONLINE_SECONDS = 20
STALE_SECONDS = 300

AGENTS: list[tuple[str, str, Literal["ai", "deterministic"], str]] = [
    (
        "validation",
        "Policy validation",
        "deterministic",
        "Checks each request against policy rules and the identity platform.",
    ),
    (
        "knowledge",
        "Knowledge agent",
        "ai",
        "Retrieves approved guidance and writes a cited summary.",
    ),
    (
        "planning",
        "Planning agent",
        "ai",
        "Drafts onboarding tasks with citations; may suggest setting changes.",
    ),
    (
        "routing",
        "Routing agent",
        "ai",
        "Suggests review teams. Advisory only: policy decides who must approve.",
    ),
    (
        "verification",
        "Verification guard",
        "deterministic",
        "Checks AI output: citations, proposals, and suggested settings re-validated.",
    ),
    (
        "final_check",
        "Final check",
        "deterministic",
        "Re-validates the request after the last approval.",
    ),
]


# ---------- inputs ---------------------------------------------------------------------


@dataclass(frozen=True)
class StepRecord:
    workflow_id: str
    revision: int
    step: str
    status: str
    output: dict[str, Any]
    versions: dict[str, Any]
    started_at: datetime
    finished_at: datetime


@dataclass(frozen=True)
class EventRecord:
    workflow_id: str
    revision: int
    action: str
    to_state: str | None
    occurred_at: datetime


@dataclass(frozen=True)
class WorkerRecord:
    worker_id: str
    started_at: datetime
    last_seen_at: datetime
    status: str
    info: dict[str, Any]


@dataclass(frozen=True)
class Prices:
    per_1k_input_usd: float = 0.0
    per_1k_output_usd: float = 0.0


# ---------- outputs --------------------------------------------------------------------


class Latency(BaseModel):
    p50_ms: float | None
    p95_ms: float | None
    max_ms: float | None


class AgentStats(BaseModel):
    key: str
    name: str
    kind: Literal["ai", "deterministic"]
    description: str
    health: Literal["healthy", "degraded", "idle", "offline"]
    runs: int
    outcomes: dict[str, int]
    success_rate: float | None
    failure_rate: float | None
    latency: Latency
    last_run_at: datetime | None
    last_status: str | None
    model: str | None
    prompt_version: str | None
    est_input_tokens: int
    est_output_tokens: int
    est_cost_usd: float


class QualityStats(BaseModel):
    verification_runs: int
    verified: int
    with_findings: int
    findings_by_rule: dict[str, int]
    hallucination_proxy_rate: float | None
    fabricated_citation_rate: float | None
    unsupported_task_rate: float | None
    unsafe_suggestion_rate: float | None
    claims_total: int
    grounded_claim_rate: float | None
    avg_citations_per_claim: float | None
    tasks_total: int
    proposal_task_share: float | None
    suggested_settings_total: int
    ai_runs: int
    invalid_output_rate: float | None
    analysis_runs: int
    abstention_rate: float | None
    abstentions_by_reason: dict[str, int]


class DocumentCount(BaseModel):
    doc_id: str
    citations: int


class RetrievalStats(BaseModel):
    runs: int
    avg_evidence_chunks: float | None
    avg_documents: float | None
    top_cited_documents: list[DocumentCount]
    missing_topics: dict[str, int]
    index_versions: list[str]


class HumanStats(BaseModel):
    approvals: int
    rejections: int
    escalations_to_humans: int
    escalation_rate: float | None
    triage_accepted: int
    triage_rejected: int
    denied_attempts: int
    median_minutes_to_decision: float | None


class WorkflowStats(BaseModel):
    total: int
    by_state: dict[str, int]
    submitted: int
    approved: int
    rejected: int
    validation_failed: int
    cancelled: int
    approval_rate: float | None
    median_minutes_submit_to_approved: float | None


class QueueStats(BaseModel):
    pending: int
    running: int
    failed: int
    done: int
    oldest_pending_seconds: float | None


class WorkerStats(BaseModel):
    worker_id: str
    status: Literal["online", "stale", "stopped", "offline"]
    started_at: datetime
    last_seen_at: datetime
    seconds_since_seen: float
    info: dict[str, Any]


class SeriesPoint(BaseModel):
    start: datetime
    ai_runs: int
    ai_failures: int
    escalations: int
    guard_runs: int


class CostStats(BaseModel):
    est_input_tokens: int
    est_output_tokens: int
    est_cost_usd: float
    priced: bool  # False when no prices are configured (e.g. the fake model)


class MetricsReport(BaseModel):
    generated_at: datetime
    window_hours: int | None
    since: datetime | None
    bucket: Literal["hour", "day"]
    model_providers: list[str]
    agents: list[AgentStats]
    quality: QualityStats
    retrieval: RetrievalStats
    human: HumanStats
    workflows: WorkflowStats
    queue: QueueStats
    workers: list[WorkerStats]
    cost: CostStats
    series: list[SeriesPoint]


# ---------- helpers --------------------------------------------------------------------


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile; None for no data."""
    if not values:
        return None
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered))  # nearest-rank method
    index = max(0, min(len(ordered) - 1, rank - 1))
    return round(ordered[index], 1)


def est_tokens(chars: int) -> int:
    return round(chars / 4)  # rough rule of thumb for English text


def _doc_of(chunk_id: str) -> str:
    return chunk_id.split("@", 1)[0]


def _median_minutes(durations: list[timedelta]) -> float | None:
    if not durations:
        return None
    return round(statistics.median(d.total_seconds() for d in durations) / 60, 1)


# ---------- computation ----------------------------------------------------------------


def compute_report(
    *,
    now: datetime,
    window_hours: int | None,
    steps: list[StepRecord],
    events: list[EventRecord],
    workflow_states: list[str],
    job_counts: dict[str, int],
    oldest_pending: datetime | None,
    workers: list[WorkerRecord],
    prices: Prices,
) -> MetricsReport:
    since = now - timedelta(hours=window_hours) if window_hours else None
    worker_stats = [_worker(w, now) for w in workers]
    any_online = any(w.status == "online" for w in worker_stats)
    by_step: dict[str, list[StepRecord]] = defaultdict(list)
    for s in steps:
        by_step[s.step].append(s)

    agents = [
        _agent(key, name, kind, desc, by_step.get(key, []), any_online, prices)
        for key, name, kind, desc in AGENTS
    ]
    cost_in = sum(a.est_input_tokens for a in agents)
    cost_out = sum(a.est_output_tokens for a in agents)
    bucket: Literal["hour", "day"] = "hour" if window_hours and window_hours <= 48 else "day"
    return MetricsReport(
        generated_at=now,
        window_hours=window_hours,
        since=since,
        bucket=bucket,
        model_providers=sorted(
            {str(s.versions["provider"]) for s in steps if s.versions.get("provider")}
        ),
        agents=agents,
        quality=_quality(by_step),
        retrieval=_retrieval(by_step.get("knowledge", [])),
        human=_human(events, len(by_step.get("knowledge", []))),
        workflows=_workflows(events, workflow_states),
        queue=QueueStats(
            pending=job_counts.get("pending", 0),
            running=job_counts.get("running", 0),
            failed=job_counts.get("failed", 0),
            done=job_counts.get("done", 0),
            oldest_pending_seconds=round((now - oldest_pending).total_seconds(), 1)
            if oldest_pending
            else None,
        ),
        workers=worker_stats,
        cost=CostStats(
            est_input_tokens=cost_in,
            est_output_tokens=cost_out,
            est_cost_usd=round(sum(a.est_cost_usd for a in agents), 4),
            priced=bool(prices.per_1k_input_usd or prices.per_1k_output_usd),
        ),
        series=_series(steps, events, now, since, bucket),
    )


def _worker(w: WorkerRecord, now: datetime) -> WorkerStats:
    age = (now - w.last_seen_at).total_seconds()
    status: Literal["online", "stale", "stopped", "offline"]
    if w.status == "stopped":
        status = "stopped"
    elif age <= ONLINE_SECONDS:
        status = "online"
    elif age <= STALE_SECONDS:
        status = "stale"
    else:
        status = "offline"
    return WorkerStats(
        worker_id=w.worker_id,
        status=status,
        started_at=w.started_at,
        last_seen_at=w.last_seen_at,
        seconds_since_seen=round(age, 1),
        info=w.info,
    )


def _agent(
    key: str,
    name: str,
    kind: Literal["ai", "deterministic"],
    description: str,
    runs: list[StepRecord],
    any_online: bool,
    prices: Prices,
) -> AgentStats:
    outcomes = Counter(r.status for r in runs)
    failures = sum(n for status, n in outcomes.items() if status in AI_FAILURES | GUARD_FAILURES)
    successes = sum(
        n for status, n in outcomes.items() if status in {"succeeded", "passed", "verified"}
    )
    latencies = [(r.finished_at - r.started_at).total_seconds() * 1000 for r in runs]
    in_chars = sum(int(r.output.get("usage", {}).get("input_chars", 0)) for r in runs)
    out_chars = sum(int(r.output.get("usage", {}).get("output_chars", 0)) for r in runs)
    tokens_in, tokens_out = est_tokens(in_chars), est_tokens(out_chars)
    latest = max(runs, key=lambda r: r.finished_at) if runs else None
    failure_rate = rate(failures, len(runs))

    health: Literal["healthy", "degraded", "idle", "offline"]
    if not any_online:
        health = "offline"
    elif not runs:
        health = "idle"
    elif failure_rate is not None and failure_rate >= 0.2:
        health = "degraded"
    else:
        health = "healthy"

    return AgentStats(
        key=key,
        name=name,
        kind=kind,
        description=description,
        health=health,
        runs=len(runs),
        outcomes=dict(outcomes),
        success_rate=rate(successes, len(runs)),
        failure_rate=failure_rate,
        latency=Latency(
            p50_ms=percentile(latencies, 50),
            p95_ms=percentile(latencies, 95),
            max_ms=round(max(latencies), 1) if latencies else None,
        ),
        last_run_at=latest.finished_at if latest else None,
        last_status=latest.status if latest else None,
        model=str(latest.versions.get("model"))
        if latest and latest.versions.get("model")
        else None,
        prompt_version=str(latest.versions["prompt"])
        if latest and latest.versions.get("prompt")
        else None,
        est_input_tokens=tokens_in,
        est_output_tokens=tokens_out,
        est_cost_usd=round(
            tokens_in / 1000 * prices.per_1k_input_usd
            + tokens_out / 1000 * prices.per_1k_output_usd,
            4,
        ),
    )


def _quality(by_step: dict[str, list[StepRecord]]) -> QualityStats:
    verifications = by_step.get("verification", [])
    rules_per_run = [{f["rule_id"] for f in v.output.get("findings", [])} for v in verifications]
    findings = Counter(rule for rules in rules_per_run for rule in rules)
    n = len(verifications)

    claims = grounded = citations = 0
    for k in by_step.get("knowledge", []):
        retrieved = {e["chunk_id"] for e in k.output.get("evidence", [])}
        for claim in (k.output.get("model_output") or {}).get("claims", []):
            claims += 1
            citations += len(claim["citations"])
            grounded += set(claim["citations"]) <= retrieved

    tasks = proposals = settings = 0
    for p in by_step.get("planning", []):
        plan = p.output.get("model_output") or {}
        tasks += len(plan.get("tasks", []))
        proposals += sum(1 for t in plan.get("tasks", []) if t.get("is_proposal"))
        settings += len(plan.get("proposed_settings", []))

    ai_runs = [r for step in ("knowledge", "planning", "routing") for r in by_step.get(step, [])]
    knowledge_runs = by_step.get("knowledge", [])
    abstentions: Counter[str] = Counter()
    for k in knowledge_runs:
        if k.status == "abstained":
            reason = k.output.get("abstain_reason") or (k.output.get("model_output") or {}).get(
                "abstain_reason"
            )
            abstentions[str(reason or "unspecified")] += 1

    return QualityStats(
        verification_runs=n,
        verified=sum(1 for v in verifications if v.status == "verified"),
        with_findings=sum(1 for v in verifications if v.status == "findings"),
        findings_by_rule=dict(sorted(findings.items())),
        hallucination_proxy_rate=rate(
            sum(1 for rules in rules_per_run if rules & {"VER-001", "VER-002"}), n
        ),
        fabricated_citation_rate=rate(findings["VER-001"], n),
        unsupported_task_rate=rate(findings["VER-002"], n),
        unsafe_suggestion_rate=rate(findings["VER-004"], n),
        claims_total=claims,
        grounded_claim_rate=rate(grounded, claims),
        avg_citations_per_claim=round(citations / claims, 2) if claims else None,
        tasks_total=tasks,
        proposal_task_share=rate(proposals, tasks),
        suggested_settings_total=settings,
        ai_runs=len(ai_runs),
        invalid_output_rate=rate(
            sum(1 for r in ai_runs if r.status == "invalid_output"), len(ai_runs)
        ),
        analysis_runs=len(knowledge_runs),
        abstention_rate=rate(sum(abstentions.values()), len(knowledge_runs)),
        abstentions_by_reason=dict(abstentions),
    )


def _retrieval(knowledge_runs: list[StepRecord]) -> RetrievalStats:
    evidence_counts, document_counts = [], []
    cited: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    indexes: set[str] = set()
    for k in knowledge_runs:
        evidence = k.output.get("evidence", [])
        if "evidence" in k.output:
            evidence_counts.append(len(evidence))
            document_counts.append(len({e["doc_id"] for e in evidence}))
        for claim in (k.output.get("model_output") or {}).get("claims", []):
            cited.update(_doc_of(c) for c in claim["citations"])
        missing.update(k.output.get("missing_topics", []))
        if k.versions.get("retrieval_index"):
            indexes.add(str(k.versions["retrieval_index"]))
    return RetrievalStats(
        runs=len(knowledge_runs),
        avg_evidence_chunks=round(statistics.mean(evidence_counts), 1) if evidence_counts else None,
        avg_documents=round(statistics.mean(document_counts), 1) if document_counts else None,
        top_cited_documents=[DocumentCount(doc_id=d, citations=c) for d, c in cited.most_common(6)],
        missing_topics=dict(missing.most_common()),
        index_versions=sorted(indexes),
    )


def _human(events: list[EventRecord], analysis_runs: int) -> HumanStats:
    actions = Counter(e.action for e in events)
    escalations = actions["ANALYSIS_NEEDS_REVIEW"] + actions["VERIFICATION_FINDINGS"]

    # Time from entering PENDING_APPROVAL to the final human decision, per workflow revision.
    entered: dict[tuple[str, int], datetime] = {}
    waits: list[timedelta] = []
    for e in sorted(events, key=lambda e: e.occurred_at):
        key = (e.workflow_id, e.revision)
        if e.to_state == "PENDING_APPROVAL" and key not in entered:
            entered[key] = e.occurred_at
        elif e.action in {"APPROVE_FINAL", "REJECT"} and key in entered:
            waits.append(e.occurred_at - entered.pop(key))

    return HumanStats(
        approvals=actions["APPROVE_PARTIAL"] + actions["APPROVE_FINAL"],
        rejections=actions["REJECT"],
        escalations_to_humans=escalations,
        escalation_rate=rate(escalations, analysis_runs),
        triage_accepted=actions["TRIAGE_ACCEPT"],
        triage_rejected=actions["TRIAGE_REJECT"],
        denied_attempts=sum(n for a, n in actions.items() if a.startswith("DENIED_")),
        median_minutes_to_decision=_median_minutes(waits),
    )


def _workflows(events: list[EventRecord], states: list[str]) -> WorkflowStats:
    actions = Counter(e.action for e in events)
    approved = actions["FINAL_CHECK_PASSED"]
    rejected = actions["REJECT"] + actions["TRIAGE_REJECT"]
    failed = actions["VALIDATION_BLOCKED"] + actions["FINAL_CHECK_BLOCKED"]

    submitted_at: dict[str, datetime] = {}
    lead_times: list[timedelta] = []
    for e in sorted(events, key=lambda e: e.occurred_at):
        if e.action == "SUBMIT":
            submitted_at[e.workflow_id] = e.occurred_at
        elif e.action == "FINAL_CHECK_PASSED" and e.workflow_id in submitted_at:
            lead_times.append(e.occurred_at - submitted_at[e.workflow_id])

    return WorkflowStats(
        total=len(states),
        by_state=dict(Counter(states).most_common()),
        submitted=actions["SUBMIT"],
        approved=approved,
        rejected=rejected,
        validation_failed=failed,
        cancelled=actions["CANCEL"],
        approval_rate=rate(approved, approved + rejected),
        median_minutes_submit_to_approved=_median_minutes(lead_times),
    )


def _series(
    steps: list[StepRecord],
    events: list[EventRecord],
    now: datetime,
    since: datetime | None,
    bucket: Literal["hour", "day"],
) -> list[SeriesPoint]:
    size = timedelta(hours=1) if bucket == "hour" else timedelta(days=1)
    earliest = min([s.finished_at for s in steps] + [e.occurred_at for e in events], default=now)
    start = since or earliest
    start = (
        start.replace(minute=0, second=0, microsecond=0)
        if bucket == "hour"
        else start.replace(hour=0, minute=0, second=0, microsecond=0)
    )
    points: dict[datetime, dict[str, int]] = {}
    t = start
    while t <= now:
        points[t] = {"ai_runs": 0, "ai_failures": 0, "escalations": 0, "guard_runs": 0}
        t += size

    def slot(at: datetime) -> dict[str, int] | None:
        index = int((at - start) / size)
        return points.get(start + index * size)

    ai_steps = {"knowledge", "planning", "routing"}
    for s in steps:
        p = slot(s.finished_at)
        if p is None:
            continue
        if s.step in ai_steps:
            p["ai_runs"] += 1
            p["ai_failures"] += s.status in AI_FAILURES
        else:
            p["guard_runs"] += 1
    for e in events:
        if e.action in {"ANALYSIS_NEEDS_REVIEW", "VERIFICATION_FINDINGS"}:
            p = slot(e.occurred_at)
            if p is not None:
                p["escalations"] += 1
    return [SeriesPoint(start=k.astimezone(UTC), **v) for k, v in points.items()]
