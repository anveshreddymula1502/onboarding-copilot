// Shapes returned by the API (see /api docs at http://127.0.0.1:8000/docs).

export type State =
  | "SUBMITTED"
  | "VALIDATING"
  | "VALIDATION_FAILED"
  | "ANALYZING"
  | "VERIFYING"
  | "NEEDS_REVIEW"
  | "PENDING_APPROVAL"
  | "FINAL_CHECK"
  | "APPROVED"
  | "REJECTED"
  | "ERROR"
  | "CANCELLED";

export const IN_PROGRESS: State[] = ["SUBMITTED", "VALIDATING", "ANALYZING", "VERIFYING", "FINAL_CHECK"];
export const TERMINAL: State[] = ["APPROVED", "CANCELLED"];

export type Team = "iam-engineering" | "iam-security" | "customer-identity";

export interface OnboardingRequest {
  client_id: string;
  display_name: string;
  description: string;
  business_owner_email: string;
  technical_contact_email: string;
  environment: "dev" | "staging" | "prod";
  data_classification: "public" | "internal" | "confidential" | "restricted";
  user_population: "workforce" | "customer";
  application_type: "web" | "spa" | "native" | "service";
  client_type: "confidential" | "public";
  grant_types: string[];
  pkce_method: "S256" | null;
  token_endpoint_auth_method: "client_secret_basic" | "private_key_jwt" | "none";
  redirect_uris: string[];
  post_logout_redirect_uris: string[];
  scopes: string[];
  realm: string;
  authentication_tree: string;
  justification: string;
}

export interface Workflow {
  id: string;
  ticket: string; // human-friendly reference, e.g. "ONB-1007"
  state: State;
  version: number;
  requester_sub: string;
  current_revision: number;
  failed_stage: State | null;
  created_at: string;
  updated_at: string;
  request: OnboardingRequest;
}

export interface StepResult {
  id: string;
  revision: number;
  step: string;
  status: string;
  output: any; // step-specific; see docs/request-schema.md §4
  versions: Record<string, unknown>;
  started_at: string;
  finished_at: string;
}

export interface AuditEvent {
  id: string;
  seq: number;
  occurred_at: string;
  actor_sub: string;
  actor_kind: string;
  action: string;
  from_state: State | null;
  to_state: State | null;
  revision: number;
  details: Record<string, unknown>;
  correlation_id: string | null;
  hash: string;
}

export interface ApprovalSummary {
  revision: number;
  state: State;
  required: { team: Team; source_rules: string[] }[];
  decisions: {
    team: Team;
    decision: "approve" | "reject";
    reason: string | null;
    actor_sub: string;
    decided_at: string;
  }[];
  pending_teams: Team[];
  teams_you_can_decide: Team[];
}

export interface Me {
  subject: string;
  roles: string[];
}

export interface Finding {
  rule_id: string;
  severity: "block" | "review" | "info";
  field: string | null;
  message: string;
}

// --- AI operations dashboard (GET /api/v1/admin/metrics) ---------------------------------

export type MetricsWindow = "1h" | "24h" | "7d" | "30d" | "all";

export interface AgentStats {
  key: string;
  name: string;
  kind: "ai" | "deterministic";
  description: string;
  health: "healthy" | "degraded" | "idle" | "offline";
  runs: number;
  outcomes: Record<string, number>;
  success_rate: number | null;
  failure_rate: number | null;
  latency: { p50_ms: number | null; p95_ms: number | null; max_ms: number | null };
  last_run_at: string | null;
  last_status: string | null;
  model: string | null;
  prompt_version: string | null;
  est_input_tokens: number;
  est_output_tokens: number;
  est_cost_usd: number;
}

export interface MetricsReport {
  generated_at: string;
  window_hours: number | null;
  since: string | null;
  bucket: "hour" | "day";
  model_providers: string[];
  agents: AgentStats[];
  quality: {
    verification_runs: number;
    verified: number;
    with_findings: number;
    findings_by_rule: Record<string, number>;
    hallucination_proxy_rate: number | null;
    fabricated_citation_rate: number | null;
    unsupported_task_rate: number | null;
    unsafe_suggestion_rate: number | null;
    claims_total: number;
    grounded_claim_rate: number | null;
    avg_citations_per_claim: number | null;
    tasks_total: number;
    proposal_task_share: number | null;
    suggested_settings_total: number;
    ai_runs: number;
    invalid_output_rate: number | null;
    analysis_runs: number;
    abstention_rate: number | null;
    abstentions_by_reason: Record<string, number>;
  };
  retrieval: {
    runs: number;
    avg_evidence_chunks: number | null;
    avg_documents: number | null;
    top_cited_documents: { doc_id: string; citations: number }[];
    missing_topics: Record<string, number>;
    index_versions: string[];
  };
  human: {
    approvals: number;
    rejections: number;
    escalations_to_humans: number;
    escalation_rate: number | null;
    triage_accepted: number;
    triage_rejected: number;
    denied_attempts: number;
    median_minutes_to_decision: number | null;
  };
  workflows: {
    total: number;
    by_state: Record<string, number>;
    submitted: number;
    approved: number;
    rejected: number;
    validation_failed: number;
    cancelled: number;
    approval_rate: number | null;
    median_minutes_submit_to_approved: number | null;
  };
  queue: { pending: number; running: number; failed: number; done: number; oldest_pending_seconds: number | null };
  workers: {
    worker_id: string;
    status: "online" | "stale" | "stopped" | "offline";
    started_at: string;
    last_seen_at: string;
    seconds_since_seen: number;
    info: Record<string, unknown>;
  }[];
  cost: { est_input_tokens: number; est_output_tokens: number; est_cost_usd: number; priced: boolean };
  series: { start: string; ai_runs: number; ai_failures: number; escalations: number; guard_runs: number }[];
}
