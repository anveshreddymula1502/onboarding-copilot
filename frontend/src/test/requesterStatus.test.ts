import { describe, expect, it } from "vitest";
import { DEFAULT_REQUEST } from "../requestForm";
import { progressItems, statusSummary } from "../requesterStatus";
import type { ApprovalSummary, AuditEvent, State, Workflow } from "../types";

function workflow(state: State, extra: Partial<Workflow> = {}): Workflow {
  return {
    id: "wf-1",
    ticket: "ONB-1042",
    state,
    version: 5,
    requester_sub: "dev:alice",
    current_revision: 1,
    failed_stage: null,
    created_at: "2026-12-18T10:00:00Z",
    updated_at: "2026-12-18T10:05:00Z",
    request: DEFAULT_REQUEST,
    ...extra,
  };
}

const approvals = (extra: Partial<ApprovalSummary> = {}): ApprovalSummary => ({
  revision: 1,
  state: "PENDING_APPROVAL",
  required: [
    { team: "iam-engineering", source_rules: ["APR-001"] },
    { team: "iam-security", source_rules: ["APR-002"] },
  ],
  decisions: [
    { team: "iam-engineering", decision: "approve", reason: null, actor_sub: "dev:rita", decided_at: "2026-12-18T10:04:00Z" },
  ],
  pending_teams: ["iam-security"],
  teams_you_can_decide: [],
  ...extra,
});

let seq = 0;
function event(action: string, extra: Partial<AuditEvent> = {}): AuditEvent {
  seq += 1;
  return {
    id: `e${seq}`,
    seq,
    occurred_at: `2026-12-18T10:0${seq % 10}:00Z`,
    actor_sub: "system:worker",
    actor_kind: "system",
    action,
    from_state: null,
    to_state: null,
    revision: 1,
    details: {},
    correlation_id: null,
    hash: "h",
    ...extra,
  };
}

describe("statusSummary", () => {
  it("names the pending team and offers its contact", () => {
    const s = statusSummary(workflow("PENDING_APPROVAL"), approvals(), []);
    expect(s.headline).toBe("Waiting for IAM Security approval");
    expect(s.detail).toContain("1 of 2 required approvals received");
    expect(s.contacts.map((c) => c.name)).toEqual(["IAM Security"]);
  });

  it("tells the requester what to fix when validation fails", () => {
    const fixes = [{ rule_id: "URI-001", severity: "block" as const, field: "redirect_uris", message: "wildcard" }];
    const s = statusSummary(workflow("VALIDATION_FAILED"), approvals({ required: [] }), fixes);
    expect(s.headline).toBe("Action needed: fix 1 policy issue");
    expect(s.waitingOn).toBe("You");
    expect(s.fixes).toEqual(fixes);
  });

  it("shows who rejected and why", () => {
    const s = statusSummary(
      workflow("REJECTED"),
      approvals({
        decisions: [
          { team: "iam-security", decision: "reject", reason: "Use MFA", actor_sub: "dev:sam", decided_at: "2026-12-18T10:04:00Z" },
        ],
      }),
      [],
    );
    expect(s.headline).toBe("Rejected by IAM Security");
    expect(s.detail).toContain('"Use MFA"');
    expect(s.contacts[0].name).toBe("IAM Security");
  });

  it("routes system failures to Platform Operations", () => {
    const s = statusSummary(workflow("ERROR", { failed_stage: "ANALYZING" }), approvals(), []);
    expect(s.contacts[0].name).toBe("Platform Operations");
    expect(s.detail).toContain("analyzing");
  });
});

describe("progressItems", () => {
  it("lists what happened, what is happening now, and what is next", () => {
    const wf = workflow("PENDING_APPROVAL");
    const audit = [
      event("SUBMIT", { actor_kind: "user", actor_sub: "dev:alice" }),
      event("START_VALIDATION"),
      event("VALIDATION_PASSED"),
      event("ANALYSIS_SUCCEEDED"),
      event("VERIFIED"),
      event("DENIED_CANCEL", { actor_kind: "user", actor_sub: "dev:mallory" }),
      event("APPROVE_PARTIAL", { actor_kind: "user", actor_sub: "dev:rita", details: { team: "iam-engineering" } }),
    ];
    const items = progressItems(wf, audit, statusSummary(wf, approvals(), []));
    expect(items.map((i) => [i.label, i.status])).toEqual([
      ["Request submitted", "done"],
      ["Passed policy validation", "done"],
      ["Guidance and onboarding plan prepared", "done"],
      ["Recommendations verified", "done"],
      ["Approved by IAM Engineering", "done"],
      ["Waiting for IAM Security approval", "current"],
      ["Final check", "upcoming"],
      ["Approved", "upcoming"],
    ]);
    expect(items[4].by).toBe("Rita");
  });

  it("only shows the current revision and asks for a resubmission after rejection", () => {
    const wf = workflow("REJECTED", { current_revision: 2 });
    const audit = [
      event("SUBMIT", { revision: 1 }),
      event("VALIDATION_BLOCKED", { revision: 1 }),
      event("REVISE", { revision: 2 }),
      event("VALIDATION_PASSED", { revision: 2 }),
      event("REJECT", { revision: 2, details: { team: "iam-security" } }),
    ];
    const items = progressItems(wf, audit, statusSummary(wf, approvals(), []));
    expect(items.map((i) => [i.label, i.status])).toEqual([
      ["Revision 2 submitted", "done"],
      ["Passed policy validation", "done"],
      ["Rejected by IAM Security", "failed"],
      ["Waiting for you to edit and resubmit", "current"],
    ]);
  });
});
