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
