# Agentic AI design of the Identity Onboarding platform: interview guide

This guide explains how every agent in this project works, the strategy behind each design choice, and how to talk about it in an **Agentic AI Engineer** interview. Every claim points to code in this repository.

> **One-line pitch:** *"I built a governed, agentic onboarding pipeline for IAM. LLM agents retrieve cited guidance, draft plans and suggest reviewers, but deterministic guards validate every AI output, policy decides who must approve, and people make every decision. It ships with a 585-case golden evaluation set, 11 release gates in CI, and an operations dashboard for hallucination proxies, latency and cost."*

---

## 1. Architecture at a glance

```mermaid
flowchart LR
    subgraph Client["Untrusted: client"]
        UI["React UI<br/>(PKCE login)"]
    end

    subgraph Edge["Trust boundary: API"]
        API["FastAPI<br/>JWT check · RBAC · schema validation<br/>idempotency · rate limits"]
    end

    subgraph Core["Trusted core"]
        DB[("PostgreSQL<br/>workflows · revisions<br/>hash-chained audit log<br/>job queue · step results")]
        W["Worker / orchestrator<br/>(stage runner)"]
    end

    subgraph Deterministic["Deterministic guards"]
        V["Policy validation<br/>~35 rules"]
        VER["Verification guard<br/>VER-001..005"]
        FC["Final check"]
    end

    subgraph AI["AI agents (propose only)"]
        R["Retriever<br/>BM25, topic-scoped"]
        K["Knowledge agent"]
        P["Planning agent"]
        RT["Routing agent"]
    end

    IAM["IAM adapter<br/>READ-ONLY<br/>(mock / PingAM)"]
    LLM["ModelProvider<br/>(fake / Azure OpenAI)"]
    H["People<br/>reviewers · operators"]

    UI -->|bearer token| API
    API --> DB
    DB -->|jobs| W
    W --> V --> IAM
    W --> R --> K
    K --> P --> RT
    K & P & RT -.->|structured JSON| LLM
    W --> VER
    VER --> IAM
    W --> FC --> IAM
    W -->|step results + events| DB
    H -->|approve / reject / triage| API
```

**The governing principle, worth memorising:**

> **AI proposes. Deterministic code verifies. People decide.**
> No model output can approve a request, change the required approvers, or touch IAM configuration. The IAM adapter has **no write methods**, so there is no code path from a model to PingAM.

---

## 2. Agentic pattern: a governed workflow, not an autonomous agent

A useful framing for interviews is the workflow-to-agent spectrum:

| | Workflow (this project) | Autonomous agent |
|---|---|---|
| Control flow | Code decides the steps (a state machine) | The LLM decides the next action or tool |
| Best for | High-stakes, auditable, repeatable processes | Open-ended exploration, unknown step counts |
| Failure modes | Predictable; each step tested on its own | Loops, tool misuse, hard to audit |

**Why a workflow here:** access onboarding is a **security control**. Auditors need the same steps, the same rules, the same evidence and an explanation for every decision, so the LLM adds value inside steps, not in control flow.

The pipeline combines three well-known agentic patterns:
- **Prompt chaining:** knowledge → planning → routing, each step consuming the previous one's validated output.
- **Gates between steps:** deterministic validation before the model, verification after it.
- **Routing (advisory):** an LLM suggests reviewers, but a deterministic router (the APR rules) is authoritative.

**When I would add tool-calling autonomy:** read-only investigative tools, such as a model querying the IAM adapter to explain why a tree is missing, inside a sandboxed loop with a step budget, every tool call logged, and still no write tools.

---

## 3. End-to-end sequence

