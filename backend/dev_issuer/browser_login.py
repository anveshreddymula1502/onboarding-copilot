"""Browser login for the local UI: OAuth 2.0 authorization code flow with PKCE (S256).

LOCAL ONLY. Instead of a password, the login page lets you pick a test persona. Real
protocol checks still apply, so the UI's login code is the same as it would be against
PingAM: exact client_id and redirect_uri allowlists, S256 PKCE, single-use codes valid
for 60 seconds, and redirects only to allowlisted URIs (errors are shown on the page,
never redirected).
"""

import base64
import hashlib
import html
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.auth.actor import Role

CODE_TTL_SECONDS = 60
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{43}$")  # base64url SHA-256, no padding
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_SUBJECT = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_STATE = re.compile(r"^[A-Za-z0-9._~-]{1,256}$")

PERSONAS: list[tuple[str, list[Role], str]] = [
    ("alice", [Role.REQUESTER], "Application owner who submits requests"),
    ("rita", [Role.REVIEWER_IAM_ENGINEERING], "IAM engineering reviewer"),
    ("sam", [Role.REVIEWER_IAM_SECURITY], "IAM security reviewer"),
    ("carla", [Role.REVIEWER_CUSTOMER_IDENTITY], "Customer identity reviewer"),
    ("olivia", [Role.OPERATOR], "Operator (retries failed steps)"),
    ("audrey", [Role.AUDITOR], "Auditor (read-only)"),
    ("adam", [Role.ADMIN], "Platform admin (AI operations dashboard)"),
]


@dataclass(frozen=True)
class _PendingCode:
    subject: str
    roles: list[Role]
    redirect_uri: str
    challenge: str
    expires_at: float


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def _form(request: Request) -> dict[str, str]:
    body = (await request.body()).decode("utf-8", errors="replace")
    return {k: v[0] for k, v in parse_qs(body, keep_blank_values=True).items()}


def _error_page(message: str, status: int = 400) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><title>Dev login error</title><body style='font-family:sans-serif'>"
        f"<h1>Dev login error</h1><p>{html.escape(message)}</p></body>",
        status_code=status,
    )


_PAGE_CSS = """
:root { --bg:#f4f6f9; --surface:#fff; --border:#e3e8ef; --text:#0f1728; --muted:#667085;
  --primary:#1e3a5f; --accent:#2f6fdd; }
* { box-sizing: border-box; }
body { margin:0; font-family: Inter, system-ui, sans-serif; font-size:14px; color:var(--text);
  background: radial-gradient(900px 500px at 0% 0%, #dfe9fb 0%, transparent 60%), var(--bg);
  min-height:100vh; }
.banner { background:#fffaeb; color:#b54708; border-bottom:1px solid #fedf89; padding:8px 20px;
  font-size:13px; }
main { display:grid; place-items:center; padding:48px 16px; }
.card { width:100%; max-width:520px; background:var(--surface); border:1px solid var(--border);
  border-radius:14px; padding:28px; box-shadow:0 12px 32px rgba(16,24,40,.12); }
.brand { display:flex; align-items:center; gap:8px; font-weight:600; color:var(--muted);
  font-size:13px; }
.mark { width:26px; height:26px; border-radius:7px; display:grid; place-items:center;
  color:#fff; background:linear-gradient(135deg,#2f6fdd,#1e3a5f); font-size:12px; }
h1 { font-size:22px; margin:14px 0 4px; letter-spacing:-.01em; }
.sub { color:var(--muted); margin:0 0 18px; }
.list { display:grid; gap:8px; }
.persona { display:flex; align-items:center; gap:12px; width:100%; text-align:left; font:inherit;
  padding:10px 12px; border:1px solid var(--border); border-radius:10px; background:#fff;
  cursor:pointer; transition:border-color .15s, box-shadow .15s, background .15s; }
.persona:hover { border-color:var(--accent); background:#f7faff;
  box-shadow:0 0 0 4px rgba(47,111,221,.12); }
.avatar { width:34px; height:34px; border-radius:50%; display:grid; place-items:center; flex:none;
  background:linear-gradient(135deg,#dbe7fb,#c2d4f5); color:var(--primary); font-weight:700;
  font-size:12px; }
.who { display:flex; flex-direction:column; flex:1; min-width:0; }
.who small { color:var(--muted); }
.role { font-size:11px; font-weight:600; color:#175cd3; background:#eff8ff;
  border:1px solid #b2ddff;
  border-radius:999px; padding:2px 8px; white-space:nowrap; }
details { margin-top:18px; border-top:1px solid var(--border); padding-top:14px; }
summary { cursor:pointer; color:var(--accent); font-weight:500; }
.custom { display:grid; gap:12px; margin-top:12px; }
.custom label { display:grid; gap:6px; font-weight:500; }
input[type=text] { font:inherit; padding:9px 12px; border:1px solid #cdd5df; border-radius:8px; }
.roles { display:grid; grid-template-columns:1fr 1fr; gap:4px 12px; }
.check { font-weight:400 !important; display:flex !important; gap:6px; align-items:center; }
.primary { font:inherit; font-weight:600; color:#fff; background:var(--primary); border:none;
  border-radius:8px; padding:10px 16px; cursor:pointer; justify-self:start; }
"""


