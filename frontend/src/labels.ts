// Human-readable labels for API values.

import type { State, Team } from "./types";

export const TEAM_LABEL: Record<Team, string> = {
  "iam-engineering": "IAM Engineering",
  "iam-security": "IAM Security",
  "customer-identity": "Customer Identity",
};

export const STATE_LABEL: Record<State, string> = {
  SUBMITTED: "Submitted",
  VALIDATING: "Validating",
  VALIDATION_FAILED: "Validation failed",
  ANALYZING: "Analyzing",
  VERIFYING: "Verifying",
  NEEDS_REVIEW: "Needs review",
  PENDING_APPROVAL: "Pending approval",
  FINAL_CHECK: "Final check",
  APPROVED: "Approved",
  REJECTED: "Rejected",
  ERROR: "Error",
  CANCELLED: "Cancelled",
};

export const ROLE_LABEL: Record<string, string> = {
  requester: "Requester",
  "reviewer:iam-engineering": "IAM Engineering reviewer",
  "reviewer:iam-security": "IAM Security reviewer",
  "reviewer:customer-identity": "Customer Identity reviewer",
  operator: "Operator",
  auditor: "Auditor",
  admin: "Platform admin",
};

export function initials(subject: string): string {
  const name = subject.replace(/^dev:/, "");
  return name.slice(0, 2).toUpperCase();
}

export function displayName(subject: string): string {
  const name = subject.replace(/^dev:/, "");
  return name.charAt(0).toUpperCase() + name.slice(1);
}

export function relativeTime(iso: string): string {
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