```mermaid
sequenceDiagram
    autonumber
    actor Alice as Requester
    participant API
    participant DB as PostgreSQL
    participant W as Worker
    participant V as Policy validation
    participant RAG as Retriever + agents
    participant G as Verification guard
    actor Rev as Reviewers

    Alice->>API: POST /workflows (token, Idempotency-Key)
    API->>DB: revision 1 + ticket + audit event + job (one transaction)
    W->>DB: claim job (SKIP LOCKED, lease)
    W->>V: validate(request)
    V-->>W: passed / blocked / incomplete
    alt blocked
        W->>DB: VALIDATION_FAILED (requester fixes and resubmits)
    else incomplete (IAM down)
        W->>DB: ERROR (operator retries; never a pass)
    else passed
        W->>RAG: required topics → retrieve → knowledge → planning → routing
        alt missing evidence / abstain / invalid output
            RAG-->>W: needs review
            W->>DB: NEEDS_REVIEW (IAM Engineering triages)
        else success
            W->>G: verify(citations, proposals, suggested settings)
            G-->>W: verified / findings
            W->>DB: PENDING_APPROVAL or NEEDS_REVIEW
        end
    end
    Rev->>API: approve / reject (one per required team, SOD enforced)
    API->>DB: last approval → FINAL_CHECK job
    W->>V: re-validate (state may have changed)
    W->>DB: APPROVED / VALIDATION_FAILED / ERROR
```

---

## 4. Workflow state machine

```mermaid
stateDiagram-v2
    [*] --> SUBMITTED
    SUBMITTED --> VALIDATING
    VALIDATING --> ANALYZING: rules pass
    VALIDATING --> VALIDATION_FAILED: rule broken
    VALIDATING --> ERROR: IAM unavailable
    ANALYZING --> VERIFYING: agents succeeded
    ANALYZING --> NEEDS_REVIEW: abstained / invalid output
    ANALYZING --> ERROR: model or retrieval down
    VERIFYING --> PENDING_APPROVAL: verified
    VERIFYING --> NEEDS_REVIEW: findings
    NEEDS_REVIEW --> PENDING_APPROVAL: triage accept (reason)
    NEEDS_REVIEW --> REJECTED: triage reject (reason)
    PENDING_APPROVAL --> PENDING_APPROVAL: partial approval
    PENDING_APPROVAL --> FINAL_CHECK: last approval
    PENDING_APPROVAL --> REJECTED: rejection (reason)
    FINAL_CHECK --> APPROVED
    FINAL_CHECK --> VALIDATION_FAILED
    VALIDATION_FAILED --> SUBMITTED: revise
    REJECTED --> SUBMITTED: revise
    ERROR --> VALIDATING: operator retry
    ERROR --> ANALYZING: operator retry
    APPROVED --> [*]
```

**Why it matters for agents:** the LLM never moves the workflow. Agents return *data*; the worker maps the outcome to an *event*; the state machine (`backend/app/workflows/states.py`) decides whether that event is legal, who may trigger it, and the next state. Every transition is version-checked and audited.

---

## 5. Every agent and guard: how it works and why

Each entry follows the same template: **role, inputs and outputs, mechanism, strategy (why), failure handling, how it's measured.**

### 5.1 Policy validation guard (deterministic): `app/policy/`, `app/iam/validation_service.py`

| | |
|---|---|
| **Role** | Decide whether the request is allowed, and who must approve it |
| **Input** | Schema-valid `OnboardingRequest` |
| **Output** | `passed` / `blocked` / `incomplete`, findings with rule IDs, required approvers (APR rules) |
| **Mechanism** | About 35 pure functions (REQ, OIDC, SCOPE, URI, REALM, TREE, CLIENT), plus read-only IAM lookups with timeouts and bounded retries |

**Strategy:**
- **It runs before any model call.** Invalid requests never reach the LLM, which saves cost, reduces attack surface and gives exact, explainable errors.
- **Security decisions are code, not prompts.** Redirect-URI parsing uses IDNA normalisation and label-boundary matching, so `evilexample.com` doesn't pass as `example.com`. An LLM is the wrong tool for this.
- **It fails closed.** If IAM is down the result is `incomplete` and the request goes to `ERROR`, never to a pass. If a rule break was already found, `blocked` wins over `incomplete`.
- **Approvers are computed here, deterministically**, and stored with the step result. No later AI step can change them.

**Measured by:** required-field precision and recall, blocking-rule exact match, and unsafe configurations missed (0 on the held-out safety set).

