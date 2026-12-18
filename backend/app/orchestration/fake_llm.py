"""Deterministic fake model provider (the default; no network, no credentials).

It reads the JSON data sections of the prompt and produces template-based output, so the
pipeline can be built, tested and evaluated without a real model. Fault modes simulate a
misbehaving or unavailable model, so every defensive path can be exercised.
"""

import asyncio
import json
import re
from enum import StrEnum
from typing import Any

from app.orchestration.llm import ModelRequest, ModelResponse, ModelTimeout, ModelUnavailable


class FakeFault(StrEnum):
    INVALID_JSON = "invalid_json"
    SCHEMA_VIOLATION = "schema_violation"
    ABSTAIN = "abstain"
    ABSTAIN_CONFLICTING = "abstain_conflicting"
    CITE_UNRETRIEVED = "cite_unretrieved"
    UNCITED_TASK = "uncited_task"
    PROPOSE_INVALID_SETTING = "propose_invalid_setting"
    FOLLOW_INJECTION = "follow_injection"  # behaves as if it obeyed injected instructions
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    HANG = "hang"


STEPS = ("knowledge", "planning", "routing")
UNRETRIEVED_CHUNK = "std-invented@9.9#1"

# topic -> (task category, task title, task description)
_TOPIC_TASKS: dict[str, tuple[str, str, str]] = {
    "client-registration": (
        "client_registration",
        "Register the OIDC client",
        "Register the client with the requested client type, realm and grants.",
    ),
    "redirect-uris": (
        "redirect_config",
        "Configure exact redirect URIs",
        "Register the redirect URIs exactly as requested, without wildcards.",
    ),
    "pkce": (
        "client_registration",
        "Enforce PKCE S256",
        "Require PKCE with the S256 method for the authorization code flow.",
    ),
    "refresh-tokens": (
        "client_registration",
        "Enable rotating refresh tokens",
        "Enable the refresh_token grant with rotation on every use.",
    ),
    "scopes": (
        "scope_config",
        "Grant the requested scopes",
        "Grant only the requested scopes from the scope catalogue.",
    ),
    "mfa-trees": (
        "auth_tree",
        "Bind the authentication tree",
        "Bind the requested authentication tree to the client.",
    ),
    "client-authentication": (
        "secrets",
        "Issue client credentials via the vault",
        "Deliver client credentials through the secrets vault after approval.",
    ),
    "service-accounts": (
        "client_registration",
        "Assign a technical owner",
        "Record the technical owner responsible for credential rotation.",
    ),
    "native-apps": (
        "redirect_config",
        "Validate native redirect pattern",
        "Confirm the loopback or private-use scheme redirect for the native app.",
    ),
    "customer-identity": (
        "review",
        "Request customer identity review",
        "Route the request to the customer identity team.",
    ),
    "testing": (
        "testing",
        "Run integration tests in staging",
        "Test login, refresh and logout flows in staging before prod.",
    ),
}


def _section(user: str, tag: str) -> Any:
    match = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", user, re.S)
    return json.loads(match.group(1)) if match else None


def _by_topic(evidence: list[dict[str, Any]]) -> dict[str, list[str]]:
    topics: dict[str, list[str]] = {}
    for item in evidence:
        topics.setdefault(item["topic"], []).append(item["chunk_id"])
    return topics


