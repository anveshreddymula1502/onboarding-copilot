"""Analysis stage: retrieval, then the knowledge, planning and routing AI steps.

Outcomes:
- SUCCEEDED: every step produced schema-valid output.
- NEEDS_REVIEW: a required topic had no evidence, the model abstained, or a step returned
  invalid output. Invalid output is not retried: retrying until something parses would
  hide failures.
- DEPENDENCY_FAILED: retrieval or the model was unavailable or timed out after bounded
  retries. An operator can retry once it recovers.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError

from app.orchestration import prompts
from app.orchestration.ai_schemas import KnowledgeOutput, PlanningOutput, RoutingOutput
from app.orchestration.llm import ModelError, ModelProvider, ModelRequest, ModelTimeout
from app.orchestration.topics import required_topics
from app.retrieval.retriever import Evidence, Retriever
from app.workflows.schemas import OnboardingRequest

log = structlog.get_logger(__name__)

_MAX_STORED_RAW_OUTPUT = 4000


class StepStatus(StrEnum):
    SUCCEEDED = "succeeded"
    ABSTAINED = "abstained"
    INVALID_OUTPUT = "invalid_output"
    TIMED_OUT = "timed_out"
    UNAVAILABLE = "unavailable"


class AnalysisOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    NEEDS_REVIEW = "needs_review"
    DEPENDENCY_FAILED = "dependency_failed"


_OUTCOME_FOR_STATUS = {
    StepStatus.ABSTAINED: AnalysisOutcome.NEEDS_REVIEW,
    StepStatus.INVALID_OUTPUT: AnalysisOutcome.NEEDS_REVIEW,
    StepStatus.TIMED_OUT: AnalysisOutcome.DEPENDENCY_FAILED,
    StepStatus.UNAVAILABLE: AnalysisOutcome.DEPENDENCY_FAILED,
}


@dataclass(frozen=True)
class StepRun:
    step: str
    status: StepStatus
    output: dict[str, Any]
    versions: dict[str, Any]
    started_at: datetime


@dataclass
class AnalysisResult:
    outcome: AnalysisOutcome
    steps: list[StepRun] = field(default_factory=list)


class _StepFailed(Exception):
    def __init__(
        self, status: StepStatus, detail: str, usage: dict[str, int] | None = None
    ) -> None:
        self.status = status
        self.detail = detail
        self.usage = usage


def evidence_item(e: Evidence) -> dict[str, Any]:
    return {
        "chunk_id": e.chunk.chunk_id,
        "doc_id": e.chunk.doc_id,
        "doc_version": e.chunk.doc_version,
        "title": e.chunk.title,
        "section": e.chunk.section,
        "passage": e.chunk.text,
        "topic": e.topic,
        "score": e.score,
    }


class AnalysisService:
    def __init__(
        self,
        retriever: Retriever,
        model: ModelProvider,
        *,
        top_k_per_topic: int,
        timeout_seconds: float,
        max_retries: int,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._retriever = retriever
        self._model = model
        self._top_k = top_k_per_topic
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    def describe(self) -> dict[str, Any]:
        """Configuration summary for the operations dashboard."""
        return {
            "model_provider": self._model.name,
            "model": self._model.model,
            "prompts": {step: prompts.prompt_version(step) for step in prompts.PROMPTS},
            "retriever": self._retriever.name,
            "retrieval_index": self._retriever.index_version,
            "corpus_documents": len(self._retriever.document_versions),
        }

    async def analyze(self, req: OnboardingRequest) -> AnalysisResult:
        result = AnalysisResult(AnalysisOutcome.SUCCEEDED)
        started = datetime.now(UTC)
        topics = required_topics(req)
        retrieval_versions = {
            "retriever": self._retriever.name,
            "retrieval_index": self._retriever.index_version,
            "corpus": self._retriever.document_versions,
        }

        try:
            evidence = await self._retrieve(topics)
        except _StepFailed as exc:
            return self._stop(
                result, "knowledge", exc, {"topics": sorted(topics)}, retrieval_versions, started
            )

        covered = {e["topic"] for e in evidence}
        retrieval = {"topics": sorted(topics), "evidence": evidence}
        if missing := sorted(set(topics) - covered):
            # No evidence for a required topic: abstain before calling the model.
            result.steps.append(
                StepRun(
                    "knowledge",
                    StepStatus.ABSTAINED,
                    {
                        **retrieval,
                        "abstain_reason": "insufficient_evidence",
                        "missing_topics": missing,
                    },
                    retrieval_versions,
                    started,
                )
            )
            result.outcome = AnalysisOutcome.NEEDS_REVIEW
            return result

        user = prompts.user_message(req, evidence)
        try:
            knowledge, usage = await self._model_step("knowledge", KnowledgeOutput, user)
        except _StepFailed as exc:
            return self._stop(
                result,
                "knowledge",
                exc,
                retrieval,
                self._versions("knowledge", retrieval_versions),
                started,
            )
        knowledge_output = {
            **retrieval,
            "model_output": knowledge.model_dump(mode="json"),
            "usage": usage,
        }
        if knowledge.abstained:
            result.steps.append(
                StepRun(
                    "knowledge",
                    StepStatus.ABSTAINED,
                    {**knowledge_output, "abstain_reason": knowledge.abstain_reason},
                    self._versions("knowledge", retrieval_versions),
                    started,
                )
            )
            result.outcome = AnalysisOutcome.NEEDS_REVIEW
            return result
        result.steps.append(
            StepRun(
                "knowledge",
                StepStatus.SUCCEEDED,
                knowledge_output,
                self._versions("knowledge", retrieval_versions),
                started,
            )
        )

        user = prompts.user_message(req, evidence, knowledge.model_dump(mode="json"))
        steps: tuple[tuple[str, type[BaseModel]], ...] = (
            ("planning", PlanningOutput),
            ("routing", RoutingOutput),
        )
        for step, schema in steps:
            step_started = datetime.now(UTC)
            try:
                output, usage = await self._model_step(step, schema, user)
            except _StepFailed as exc:
                return self._stop(
                    result, step, exc, {}, self._versions(step, retrieval_versions), step_started
                )
            result.steps.append(
                StepRun(
                    step,
                    StepStatus.SUCCEEDED,
                    {"model_output": output.model_dump(mode="json"), "usage": usage},
                    self._versions(step, retrieval_versions),
                    step_started,
                )
            )
        return result

    async def _retrieve(self, topics: dict[str, str]) -> list[dict[str, Any]]:
        async def search_all() -> list[dict[str, Any]]:
            found = []
            for topic, query in sorted(topics.items()):
                found += [
                    evidence_item(e)
                    for e in await self._retriever.search(topic, query, self._top_k)
                ]
            return found

        return await self._with_retries("retrieval", search_all)

    async def _model_step[M: BaseModel](
        self, step: str, schema: type[M], user: str
    ) -> tuple[M, dict[str, int]]:
        """Call the model and validate its output. Also returns prompt/response sizes, from
        which the operations dashboard estimates tokens and cost."""
        request = ModelRequest(
            step=step,
            system=prompts.system_prompt(step),
            user=user,
            response_schema=schema.model_json_schema(),
        )
        response = await self._with_retries(step, lambda: self._model.complete(request))
        usage = {
            "input_chars": len(request.system) + len(request.user),
            "output_chars": len(response.text),
        }
        try:
            return schema.model_validate(json.loads(response.text)), usage
        except (json.JSONDecodeError, ValidationError) as exc:
            log.warning("model_output_invalid", step=step, error_type=type(exc).__name__)
            raise _StepFailed(
                StepStatus.INVALID_OUTPUT,
                f"{type(exc).__name__}: {str(exc)[:500]}\n"
                f"raw: {response.text[:_MAX_STORED_RAW_OUTPUT]}",
                usage,
            ) from exc

    async def _with_retries[T](self, what: str, call: Callable[[], Awaitable[T]]) -> T:
        attempt = 0
        while True:
            try:
                return await asyncio.wait_for(call(), timeout=self._timeout)
            except (TimeoutError, ModelTimeout):
                status, retryable = StepStatus.TIMED_OUT, True
            except ModelError as exc:
                status, retryable = StepStatus.UNAVAILABLE, exc.retryable
            except Exception:  # retrieval or provider bug: fail closed, don't retry
                log.exception("dependency_unexpected_error", step=what)
                status, retryable = StepStatus.UNAVAILABLE, False
            if not retryable or attempt >= self._max_retries:
                log.warning("dependency_failed", step=what, status=status, attempts=attempt + 1)
                raise _StepFailed(status, f"{what} {status} after {attempt + 1} attempt(s)")
            attempt += 1
            await asyncio.sleep(self._backoff * 2 ** (attempt - 1))

    def _versions(self, step: str, retrieval_versions: dict[str, Any]) -> dict[str, Any]:
        return {
            "provider": self._model.name,
            "model": self._model.model,
            "prompt": prompts.prompt_version(step),
            "prompt_sha256": prompts.system_prompt_sha256(step),
            **retrieval_versions,
        }

    @staticmethod
    def _stop(
        result: AnalysisResult,
        step: str,
        exc: _StepFailed,
        output: dict[str, Any],
        versions: dict[str, Any],
        started: datetime,
    ) -> AnalysisResult:
        failed_output = {**output, "error": exc.detail}
        if exc.usage is not None:  # the model answered, but the answer was invalid
            failed_output["usage"] = exc.usage
        result.steps.append(StepRun(step, exc.status, failed_output, versions, started))
        result.outcome = _OUTCOME_FOR_STATUS[exc.status]
        return result
