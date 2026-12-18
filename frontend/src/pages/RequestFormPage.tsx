import { type FormEvent, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ApiError, api } from "../api";
import { ArrowLeftIcon } from "../components/Icons";
import { DEFAULT_REQUEST, EXAMPLES, type FormValues, fromForm, toForm } from "../requestForm";
import type { OnboardingRequest } from "../types";

type Field = {
  name: keyof OnboardingRequest;
  label: string;
  options?: string[];
  multiline?: boolean;
  hint?: string;
  wide?: boolean;
};

const SECTIONS: { title: string; description: string; fields: Field[] }[] = [
  {
    title: "Application",
    description: "What is being onboarded and where it runs.",
    fields: [
      { name: "display_name", label: "Display name" },
      { name: "client_id", label: "Client ID", hint: "Lowercase letters, digits and hyphens; 4–64 characters." },
      { name: "environment", label: "Environment", options: ["dev", "staging", "prod"] },
      {
        name: "data_classification",
        label: "Data classification",
        options: ["public", "internal", "confidential", "restricted"],
      },
      { name: "description", label: "Description", multiline: true, wide: true },
    ],
  },
  {
    title: "Ownership",
    description: "Who is accountable for this application.",
    fields: [
      { name: "business_owner_email", label: "Business owner" },
      { name: "technical_contact_email", label: "Technical contact" },
    ],
  },
  {
    title: "OAuth configuration",
    description: "How the application authenticates and what it may request.",
    fields: [
      { name: "application_type", label: "Application type", options: ["web", "spa", "native", "service"] },
      { name: "client_type", label: "Client type", options: ["confidential", "public"] },
      {
        name: "token_endpoint_auth_method",
        label: "Token endpoint authentication",
        options: ["client_secret_basic", "private_key_jwt", "none"],
      },
      { name: "pkce_method", label: "PKCE method", options: ["S256", ""], hint: "Required for authorization_code." },
      {
        name: "grant_types",
        label: "Grant types",
        multiline: true,
        hint: "One per line: authorization_code, refresh_token, client_credentials.",
      },
      {
        name: "scopes",
        label: "Scopes",
        multiline: true,
        hint: "openid, profile, email, phone, address, offline_access, groups, internal_api.",
      },
      { name: "redirect_uris", label: "Redirect URIs", multiline: true, hint: "One per line. Exact match, no wildcards." },
      { name: "post_logout_redirect_uris", label: "Post-logout redirect URIs", multiline: true, hint: "Optional." },
    ],
  },
  {
    title: "Identity platform",
    description: "Where users sign in.",
    fields: [
      { name: "user_population", label: "User population", options: ["workforce", "customer"] },
      { name: "realm", label: "Realm", options: ["workforce", "customer"] },
      {
        name: "authentication_tree",
        label: "Authentication tree",
        options: ["WorkforceSSO", "WorkforceMFA", "CustomerLogin", "CustomerMFA"],
        hint: "MFA trees are required for prod workforce apps and sensitive data.",
      },
    ],
  },
  {
    title: "Justification",
    description: "Why this access is needed. Reviewers read this.",
    fields: [{ name: "justification", label: "Business justification", multiline: true, wide: true }],
  },
];

/** New request (/new) or new revision of an existing one (/workflows/:id/revise). */
export function RequestFormPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [values, setValues] = useState<FormValues>(toForm(DEFAULT_REQUEST));
  const [version, setVersion] = useState<number | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!id) return;
    api.getWorkflow(id).then((w) => {
      setValues(toForm(w.request));
      setVersion(w.version);
    });
  }, [id]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const request = fromForm(values);
      const workflow = id && version ? await api.revise(id, version, request) : await api.submit(request);
      navigate(`/workflows/${workflow.id}`);
    } catch (err) {
      setError(err as Error);
      window.scrollTo({ top: 0, behavior: "smooth" });
    } finally {
      setBusy(false);
    }
  }

  const set = (name: keyof OnboardingRequest, value: string) => setValues({ ...values, [name]: value });

  return (
    <section className="form-page">
      <Link to={id ? `/workflows/${id}` : "/"} className="back-link">
        <ArrowLeftIcon size={16} /> {id ? "Back to request" : "All requests"}
      </Link>
      <div className="page-head">
        <div>
          <h1>{id ? "Revise request" : "New onboarding request"}</h1>
          <p className="page-sub">
            After you submit, the request is validated against policy, analysed with cited guidance, and
            routed to the required approvers. Use synthetic test data only.
          </p>
        </div>
      </div>
      {error && <ErrorBox error={error} />}
      {!id && (
        <div className="example-picker">
          <label className="field">
            <span className="field-label">Start from an example</span>
            <select
              defaultValue="0"
              onChange={(e) => setValues(toForm(EXAMPLES[Number(e.target.value)].request))}
            >
              {EXAMPLES.map((example, i) => (
                <option key={example.label} value={i}>
                  {example.label}
                </option>
              ))}
            </select>
            <span className="field-hint">Pre-fills the form with synthetic values; change anything before submitting.</span>
          </label>
        </div>
      )}
      <form onSubmit={submit}>
        {SECTIONS.map((section) => (
          <div className="form-section" key={section.title}>
            <div className="form-section-intro">
              <h2>{section.title}</h2>
              <p>{section.description}</p>
            </div>
            <div className="form-grid">
              {section.fields.map((f) => (
                <label key={f.name} className={`field${f.wide ? " field-wide" : ""}`}>
                  <span className="field-label">{f.label}</span>
                  {f.options ? (
                    <select value={values[f.name]} onChange={(e) => set(f.name, e.target.value)}>
                      {f.options.map((o) => (
                        <option key={o} value={o}>
                          {o || "None"}
                        </option>
                      ))}
                    </select>
                  ) : f.multiline ? (
                    <textarea rows={3} value={values[f.name]} onChange={(e) => set(f.name, e.target.value)} />
                  ) : (
                    <input value={values[f.name]} onChange={(e) => set(f.name, e.target.value)} />
                  )}
                  {f.hint && <span className="field-hint">{f.hint}</span>}
                </label>
              ))}
            </div>
          </div>
        ))}
        <div className="form-footer">
          <Link to={id ? `/workflows/${id}` : "/"} className="btn btn-secondary">
            Cancel
          </Link>
          <button className="btn btn-primary" type="submit" disabled={busy}>
            {busy ? "Submitting…" : id ? "Submit revision" : "Submit request"}
          </button>
        </div>
      </form>
    </section>
  );
}

function ErrorBox({ error }: { error: ApiError | Error }) {
  const details = error instanceof ApiError && Array.isArray(error.details) ? error.details : [];
  return (
    <div className="alert alert-bad" role="alert">
      <strong>{error.message}</strong>
      {details.length > 0 && (
        <ul>
          {details.map((d: { loc: string[]; msg: string }, i: number) => (
            <li key={i}>
              <code>{d.loc.slice(1).join(".")}</code>: {d.msg}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
