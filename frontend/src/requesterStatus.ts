// Plain-language status for requesters: what their request is waiting for, whom to contact,
// and a short progress history. Pure functions, so they are easy to test.

import { STATE_LABEL, TEAM_LABEL, displayName } from "./labels";
import type { ApprovalSummary, AuditEvent, Finding, State, Team, Workflow } from "./types";

export type ContactKey = Team | "platform-operations";

export interface Contact {
  key: ContactKey;
  name: string;
  email: string;
  channel: string;
  hours: string;
}

// EXAMPLE contacts only. Replace with your organisation's team directory.
export const CONTACTS: Record<ContactKey, Contact> = {
  "iam-engineering": {
    key: "iam-engineering",
    name: "IAM Engineering",
    email: "iam-engineering@example.com",
    channel: "#iam-engineering",
    hours: "Mon–Fri, 09:00–17:00",
  },
  "iam-security": {
    key: "iam-security",
    name: "IAM Security",
    email: "iam-security@example.com",
    channel: "#iam-security",
    hours: "Mon–Fri, 09:00–17:00",
  },
  "customer-identity": {
    key: "customer-identity",
    name: "Customer Identity",
    email: "customer-identity@example.com",
    channel: "#customer-identity",
    hours: "Mon–Fri, 09:00–17:00",
  },
  "platform-operations": {
    key: "platform-operations",
    name: "Platform Operations",
    email: "platform-ops@example.com",
    channel: "#platform-ops",
    hours: "24/7",
  },
};

export type Tone = "progress" | "attention" | "action" | "good" | "bad" | "neutral";

export interface StatusSummary {
  tone: Tone;
  headline: string;
  detail: string;
  waitingOn: string; // who or what the request is waiting for
  contacts: Contact[];
  fixes?: Finding[]; // blocking findings the requester must fix
}

const teamList = (teams: Team[]) => teams.map((t) => TEAM_LABEL[t]).join(" and ");

export function statusSummary(
  workflow: Workflow,
  approvals: ApprovalSummary,
  blockingFindings: Finding[],
): StatusSummary {
  const eng = CONTACTS["iam-engineering"];
  switch (workflow.state) {
    case "SUBMITTED":
    case "VALIDATING":
      return {
        tone: "progress",
        headline: "Checking your request against policy",
        detail: "Automated checks run against the onboarding policy and the identity platform. This usually takes under a minute.",
        waitingOn: "Automated policy checks",
        contacts: [eng],
      };
    case "ANALYZING":
    case "VERIFYING":
      return {
        tone: "progress",
        headline: "Preparing guidance and an onboarding plan",
        detail: "Your request passed policy validation. The system is matching it to approved guidance and checking the result before it goes to reviewers.",
        waitingOn: "Automated analysis",
        contacts: [eng],
      };
    case "NEEDS_REVIEW":
      return {
        tone: "attention",
        headline: "Waiting for IAM Engineering to review",
        detail: "The automated analysis could not complete with confidence, so an IAM engineer is reviewing your request by hand. No action is needed from you.",
        waitingOn: "IAM Engineering (manual review)",
        contacts: [eng],
      };
    case "PENDING_APPROVAL": {
      const received = approvals.required.length - approvals.pending_teams.length;
      return {
        tone: "attention",
        headline: `Waiting for ${teamList(approvals.pending_teams)} approval`,
        detail: `${received} of ${approvals.required.length} required approvals received. Reviewers are notified automatically; reach out if your request is urgent.`,
        waitingOn: teamList(approvals.pending_teams),
        contacts: approvals.pending_teams.map((t) => CONTACTS[t]),
      };
    }
    case "FINAL_CHECK":
      return {
        tone: "progress",
        headline: "All approvals received; running a final check",
        detail: "Policy and the identity platform are checked one last time before the request is approved.",
        waitingOn: "Final automated check",
        contacts: [eng],
      };
    case "APPROVED":
      return {
        tone: "good",
        headline: "Approved",
        detail: "Every required team approved your request and the final check passed. No further action is needed from you.",
        waitingOn: "Nothing",
        contacts: [eng],
      };
    case "VALIDATION_FAILED":
      return {
        tone: "action",
        headline:
          blockingFindings.length === 1
            ? "Action needed: fix 1 policy issue"
            : `Action needed: fix ${blockingFindings.length} policy issues`,
        detail: "Your request does not meet the onboarding policy yet. Fix the issues below, then edit and resubmit. Contact IAM Engineering if you need help.",
        waitingOn: "You",
        contacts: [eng],
        fixes: blockingFindings,
      };
    case "REJECTED": {
      const rejection = approvals.decisions.find((d) => d.decision === "reject");
      const team = rejection?.team;
      return {
        tone: "action",
        headline: team ? `Rejected by ${TEAM_LABEL[team]}` : "Rejected",
        detail: rejection?.reason
          ? `Reason: "${rejection.reason}". You can edit and resubmit the request.`
          : "You can edit and resubmit the request, or contact the reviewing team.",
        waitingOn: "You",
        contacts: [CONTACTS[team ?? "iam-engineering"]],
      };
    }
    case "ERROR":
      return {
        tone: "bad",
        headline: "Delayed by a system issue",
        detail: `A supporting system was unavailable during ${STATE_LABEL[workflow.failed_stage ?? "VALIDATING"].toLowerCase()}. Nothing was approved or lost; Platform Operations will retry. No action is needed from you.`,
        waitingOn: "Platform Operations",
        contacts: [CONTACTS["platform-operations"]],
      };
    case "CANCELLED":
      return {
        tone: "neutral",
        headline: "Cancelled",
        detail: "This request was cancelled and will not be processed further.",
        waitingOn: "Nothing",
        contacts: [],
      };
  }
}