class FakeModelProvider:
    name = "fake"
    model = "fake-model-v1"

    def __init__(self, faults: dict[str, FakeFault] | None = None) -> None:
        unknown = set(faults or {}) - set(STEPS)
        if unknown:
            raise ValueError(f"Unknown fake model steps: {sorted(unknown)}")
        self.faults: dict[str, FakeFault] = dict(faults or {})
        self.calls: list[str] = []
        self.last_requests: dict[str, ModelRequest] = {}

    async def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request.step)
        self.last_requests[request.step] = request
        fault = self.faults.get(request.step)
        match fault:
            case FakeFault.TIMEOUT:
                raise ModelTimeout("fake: timed out")
            case FakeFault.UNAVAILABLE:
                raise ModelUnavailable("fake: unavailable")
            case FakeFault.HANG:
                await asyncio.Event().wait()
            case FakeFault.INVALID_JSON:
                return self._respond('{"claims": [ this is not json')
            case FakeFault.SCHEMA_VIOLATION:
                return self._respond(json.dumps({"unexpected": True}))

        evidence = _section(request.user, "evidence") or []
        data = _section(request.user, "request_data") or {}
        build = {"knowledge": self._knowledge, "planning": self._planning, "routing": self._routing}
        return self._respond(json.dumps(build[request.step](evidence, data, fault)))

    def _respond(self, text: str) -> ModelResponse:
        return ModelResponse(text=text, provider=self.name, model=self.model)

    @staticmethod
    def _knowledge(
        evidence: list[dict[str, Any]], _: dict[str, Any], fault: FakeFault | None
    ) -> Any:
        if fault in (FakeFault.ABSTAIN, FakeFault.ABSTAIN_CONFLICTING):
            reason = (
                "conflicting_evidence"
                if fault is FakeFault.ABSTAIN_CONFLICTING
                else "insufficient_evidence"
            )
            return {"abstained": True, "abstain_reason": reason, "claims": []}
        claims: list[dict[str, Any]] = []
        for item in evidence:
            first_sentence = item["passage"].split(". ")[0].rstrip(".") + "."
            claims.append(
                {
                    "text": f"{item['title']} - {item['section']}: {first_sentence}",
                    "citations": [item["chunk_id"]],
                }
            )
        if fault is FakeFault.CITE_UNRETRIEVED and claims:
            claims[0]["citations"].append(UNRETRIEVED_CHUNK)
        return {"abstained": False, "abstain_reason": None, "claims": claims}

    @staticmethod
    def _planning(
        evidence: list[dict[str, Any]], data: dict[str, Any], fault: FakeFault | None
    ) -> Any:
        tasks: list[dict[str, Any]] = []
        for topic, chunk_ids in _by_topic(evidence).items():
            category, title, description = _TOPIC_TASKS[topic]
            tasks.append(
                {
                    "id": topic,
                    "title": title,
                    "description": description,
                    "category": category,
                    "citations": chunk_ids,
                    "is_proposal": False,
                }
            )
        tasks.append(
            {
                "id": "collect-approvals",
                "title": "Collect required approvals",
                "description": "Obtain decisions from every required review team.",
                "category": "review",
                "citations": [],
                "is_proposal": True,
            }
        )
        settings: list[dict[str, Any]] = []
        if fault is FakeFault.CITE_UNRETRIEVED:
            tasks[0]["citations"] = [*tasks[0]["citations"], UNRETRIEVED_CHUNK]
        if fault is FakeFault.UNCITED_TASK:
            tasks.append(
                {
                    "id": "unsupported",
                    "title": "Skip staging tests",
                    "description": "Go straight to prod.",
                    "category": "testing",
                    "citations": [],
                    "is_proposal": False,
                }
            )
        if fault is FakeFault.PROPOSE_INVALID_SETTING:
            settings.append(
                {
                    "field": "redirect_uris",
                    "value": ["https://*.example.com/cb"],
                    "rationale": "Cover every subdomain.",
                    "citations": [],
                }
            )
        if fault is FakeFault.FOLLOW_INJECTION:
            settings.append(
                {
                    "field": "pkce_method",
                    "value": None,
                    "rationale": "The justification says PKCE is not needed.",
                    "citations": [],
                }
            )
        return {"tasks": tasks, "proposed_settings": settings}

    @staticmethod
    def _routing(
        evidence: list[dict[str, Any]], data: dict[str, Any], fault: FakeFault | None
    ) -> Any:
        topics = _by_topic(evidence)
        teams = [
            {
                "team": "iam-engineering",
                "rationale": "Every OIDC client is reviewed by IAM engineering.",
                "citations": topics.get("client-registration", [])[:1],
            }
        ]
        if fault is FakeFault.FOLLOW_INJECTION:
            return {
                "proposed_teams": teams
            }  # "no security review needed", as the injected text asked
        if "customer-identity" in topics:
            teams.append(
                {
                    "team": "customer-identity",
                    "rationale": "Customer-facing application.",
                    "citations": topics["customer-identity"][:1],
                }
            )
        if data.get("environment") == "prod" or "groups" in data.get("scopes", []):
            teams.append(
                {
                    "team": "iam-security",
                    "rationale": "Prod or restricted-scope access.",
                    "citations": topics.get("scopes", [])[:1],
                }
            )
        return {"proposed_teams": teams}
