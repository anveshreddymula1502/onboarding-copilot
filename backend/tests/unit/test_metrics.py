"""AI operations metrics: each formula checked on small, hand-built records."""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.metrics.compute import (
    EventRecord,
    Prices,
    StepRecord,
    WorkerRecord,
    compute_report,
    percentile,
)

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


def step(
    step: str,
    status: str,
    output: dict[str, Any] | None = None,
    ms: int = 100,
    wf: str = "w1",
    minutes_ago: int = 10,
    versions: dict[str, Any] | None = None,
) -> StepRecord:
    finished = NOW - timedelta(minutes=minutes_ago)
    return StepRecord(
        workflow_id=wf,
        revision=1,
        step=step,
        status=status,
        output=output or {},
        versions=versions or {},
        started_at=finished - timedelta(milliseconds=ms),
        finished_at=finished,
    )


def event(
    action: str, wf: str = "w1", to_state: str | None = None, minutes_ago: int = 10
) -> EventRecord:
    return EventRecord(
        workflow_id=wf,
        revision=1,
        action=action,
        to_state=to_state,
        occurred_at=NOW - timedelta(minutes=minutes_ago),
    )


def report(**overrides: Any) -> Any:
    args: dict[str, Any] = {
        "now": NOW,
        "window_hours": 24,
        "steps": [],
        "events": [],
        "workflow_states": [],
        "job_counts": {},
        "oldest_pending": None,
        "workers": [
            WorkerRecord("w-1", NOW - timedelta(hours=1), NOW - timedelta(seconds=3), "running", {})
        ],
        "prices": Prices(),
    }
    args.update(overrides)
    return compute_report(**args)


def agent(r: Any, key: str) -> Any:
    return next(a for a in r.agents if a.key == key)


def knowledge(claims: list[list[str]], evidence: list[str]) -> dict[str, Any]:
    return {
        "evidence": [{"chunk_id": c, "doc_id": c.split("@")[0]} for c in evidence],
        "model_output": {"claims": [{"text": "t", "citations": c} for c in claims]},
        "usage": {"input_chars": 4000, "output_chars": 400},
    }


def test_percentile_nearest_rank() -> None:
    assert percentile([], 95) is None
    assert percentile([10, 20, 30, 40], 50) == 20
    assert percentile(list(range(1, 101)), 95) == 95


def test_agent_outcomes_rates_latency_and_health() -> None:
    steps = [
        step("planning", "succeeded", ms=100),
        step("planning", "succeeded", ms=300),
        step("planning", "invalid_output", ms=200),
        step(
            "planning",
            "unavailable",
            ms=900,
            versions={"model": "fake-model-v1", "prompt": "planning-v1"},
            minutes_ago=1,
        ),
    ]
    a = agent(report(steps=steps), "planning")
    assert a.runs == 4
    assert a.outcomes == {"succeeded": 2, "invalid_output": 1, "unavailable": 1}
    assert (a.success_rate, a.failure_rate) == (0.5, 0.5)
    assert a.health == "degraded"  # failure rate >= 20%
    assert (a.latency.p50_ms, a.latency.max_ms) == (200.0, 900.0)
    assert (a.last_status, a.model, a.prompt_version) == (
        "unavailable",
        "fake-model-v1",
        "planning-v1",
    )


def test_health_idle_and_offline() -> None:
    assert agent(report(), "routing").health == "idle"
    stopped = [WorkerRecord("w-1", NOW, NOW, "stopped", {})]
    assert (
        agent(report(workers=stopped, steps=[step("routing", "succeeded")]), "routing").health
        == "offline"
    )


def test_worker_status_from_heartbeat_age() -> None:
    workers = [
        WorkerRecord("fresh", NOW, NOW - timedelta(seconds=5), "running", {}),
        WorkerRecord("slow", NOW, NOW - timedelta(minutes=2), "running", {}),
        WorkerRecord("gone", NOW, NOW - timedelta(hours=1), "running", {}),
        WorkerRecord("done", NOW, NOW - timedelta(seconds=5), "stopped", {}),
    ]
    statuses = {w.worker_id: w.status for w in report(workers=workers).workers}
    assert statuses == {"fresh": "online", "slow": "stale", "gone": "offline", "done": "stopped"}


def test_grounded_claims_and_citation_density() -> None:
    steps = [
        step(
            "knowledge",
            "succeeded",
            knowledge([["a@1#1"], ["a@1#1", "b@1#1"], ["x@9#9"]], ["a@1#1", "b@1#1"]),
        ),
    ]
    q = report(steps=steps).quality
    assert q.claims_total == 3
    assert q.grounded_claim_rate == round(2 / 3, 4)  # the x@9#9 citation was never retrieved
    assert q.avg_citations_per_claim == round(4 / 3, 2)


def test_hallucination_proxies_from_verification_findings() -> None:
    def verification(*rules: str) -> StepRecord:
        return step(
            "verification",
            "findings" if rules else "verified",
            {"findings": [{"rule_id": r} for r in rules]},
        )

    steps = [
        verification(),
        verification(),
        verification("VER-001"),
        verification("VER-002", "VER-004"),
        verification("VER-004"),
    ]
    q = report(steps=steps).quality
    assert (q.verification_runs, q.verified, q.with_findings) == (5, 2, 3)
    assert q.findings_by_rule == {"VER-001": 1, "VER-002": 1, "VER-004": 2}
    assert q.fabricated_citation_rate == 0.2
    assert q.unsupported_task_rate == 0.2
    assert q.unsafe_suggestion_rate == 0.4
    assert q.hallucination_proxy_rate == 0.4  # runs with VER-001 or VER-002


