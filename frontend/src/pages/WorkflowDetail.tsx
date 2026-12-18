import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { FindingsList, KnowledgeView, PlanView, VerificationView } from "../components/Analysis";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { AlertIcon, ArrowLeftIcon, RefreshIcon } from "../components/Icons";
import { Pipeline } from "../components/Pipeline";
import { StateBadge } from "../components/StateBadge";
import { RequesterView } from "./RequesterView";
import { STATE_LABEL, displayName, relativeTime } from "../labels";
import {
  IN_PROGRESS,
  TERMINAL,
  type ApprovalSummary,
  type AuditEvent,
  type Finding,
  type Me,
  type StepResult,
  type Team,
  type Workflow,
} from "../types";

interface Data {
  workflow: Workflow;
  steps: StepResult[];
  audit: AuditEvent[];
  approvals: ApprovalSummary;
}

const STATUS_PILL: Record<string, string> = {
  passed: "good",
  succeeded: "good",
  verified: "good",
  blocked: "bad",
  findings: "bad",
  invalid_output: "bad",
  incomplete: "bad",
  unavailable: "bad",
  timed_out: "bad",
  abstained: "warn",
};

export function WorkflowDetail({ me }: { me: Me | null }) {
  const { id = "" } = useParams();
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [workflow, steps, audit, approvals] = await Promise.all([
        api.getWorkflow(id),
        api.steps(id),
        api.audit(id),
        api.approvals(id),
      ]);
      setData({ workflow, steps, audit, approvals });
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);

  const ticket = data?.workflow.ticket;
  const appName = data?.workflow.request.display_name;
  useEffect(() => {
    if (ticket) document.title = `${ticket} · ${appName} · Identity Onboarding`;
    return () => {
      document.title = "Identity Onboarding";
    };
  }, [ticket, appName]);

  // Poll while the worker is processing, so the page follows the pipeline live.
  const inProgress = data && IN_PROGRESS.includes(data.workflow.state);
  useEffect(() => {
    if (!inProgress) return;
    const timer = setInterval(load, 1500);
    return () => clearInterval(timer);
  }, [inProgress, load]);

  if (error && !data) return <div className="alert alert-bad">{error}</div>;
  if (!data) return <p className="empty">Loading request…</p>;
  const { workflow, steps, audit, approvals } = data;
  const r = workflow.request;

  // Latest result of each step for the current revision.
  const latest: Record<string, StepResult> = {};
  for (const s of steps) if (s.revision === workflow.current_revision) latest[s.step] = s;
  const validation = latest.final_check ?? latest.validation;

  const isOwner = me?.subject === workflow.requester_sub;
  const roles = new Set(me?.roles ?? []);
  const canTriage = workflow.state === "NEEDS_REVIEW" && roles.has("reviewer:iam-engineering") && !isOwner;

  async function act(action: () => Promise<unknown>) {
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    }
    await load();
  }

  return (
    <article className="detail">
      <Link to="/" className="back-link">
        <ArrowLeftIcon size={16} /> All requests
      </Link>

      <header className="detail-head">
        <div className="detail-title">
          <span className="ticket ticket-lg">{workflow.ticket}</span>
          <div className="title-row">
            <h1>{r.display_name}</h1>
            <StateBadge state={workflow.state} />
          </div>
          <p className="page-sub">
            <span className="mono">{r.client_id}</span>
            <span className="sep">·</span>
            <span className={`env env-${r.environment}`}>{r.environment}</span>
            <span className="sep">·</span>
            {r.application_type} ({r.client_type}) for {r.user_population} users
            <span className="sep">·</span>
            Requested by {displayName(workflow.requester_sub)} {relativeTime(workflow.created_at)}
          </p>
        </div>
        <div className="btn-row">
          {isOwner && ["VALIDATION_FAILED", "REJECTED"].includes(workflow.state) && (
            <Link className="btn btn-primary" to={`/workflows/${workflow.id}/revise`}>
              Edit and resubmit
            </Link>
          )}
          {roles.has("operator") && workflow.state === "ERROR" && (
            <button className="btn btn-primary" onClick={() => act(() => api.retry(workflow.id, workflow.version))}>
              <RefreshIcon size={16} /> Retry {workflow.failed_stage ? STATE_LABEL[workflow.failed_stage].toLowerCase() : "step"}
            </button>
          )}
          {isOwner && !TERMINAL.includes(workflow.state) && (
            <button
              className="btn btn-secondary"
              onClick={() => {
                const reason = window.prompt("Why are you cancelling this request?");
                if (reason !== null) act(() => api.cancel(workflow.id, workflow.version, reason));
              }}
            >
              Cancel request
            </button>
          )}
        </div>
      </header>

      {error && <div className="alert alert-bad">{error}</div>}
      {isOwner ? (
        <RequesterView
          workflow={workflow}
          audit={audit}
          approvals={approvals}
          blockingFindings={(validation?.output.findings ?? []).filter((f: Finding) => f.severity === "block")}
        />
      ) : (
        <>
          <div className="panel pipeline-panel">
            <Pipeline state={workflow.state} failedStage={workflow.failed_stage} />
            {inProgress && <p className="live-note"><span className="dot pulse" /> Processing · this page updates automatically</p>}
          </div>

          {workflow.state === "ERROR" && (
            <div className="alert alert-bad">
              <AlertIcon size={16} />
              <div>
                A dependency failed during <strong>{workflow.failed_stage && STATE_LABEL[workflow.failed_stage]}</strong>.
                Nothing was approved. An operator can retry once the dependency recovers.
              </div>
            </div>
          )}

          <div className="detail-grid">
            <div className="detail-main">
              {canTriage && (
                <TriagePanel onTriage={(decision, reason) => act(() => api.triage(workflow.id, workflow.version, decision, reason))} />
              )}

              <Card title="Policy validation" status={validation?.status} note="Deterministic rules and identity-platform checks">
                {validation ? (
                  <>
                    <FindingsList findings={validation.output.findings} />
                    {validation.output.incomplete_checks?.length > 0 && (
                      <div className="alert alert-bad">
                        <AlertIcon size={16} />
                        <div>
                          Checks that could not complete:{" "}
                          {validation.output.incomplete_checks
                            .map((c: { operation: string; error_kind: string }) => `${c.operation} (${c.error_kind})`)
                            .join(", ")}
                        </div>
                      </div>
                    )}
                  </>
                ) : (
                  <p className="muted">Not run yet.</p>
                )}
              </Card>

              {latest.knowledge && (
                <Card title="Guidance" status={latest.knowledge.status} note="AI summary of approved documents, with citations">
                  <KnowledgeView step={latest.knowledge} />
                </Card>
              )}
              {latest.planning && (
                <Card title="Onboarding plan" status={latest.planning.status} note="AI draft; uncited tasks are marked as proposals">
                  <PlanView step={latest.planning} />
                </Card>
              )}
              {latest.verification && (
                <Card title="Verification of AI output" status={latest.verification.status} note="Citations, proposals and settings re-checked against policy">
                  <VerificationView step={latest.verification} />
                </Card>
              )}

              <Card title="Activity" note="Append-only, hash-chained audit trail">
                <ol className="timeline">
                  {[...audit].reverse().map((e) => (
                    <li key={e.id} className={e.action.startsWith("DENIED") ? "tl-denied" : e.actor_kind === "system" ? "tl-system" : "tl-user"}>
                      <div className="tl-head">
                        <strong>{e.action.replace(/_/g, " ").toLowerCase()}</strong>
                        <span className="muted">
                          {" "}
                          by {e.actor_kind === "system" ? "system" : displayName(e.actor_sub)} · {new Date(e.occurred_at).toLocaleString()}
                        </span>
                      </div>
                      <div className="tl-sub">
                        {e.from_state ? `${STATE_LABEL[e.from_state]} → ` : ""}
                        {e.to_state && STATE_LABEL[e.to_state]}
                        <span className="mono hash" title={e.hash}>
                          #{e.seq} · {e.hash.slice(0, 12)}
                        </span>
                      </div>
                      {typeof e.details.reason === "string" && <blockquote>{e.details.reason}</blockquote>}
                    </li>
                  ))}
                </ol>
              </Card>
            </div>

            <aside className="detail-side">
              <Card title="Approvals" note="Required teams come from policy, never from AI">
                {approvals.required.length ? (
                  <ApprovalPanel
                    summary={approvals}
                    onDecide={async (team: Team, decision, reason) => {
                      await api.decide(workflow.id, workflow.version, team, decision, reason);
                      await load();
                    }}
                  />
                ) : (
                  <p className="muted">Determined once validation passes.</p>
                )}
              </Card>

              <Card title="Request details">
                <dl className="facts">
                  <Fact label="Realm / tree" value={`${r.realm} / ${r.authentication_tree}`} />
                  <Fact label="Data classification" value={r.data_classification} />
                  <Fact label="Grant types" value={r.grant_types.join(", ")} />
                  <Fact label="PKCE" value={r.pkce_method ?? "none"} />
                  <Fact label="Token auth" value={r.token_endpoint_auth_method} />
                  <Fact label="Scopes" value={r.scopes.join(" ")} mono />
                  <Fact label="Redirect URIs" value={r.redirect_uris.join("\n") || "none"} mono />
                  <Fact label="Business owner" value={r.business_owner_email} />
                  <Fact label="Technical contact" value={r.technical_contact_email} />
                  <Fact label="Revision / version" value={`${workflow.current_revision} / ${workflow.version}`} />
                </dl>
                <div className="justification">
                  <span className="fact-label">Justification</span>
                  <p>{r.justification}</p>
                </div>
              </Card>
            </aside>
          </div>
        </>
      )}
    </article>
  );
}

