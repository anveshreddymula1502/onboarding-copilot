# Deployment

## Before you start
- CI is green on the commit: backend, frontend, evaluation gates on all splits, manifests, image scan.
- The change log names any migration. Migrations must be **backwards compatible** with the version currently running (expand/contract): add columns or tables first, switch code to use them, remove old ones in a later release. This keeps rollback a Deployment-only operation.
- Changes to prompts, models, retrieval, the corpus or policy have a fresh evaluation report attached (`evals/reports/latest-*`), and no gate regressed.

## Steps (per environment: dev → staging → prod)
1. **Build and push images** tagged with the git SHA (CI builds them; the push step needs your registry). Record their digests.
2. **Set images:** dev and staging use the tag; prod pins the digest in `overlays/prod/kustomization.yaml`.
   ```sh
   cd deploy/kubernetes/overlays/staging
   kustomize edit set image registry.example.com/onboarding/backend:<sha> registry.example.com/onboarding/frontend:<sha>
   ```
3. **Check the secret exists:** `onboarding-secrets` must have the keys `database-url` (app role) and `migrator-database-url` (schema owner), provisioned by the secret store. Never commit it.
4. **Run migrations and grants:**
   ```sh
   kubectl -n onboarding-staging delete job onboarding-migrate --ignore-not-found
   kubectl apply -k deploy/kubernetes/overlays/staging   # creates the Job with the new image
   kubectl -n onboarding-staging wait --for=condition=complete job/onboarding-migrate --timeout=10m
   ```
   If the Job fails, stop: nothing user-facing has changed yet. Read its logs (`kubectl logs job/onboarding-migrate -c migrate`).
5. **Roll out** (the same `apply -k` updates the Deployments; `maxUnavailable: 0` keeps capacity):
   ```sh
   kubectl -n onboarding-staging rollout status deploy/onboarding-api --timeout=5m
   kubectl -n onboarding-staging rollout status deploy/onboarding-worker --timeout=5m
   kubectl -n onboarding-staging rollout status deploy/onboarding-frontend --timeout=5m
   ```
6. **Verify:**
   - `/health/ready` is 200 through the ingress;
   - the AI operations dashboard shows workers online and healthy agents;
   - submit one synthetic request and watch it reach `PENDING_APPROVAL`;
   - no new alerts within 15 minutes.
7. **Verify the audit log** in staging and prod after any migration that touches audit tables:
   `kubectl exec deploy/onboarding-api -- python -m app.persistence.verify_audit`

If anything in steps 5–7 fails, follow [rollback.md](rollback.md).
