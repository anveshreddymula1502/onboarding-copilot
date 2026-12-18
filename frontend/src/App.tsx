import { useEffect, useState } from "react";
import { NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api } from "./api";
import { IS_DEV_ISSUER, completeLogin, getToken, logout, startLogin } from "./auth";
import { ChartIcon, ListIcon, LogoutIcon, PlusIcon, ShieldIcon } from "./components/Icons";
import { ROLE_LABEL, displayName, initials } from "./labels";
import { AdminDashboard } from "./pages/AdminDashboard";
import { RequestFormPage } from "./pages/RequestFormPage";
import { WorkflowDetail } from "./pages/WorkflowDetail";
import { WorkflowList } from "./pages/WorkflowList";
import type { Me } from "./types";

export function App() {
  const location = useLocation();
  if (location.pathname === "/callback") return <Callback />;
  if (!getToken()) return <SignIn />;
  return <Shell />;
}

function DevBanner() {
  if (!IS_DEV_ISSUER) return null;
  return (
    <div className="dev-banner" role="note">
      <strong>Local development</strong> · Signed in through the dev token issuer. This is not real
      authentication.
    </div>
  );
}

function Brand() {
  return (
    <div className="brand">
      <span className="brand-mark">
        <ShieldIcon size={18} />
      </span>
      <span className="brand-text">
        <span className="brand-name">Identity Onboarding</span>
        <span className="brand-sub">OIDC application access</span>
      </span>
    </div>
  );
}

function SignIn() {
  return (
    <div className="signin">
      <DevBanner />
      <div className="signin-grid">
        <section className="signin-hero">
          <Brand />
          <h1>Onboard applications to the identity platform, safely.</h1>
          <p>
            Submit an OIDC integration request. It is validated against policy, checked against the
            identity platform, analysed with cited guidance, and approved by the right teams, with a
            complete audit trail.
          </p>
          <ul className="signin-points">
            <li>Deterministic policy checks before any AI step</li>
            <li>Every recommendation traced to approved guidance</li>
            <li>Separation of duties on every approval</li>
          </ul>
        </section>
        <section className="signin-panel">
          <div className="signin-card">
            <h2>Sign in</h2>
            <p className="muted">Continue with your organisation's identity provider.</p>
            <button className="btn btn-primary btn-block" onClick={() => startLogin()}>
              Continue with single sign-on
            </button>
            {IS_DEV_ISSUER && (
              <p className="fine-print">
                Locally, this opens the dev issuer, where you pick a test persona.
              </p>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

function Callback() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    completeLogin(window.location.search)
      .then(() => navigate("/", { replace: true }))
      .catch((e: Error) => setError(e.message));
  }, [navigate]);
  return (
    <div className="center-screen">
      <div className="signin-card">
        {error ? (
          <>
            <h2>Sign-in failed</h2>
            <p className="text-bad">{error}</p>
            <button className="btn btn-primary" onClick={() => startLogin()}>
              Try again
            </button>
          </>
        ) : (
          <p className="muted">Signing you in…</p>
        )}
      </div>
    </div>
  );
}

function Shell() {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    api.me().then(setMe).catch(() => setMe(null));
  }, []);
  const canSubmit = me?.roles.some((r) => r === "requester" || r.startsWith("reviewer:"));
  const canSeeOps = me?.roles.some((r) => r === "admin" || r === "operator" || r === "auditor");
  const signOut = () => {
    logout();
    window.location.assign("/");
  };
  return (
    <div className="app">
      <aside className="sidebar">
        <Brand />
        <nav className="nav">
          <span className="nav-heading">Workspace</span>
          <NavLink to="/" end className="nav-link">
            <ListIcon /> Requests
          </NavLink>
          {canSubmit && (
            <NavLink to="/new" className="nav-link">
              <PlusIcon /> New request
            </NavLink>
          )}
          {canSeeOps && (
            <>
              <span className="nav-heading">Administration</span>
              <NavLink to="/ops" className="nav-link">
                <ChartIcon /> AI operations
              </NavLink>
            </>
          )}
        </nav>
        <div className="sidebar-foot">
          <span className="env-tag">{IS_DEV_ISSUER ? "Local · dev issuer" : "Connected"}</span>
          <span className="muted-inverse">Prototype build</span>
        </div>
      </aside>
      <div className="main-col">
        <DevBanner />
        <header className="topbar">
          <div />
          {me && (
            <div className="user-chip">
              <span className="avatar">{initials(me.subject)}</span>
              <span className="user-meta">
                <span className="user-name">{displayName(me.subject)}</span>
                <span className="user-roles">
                  {me.roles.length ? me.roles.map((r) => ROLE_LABEL[r] ?? r).join(" · ") : "No roles"}
                </span>
              </span>
              <button className="btn btn-ghost btn-icon" onClick={signOut} title="Sign out" aria-label="Sign out">
                <LogoutIcon />
              </button>
            </div>
          )}
        </header>
        <main className="content">
          <Routes>
            <Route path="/" element={<WorkflowList me={me} />} />
            <Route path="/new" element={<RequestFormPage />} />
            <Route path="/ops" element={<AdminDashboard />} />
            <Route path="/workflows/:id" element={<WorkflowDetail me={me} />} />
            <Route path="/workflows/:id/revise" element={<RequestFormPage />} />
            <Route path="*" element={<p>Page not found.</p>} />
          </Routes>
        </main>
      </div>
    </div>
  );
}
