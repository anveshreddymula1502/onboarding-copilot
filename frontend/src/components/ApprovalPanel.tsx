import { useState } from "react";
import { TEAM_LABEL } from "../labels";
import type { ApprovalSummary, Team } from "../types";
import { CheckIcon, ClockIcon, XIcon } from "./Icons";

interface Props {
  summary: ApprovalSummary;
  onDecide: (team: Team, decision: "approve" | "reject", reason: string | null) => Promise<void>;
}

/** Required approvers (from policy rules) and, for reviewers, the decision controls.
 *  The server enforces every rule; this panel only hides controls you could not use. */
export function ApprovalPanel({ summary, onDecide }: Props) {
  const decided = new Map(summary.decisions.map((d) => [d.team, d]));
  return (
    <div className="approvals">
      <ul className="approver-list">
        {summary.required.map((r) => {
          const d = decided.get(r.team);
          const status = d ? d.decision : "pending";
          return (
            <li key={r.team} className={`approver approver-${status}`}>
              <span className="approver-icon">
                {status === "approve" ? <CheckIcon size={16} /> : status === "reject" ? <XIcon size={16} /> : <ClockIcon size={16} />}
              </span>
              <div className="approver-body">
                <div className="approver-head">
                  <strong>{TEAM_LABEL[r.team]}</strong>
                  <span className="rule-chips">
                    {r.source_rules.map((rule) => (
                      <code key={rule} className="chip">
                        {rule}
                      </code>
                    ))}
                  </span>
                </div>
                {d ? (
                  <div className="approver-status">
                    {d.decision === "approve" ? "Approved" : "Rejected"} by {d.actor_sub}
                    {d.reason && <blockquote>{d.reason}</blockquote>}
                  </div>
                ) : (
                  <div className="approver-status muted">Pending</div>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {summary.teams_you_can_decide.map((team) => (
        <DecisionForm key={team} team={team} onDecide={onDecide} />
      ))}
    </div>
  );
}

function DecisionForm({ team, onDecide }: { team: Team; onDecide: Props["onDecide"] }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: "approve" | "reject") {
    if (decision === "reject" && !reason.trim()) {
      setError("A reason is required to reject.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onDecide(team, decision, reason.trim() || null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="decision-form" aria-label={`Decision for ${team}`}>
      <div className="decision-title">
        Your decision as <strong>{TEAM_LABEL[team]}</strong>
      </div>
      <textarea
        rows={3}
        placeholder="Reason (required to reject, optional to approve)"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        maxLength={2000}
      />
      <div className="btn-row">
        <button className="btn btn-success" disabled={busy} onClick={() => decide("approve")}>
          <CheckIcon size={16} /> Approve as {team}
        </button>
        <button className="btn btn-danger-outline" disabled={busy} onClick={() => decide("reject")}>
          Reject
        </button>
      </div>
      {error && <p className="form-error">{error}</p>}
    </div>
  );
}