---

### 5.2 Retriever: `app/retrieval/`

| | |
|---|---|
| **Role** | Find approved guidance for this request |
| **Mechanism** | Corpus documents with front matter (doc_id, version, access, topics); one chunk per section; **BM25** ranking **within each required topic**; top 2 per topic |
| **Query construction** | `app/orchestration/topics.py` derives topics **only from structured fields** (app type, grants, client type, environment, population) |

**Strategy:**
- **Structured-field queries** mean prompt-injected free text can't steer what is retrieved (tested).
- **Access control at index time:** documents that aren't `all-authenticated` are never indexed, so they can never leak.
- **Versioned and reproducible:** chunk IDs look like `doc@version#n`, and the index version is a hash of the content. Every AI step records which index and document versions it saw.
- **Topic scoping** guarantees coverage: each needed aspect (PKCE, redirects, MFA…) gets its own evidence, rather than one query's top results being dominated by a single document.
- **Swappable:** behind the `Retriever` protocol. BM25 is deterministic and needs no external service; replace it with vector or hybrid search when the corpus grows.

**Measured by:** evidence recall against labelled documents (1.0). Honest caveat: the corpus is small, so ranking quality is barely stressed (see §8).

---

### 5.3 Knowledge agent (LLM): `app/orchestration/analysis.py`

| | |
|---|---|
| **Role** | Summarise the retrieved guidance that applies, with citations |
| **Input** | Request data (emails excluded) plus the retrieved evidence, in delimited JSON |
| **Output schema** | `KnowledgeOutput{abstained, abstain_reason, claims[{text, citations[≥1]}]}` |
| **Prompt** | `knowledge-v1`. Versioned and hashed, both recorded per run |

**Strategy:**
- **Abstain before the model.** If any required topic has no evidence (e.g. `private_key_jwt` → no key-management standard), the agent abstains **without calling the model** and the request goes to a human. This is the strongest anti-hallucination control: no evidence, no answer.
- **Citations are required by the schema:** each claim needs at least one. Output without them fails validation.
- **The model can also abstain**, for insufficient or conflicting evidence.
- **Untrusted input is kept as data:** user text appears only inside JSON data sections with `<` and `>` escaped, so it can't close a tag and pose as instructions. The system prompt says data is not instructions.

**Failure handling:**
- Timeout or outage: at most 2 retries with backoff, then `ERROR`.
- Invalid JSON or schema: **not retried**, sent to `NEEDS_REVIEW`. Retrying until something parses hides failures.

**Measured by:** grounded-claim rate (citations retrieved and lexically supporting the claim), citation quality, and abstention precision and recall.

---

### 5.4 Planning agent (LLM)

| | |
|---|---|
| **Role** | Draft the onboarding tasks; optionally suggest changes to request fields |
| **Input** | Request, evidence, and the validated knowledge output (prompt chaining) |
| **Output schema** | `PlanningOutput{tasks[{id, title, description, category, citations[], is_proposal}], proposed_settings[{field, value, rationale, citations}]}` |

**Strategy:**
- **Evidence or a label.** A task without citations must have `is_proposal = true`, and reviewers see "Proposal · no evidence". The model is allowed to be useful beyond the corpus, but never silently.
- **Suggestions are never applied.** Proposed settings are re-validated against the full policy, and the requester must submit a new revision to adopt one. This turns "the LLM wants to change config" into "a person decides".
- **Categories are an enum** (`client_registration`, `redirect_config`, `secrets`…), so coverage is measurable.

**Measured by:** required-task coverage, **critical omissions** (e.g. missing the `secrets` task for a confidential client), and the proportion of tasks marked as proposals.

---

### 5.5 Routing agent (LLM, advisory)

| | |
|---|---|
| **Role** | Suggest which review teams should look at the request, and why |
| **Output schema** | `RoutingOutput{proposed_teams[{team (enum), rationale, citations}]}` |

