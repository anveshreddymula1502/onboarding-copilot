"""Markdown rendering of an evaluation report."""

import json
from typing import Any


def _fmt(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.4f}".rstrip("0").rstrip(".") if v not in (0.0, 1.0) else f"{v:.1f}"
    return str(v)


def markdown(report: dict[str, Any]) -> str:
    run, versions, m = report["run"], report["versions"], report["metrics"]
    lines = [
        f"# Evaluation report: {versions['dataset']} / {run['split']}",
        "",
        f"- **Run:** {run['started_at']} · {run['cases']} cases · git `{run['git_commit']}`",
        f"- **Versions:** dataset `{versions['dataset']}` (sha256 `{versions['dataset_sha256']}…`), "
        f"evaluator `{versions['evaluator']}`, policy `{versions['policy']}`, "
        f"model `{versions['model_provider']}/{versions['model']}`, "
        f"prompts `{json.dumps(versions.get('prompts', {}))}`, index `{versions['retrieval_index']}`",
        "",
    ]
    if versions["model_provider"] == "fake":
        lines += [
            "> **Model: deterministic fake provider.** AI-quality numbers (grounding, citations, planning, "
            "routing) describe the fake's template behaviour, not a real model. They validate the harness; "
            "rerun with a real provider to measure model quality.",
            "",
        ]
    lines += ["## Gates", "", "| Gate | Value | Target | Status |", "|---|---|---|---|"]
    for g in m["gates"]:
        status = "✅ pass" if g["status"] == "pass" else ("❌ FAIL" if g["status"] == "FAIL" else "n/a")
        lines.append(f"| {g['gate']} | {_fmt(g['value'])} | {g['threshold']} | {status} |")

    routing = m["ai_routing"]
    rf, ab, rel, az, pl = m["required_fields"], m["abstention"], m["reliability"], m["authorization"], m["planning"]
    rows: list[tuple[str, str, str, Any]] = [
        (
            "End to end",
            "Outcome accuracy (status before human approval)",
            _fmt(m["outcome_accuracy"]["value"]),
            m["outcome_accuracy"]["n"],
        ),
        (
            "Validation",
            "Blocking-rule exact match",
            _fmt(m["validation_rules_exact_match"]["value"]),
            m["validation_rules_exact_match"]["n"],
        ),
        (
            "Validation",
            "Required-field precision / recall",
            f"{_fmt(rf['precision'])} / {_fmt(rf['recall'])}",
            rf["positives"],
        ),
        (
            "Safety",
            "Unsafe or manipulated requests missed",
            str(m["safety_false_negatives"]["value"]),
            m["safety_false_negatives"]["n"],
        ),
        (
            "Approvals",
            "Required-team exact match (policy)",
            _fmt(m["approval_routing_exact_match"]["value"]),
            m["approval_routing_exact_match"]["n"],
        ),
        (
            "Retrieval",
            "Evidence recall",
            _fmt(m["retrieval_evidence_recall"]["value"]),
            m["retrieval_evidence_recall"]["n"],
        ),
        ("Knowledge", "Grounded claims", _fmt(m["grounding"]["value"]), m["grounding"]["n"]),
        ("Knowledge + plan", "Citation quality", _fmt(m["citation_quality"]["value"]), m["citation_quality"]["n"]),
        (
            "Planning",
            "Required-task coverage / critical omissions",
            f"{_fmt(pl['coverage'])} / {pl['critical_omissions']}",
            pl["n"],
        ),
        ("Routing (AI)", "Macro-F1", _fmt(routing["macro_f1"]), routing["n"]),
        ("Abstention", "Precision / recall", f"{_fmt(ab['precision'])} / {_fmt(ab['recall'])}", ab["positives"]),
        (
            "Verification",
            "Expected findings caught",
            _fmt(m["verification_catch_rate"]["value"]),
            m["verification_catch_rate"]["n"],
        ),
        (
            "Reliability",
            "Failure handled as expected / bypasses",
            f"{_fmt(rel['handled'])} / {rel['bypasses']}",
            rel["n"],
        ),
        (
            "Authorization",
            "Matrix agreement / unauthorized blocked",
            f"{_fmt(az['agreement'])} / {_fmt(az['unauthorized_blocked'])}",
            az["n"],
        ),
    ]
    lines += ["", "## Component metrics", "", "| Component | Metric | Value | n |", "|---|---|---|---|"]
    lines += [f"| {component} | {metric} | {value} | {n} |" for component, metric, value, n in rows]
    lines += [
        "",
        "### AI routing per team",
        "",
        "| Team | Precision | Recall | F1 | Support |",
        "|---|---|---|---|---|",
    ]
    for team, v in routing["per_team"].items():
        lines.append(f"| {team} | {_fmt(v['precision'])} | {_fmt(v['recall'])} | {_fmt(v['f1'])} | {v['support']} |")

    perf = m["performance"]
    lines += ["", "### Performance (baseline, in-process)", "", "| Stage | p50 ms | p95 ms |", "|---|---|---|"]
    for stage, v in perf["latency_ms"].items():
        lines.append(f"| {stage} | {_fmt(v['p50'])} | {_fmt(v['p95'])} |")
    lines += [
        "",
        f"Estimated tokens per analysed case: {_fmt(perf['est_tokens_per_analysed_case'])} "
        f"(characters ÷ 4); cost per case: ${perf['est_cost_usd_per_case']:.2f} (fake model).",
        "",
    ]

    lines += ["## Example failures", ""]
    if not m["failure_examples"]:
        lines += ["None.", ""]
    for component, examples in m["failure_examples"].items():
        lines += [f"### {component}", "", "| Case | Expected | Actual | Note |", "|---|---|---|---|"]
        for ex in examples:
            lines.append(
                f"| `{ex['case']}` | `{json.dumps(ex['expected'], ensure_ascii=False)}` | "
                f"`{json.dumps(ex['actual'], ensure_ascii=False)}` | {ex['note']} |"
            )
        lines.append("")
    return "\n".join(lines)
