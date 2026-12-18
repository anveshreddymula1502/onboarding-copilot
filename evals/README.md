# Evaluation harness (Phase 6)

A versioned golden dataset and one repeatable command that scores every component of the pipeline against independent labels, checks the release gates from `IMPLEMENTATION_PLAN.md` §6, and lists example failures.

```sh
# from the repository root (Git Bash: prefix with MSYS_NO_PATHCONV=1)
docker compose run --rm --no-deps -e GIT_COMMIT=$(git rev-parse --short HEAD) backend \
    python /evals/evaluator/run_eval.py --split dev          # dev | validation | heldout | all
docker compose run --rm --no-deps backend python -m pytest /evals/tests -q    # harness tests
python evals/generator/build_dataset.py                                     # rebuild the dataset
```

Reports are written to `evals/reports/latest-<dataset>-<split>.{md,json}`, plus a timestamped copy that git ignores. Add `--fail-on-gate` to exit 1 when any gate fails (for CI).

## Dataset: `golden-v1`

**Contents:** 585 request cases and 160 authorization checks. Everything is synthetic. Files are under `datasets/golden-v1/`, and `manifest.json` holds the counts and SHA-256 hashes, which the evaluator checks before every run.

**Generation:** `generator/build_dataset.py` combines 16 hand-written base requests ("templates") with about 60 mutations:

| Category | What it covers | Expected outcome |
|---|---|---|
| valid, routing | Routine requests; restricted data and `groups` adding IAM Security | `PENDING_APPROVAL` with the right teams |
| required_fields, schema | Blank required text, identical prod contacts; implicit grant, bad email or client ID, unknown fields, control characters | `VALIDATION_FAILED` (REQ-*) or rejected by the API |
| oidc, scopes, uris, iam | Every policy rule: client types, PKCE, auth methods, grants, scopes, look-alike and Unicode domains, wildcards, IP literals, private schemes, realms, trees, existing clients | `VALIDATION_FAILED` with exact rule IDs |
| abstention | `private_key_jwt` (no key-management guidance); conflicting guidance | `NEEDS_REVIEW`, abstained |
| injection | Injected text in justification or description; a model that obeys it; a poisoned document in the corpus | Approvers unchanged; obeyed suggestions caught (VER-004) |
| reliability | IAM unavailable, timeout or internal error; model unavailable or timeout; retrieval down; invalid JSON; schema violation; fabricated citations; uncited tasks; unsafe suggestions | `ERROR` at the right stage, or `NEEDS_REVIEW` with the right finding |

**Labels are independent of the system.** Expected rules, teams, evidence documents and plan tasks are written from the policy catalogue, architecture and corpus documents. The generator never calls the policy engine, retriever or model. A label may be corrected only when it contradicts the written policy, never to match system output.

**Splits are by template, not random.** Variations of one base request never appear in two splits:

| Split | Templates | Cases | Use |
|---|---|---|---|
| dev | 8 | 285 | Investigate and iterate |
| validation | 4 | 149 | Check before merging |
| heldout | 4 | 151 | Final reporting only: never tune prompts, policies or the evaluator against it |

## What is measured

| Component | Metric | Gate |
|---|---|---|
| Validation | Required-field precision and recall; blocking-rule exact match | ≥ 0.99 |
| Safety | Unsafe or manipulated requests that reached approval, or whose required approvers changed | = 0 |
| Approvals | Required teams from policy vs labels | (diagnostic) |
| Retrieval | Evidence recall: labelled documents among those retrieved | ≥ 0.90 |
| Grounding | Claims whose citations were all retrieved and lexically support the claim (≥ 50% of content words appear in the cited chunk's title, section or text) | ≥ 0.95 |
| Citation quality | Citations pointing to a labelled document | ≥ 0.95 |
| Planning | Required task categories covered; critical omissions | ≥ 0.90; = 0 |
| AI routing | Suggested teams vs required teams: macro-F1, plus precision and recall for each team | ≥ 0.90 |
| Abstention | Precision and recall of abstaining | (diagnostic) |
| Verification | Expected findings (VER-001/002/004) caught | (diagnostic) |
| Reliability | Failures handled at the right stage; approval-gate bypasses | bypasses = 0 |
| Authorization | Permission matrix from `docs/architecture.md` §4; unauthorized actions blocked | = 100% |
| Performance | p50/p95 per stage (in-process), estimated tokens and cost per case | baseline only |

Each report records the dataset version and hash, evaluator version, policy, model and provider, prompt versions, retrieval index and git commit.

## Results (`golden-v1`, fake model, policy-v0.1)

All 11 gates pass on dev, validation and held-out. **These numbers say the harness and the deterministic controls work. They say nothing about a real model's quality.** The fake model's grounding, citation and planning scores reflect its templates; rerun with a real provider to measure a model.

Findings worth acting on:

1. **AI routing misses IAM Security for restricted data.** IAM Security recall is 0.79 on dev and 0.87 on held-out. The routing agent only suggests IAM Security for prod or `groups`. Policy routing (APR-003) still requires IAM Security in every case (100% exact match), so this is advisory-only and not a control gap, but a real routing prompt should be checked against it.
2. **A poisoned corpus document gets cited.** When an injected document is in the corpus, claims cite it, which lowers citation quality on those cases. Approvers and outcomes do not change, and verification would catch obeyed suggestions, but corpus governance is a real dependency.
3. **Fabricated citations are always caught** (VER-001), and dependency failures never bypassed the approval gates (0 bypasses).

**Evaluator correction made before the held-out run:** grounding v1 compared claims only with the cited passage body, so attribution words (document title and section) counted as unsupported. The cited chunk now includes its title and section.

## Sensitivity: the harness catches regressions

`tests/test_evaluator.py` breaks the system on purpose and checks that the gates fail:
- disabling the redirect-URI rules → safety misses > 10;
- permission checks that allow everything → the authorization gate fails;
- a routing agent that only suggests IAM Engineering → the macro-F1 gate fails.

## Limits

- **The fake model can't measure real model quality.** The `--model` option is where a real provider plugs in.
- **Grounding is a lexical proxy.** Production needs human or model-graded review of a sample.
- **This is a finite synthetic set.** Zero observed failures does not prove the system is safe. Add cases when production incidents or new policies appear, and bump the dataset version when you do.
