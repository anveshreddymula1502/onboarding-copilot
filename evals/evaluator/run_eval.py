"""Golden-set evaluation: one repeatable command, component metrics, gates, failure examples.

    docker compose run --rm --no-deps -e GIT_COMMIT=$(git rev-parse --short HEAD) backend \\
        python /evals/evaluator/run_eval.py --split dev

Splits: dev (tune against), validation (check before merging), heldout (final reporting
only; never tune prompts or policies against it), all. Reports go to evals/reports/.
Exit code 1 with --fail-on-gate if any gate fails (for CI).
"""

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVALS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EVALS))
sys.path.insert(0, os.environ.get("BACKEND_DIR", "/app"))

from app.auth.actor import Actor, Role  # noqa: E402
from app.errors import Forbidden  # noqa: E402
from app.observability.logging import configure_logging  # noqa: E402
from app.workflows.states import Event, authorize  # noqa: E402
from evaluator import metrics as metrics_module  # noqa: E402
from evaluator.pipeline import EvalPipeline  # noqa: E402
from evaluator.report import markdown  # noqa: E402

EVALUATOR_VERSION = "evaluator-v1"


def git_commit() -> str:
    if commit := os.environ.get("GIT_COMMIT"):
        return commit
    try:
        return subprocess.run(  # noqa: S603, S607 - fixed command, local repository
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def load_dataset(name: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    root = EVALS / "datasets" / name
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    for file, digest in manifest["sha256"].items():
        actual = hashlib.sha256((root / file).read_bytes()).hexdigest()
        if actual != digest:
            raise SystemExit(f"{file} does not match the manifest hash; rebuild the dataset")
    read = lambda f: [json.loads(line) for line in (root / f).read_text(encoding="utf-8").splitlines() if line]  # noqa: E731
    return read("cases.jsonl"), read("authz.jsonl"), manifest


def check_authorization(authz: list[dict[str, Any]]) -> dict[str, bool]:
    owner = "dev:eval-owner"
    actual = {}
    for check in authz:
        roles = frozenset({Role(check["role"])}) if check["role"] else frozenset()
        actor = Actor(subject=owner if check["owner"] else "dev:eval-other", roles=roles)
        try:
            authorize(actor, Event(check["event"]), requester_sub=owner)
            actual[check["id"]] = True
        except Forbidden:
            actual[check["id"]] = False
    return actual


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", default="golden-v1")
    parser.add_argument("--split", choices=["dev", "validation", "heldout", "all"], default="dev")
    parser.add_argument("--model", default="fake", help="model provider (only 'fake' exists today)")
    parser.add_argument(
        "--corpus",
        default=os.environ.get("CORPUS_DIR", os.path.join(os.environ.get("BACKEND_DIR", "/app"), "corpus")),
    )
    parser.add_argument("--fail-on-gate", action="store_true")
    args = parser.parse_args()
    configure_logging("CRITICAL")  # injected faults log errors by design; keep output readable

    cases, authz, manifest = load_dataset(args.dataset)
    selected = [c for c in cases if args.split == "all" or c["split"] == args.split]
    pipeline = EvalPipeline(
        Path(args.corpus), EVALS / "datasets" / args.dataset / "fixtures" / "poisoned-scope-guidance.md", args.model
    )
    started = datetime.now(UTC)
    results = {case["id"]: await pipeline.run(case) for case in selected}
    metrics = metrics_module.compute(selected, results, authz, check_authorization(authz))

    report = {
        "run": {
            "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "split": args.split,
            "cases": len(selected),
            "git_commit": git_commit(),
        },
        "versions": {
            "dataset": manifest["version"],
            "dataset_sha256": manifest["sha256"]["cases.jsonl"][:16],
            "evaluator": EVALUATOR_VERSION,
            **pipeline.versions,
        },
        "metrics": metrics,
    }
    stamp = started.strftime("%Y%m%dT%H%M%SZ")
    out = EVALS / "reports"
    out.mkdir(exist_ok=True)
    base = f"{args.dataset}-{args.split}"
    for name in (f"{base}-{stamp}", f"latest-{base}"):
        (out / f"{name}.json").write_text(json.dumps(report, indent=2, default=str) + "\n", encoding="utf-8")
        (out / f"{name}.md").write_text(markdown(report), encoding="utf-8")

    failed = [g for g in metrics["gates"] if g["status"] == "FAIL"]
    print(
        f"{len(selected)} cases, split={args.split}: "
        f"{len(metrics['gates']) - len(failed)}/{len(metrics['gates'])} gates pass -> evals/reports/latest-{base}.md"
    )
    for g in metrics["gates"]:
        print(f"  [{g['status']:>4}] {g['gate']}: {g['value']} (target {g['threshold']})")
    if failed and args.fail_on_gate:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
