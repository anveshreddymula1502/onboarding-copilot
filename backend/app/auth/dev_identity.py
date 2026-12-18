"""Header-based development identity.

TEMPORARY stand-in until Phase 2 adds OIDC JWT verification. It is only active when
``DEV_IDENTITY_ENABLED=true``, which ``Settings`` refuses outside local/test. Subjects
are prefixed with ``dev:`` so dev identities are visible as such in audit records.
"""

import re
from typing import Annotated

from fastapi import Header, Request

from app.auth.actor import Actor, Role
from app.errors import Unauthenticated

DEV_SUBJECT_PREFIX = "dev:"
_VALID_SUBJECT = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_KNOWN_ROLES = {r.value: r for r in Role}


async def get_actor(
    request: Request,
    x_dev_subject: Annotated[str | None, Header()] = None,
    x_dev_roles: Annotated[str | None, Header()] = None,
) -> Actor:
    if not request.app.state.settings.dev_identity_enabled:
        raise Unauthenticated("No authentication method is configured")
    if not x_dev_subject or not _VALID_SUBJECT.match(x_dev_subject):
        raise Unauthenticated("Missing or malformed X-Dev-Subject header")
    requested = {r.strip() for r in (x_dev_roles or "").split(",") if r.strip()}
    roles = frozenset(_KNOWN_ROLES[r] for r in requested if r in _KNOWN_ROLES)
    return Actor(subject=f"{DEV_SUBJECT_PREFIX}{x_dev_subject}", roles=roles)
