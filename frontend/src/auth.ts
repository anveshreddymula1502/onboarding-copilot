// Browser login: OAuth 2.0 authorization code flow with PKCE (RFC 7636).
//
// 1. startLogin() creates a random code_verifier, sends its SHA-256 hash (the challenge)
//    to the issuer's /authorize page, and remembers the verifier in sessionStorage.
// 2. The issuer redirects back to /callback?code=...&state=...
// 3. completeLogin() checks `state` (CSRF protection) and exchanges the code plus the
//    original verifier for an access token. Without the verifier, a stolen code is useless.
//
// Locally the issuer is the dev issuer (no passwords). The same code works against a real
// OIDC provider such as PingAM by changing ISSUER_URL and CLIENT_ID.

const ISSUER_URL = import.meta.env.VITE_ISSUER_URL || "http://127.0.0.1:8001";
// Locally the token endpoint is proxied by Vite (same origin); in production it is the
// identity provider's token endpoint, set at build time.
const TOKEN_URL = import.meta.env.VITE_TOKEN_URL || "/issuer/oauth/token";
const CLIENT_ID = import.meta.env.VITE_CLIENT_ID || "onboarding-ui";
const TOKEN_KEY = "access_token";
const PKCE_KEY = "pkce";

export const IS_DEV_ISSUER = ISSUER_URL.startsWith("http://");

function base64url(bytes: Uint8Array): string {
  let binary = "";
  bytes.forEach((b) => (binary += String.fromCharCode(b)));
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function randomString(byteLength = 32): string {
  return base64url(crypto.getRandomValues(new Uint8Array(byteLength)));
}

export async function pkceChallenge(verifier: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return base64url(new Uint8Array(digest));
}

function redirectUri(): string {
  return `${window.location.origin}/callback`;
}

export async function startLogin(): Promise<void> {
  const verifier = randomString(48);
  const state = randomString(16);
  sessionStorage.setItem(PKCE_KEY, JSON.stringify({ verifier, state }));
  const params = new URLSearchParams({
    response_type: "code",
    client_id: CLIENT_ID,
    redirect_uri: redirectUri(),
    code_challenge: await pkceChallenge(verifier),
    code_challenge_method: "S256",
    state,
  });
  window.location.assign(`${ISSUER_URL}/authorize?${params}`);
}

export async function completeLogin(search: string): Promise<void> {
  const params = new URLSearchParams(search);
  const saved = JSON.parse(sessionStorage.getItem(PKCE_KEY) ?? "null") as {
    verifier: string;
    state: string;
  } | null;
  sessionStorage.removeItem(PKCE_KEY);
  if (!saved || params.get("state") !== saved.state) {
    throw new Error("Login state mismatch. Please sign in again.");
  }
  const response = await fetch(TOKEN_URL, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code: params.get("code") ?? "",
      redirect_uri: redirectUri(),
      client_id: CLIENT_ID,
      code_verifier: saved.verifier,
    }),
  });
  if (!response.ok) {
    throw new Error("The issuer rejected the login. Please sign in again.");
  }
  const body = (await response.json()) as { access_token: string };
  sessionStorage.setItem(TOKEN_KEY, body.access_token);
}

/** The stored token, or null if there is none or it has expired. */
export function getToken(): string | null {
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (!token) return null;
  try {
    const payload = JSON.parse(atob(token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/")));
    if (typeof payload.exp === "number" && payload.exp * 1000 < Date.now()) {
      sessionStorage.removeItem(TOKEN_KEY);
      return null;
    }
  } catch {
    sessionStorage.removeItem(TOKEN_KEY);
    return null;
  }
  return token;
}

export function logout(): void {
  sessionStorage.removeItem(TOKEN_KEY);
}
