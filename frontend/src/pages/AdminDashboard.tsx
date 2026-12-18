import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { OutcomeMeter, RankedBars, ThroughputChart } from "../components/Charts";
import { AlertIcon, RefreshIcon } from "../components/Icons";
import { STATE_LABEL, relativeTime } from "../labels";
import type { AgentStats, MetricsReport, MetricsWindow, State } from "../types";

const WINDOWS: { key: MetricsWindow; label: string }[] = [
  { key: "1h", label: "1 hour" },
  { key: "24h", label: "24 hours" },
  { key: "7d", label: "7 days" },
  { key: "30d", label: "30 days" },
  { key: "all", label: "All time" },
];

const pct = (v: number | null, digits = 1) => (v === null ? "—" : `${(v * 100).toFixed(digits)}%`);
const ms = (v: number | null) => (v === null ? "—" : v >= 1000 ? `${(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`);
const num = (v: number) => v.toLocaleString();
const minutes = (v: number | null) => (v === null ? "—" : v >= 60 ? `${(v / 60).toFixed(1)} h` : `${v} min`);

/** AI operations dashboard for admins, operators and auditors. Aggregates only. */
export function AdminDashboard() {
  const [range, setRange] = useState<MetricsWindow>("24h");
  const [report, setReport] = useState<MetricsReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api
      .metrics(range)
      .then((r) => {
        setReport(r);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [range]);

  useEffect(() => {
    load();
    const timer = setInterval(load, 10_000);
    return () => clearInterval(timer);
  }, [load]);

  return (
    <section className="ops">
      <div className="page-head">
        <div>
          <h1>AI operations</h1>
          <p className="page-sub">
            Agent health, quality and oversight, computed from the pipeline's own records.
            {report && <> Updated {relativeTime(report.generated_at)}; refreshes every 10 seconds.</>}
          </p>
        </div>
        <div className="head-controls">
          <div className="segmented" role="radiogroup" aria-label="Time window">
            {WINDOWS.map((w) => (
              <button
                key={w.key}
                role="radio"
                aria-checked={range === w.key}
                className={range === w.key ? "seg seg-active" : "seg"}
                onClick={() => setRange(w.key)}
              >
                {w.label}
              </button>
            ))}
          </div>
          <button className="btn btn-secondary btn-icon" onClick={load} title="Refresh now" aria-label="Refresh now">
            <RefreshIcon size={16} />
          </button>
        </div>
      </div>

      {error && <div className="alert alert-bad">{error}</div>}
      {!report ? <p className="empty">Loading metrics…</p> : <Report report={report} />}
    </section>
  );
}

function Report({ report }: { report: MetricsReport }) {
  const { quality: q, human: h, workflows: wf, retrieval: rt, queue, cost } = report;
  const ai = report.agents.filter((a) => a.kind === "ai");
  const aiRuns = ai.reduce((s, a) => s + a.runs, 0);
  const aiOk = ai.reduce((s, a) => s + (a.outcomes.succeeded ?? 0), 0);
  const p95 = Math.max(0, ...ai.map((a) => a.latency.p95_ms ?? 0)) || null;
  const online = report.workers.filter((w) => w.status === "online").length;
  const fake = report.model_providers.includes("fake");

  return (
    <>
      {online === 0 && (
        <div className="alert alert-bad">
          <AlertIcon size={16} />
          <div>
            <strong>No pipeline worker is online.</strong> Requests will wait in the queue until a worker starts
            (<code>docker compose up -d worker</code>).
          </div>
        </div>
      )}
      {fake && (
        <div className="alert alert-info">
          <AlertIcon size={16} />
          <div>
            <strong>Model: deterministic fake provider.</strong> Quality rates here reflect injected test faults,
            not real model behaviour. They show what this dashboard will measure once a real model is connected.
          </div>
        </div>
      )}

      <div className="kpis">
        <Kpi label="Requests submitted" value={num(wf.submitted)} sub={`${num(wf.total)} in total`} />
        <Kpi label="Approval rate" value={pct(wf.approval_rate, 0)} sub={`${wf.approved} approved · ${wf.rejected} rejected`} />
        <Kpi label="AI success rate" value={pct(aiRuns ? aiOk / aiRuns : null)} sub={`${num(aiRuns)} agent runs`} />
        <Kpi
          label="Hallucination proxy"
          value={pct(q.hallucination_proxy_rate)}
          sub="fabricated citations or unsupported tasks"
          tone={q.hallucination_proxy_rate ? "bad" : "good"}
        />
        <Kpi label="Grounded claims" value={pct(q.grounded_claim_rate)} sub={`${num(q.claims_total)} claims checked`} />
        <Kpi label="Escalated to humans" value={pct(h.escalation_rate)} sub={`${h.escalations_to_humans} requests`} />
        <Kpi label="Agent latency p95" value={ms(p95)} sub="slowest AI agent" />
        <Kpi
          label="Est. tokens"
          value={num(cost.est_input_tokens + cost.est_output_tokens)}
          sub={cost.priced ? `≈ $${cost.est_cost_usd.toFixed(2)}` : "no cost: fake model"}
        />
      </div>

      <h2 className="section-title">Agents</h2>
      <div className="agents">
        {report.agents.map((a) => (
          <AgentCard key={a.key} agent={a} />
        ))}
      </div>

      <div className="card">
        <header className="card-head">
          <div>
            <h2>AI agent throughput</h2>
            <p className="card-note">Runs of the knowledge, planning and routing agents per {report.bucket}</p>
          </div>
        </header>
        <ThroughputChart points={report.series} bucket={report.bucket} />
      </div>

      <div className="ops-grid">
        <div className="card">
          <header className="card-head">
            <div>
              <h2>Quality and grounding</h2>
              <p className="card-note">Measured by the verification guard on every AI output</p>
            </div>
          </header>
          <dl className="metric-list">
            <Metric
              label="Hallucination proxy rate"
              value={pct(q.hallucination_proxy_rate)}
              help="Share of verified AI outputs that cited evidence the model was never given, or included an unsupported task not marked as a proposal."
            />
            <Metric
              label="Grounded claim rate"
              value={pct(q.grounded_claim_rate)}
              help="Share of AI claims whose citations all point to passages actually retrieved for that request."
            />
            <Metric
              label="Fabricated citation rate"
              value={pct(q.fabricated_citation_rate)}
              help="Verification runs that caught a citation to an unretrieved passage (VER-001)."
            />
            <Metric
              label="Unsupported task rate"
              value={pct(q.unsupported_task_rate)}
              help="Runs with a task that has no evidence and is not marked as a proposal (VER-002)."
            />
            <Metric
              label="Unsafe suggestion rate"
              value={pct(q.unsafe_suggestion_rate)}
              help="Runs where AI-suggested setting changes would break policy (VER-004). They are never applied."
            />
            <Metric
              label="Invalid output rate"
              value={pct(q.invalid_output_rate)}
              help="AI responses that were not valid JSON or did not match the required schema."
            />
            <Metric
              label="Abstention rate"
              value={pct(q.abstention_rate)}
              help="Requests where the system declined to answer for lack of, or conflicting, approved guidance."
            />
            <Metric
              label="Tasks flagged as proposals"
              value={pct(q.proposal_task_share)}
              help="Plan tasks without supporting evidence, clearly marked as proposals for reviewers."
            />
            <Metric label="Citations per claim" value={q.avg_citations_per_claim?.toFixed(2) ?? "—"} />
          </dl>
          <p className="fine-print">
            Proxies computed from the system's own checks. True factual accuracy needs a human-labelled
            evaluation set (planned, Phase 6).
          </p>
          <h4>Verification findings by rule</h4>
          {Object.keys(q.findings_by_rule).length ? (
            <ul className="chip-list">
              {Object.entries(q.findings_by_rule).map(([rule, n]) => (
                <li key={rule}>
                  <code className="chip">{rule}</code> {n}
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted small">
              None: {q.verified} of {q.verification_runs} AI outputs passed verification.
            </p>
          )}
          {Object.keys(q.abstentions_by_reason).length > 0 && (
            <>
              <h4>Abstentions by reason</h4>
              <ul className="chip-list">
                {Object.entries(q.abstentions_by_reason).map(([reason, n]) => (
                  <li key={reason}>
                    {reason.replace(/_/g, " ")} <b>{n}</b>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>

        <div className="stack">
          <div className="card">
            <header className="card-head">
              <div>
                <h2>Human in the loop</h2>
                <p className="card-note">Decisions stay with people; AI only proposes</p>
              </div>
            </header>
            <div className="mini-stats">
              <MiniStat label="Approvals" value={h.approvals} />
              <MiniStat label="Rejections" value={h.rejections} />
              <MiniStat label="Escalations" value={h.escalations_to_humans} />
              <MiniStat label="Triage accepted" value={h.triage_accepted} />
              <MiniStat label="Triage rejected" value={h.triage_rejected} />
              <MiniStat label="Blocked attempts" value={h.denied_attempts} />
            </div>
            <dl className="metric-list compact">
              <Metric label="Median time to decision" value={minutes(h.median_minutes_to_decision)} />
              <Metric label="Median submit → approved" value={minutes(wf.median_minutes_submit_to_approved)} />
            </dl>
          </div>

          <div className="card">
            <header className="card-head">
              <div>
                <h2>Retrieval</h2>
                <p className="card-note">
                  {rt.avg_evidence_chunks ?? "—"} passages from {rt.avg_documents ?? "—"} documents per request, on
                  average
                </p>
              </div>
            </header>
            <h4 className="first">Most-cited documents</h4>
            <RankedBars
              items={rt.top_cited_documents.map((d) => ({ label: d.doc_id, value: d.citations }))}
              unit="citations"
            />
            {Object.keys(rt.missing_topics).length > 0 && (
              <>
                <h4>Guidance gaps (topics with no approved document)</h4>
                <ul className="chip-list">
                  {Object.entries(rt.missing_topics).map(([topic, n]) => (
                    <li key={topic}>
                      <code className="chip">{topic}</code> {n}×
                    </li>
                  ))}
                </ul>
              </>
            )}
            {rt.index_versions.length > 0 && <p className="fine-print mono">Index {rt.index_versions.join(", ")}</p>}
          </div>
        </div>
      </div>

      <div className="ops-grid">
        <div className="card">
          <header className="card-head">
            <div>
              <h2>Requests by status</h2>
              <p className="card-note">All requests, current status</p>
            </div>
          </header>
          <RankedBars
            items={Object.entries(wf.by_state).map(([state, n]) => ({
              label: STATE_LABEL[state as State] ?? state,
              value: n,
            }))}
            unit="requests"
          />
        </div>
        <div className="card">
          <header className="card-head">
            <div>
              <h2>Job queue</h2>
              <p className="card-note">Work waiting for the pipeline workers</p>
            </div>
          </header>
          <div className="mini-stats">
            <MiniStat label="Pending" value={queue.pending} />
            <MiniStat label="Running" value={queue.running} />
            <MiniStat label="Failed" value={queue.failed} />
            <MiniStat label="Completed" value={queue.done} />
          </div>
          <p className="muted small">
            Oldest pending job:{" "}
            {queue.oldest_pending_seconds === null ? "none" : `${Math.round(queue.oldest_pending_seconds)} s old`}
          </p>
        </div>
      </div>

      <div className="card">
        <header className="card-head">
          <div>
            <h2>Workers</h2>
            <p className="card-note">Processes that run the agents; each reports a heartbeat every few seconds</p>
          </div>
        </header>
        {report.workers.length === 0 ? (
          <p className="muted">No worker has reported yet.</p>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Worker</th>
                  <th>Status</th>
                  <th>Last heartbeat</th>
                  <th>Up since</th>
                  <th className="right">Jobs done</th>
                  <th className="right">Failed</th>
                  <th>Model / prompts</th>
                  <th>Fault injection</th>
                </tr>
              </thead>
              <tbody>
                {report.workers.map((w) => {
                  const info = w.info as Record<string, unknown>;
                  const prompts = (info.prompts ?? {}) as Record<string, string>;
                  const faults = { ...((info.model_faults ?? {}) as object), ...((info.iam_faults ?? {}) as object) };
                  return (
                    <tr key={w.worker_id}>
                      <td className="mono small">{w.worker_id}</td>
                      <td>
                        <span className={`health health-${w.status}`}>
                          <span className="dot" /> {w.status}
                        </span>
                      </td>
                      <td>{relativeTime(w.last_seen_at)}</td>
                      <td>{new Date(w.started_at).toLocaleString()}</td>
                      <td className="right num">{String(info.jobs_done ?? "—")}</td>
                      <td className="right num">{String(info.jobs_failed ?? "—")}</td>
                      <td className="small">
                        {String(info.model ?? "—")}
                        <div className="muted mono">{Object.values(prompts).join(" · ")}</div>
                      </td>
                      <td className="small mono">
                        {Object.keys(faults).length ? JSON.stringify(faults) : <span className="muted">none</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}

function AgentCard({ agent: a }: { agent: AgentStats }) {
  const healthLabel = { healthy: "Healthy", degraded: "Degraded", idle: "Idle", offline: "Offline" }[a.health];
  return (
    <article className={`agent agent-${a.health}`}>
      <header className="agent-head">
        <div>
          <span className={`kind kind-${a.kind}`}>{a.kind === "ai" ? "AI agent" : "Deterministic guard"}</span>
          <h3>{a.name}</h3>
        </div>
        <span className={`health health-${a.health}`}>
          <span className="dot" /> {healthLabel}
        </span>
      </header>
      <p className="agent-desc">{a.description}</p>
      <div className="agent-stats">
        <div>
          <span className="k">Runs</span>
          <span className="v">{num(a.runs)}</span>
        </div>
        <div>
          <span className="k">Success</span>
          <span className="v">{pct(a.success_rate, 0)}</span>
        </div>
        <div>
          <span className="k">p50 / p95</span>
          <span className="v">
            {ms(a.latency.p50_ms)} / {ms(a.latency.p95_ms)}
          </span>
        </div>
      </div>
      <OutcomeMeter outcomes={a.outcomes} />
      <footer className="agent-foot">
        <span>
          {a.last_run_at ? <>Last run {relativeTime(a.last_run_at)}</> : "No runs in this window"}
        </span>
        {a.kind === "ai" && (
          <span className="mono">
            {a.model ?? "—"} · {a.prompt_version ?? "—"} · ~{num(a.est_input_tokens + a.est_output_tokens)} tokens
          </span>
        )}
      </footer>
    </article>
  );
}

function Kpi({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "good" | "bad" }) {
  return (
    <div className={`kpi${tone ? ` kpi-${tone}` : ""}`}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{value}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </div>
  );
}

function Metric({ label, value, help }: { label: string; value: string; help?: string }) {
  return (
    <div className="metric">
      <dt>
        {label}
        {help && <span className="metric-help">{help}</span>}
      </dt>
      <dd>{value}</dd>
    </div>
  );
}

function MiniStat({ label, value }: { label: string; value: number }) {
  return (
    <div className="mini">
      <span className="mini-value">{num(value)}</span>
      <span className="mini-label">{label}</span>
    </div>
  );
}