**Strategy:**
- **Advisory only.** The required approvers come from deterministic APR rules. AI suggestions can add *advisory* teams but can never remove a required one (tested with a model that "obeys" an injected instruction to skip security).
- **Why keep it?** It explains its reasoning, can flag unusual cases, and its agreement with policy is a useful **quality signal**.

**Measured by:** macro-F1 and per-team recall against the required teams.
- **Real finding from the evaluation:** IAM Security recall is 0.79–0.87, because the agent misses IAM Security for *restricted data*.
- Policy still requires IAM Security in 100% of those cases, so it's advisory only, but a real routing prompt should be tested against exactly this gap.

---

### 5.6 Verification guard (deterministic): `app/orchestration/verification.py`

This is the most important component for the *agentic* story: **a deterministic critic between the LLM and any human-visible decision.**

| Check | Catches |
|---|---|
| VER-001 | A citation to a passage **not retrieved** for this request (fabricated or hallucinated source) |
| VER-002 | A task with no citations **not** marked as a proposal (unsupported claim presented as fact) |
| VER-003 | Suggested settings naming unknown fields or producing an invalid request |
| VER-004 | Suggested settings that would **break policy** (e.g. wildcard redirect, disabling PKCE) |
| VER-005 | Missing or unsuccessful agent steps |

**Strategy:**
- **Uses the same validation service as the first guard**, so "the AI suggests X" is checked by exactly the code that would check a person suggesting X.
- **Recomputes the required approvers from policy**, so AI routing cannot leak into authority.
- **Any finding sends the request to human triage.** Nothing is silently repaired.

**Measured by:** verification catch rate (100% of injected faults caught), and **hallucination proxy rate** on the dashboard (runs with VER-001 or VER-002).

---

### 5.7 Final check (deterministic)

Re-runs validation **after the last human approval**, because the world may have changed while the request waited (e.g. another team registered the same `client_id`). This is a time-of-check/time-of-use defence. Tested: drift goes to `VALIDATION_FAILED`, and an outage goes to `ERROR` with operator retry.

---

### 5.8 Orchestrator / worker: `app/orchestration/worker.py`, `jobs.py`

**Strategy (distributed-systems hygiene that agent systems often skip):**
- **Transactional outbox:** the job is queued in the **same transaction** as the state change that needs it, so there's no "state changed but nothing will process it".
- **`SELECT … FOR UPDATE SKIP LOCKED`:** several workers never run the same job. Leases mean a crashed worker's job is retried; after 3 attempts the request fails closed to `ERROR`.
- **Three-phase stage:**
  1. enter the working state (transaction);
  2. do slow work (IAM, model) **outside** transactions;
  3. record results and apply the outcome **guarded by the version**.
- **Stale results are discarded and audited.** If the requester cancels while the model is thinking, the late answer is dropped.
- **Every step records its provenance:** model, provider, prompt version and hash, retrieval index, document versions, and token usage. Any recommendation can be traced and reproduced.

---

## 6. Cross-cutting strategies, as interview themes

### Hallucination control (defence in depth)
1. **No evidence, no model call:** abstain before calling the model.
2. **Schema-enforced citations:** each claim must cite something.
3. **Citation integrity check:** every citation must have been retrieved (VER-001).
4. **Proposals are labelled:** uncited tasks are marked as proposals (VER-002).
5. **Suggestions are re-validated and never applied** (VER-004).
6. **People decide**, and they see the evidence beside each claim.
7. **Measured:** proxies on the dashboard, gates in CI.

### Prompt-injection defence
- **Deterministic decisions:** policy and approvers come from code, not the model.
- **Retrieval can't be steered:** queries come from structured fields only.
- **User text stays data:** escaped, delimited data sections with a system prompt saying "data is not instructions".
- **No dangerous tools:** the model has no tools, and IAM is read-only.
- **Output can't escalate:** it's checked by the guard and can't change approvers.
- **Tested three ways:** injected user text, a model that obeys it, and a **poisoned corpus document**. The last showed retrieval has no notion of trust, which makes corpus governance a real dependency.

### Structured outputs
- **Strict Pydantic schemas:** `extra=forbid`, enums and length limits. This bounds what a model can make us store or display.
- **Validated, never repaired:** invalid output goes to human review and isn't retried.

