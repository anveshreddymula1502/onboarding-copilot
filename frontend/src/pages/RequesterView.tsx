import { displayName } from "../labels";
import { type Contact, progressItems, statusSummary } from "../requesterStatus";
import type { ApprovalSummary, AuditEvent, Finding, Workflow } from "../types";
import { AlertIcon, CheckIcon, ClockIcon, XIcon } from "../components/Icons";

/** The requester's view of their own request: status, contacts, progress, and details.
 *  Technical internals (AI output, verification, audit hashes) are for reviewers. */
export function RequesterView({
  workflow,
  audit,
  approvals,
  blockingFindings,
}: {
  workflow: Workflow;
  audit: AuditEvent[];
  approvals: ApprovalSummary;
  blockingFindings: Finding[];
}) {
  const summary = statusSummary(workflow, approvals, blockingFindings);
  const items = progressItems(workflow, audit, summary);
  const r = workflow.request;

  return (
    <div className="requester">
      <section className={`status-callout status-${summary.tone}`} aria-label="Current status">
        <div className="status-icon">
          {summary.tone === "good" ? (
            <CheckIcon size={20} />
          ) : summary.tone === "action" || summary.tone === "bad" ? (
            <AlertIcon size={20} />
          ) : (
            <ClockIcon size={20} />
          )}
        </div>
        <div className="status-body">
          <p className="status-eyebrow">Current status</p>
          <h2 className="status-headline">{summary.headline}</h2>
          <p className="status-detail">{summary.detail}</p>
          {summary.fixes && summary.fixes.length > 0 && (
            <ul className="fix-list">
              {summary.fixes.map((f, i) => (
                <li key={i}>
                  {f.field && <span className="fix-field mono">{f.field}</span>}
                  {f.message}
                </li>
              ))}
            </ul>
          )}
          <dl className="status-facts">
            <div>
              <dt>Waiting on</dt>
              <dd>{summary.waitingOn}</dd>
            </div>
            <div>
              <dt>Last update</dt>
              <dd>{new Date(workflow.updated_at).toLocaleString()}</dd>
            </div>
          </dl>
        </div>
      </section>

      <div className="requester-grid">
        <section className="card">
          <header className="card-head">
            <div>
              <h2>Progress</h2>
              <p className="card-note">What has happened so far and what comes next</p>
            </div>
          </header>
          <ol className="progress">
            {items.map((item, i) => (
              <li key={i} className={`progress-item progress-${item.status}`}>
                <span className="progress-marker">
                  {item.status === "done" ? (
                    <CheckIcon size={12} />
                  ) : item.status === "failed" ? (
                    <XIcon size={12} />
                  ) : null}
                </span>
                <div className="progress-text">
                  <span className="progress-label">{item.label}</span>
                  {(item.at || item.by) && (
                    <span className="progress-meta">
                      {item.at && new Date(item.at).toLocaleString()}
                      {item.by && ` · ${item.by}`}
                    </span>
                  )}
                </div>
              </li>
            ))}
          </ol>
        </section>

        <aside>
          {summary.contacts.length > 0 && (
            <section className="card">
              <header className="card-head">
                <div>
                  <h2>Who to contact</h2>
                  <p className="card-note">About this request, quote {workflow.ticket}</p>
                </div>
              </header>
              <div className="contacts">
                {summary.contacts.map((c) => (
                  <ContactCard key={c.key} contact={c} ticket={workflow.ticket} />
                ))}
              </div>
            </section>
          )}

          <section className="card">
            <header className="card-head">
              <div>
                <h2>Your request</h2>
                <p className="card-note">
                  Revision {workflow.current_revision} · submitted by {displayName(workflow.requester_sub)}
                </p>
              </div>
            </header>
            <dl className="facts">
              <Fact label="Client ID" value={r.client_id} mono />
              <Fact label="Environment" value={r.environment} />
              <Fact label="Application" value={`${r.application_type} (${r.client_type})`} />
              <Fact label="Users" value={`${r.user_population} · ${r.realm} / ${r.authentication_tree}`} />
              <Fact label="Data classification" value={r.data_classification} />
              <Fact label="Grant types" value={r.grant_types.join(", ")} />
              <Fact label="Scopes" value={r.scopes.join(" ")} mono />
              <Fact label="Redirect URIs" value={r.redirect_uris.join("\n") || "none"} mono />
              <Fact label="Business owner" value={r.business_owner_email} />
              <Fact label="Technical contact" value={r.technical_contact_email} />
            </dl>
            <div className="justification">
              <span className="fact-label">Justification</span>
              <p>{r.justification}</p>
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}

function ContactCard({ contact, ticket }: { contact: Contact; ticket: string }) {
  const subject = encodeURIComponent(`${ticket}: onboarding request`);
  return (
    <div className="contact">
      <div className="contact-avatar">{contact.name.split(" ").map((w) => w[0]).join("")}</div>
      <div className="contact-body">
        <strong>{contact.name}</strong>
        <a href={`mailto:${contact.email}?subject=${subject}`}>{contact.email}</a>
        <span className="muted small">
          {contact.channel} · {contact.hours}
        </span>
      </div>
    </div>
  );
}

function Fact({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="fact">
      <dt className="fact-label">{label}</dt>
      <dd className={mono ? "mono" : undefined}>{value}</dd>
    </div>
  );
}