def test_abstention_and_invalid_output_rates() -> None:
    steps = [
        step("knowledge", "succeeded", knowledge([["a@1#1"]], ["a@1#1"])),
        step(
            "knowledge",
            "abstained",
            {"abstain_reason": "insufficient_evidence", "missing_topics": ["key-management"]},
        ),
        step(
            "knowledge", "abstained", {"model_output": {"abstain_reason": "conflicting_evidence"}}
        ),
        step("planning", "invalid_output"),
    ]
    r = report(steps=steps)
    assert r.quality.abstention_rate == round(2 / 3, 4)
    assert r.quality.abstentions_by_reason == {
        "insufficient_evidence": 1,
        "conflicting_evidence": 1,
    }
    assert r.quality.invalid_output_rate == 0.25  # 1 of 4 AI runs
    assert r.retrieval.missing_topics == {"key-management": 1}


def test_retrieval_top_documents() -> None:
    steps = [
        step(
            "knowledge",
            "succeeded",
            knowledge(
                [["std-pkce@1.0#1"], ["std-pkce@1.0#2", "std-scopes@3.1#1"]],
                ["std-pkce@1.0#1", "std-pkce@1.0#2", "std-scopes@3.1#1"],
            ),
        ),
    ]
    r = report(steps=steps).retrieval
    assert [(d.doc_id, d.citations) for d in r.top_cited_documents] == [
        ("std-pkce", 2),
        ("std-scopes", 1),
    ]
    assert (r.avg_evidence_chunks, r.avg_documents) == (3, 2)


def test_tokens_and_cost() -> None:
    steps = [step("knowledge", "succeeded", knowledge([], []))]
    unpriced = report(steps=steps)
    assert (unpriced.cost.est_input_tokens, unpriced.cost.est_output_tokens) == (1000, 100)
    assert (unpriced.cost.est_cost_usd, unpriced.cost.priced) == (0.0, False)
    priced = report(steps=steps, prices=Prices(per_1k_input_usd=0.003, per_1k_output_usd=0.015))
    assert priced.cost.est_cost_usd == 0.0045 and priced.cost.priced


def test_human_oversight_and_decision_time() -> None:
    events = [
        event("VERIFIED", "w1", "PENDING_APPROVAL", minutes_ago=60),
        event("APPROVE_PARTIAL", "w1", "PENDING_APPROVAL", minutes_ago=50),
        event("APPROVE_FINAL", "w1", "FINAL_CHECK", minutes_ago=30),  # 30 min after entering
        event("ANALYSIS_NEEDS_REVIEW", "w2", "NEEDS_REVIEW", minutes_ago=40),
        event("TRIAGE_ACCEPT", "w2", "PENDING_APPROVAL", minutes_ago=20),
        event("REJECT", "w2", "REJECTED", minutes_ago=10),  # 10 min after entering
        event("DENIED_CANCEL", "w2"),
    ]
    steps = [step("knowledge", "succeeded", wf="w1"), step("knowledge", "abstained", wf="w2")]
    h = report(events=events, steps=steps).human
    assert (h.approvals, h.rejections, h.triage_accepted, h.denied_attempts) == (2, 1, 1, 1)
    assert (h.escalations_to_humans, h.escalation_rate) == (1, 0.5)
    assert h.median_minutes_to_decision == 20.0


def test_workflow_outcomes_and_lead_time() -> None:
    events = [
        event("SUBMIT", "w1", minutes_ago=90),
        event("FINAL_CHECK_PASSED", "w1", minutes_ago=30),
        event("SUBMIT", "w2", minutes_ago=50),
        event("REJECT", "w2", minutes_ago=40),
        event("SUBMIT", "w3", minutes_ago=20),
        event("VALIDATION_BLOCKED", "w3", minutes_ago=19),
    ]
    w = report(
        events=events, workflow_states=["APPROVED", "REJECTED", "VALIDATION_FAILED"]
    ).workflows
    assert (w.submitted, w.approved, w.rejected, w.validation_failed) == (3, 1, 1, 1)
    assert w.approval_rate == 0.5
    assert w.median_minutes_submit_to_approved == 60.0
    assert w.by_state == {"APPROVED": 1, "REJECTED": 1, "VALIDATION_FAILED": 1}


def test_queue_and_series() -> None:
    r = report(
        job_counts={"pending": 2, "done": 7},
        oldest_pending=NOW - timedelta(seconds=90),
        steps=[
            step("knowledge", "succeeded", minutes_ago=30),
            step("routing", "timed_out", minutes_ago=30),
            step("validation", "passed", minutes_ago=30),
        ],
        events=[event("ANALYSIS_NEEDS_REVIEW", minutes_ago=30)],
    )
    assert (r.queue.pending, r.queue.done, r.queue.oldest_pending_seconds) == (2, 7, 90.0)
    assert r.bucket == "hour" and len(r.series) in (24, 25)
    totals = {
        k: sum(getattr(p, k) for p in r.series)
        for k in ("ai_runs", "ai_failures", "escalations", "guard_runs")
    }
    assert totals == {"ai_runs": 2, "ai_failures": 1, "escalations": 1, "guard_runs": 1}


def test_all_time_window_uses_daily_buckets() -> None:
    r = report(window_hours=None, steps=[step("knowledge", "succeeded", minutes_ago=60 * 24 * 3)])
    assert r.bucket == "day" and r.since is None
    assert sum(p.ai_runs for p in r.series) == 1