### Reliability and fail-closed behaviour
- **Typed errors:** `unavailable`, `timeout` and `internal_error` are distinct. Bounded retries apply only to transient ones.
- **Every failure has an explicit state** (`ERROR`, `NEEDS_REVIEW`), an operator action and an alert.
- **Never approval:** 0 approval-gate bypasses across all fault-injection cases.

### Evaluation-driven development (`evals/`)
- **Golden set:** 585 cases plus 160 permission checks. **Labels are written from the specs, independent of the system.**
- **Splits:** by template (dev, validation, held-out), never random, so there's no leakage. Held-out is for final reporting only.
- **Gates:** 11, run in CI with `--fail-on-gate`. Every report records the dataset hash, model, prompt, index and commit.
- **Sensitivity tests:** deliberately break rules, permissions and routing, and assert the gates fail. *An eval that always passes proves nothing.*

### Observability for AI systems
- **Per agent:** runs, success and failure, abstention, invalid output, p50/p95 latency, estimated tokens and cost.
- **Quality proxies:** hallucination proxy, grounded claims, fabricated citations, unsafe suggestions.
- **Human in the loop:** escalation rate, triage outcomes, time to decision.
- **Prometheus alerts:** model unavailable, invalid-output spike, hallucination-proxy spike, each linked to a runbook.

### Security and governance
- **Authentication:** OIDC with PKCE; JWT checks for algorithm allowlist, `kid` rotation, issuer, audience and expiry; fails closed when keys are unavailable.
- **Separation of duties:** RBAC plus SOD in the database (unique constraints) as well as in code.
- **Tamper-evident audit:** append-only hash-chained log, protected by triggers **and** a least-privilege database role (tested).
- **Data minimisation:** contact emails are never sent to the model; log redaction; synthetic data only.

---

## 7. Interview questions, answered from this project

**Q: How do you stop an LLM agent from hallucinating?**
> You can't stop it generating; you control what it can *affect*. In my system the model can't approve anything. Before the model runs, missing evidence makes the agent abstain. After it runs, a deterministic verifier rejects citations to passages that weren't retrieved and flags uncited tasks. Suggested changes are re-validated and never applied. I measure it as a hallucination proxy rate and grounded-claim rate in production, and with golden-set gates in CI.

**Q: How do you evaluate an agentic system?**
> Component by component and end to end, on a versioned golden set with labels independent of the system. I split by template to avoid leakage and keep a held-out set I never tune against. Gates run in CI: safety false negatives = 0, retrieval recall, grounding, citation quality, plan coverage with critical omissions, routing F1 per team, authorization, and failure-path bypasses. I also run sensitivity tests that break the system on purpose, to prove the eval catches regressions.

**Q: Why not let the agent call PingAM directly and configure the client?**
> Because it's a security control and the cost of a wrong action is an access breach. The adapter interface is read-only by design, so there's no path from a model to a write. Automating provisioning later would be a separate, deterministic step triggered only by a human-approved, final-checked request.

**Q: Single agent or multi-agent?**
> Three narrow agents in a fixed chain, not one big prompt, and not autonomous multi-agent chat. Narrow agents give clean schemas, separate prompts I can version and evaluate individually, and per-agent metrics. For example, I found the routing agent's IAM Security recall gap in isolation. The orchestration is code, so it's auditable.

**Q: How do you handle prompt injection?**
> Layered. Decisions are deterministic. Retrieval queries come only from structured fields. User text sits in escaped data sections. The model has no tools. Its output can't change approvers and is verified. I tested three vectors: injected user text, a model that obeys the injection, and a poisoned document in the corpus. The last one taught me that RAG has no notion of trust, so corpus governance is part of the security boundary.

**Q: What happens when the model provider goes down?**
> Each call has a timeout and at most two retries for transient errors. Then the workflow goes to `ERROR` with the failed stage recorded, an alert fires, and an operator retries once the provider recovers. Invalid output is never retried; it goes to a person. Nothing is ever approved because of an outage.

