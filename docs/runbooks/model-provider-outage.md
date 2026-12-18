# Model provider outage or degradation

## What the system already does
- **Outages and timeouts:** the model is called with a timeout and retried at most twice. After that the request goes to `ERROR` (stage `ANALYZING`), and an operator retries it when the provider recovers.
- **Invalid output:** never retried. The request goes to `NEEDS_REVIEW`, and IAM Engineering triages it by hand.
- **Fabricated citations, uncited tasks and unsafe suggestions:** caught by verification (VER-001/002/004) and sent to `NEEDS_REVIEW`. AI output can never approve a request or change the required approvers.

So an outage **delays** requests and **shifts work to people**; it does not create unsafe approvals.

## During an outage (OnboardingModelUnavailable)
1. Confirm on the provider's status page, and on the dashboard: *AI agent results* shows `unavailable` and `timed_out`.
2. Tell requesters that requests are delayed. The requester view already says "Delayed by a system issue".
3. Let requests collect in `ERROR`. **Do not** retry them in a loop while the provider is down.
4. When the provider recovers, operators retry the requests in `ERROR` (list them with `onboarding_workflows{state="ERROR"}`, or in the UI's "Needs your attention" tab as `olivia`).
5. If the outage is long, IAM Engineering may handle urgent requests manually. Approvals still go through the normal teams.

## Quality degradation (OnboardingModelInvalidOutput / OnboardingHallucinationProxy)
1. Check the model version and prompt version on the AI operations page (agent cards, worker list) and in step results. Did either change?
2. Run the golden evaluation against the current configuration (`evals/README.md`) and compare it with the last good report.
3. If a model or prompt change caused it, revert the change (a new release; [rollback.md](rollback.md)) and re-run the evaluation.
4. Add the failing patterns as new golden cases.

## Changing provider or model
This is treated as a release:
- it needs an approved provider and data-handling review (synthetic data only until approved);
- golden evaluation on all splits with `--fail-on-gate`;
- held-out results are reported, never tuned against;
- dashboard prices (`MODEL_COST_PER_1K_*`) updated.
