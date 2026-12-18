"""Redirect URI rules URI-001..URI-007 (docs/policy-catalogue.md).

URIs are only parsed, never fetched (threat model T12). Hosts are lowercased and
IDNA-encoded before any comparison, and domain matching is on label boundaries (T13).
"""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

from app.policy.config import PolicyConfig
from app.policy.findings import Finding, block, review
from app.workflows.schemas import ApplicationType, Environment, OnboardingRequest

_HOST_LABELS = re.compile(
    r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$"
)
_PRIVATE_SCHEME = re.compile(r"^[a-z][a-z0-9-]*(\.[a-z][a-z0-9-]*)+$")
_DEFAULT_PORTS = {"https": 443, "http": 80}


@dataclass(frozen=True)
class _Parsed:
    parts: SplitResult
    scheme: str
    host: str | None  # normalised (lowercase, IDNA, brackets stripped); None for private-use


class _Malformed(ValueError):
    pass


def _parse(uri: str) -> _Parsed:
    if any(c.isspace() or c in "\\*" for c in uri):
        raise _Malformed("contains whitespace, a backslash, or a wildcard")
    if "#" in uri:
        raise _Malformed("contains a fragment")
    try:
        parts = urlsplit(uri)
        _ = parts.port  # raises ValueError on a malformed or out-of-range port
    except ValueError as exc:
        raise _Malformed("cannot be parsed") from exc
    scheme = parts.scheme.lower()
    if not scheme:
        raise _Malformed("is not absolute")
    if "@" in parts.netloc:
        raise _Malformed("contains user information")
    if _PRIVATE_SCHEME.match(scheme):
        if parts.netloc or not parts.path.startswith("/"):
            raise _Malformed("private-use scheme URIs must have the form scheme:/path")
        return _Parsed(parts, scheme, None)
    raw_host = parts.hostname
    if not raw_host:
        raise _Malformed("has no host")
    return _Parsed(parts, scheme, _normalise_host(raw_host))


def _normalise_host(raw: str) -> str:
    try:
        return str(ipaddress.ip_address(raw))
    except ValueError:
        pass
    try:
        host = raw.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise _Malformed("host is not a valid domain name") from exc
    if not _HOST_LABELS.match(host):
        raise _Malformed("host is not a valid domain name")
    return host


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def domain_is_approved(host: str, approved: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith(f".{d}") for d in approved)


def _key(parsed: _Parsed) -> str:
    p = parsed.parts
    port = p.port if p.port not in (None, _DEFAULT_PORTS.get(parsed.scheme)) else None
    authority = f"{parsed.host}:{port}" if port else (parsed.host or "")
    return f"{parsed.scheme}://{authority}{p.path or '/'}?{p.query}"


def check_uris(
    field: str, uris: list[str], req: OnboardingRequest, cfg: PolicyConfig
) -> list[Finding]:
    findings: list[Finding] = []
    native = req.application_type is ApplicationType.NATIVE
    loopback_allowed = native or req.environment is not Environment.PROD
    seen: set[str] = set()

    for uri in uris:
        try:
            parsed = _parse(uri)
        except _Malformed as exc:
            findings.append(block("URI-001", field, f"{uri!r} {exc}"))
            continue

        key = _key(parsed)
        if key in seen:
            findings.append(block("URI-006", field, f"{uri!r} duplicates another URI"))
        seen.add(key)

        if parsed.host is None:  # private-use scheme
            reversed_domain = ".".join(reversed(parsed.scheme.split(".")))
            if not native:
                findings.append(
                    block(
                        "URI-005", field, f"{uri!r}: private-use schemes are for native apps only"
                    )
                )
            elif not domain_is_approved(reversed_domain, cfg.approved_domains):
                findings.append(
                    block(
                        "URI-005",
                        field,
                        f"{uri!r}: scheme must be a reverse domain under an approved domain",
                    )
                )
        else:
            host = parsed.host
            loopback = host in cfg.loopback_hosts
            if parsed.scheme == "http" and not (loopback and loopback_allowed):
                findings.append(
                    block(
                        "URI-002",
                        field,
                        f"{uri!r}: http is only allowed for permitted loopback redirects",
                    )
                )
            elif parsed.scheme not in ("https", "http"):
                findings.append(
                    block("URI-002", field, f"{uri!r}: scheme {parsed.scheme!r} is not allowed")
                )
            if loopback and not loopback_allowed:
                findings.append(
                    block(
                        "URI-004",
                        field,
                        f"{uri!r}: loopback is only allowed in prod for native apps",
                    )
                )
            elif not loopback and _is_ip(host):
                findings.append(
                    block("URI-004", field, f"{uri!r}: IP address hosts are not allowed")
                )
            elif (
                not loopback
                and req.environment is Environment.PROD
                and not domain_is_approved(host, cfg.approved_domains)
            ):
                findings.append(
                    block(
                        "URI-003", field, f"{uri!r}: host {host!r} is not under an approved domain"
                    )
                )

        if parsed.parts.query:
            findings.append(review("URI-007", field, f"{uri!r} has a query string"))
    return findings
