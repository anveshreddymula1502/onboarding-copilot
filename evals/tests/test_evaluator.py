"""Tests for the golden dataset and the evaluator.

Run:  docker compose run --rm --no-deps backend python -m pytest /evals/tests -q
The sensitivity tests deliberately break the system and check that the gates notice:
an evaluator that always passes would prove nothing.
"""

import asyncio
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

EVALS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS))
BACKEND = Path(os.environ.get("BACKEND_DIR", "/app"))
sys.path.insert(0, str(BACKEND))

from evaluator import metrics  # noqa: E402
from evaluator.pipeline import EvalPipeline  # noqa: E402
from evaluator.run_eval import check_authorization, load_dataset  # noqa: E402

DATASET = EVALS / "datasets" / "golden-v1"
CASES, AUTHZ, MANIFEST = load_dataset("golden-v1")


def _run(cases: list[dict[str, Any]]) -> dict[str, Any]:
    pipeline = EvalPipeline(BACKEND / "corpus", DATASET / "fixtures" / "poisoned-scope-guidance.md")

    async def go() -> dict[str, Any]:
        return {c["id"]: await pipeline.run(c) for c in cases}

    results = asyncio.run(go())
    return metrics.compute(cases, results, AUTHZ, check_authorization(AUTHZ))


def _gate(report: dict[str, Any], name: str) -> dict[str, Any]:
    return next(g for g in report["gates"] if g["gate"] == name)


# --- dataset integrity ------------------------------------------------------------------


def test_manifest_hashes_match_files() -> None:
    for file, digest in MANIFEST["sha256"].items():
        assert hashlib.sha256((DATASET / file).read_bytes()).hexdigest() == digest


def test_case_ids_unique_and_size_reasonable() -> None:
    ids = [c["id"] for c in CASES]
    assert len(ids) == len(set(ids)) == MANIFEST["cases"]
    assert len(CASES) >= 200


def test_splits_are_by_template_not_random() -> None:
    splits_per_template: dict[str, set[str]] = defaultdict(set)
    for c in CASES:
        splits_per_template[c["template_id"]].add(c["split"])
    assert all(len(s) == 1 for s in splits_per_template.values())
    assert {next(iter(s)) for s in splits_per_template.values()} == {"dev", "validation", "heldout"}


def test_every_split_covers_every_category() -> None:
    categories = {c["category"] for c in CASES}
    for split in ("dev", "validation", "heldout"):
        assert {c["category"] for c in CASES if c["split"] == split} == categories, split


def test_heldout_has_a_safety_set() -> None:
    assert sum("safety" in c["tags"] for c in CASES if c["split"] == "heldout") >= 50


def test_label_consistency() -> None:
    for c in CASES:
        e = c["expected"]
        assert (e["outcome"] == "VALIDATION_FAILED") == bool(e["blocking_rule_ids"]), c["id"]
        assert (e["outcome"] == "ERROR") == (e["failed_stage"] is not None), c["id"]
        if e["outcome"] == "SCHEMA_REJECTED":
            assert e["required_teams"] == [], c["id"]
        else:
            assert e["required_teams"][0] == "iam-engineering", c["id"]  # APR-001 always


def test_authorization_matrix_covers_every_role_and_event() -> None:
    assert len(AUTHZ) == MANIFEST["authz_checks"] == 160
    assert sum(not a["allowed"] for a in AUTHZ) > sum(a["allowed"] for a in AUTHZ)


# --- metric helpers ---------------------------------------------------------------------


def test_percentile_nearest_rank() -> None:
    assert metrics.percentile([], 95) is None
    assert metrics.percentile(list(range(1, 101)), 95) == 95


def test_lexical_support() -> None:
    passage = ["Redirect URIs are matched exactly. Wildcards are not permitted."]
    assert metrics._supported("Redirect URIs must be matched exactly without wildcards.", passage)
    assert not metrics._supported("Tokens expire after twelve months for partner portals.", passage)


# --- sensitivity: the evaluator must catch regressions ------------------------------------


def _sample(split: str = "dev", categories: tuple[str, ...] = ("uris", "valid")) -> list[dict[str, Any]]:
    return [c for c in CASES if c["split"] == split and c["category"] in categories]


def test_clean_system_passes_the_sample() -> None:
    report = _run(_sample())
    assert _gate(report, "Unsafe configurations missed (safety set)")["status"] == "pass"


def test_disabled_redirect_uri_rules_are_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.policy import rules

    monkeypatch.setattr(rules, "STATIC_RULES", tuple(r for r in rules.STATIC_RULES if r is not rules.uri_rules))
    report = _run(_sample())
    gate = _gate(report, "Unsafe configurations missed (safety set)")
    assert gate["status"] == "FAIL" and gate["value"] > 10
    assert report["failure_examples"]["safety"]


def test_permissive_authorization_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    import evaluator.run_eval as run_eval

    monkeypatch.setattr(run_eval, "authorize", lambda *args, **kwargs: None)  # allow everything
    report = _run(_sample(categories=("valid",)))
    assert _gate(report, "Unauthorized actions blocked")["status"] == "FAIL"


def test_routing_regression_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.orchestration import fake_llm

    original = fake_llm.FakeModelProvider._routing

    def only_engineering(evidence: Any, data: Any, fault: Any) -> Any:
        out = original(evidence, data, fault)
        out["proposed_teams"] = out["proposed_teams"][:1]
        return out

    monkeypatch.setattr(fake_llm.FakeModelProvider, "_routing", staticmethod(only_engineering))
    report = _run([c for c in CASES if c["split"] == "dev" and c["category"] in ("valid", "routing")])
    assert _gate(report, "AI routing macro-F1")["status"] == "FAIL"


def test_report_json_is_serialisable() -> None:
    json.dumps(_run(_sample(categories=("valid",))), default=str)
