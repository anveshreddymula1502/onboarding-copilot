// Converts between the request form's text fields and the API's OnboardingRequest, and
// offers example requests to start from. All examples are synthetic.

import type { OnboardingRequest } from "./types";

export type FormValues = Record<keyof OnboardingRequest, string>;

const LIST_FIELDS = ["grant_types", "redirect_uris", "post_logout_redirect_uris", "scopes"] as const;

const WEB_DEFAULTS = {
  environment: "dev",
  data_classification: "internal",
  user_population: "workforce",
  application_type: "web",
  client_type: "confidential",
  grant_types: ["authorization_code"],
  pkce_method: "S256",
  token_endpoint_auth_method: "client_secret_basic",
  post_logout_redirect_uris: [],
  scopes: ["openid", "profile"],
  realm: "workforce",
  authentication_tree: "WorkforceSSO",
} satisfies Partial<OnboardingRequest>;

export const EXAMPLES: { label: string; request: OnboardingRequest }[] = [
  {
    label: "Workforce web app (dev)",
    request: {
      ...WEB_DEFAULTS,
      client_id: "my-web-app",
      display_name: "My Web Application",
      description: "Describe what the application does and who uses it.",
      business_owner_email: "owner@example.com",
      technical_contact_email: "dev-team@example.com",
      redirect_uris: ["https://my-app.example.com/callback"],
      justification: "Explain why the application needs single sign-on.",
    },
  },
  {
    label: "Prod workforce portal with MFA",
    request: {
      ...WEB_DEFAULTS,
      environment: "prod",
      authentication_tree: "WorkforceMFA",
      client_id: "facilities-portal",
      display_name: "Facilities Portal",
      description: "Room booking and maintenance requests for office staff.",
      business_owner_email: "facilities-lead@example.com",
      technical_contact_email: "workplace-tech@example.com",
      redirect_uris: ["https://facilities.example.com/auth/callback"],
      scopes: ["openid", "profile", "email"],
      justification: "Staff book rooms and raise maintenance tickets with their work account.",
    },
  },
  {
    label: "Single-page app (public client)",
    request: {
      ...WEB_DEFAULTS,
      environment: "staging",
      application_type: "spa",
      client_type: "public",
      token_endpoint_auth_method: "none",
      client_id: "team-calendar",
      display_name: "Team Calendar",
      description: "Browser-based shared calendar for project teams.",
      business_owner_email: "pmo@example.com",
      technical_contact_email: "calendar-dev@example.com",
      redirect_uris: ["https://calendar.staging.example.com/callback"],
      justification: "Project teams need a staging client to test calendar sharing.",
    },
  },
  {
    label: "Customer mobile app",
    request: {
      ...WEB_DEFAULTS,
      environment: "staging",
      user_population: "customer",
      realm: "customer",
      authentication_tree: "CustomerMFA",
      application_type: "native",
      client_type: "public",
      token_endpoint_auth_method: "none",
      grant_types: ["authorization_code", "refresh_token"],
      scopes: ["openid", "profile", "offline_access"],
      client_id: "rewards-app",
      display_name: "Rewards Mobile App",
      description: "Loyalty points and offers for retail customers.",
      business_owner_email: "loyalty@example.com",
      technical_contact_email: "mobile-team@example.com",
      redirect_uris: ["com.example.rewards:/oauth/callback"],
      justification: "Customers sign in to view points and redeem offers.",
    },
  },
  {
    label: "Machine-to-machine service",
    request: {
      ...WEB_DEFAULTS,
      application_type: "service",
      grant_types: ["client_credentials"],
      pkce_method: null,
      redirect_uris: [],
      scopes: ["internal_api"],
      client_id: "report-exporter",
      display_name: "Report Exporter",
      description: "Scheduled job that exports monthly reports to the data warehouse.",
      business_owner_email: "reporting@example.com",
      technical_contact_email: "data-platform@example.com",
      justification: "Needs service-to-service access to the internal reporting API.",
    },
  },
];

export const DEFAULT_REQUEST: OnboardingRequest = EXAMPLES[0].request;

export function toForm(request: OnboardingRequest): FormValues {
  const values = {} as FormValues;
  for (const [key, value] of Object.entries(request) as [keyof OnboardingRequest, unknown][]) {
    values[key] = Array.isArray(value) ? value.join("\n") : value === null ? "" : String(value);
  }
  return values;
}

/** List fields accept one item per line (or comma-separated). Blank pkce_method is null. */
export function fromForm(values: FormValues): OnboardingRequest {
  const request: Record<string, unknown> = { ...values };
  for (const field of LIST_FIELDS) {
    request[field] = values[field]
      .split(/[\n,]/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  request.pkce_method = values.pkce_method === "" ? null : values.pkce_method;
  return request as unknown as OnboardingRequest;
}