def build_login_router(
    *,
    client_id: str,
    redirect_uris: frozenset[str],
    mint: Callable[[str, list[Role]], dict[str, Any]],
) -> APIRouter:
    router = APIRouter(tags=["browser login (dev only)"])
    codes: dict[str, _PendingCode] = {}

    def check_authorize_params(params: dict[str, str]) -> str | None:
        if params.get("response_type") != "code":
            return "response_type must be 'code'"
        if params.get("client_id") != client_id:
            return "unknown client_id"
        if params.get("redirect_uri") not in redirect_uris:
            return "redirect_uri is not registered for this client"
        if params.get("code_challenge_method") != "S256":
            return "code_challenge_method must be S256"
        if not _CHALLENGE.match(params.get("code_challenge", "")):
            return "code_challenge is missing or malformed"
        if not _STATE.match(params.get("state", "")):
            return "state is missing or malformed"
        return None

    @router.get("/authorize", response_class=HTMLResponse)
    async def authorize_page(request: Request) -> HTMLResponse:
        params = dict(request.query_params)
        if error := check_authorize_params(params):
            return _error_page(error)
        hidden = "".join(
            f'<input type="hidden" name="{name}" value="{html.escape(params[name])}">'
            for name in (
                "response_type",
                "client_id",
                "redirect_uri",
                "code_challenge",
                "code_challenge_method",
                "state",
            )
        )
        personas = "".join(
            f'<button class="persona" name="persona" value="{name}">'
            f'<span class="avatar">{name[:2].upper()}</span>'
            f'<span class="who"><b>{name.capitalize()}</b>'
            f"<small>{html.escape(desc)}</small></span>"
            f'<span class="role">{html.escape(", ".join(roles))}</span></button>'
            for name, roles, desc in PERSONAS
        )
        role_boxes = "".join(
            f'<label class="check"><input type="checkbox" name="role" value="{r.value}">'
            f" {r.value}</label>"
            for r in Role
        )
        return HTMLResponse(
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Dev sign-in (local only)</title>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<link rel='preconnect' href='https://fonts.googleapis.com'>"
            "<link href='https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700"
            "&display=swap' rel='stylesheet'>"
            f"<style>{_PAGE_CSS}</style></head><body>"
            "<div class='banner'><b>Local development only</b> · Test identity provider with no"
            " passwords. Never use outside local development.</div>"
            "<main><div class='card'>"
            "<div class='brand'><span class='mark'>&#9670;</span> Dev identity provider</div>"
            "<h1>Choose a test persona</h1>"
            "<p class='sub'>You will be signed in to <b>Identity Onboarding</b> as this"
            " persona.</p>"
            f"<form method='post' action='/authorize' class='list'>{hidden}{personas}</form>"
            "<details><summary>Use a custom identity</summary>"
            f"<form method='post' action='/authorize' class='custom'>{hidden}"
            "<label>Subject<input type='text' name='subject' pattern='[A-Za-z0-9._@-]{1,64}'"
            " required placeholder='e.g. zoe'></label>"
            f"<div class='roles'>{role_boxes}</div>"
            "<button class='primary' name='persona' value='custom'>Sign in</button>"
            "</form></details></div></main></body></html>"
        )

    @router.post("/authorize")
    async def authorize_submit(request: Request) -> Any:
        form = await _form(request)
        if error := check_authorize_params(form):
            return _error_page(error)
        persona = form.get("persona", "")
        known = {name: roles for name, roles, _ in PERSONAS}
        if persona in known:
            subject, roles = persona, known[persona]
        elif persona == "custom" and _SUBJECT.match(form.get("subject", "")):
            body = (await request.body()).decode()
            chosen = set(parse_qs(body).get("role", []))
            subject, roles = form["subject"], [r for r in Role if r.value in chosen]
        else:
            return _error_page("choose a persona or enter a valid subject")
        code = secrets.token_urlsafe(32)
        codes[code] = _PendingCode(
            subject=subject,
            roles=roles,
            redirect_uri=form["redirect_uri"],
            challenge=form["code_challenge"],
            expires_at=time.monotonic() + CODE_TTL_SECONDS,
        )
        query = urlencode({"code": code, "state": form["state"]})
        return RedirectResponse(f"{form['redirect_uri']}?{query}", status_code=303)

    @router.post("/oauth/token")
    async def exchange_code(request: Request) -> JSONResponse:
        form = await _form(request)

        def invalid(description: str) -> JSONResponse:
            return JSONResponse(
                {"error": "invalid_grant", "error_description": description}, status_code=400
            )

        if form.get("grant_type") != "authorization_code":
            return JSONResponse({"error": "unsupported_grant_type"}, status_code=400)
        pending = codes.pop(form.get("code", ""), None)  # single use, even on failure
        if pending is None or pending.expires_at < time.monotonic():
            return invalid("code is unknown, used, or expired")
        if form.get("client_id") != client_id or form.get("redirect_uri") != pending.redirect_uri:
            return invalid("client_id or redirect_uri does not match the authorization request")
        verifier = form.get("code_verifier", "")
        if not _VERIFIER.match(verifier) or not secrets.compare_digest(
            _s256(verifier), pending.challenge
        ):
            return invalid("PKCE verification failed")
        return JSONResponse(
            mint(pending.subject, pending.roles), headers={"Cache-Control": "no-store"}
        )

    return router
