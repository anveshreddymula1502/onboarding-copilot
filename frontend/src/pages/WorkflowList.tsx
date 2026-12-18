import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { PlusIcon } from "../components/Icons";
import { STATE_TONE, StateBadge } from "../components/StateBadge";
import { displayName, relativeTime } from "../labels";
import type { Me, Workflow } from "../types";

type Filter = "all" | "attention" | "progress" | "done";

/** Workflows that likely need something from this user (the server still decides). */
function needsMe(w: Workflow, me: Me | null): boolean {
  if (!me) return false;
  const roles = new Set(me.roles);
  const own = w.requester_sub === me.subject;
  if (own && (w.state === "VALIDATION_FAILED" || w.state === "REJECTED")) return true;
  if (!own && w.state === "PENDING_APPROVAL" && me.roles.some((r) => r.startsWith("reviewer:"))) return true;
  if (!own && w.state === "NEEDS_REVIEW" && roles.has("reviewer:iam-engineering")) return true;
  return w.state === "ERROR" && roles.has("operator");
}

export function WorkflowList({ me }: { me: Me | null }) {
  const navigate = useNavigate();
  const [workflows, setWorkflows] = useState<Workflow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");

  useEffect(() => {
    const load = () =>
      api
        .listWorkflows()
        .then((w) => {
          setWorkflows(w);
          setError(null);
        })
        .catch((e: Error) => setError(e.message));
    load();
    const timer = setInterval(load, 3000);
    return () => clearInterval(timer);
  }, []);

  const groups = useMemo(() => {
    const all = workflows ?? [];
    return {
      all,
      attention: all.filter((w) => needsMe(w, me)),
      progress: all.filter((w) => STATE_TONE[w.state] === "progress" || STATE_TONE[w.state] === "attention"),
      done: all.filter((w) => ["APPROVED", "REJECTED", "CANCELLED", "VALIDATION_FAILED"].includes(w.state)),
    };
  }, [workflows, me]);

  const canSubmit = me?.roles.some((r) => r === "requester" || r.startsWith("reviewer:"));
  const tabs: { key: Filter; label: string }[] = [
    { key: "all", label: "All requests" },
    { key: "attention", label: "Needs your attention" },
    { key: "progress", label: "In progress" },
    { key: "done", label: "Completed" },
  ];
  const q = query.trim().toLowerCase();
  const rows = groups[filter].filter(
    (w) =>
      !q ||
      w.ticket.toLowerCase().includes(q) ||
      w.request.display_name.toLowerCase().includes(q) ||
      w.request.client_id.toLowerCase().includes(q),
  );

  return (
    <section>
      <div className="page-head">
        <div>
          <h1>Onboarding requests</h1>
          <p className="page-sub">OIDC application integrations you can see, refreshed automatically.</p>
        </div>
        {canSubmit && (
          <Link to="/new" className="btn btn-primary">
            <PlusIcon size={16} /> New request
          </Link>
        )}
      </div>

      <div className="stats">
        <Stat label="Total" value={groups.all.length} />
        <Stat label="Needs your attention" value={groups.attention.length} tone="attention" />
        <Stat label="In progress" value={groups.progress.length} tone="progress" />
        <Stat label="Approved" value={groups.all.filter((w) => w.state === "APPROVED").length} tone="good" />
      </div>

      <div className="panel">
        <div className="toolbar">
          <div className="tabs" role="tablist">
            {tabs.map((t) => (
              <button
                key={t.key}
                role="tab"
                aria-selected={filter === t.key}
                className={`tab${filter === t.key ? " tab-active" : ""}`}
                onClick={() => setFilter(t.key)}
              >
                {t.label}
                <span className="tab-count">{groups[t.key].length}</span>
              </button>
            ))}
          </div>
          <input
            type="search"
            className="search"
            placeholder="Search ticket, application or client ID"
            aria-label="Search requests"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        {error && <p className="alert alert-bad">{error}</p>}
        {!workflows ? (
          <p className="empty">Loading requests…</p>
        ) : rows.length === 0 ? (
          <div className="empty">
            <p>{q ? `No requests match "${query.trim()}".` : "No requests here."}</p>
            {canSubmit && filter === "all" && (
              <Link to="/new" className="btn btn-secondary">
                Submit your first request
              </Link>
            )}
          </div>
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Ticket</th>
                  <th>Application</th>
                  <th>Environment</th>
                  <th>Requester</th>
                  <th>Status</th>
                  <th className="right">Updated</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((w) => (
                  <tr key={w.id} className="row-link" onClick={() => navigate(`/workflows/${w.id}`)}>
                    <td>
                      <span className="ticket">{w.ticket}</span>
                    </td>
                    <td>
                      <Link to={`/workflows/${w.id}`} className="cell-title" onClick={(e) => e.stopPropagation()}>
                        {w.request.display_name}
                      </Link>
                      <div className="cell-sub mono">{w.request.client_id}</div>
                    </td>
                    <td>
                      <span className={`env env-${w.request.environment}`}>{w.request.environment}</span>
                    </td>
                    <td className="cell-muted">{displayName(w.requester_sub)}</td>
                    <td>
                      <StateBadge state={w.state} />
                    </td>
                    <td className="right cell-muted">{relativeTime(w.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
}

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div className={`stat${tone ? ` stat-${tone}` : ""}`}>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
    </div>
  );
}
