// Thin typed client for the backend API. Every call sends the bearer token; every
// state-changing call sends a fresh Idempotency-Key, as the API requires.

import { getToken, logout } from "./auth";
import type {
  ApprovalSummary,
  AuditEvent,
  Me,
  MetricsReport,
  MetricsWindow,
  OnboardingRequest,
  StepResult,
  Team,
  Workflow,
} from "./types";

const BASE = "/api/v1";

/** An error response from the API: {"error": {"code", "message", "details"}}. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: unknown = null,
  ) {
    super(message);
  }
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    headers["Idempotency-Key"] = crypto.randomUUID();
  }
  const response = await fetch(`${BASE}${path}`, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401) logout(); // expired or invalid: force a new login
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const error = payload?.error ?? {};
    throw new ApiError(
      response.status,
      error.code ?? "unknown_error",
      error.message ?? `Request failed (${response.status})`,
      error.details ?? null,
    );
  }
  return payload as T;
}

export const api = {
  me: () => call<Me>("GET", "/me"),
  metrics: (window: MetricsWindow) => call<MetricsReport>("GET", `/admin/metrics?window=${window}`),
  listWorkflows: () => call<Workflow[]>("GET", "/workflows?limit=100"),
  getWorkflow: (id: string) => call<Workflow>("GET", `/workflows/${id}`),
  steps: (id: string) => call<StepResult[]>("GET", `/workflows/${id}/steps`),
  audit: (id: string) => call<AuditEvent[]>("GET", `/workflows/${id}/audit-events`),
  approvals: (id: string) => call<ApprovalSummary>("GET", `/workflows/${id}/approvals`),
  submit: (request: OnboardingRequest) => call<Workflow>("POST", "/workflows", request),
  revise: (id: string, version: number, request: OnboardingRequest) =>
    call<Workflow>("POST", `/workflows/${id}/revisions`, { expected_version: version, request }),
  cancel: (id: string, version: number, reason: string) =>
    call<Workflow>("POST", `/workflows/${id}/cancel`, { expected_version: version, reason }),
  retry: (id: string, version: number) =>
    call<Workflow>("POST", `/workflows/${id}/retry`, { expected_version: version }),
  decide: (id: string, version: number, team: Team, decision: "approve" | "reject", reason: string | null) =>
    call<Workflow>("POST", `/workflows/${id}/decisions`, {
      expected_version: version,
      team,
      decision,
      reason,
    }),
  triage: (id: string, version: number, decision: "accept" | "reject", reason: string) =>
    call<Workflow>("POST", `/workflows/${id}/triage`, { expected_version: version, decision, reason }),
};