export type ItemStatus = "done" | "current" | "failed" | "upcoming";

export interface ProgressItem {
  label: string;
  status: ItemStatus;
  at?: string;
  by?: string;
}

const STAGES = ["Policy validation", "Guidance and plan", "Verification", "Approvals", "Final check", "Approved"];

const STAGE_INDEX: Partial<Record<State, number>> = {
  SUBMITTED: 0,
  VALIDATING: 0,
  ANALYZING: 1,
  NEEDS_REVIEW: 2,
  VERIFYING: 2,
  PENDING_APPROVAL: 3,
  FINAL_CHECK: 4,
};

function eventItem(e: AuditEvent): ProgressItem | null {
  const team = e.details.team as Team | undefined;
  const who = e.actor_kind === "user" ? displayName(e.actor_sub) : undefined;
  const at = e.occurred_at;
  switch (e.action) {
    case "SUBMIT":
      return { label: "Request submitted", status: "done", at, by: who };
    case "REVISE":
      return { label: `Revision ${e.revision} submitted`, status: "done", at, by: who };
    case "VALIDATION_PASSED":
      return { label: "Passed policy validation", status: "done", at };
    case "VALIDATION_BLOCKED":
      return { label: "Policy validation found issues", status: "failed", at };
    case "DEPENDENCY_FAILED":
      return { label: `Delayed during ${STATE_LABEL[e.from_state ?? "VALIDATING"].toLowerCase()}`, status: "failed", at };
    case "RETRY_VALIDATION":
    case "RETRY_ANALYSIS":
    case "RETRY_VERIFICATION":
    case "RETRY_FINAL_CHECK":
      return { label: "Retried by Platform Operations", status: "done", at };
    case "ANALYSIS_SUCCEEDED":
      return { label: "Guidance and onboarding plan prepared", status: "done", at };
    case "ANALYSIS_NEEDS_REVIEW":
    case "VERIFICATION_FINDINGS":
      return { label: "Sent to IAM Engineering for manual review", status: "done", at };
    case "VERIFIED":
      return { label: "Recommendations verified", status: "done", at };
    case "TRIAGE_ACCEPT":
      return { label: "Manual review completed", status: "done", at, by: who };
    case "TRIAGE_REJECT":
      return { label: "Rejected during manual review", status: "failed", at, by: who };
    case "APPROVE_PARTIAL":
    case "APPROVE_FINAL":
      return { label: `Approved by ${team ? TEAM_LABEL[team] : "reviewer"}`, status: "done", at, by: who };
    case "REJECT":
      return { label: `Rejected by ${team ? TEAM_LABEL[team] : "reviewer"}`, status: "failed", at, by: who };
    case "FINAL_CHECK_PASSED":
      return { label: "Final check passed · approved", status: "done", at };
    case "FINAL_CHECK_BLOCKED":
      return { label: "Final check found a problem", status: "failed", at };
    case "CANCEL":
      return { label: "Request cancelled", status: "failed", at, by: who };
    default:
      return null; // internal steps (start of validation, denied attempts, discarded results)
  }
}

/** What has happened to the current revision, then what is happening now and what is next. */
export function progressItems(workflow: Workflow, audit: AuditEvent[], summary: StatusSummary): ProgressItem[] {
  const items = audit
    .filter((e) => e.revision === workflow.current_revision)
    .map(eventItem)
    .filter((i): i is ProgressItem => i !== null);

  const state = workflow.state;
  if (state === "APPROVED" || state === "CANCELLED") return items;
  if (state === "VALIDATION_FAILED" || state === "REJECTED") {
    return [...items, { label: "Waiting for you to edit and resubmit", status: "current" }];
  }
  const stage = STAGE_INDEX[state === "ERROR" ? (workflow.failed_stage ?? "VALIDATING") : state] ?? 0;
  return [
    ...items,
    { label: summary.headline, status: "current" },
    ...STAGES.slice(stage + 1).map((label) => ({ label, status: "upcoming" as const })),
  ];
}