function Card({
  title,
  note,
  status,
  children,
}: {
  title: string;
  note?: string;
  status?: string;
  children: React.ReactNode;
}) {
  return (
    <section className="card">
      <header className="card-head">
        <div>
          <h2>{title}</h2>
          {note && <p className="card-note">{note}</p>}
        </div>
        {status && <span className={`pill pill-${STATUS_PILL[status] ?? "neutral"}`}>{status.replace(/_/g, " ")}</span>}
      </header>
      {children}
    </section>
  );
}

function Fact({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="fact">
      <dt className="fact-label">{label}</dt>
      <dd className={mono ? "mono" : undefined}>{value}</dd>
    </div>
  );
}

function TriagePanel({ onTriage }: { onTriage: (d: "accept" | "reject", reason: string) => void }) {
  const [reason, setReason] = useState("");
  return (
    <section className="card card-attention">
      <header className="card-head">
        <div>
          <h2>Triage required</h2>
          <p className="card-note">
            The automated analysis could not produce a trustworthy recommendation. Review the details, then
            send the request on to approval or reject it.
          </p>
        </div>
      </header>
      <textarea rows={3} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason (required)" />
      <div className="btn-row">
        <button className="btn btn-primary" disabled={!reason.trim()} onClick={() => onTriage("accept", reason)}>
          Send to approval
        </button>
        <button className="btn btn-danger-outline" disabled={!reason.trim()} onClick={() => onTriage("reject", reason)}>
          Reject
        </button>
      </div>
    </section>
  );
}
