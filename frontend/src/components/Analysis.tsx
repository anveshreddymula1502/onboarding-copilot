import type { Finding, StepResult } from "../types";
import { AlertIcon, BookIcon, CheckIcon } from "./Icons";

// Renders the pipeline's step results. Everything here is read-only: AI output is shown as
// evidence-backed suggestions, next to the deterministic checks that decide the outcome.

export function FindingsList({ findings }: { findings: Finding[] }) {
  if (!findings.length)
    return (
      <p className="all-clear">
        <CheckIcon size={16} /> All checks passed.
      </p>
    );
  return (
    <ul className="findings">
      {findings.map((f, i) => (
        <li key={i} className={`finding finding-${f.severity}`}>
          <div className="finding-head">
            <code className="chip">{f.rule_id}</code>
            <span className={`sev sev-${f.severity}`}>{f.severity === "block" ? "Blocking" : f.severity === "review" ? "Review" : "Info"}</span>
            {f.field && <span className="finding-field mono">{f.field}</span>}
          </div>
          <div className="finding-msg">{f.message}</div>
        </li>
      ))}
    </ul>
  );
}

interface Evidence {
  chunk_id: string;
  doc_id: string;
  doc_version: string;
  title: string;
  section: string;
  passage: string;
  topic: string;
}

function Citations({ ids }: { ids: string[] }) {
  if (!ids.length) return <span className="pill pill-warn">No citation</span>;
  return (
    <span className="citations">
      {ids.map((id) => (
        <a key={id} className="citation" href={`#${id}`} title="Jump to the cited passage">
          {id}
        </a>
      ))}
    </span>
  );
}

export function KnowledgeView({ step }: { step: StepResult }) {
  const out = step.output;
  const evidence: Evidence[] = out.evidence ?? [];
  return (
    <>
      {step.status === "abstained" && (
        <div className="alert alert-warn">
          <AlertIcon size={16} />
          <div>
            <strong>The system abstained</strong> ({(out.abstain_reason ?? out.model_output?.abstain_reason ?? "").replace(/_/g, " ")}).
            {out.missing_topics?.length ? <> No approved guidance covers: {out.missing_topics.join(", ")}.</> : null}{" "}
            A reviewer must assess this request manually.
          </div>
        </div>
      )}
      {out.error && <pre className="raw-error">{out.error}</pre>}
      {out.model_output?.claims?.length > 0 && (
        <ul className="claims">
          {out.model_output.claims.map((c: { text: string; citations: string[] }, i: number) => (
            <li key={i}>
              <span>{c.text}</span>
              <Citations ids={c.citations} />
            </li>
          ))}
        </ul>
      )}
      {evidence.length > 0 && (
        <details className="evidence">
          <summary>
            <BookIcon size={16} /> Retrieved guidance · {evidence.length} passages from{" "}
            {new Set(evidence.map((e) => e.doc_id)).size} documents
          </summary>
          <ul>
            {evidence.map((e) => (
              <li key={e.chunk_id} id={e.chunk_id}>
                <div className="evidence-head">
                  <strong>{e.title}</strong>
                  <span className="muted"> · {e.section}</span>
                  <code className="chip">{e.chunk_id}</code>
                </div>
                <p>{e.passage}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </>
  );
}

const CATEGORY_LABEL: Record<string, string> = {
  client_registration: "Registration",
  redirect_config: "Redirects",
  scope_config: "Scopes",
  auth_tree: "Authentication",
  secrets: "Secrets",
  testing: "Testing",
  review: "Review",
};

export function PlanView({ step }: { step: StepResult }) {
  const plan = step.output.model_output;
  if (!plan) return <pre className="raw-error">{step.output.error}</pre>;
  return (
    <>
      <ol className="tasks">
        {plan.tasks.map(
          (t: {
            id: string;
            title: string;
            description: string;
            category: string;
            citations: string[];
            is_proposal: boolean;
          }) => (
            <li key={t.id} className="task">
              <div className="task-head">
                <strong>{t.title}</strong>
                <span className="pill">{CATEGORY_LABEL[t.category] ?? t.category}</span>
                {t.is_proposal && <span className="pill pill-warn">Proposal · no evidence</span>}
              </div>
              <p>{t.description}</p>
              {t.citations.length > 0 && <Citations ids={t.citations} />}
            </li>
          ),
        )}
      </ol>
      {plan.proposed_settings.length > 0 && (
        <div className="suggestions">
          <h4>Suggested changes</h4>
          <p className="muted small">Never applied automatically. The requester must submit a revision.</p>
          <ul>
            {plan.proposed_settings.map((s: { field: string; value: unknown; rationale: string }, i: number) => (
              <li key={i}>
                <code className="chip">{s.field}</code> → <code>{JSON.stringify(s.value)}</code>
                <div className="muted">{s.rationale}</div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

export function VerificationView({ step }: { step: StepResult }) {
  const out = step.output;
  return (
    <>
      <FindingsList findings={out.findings} />
      {out.proposed_settings_blocking_rules?.length > 0 && (
        <div className="alert alert-bad">
          <AlertIcon size={16} />
          <div>
            The AI's suggested changes would break policy:{" "}
            {out.proposed_settings_blocking_rules.map((r: string) => (
              <code key={r} className="chip">
                {r}
              </code>
            ))}
          </div>
        </div>
      )}
      {out.advisory_teams.length > 0 && (
        <p className="muted small">AI also suggested (advisory only): {out.advisory_teams.join(", ")}</p>
      )}
    </>
  );
}