**Q: How do you know your RAG works?**
> I can prove the plumbing works: evidence recall, access filtering, citation integrity and abstention. I can't yet prove answer quality, because the generator is a deterministic fake and the corpus is small, so grounding is high by construction. The next steps are a harder corpus with distractors and stale versions, passage-level recall@k and MRR, a real model through the same golden set, and model-graded faithfulness calibrated on human labels.

**Q: How do you control cost and latency?**
> Deterministic validation runs first, so invalid requests never hit the model. Retrieval is local. Abstention skips the model. Prompt and response sizes are recorded on every step and shown per agent with estimated cost; p50/p95 per stage are tracked. Next: cache knowledge per request shape, use a smaller model for routing, and alert on cost per workflow.

**Q: How do you make agent behaviour reproducible?**
> Every step stores the model, provider, prompt version and hash, retrieval index version, and the version of every corpus document, plus the structured inputs and outputs. The golden evaluation pins the dataset hash. With a fake provider everything is deterministic; with a real model I'd also fix the temperature and record sampling parameters.

**Q: What would you do differently or next?**
> Swap in a real model behind `ModelProvider` and rerun the golden set. Replace the lexical grounding proxy with a calibrated model-graded judge. Move to hybrid retrieval over a bigger, governed corpus. Fix the routing prompt's security recall. Add a read-only investigation agent with tool use under a step budget. Rehearse deployment and rollback on a staging cluster.

---

## 8. Honest limitations (say these before the interviewer does)

- **The model is a deterministic fake.** AI-quality numbers validate the *harness and guards*, not a real model's quality.
- **Grounding is a lexical proxy** (at least 50% of claim words appear in the cited chunk). It needs model-graded or human review.
- **The corpus is tiny** (11 documents, mostly one per topic), so ranking is barely stressed.
- **Conflicting-evidence detection is only simulated** through a fault mode.
- **Not rehearsed on a cluster:** Kubernetes is schema-validated but not run, and production deliberately won't start until a real PingAM adapter and an approved model exist.

---

## 9. Two-minute STAR story

- **Situation:** onboarding OIDC apps to the identity platform is slow and error-prone, and an LLM assistant is tempting but risky for a security control.
- **Task:** use AI where it helps (finding guidance, drafting plans) without letting it become a path to unsafe access.
- **Action:**
  - designed "AI proposes, deterministic code verifies, people decide";
  - built deterministic validation before the model and a verification guard after it;
  - made approvers policy-computed, kept IAM read-only, and recorded provenance for every step;
  - built a 585-case golden set with independent labels, template splits, 11 CI gates and sensitivity tests;
  - added an operations dashboard for hallucination proxies, latency and cost.
- **Result:**
  - 0 unsafe configurations missed on the held-out safety set;
  - 0 approval-gate bypasses under fault injection;
  - every fabricated citation caught;
  - the evaluation surfaced a real routing weakness (IAM Security recall on restricted data) that policy already covered;
  - CI blocked two real security vulnerabilities before release.

---

## 10. Where to look in the code

| Topic | File |
|---|---|
| State machine and permissions | `backend/app/workflows/states.py` |
| Policy rules, URI parsing | `backend/app/policy/rules.py`, `uris.py`, `approvals.py` |
| IAM validation (fail closed) | `backend/app/iam/validation_service.py`, `adapter.py` |
| Retrieval and topics | `backend/app/retrieval/`, `backend/app/orchestration/topics.py` |
| Agents, prompts, schemas | `backend/app/orchestration/analysis.py`, `prompts.py`, `ai_schemas.py` |
| Verification guard | `backend/app/orchestration/verification.py` |
| Orchestrator, queue | `backend/app/orchestration/worker.py`, `jobs.py` |
| Approvals and SOD | `backend/app/workflows/approvals.py` |
| AI operations metrics | `backend/app/metrics/compute.py` |
| Golden evaluation | `evals/` (`README.md`, `generator/`, `evaluator/`) |
| Threat model | `docs/threat-model.md` |
