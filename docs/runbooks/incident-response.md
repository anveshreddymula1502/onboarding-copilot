# Incident response

## First five minutes
1. **Acknowledge** the alert and open the Grafana dashboard *Identity Onboarding: operations* and the in-app **AI operations** page.
2. **Assess impact:**
   - Are logins failing (`auth_unavailable`)?
   - Is the API returning 5xx?
   - Are requests stuck (queue age, workers online)?
   - Are AI outputs being rejected?
3. **Remember the safety property:** failures fail *closed*. Nothing is approved and no IAM configuration changes because of an outage. The usual impact is delay, not unsafe approvals.

## By alert

| Alert | Likely cause | Action |
|---|---|---|
| OnboardingApiDown / ErrorRate | Bad release, database down, crash loop | `kubectl get pods`, `kubectl logs deploy/onboarding-api`; check `/health/ready` (database). If the cause is a release, [roll back](rollback.md). |
| OnboardingApiSlow | Database load, retrieval or model latency | Check database CPU and connections; check stage p95 on the dashboard. |
| OnboardingNoWorkerOnline | Worker crash loop, liveness kill, database credentials | `kubectl logs deploy/onboarding-worker`; the liveness probe restarts a stuck loop. Requests wait in the queue and nothing is lost. |
| OnboardingQueueBacklog | Too few workers, slow model | Scale `deploy/onboarding-worker`; check model latency ([model-provider-outage.md](model-provider-outage.md)). |
| OnboardingJobsFailing | Code bug or dependency raising errors | Worker logs show `job_failed` with `stage`, `workflow_id` and `ticket`. After 3 attempts the request goes to `ERROR`. |
| OnboardingWorkflowsInError | IAM, model or retrieval outage during a stage | Fix the dependency, then an **operator** retries each request (UI button, or `POST /api/v1/workflows/{id}/retry`). |
| OnboardingAuthProviderUnavailable | Identity provider or JWKS endpoint down, network policy | Check `AUTH_JWKS_URL` reachability from the API pods. Cached keys keep working; with none, logins fail closed (503). |
| OnboardingInvalidTokenSpike | Client misconfiguration, key rotation, probing | Check `auth_failure` log reasons; confirm the issuer's current keys. If the pattern looks malicious, involve security. |
| OnboardingModelUnavailable / InvalidOutput / HallucinationProxy | Model provider or prompt problem | [model-provider-outage.md](model-provider-outage.md) |

## Finding a specific request
Every API log line has `correlation_id`, `actor_sub`, `workflow_id` and `ticket`; worker lines have `workflow_id`, `job_id` and `ticket`. Users can quote their ticket (for example ONB-1015). The audit trail for a ticket is in the UI (Activity), or in SQL via [backup-restore.md](backup-restore.md#audit-access).

## Afterwards
- Write a short incident note: timeline, impact (tickets delayed), cause, and follow-ups.
- If an AI-quality issue was involved, add golden cases that reproduce it to the next dataset version (`evals/`).
