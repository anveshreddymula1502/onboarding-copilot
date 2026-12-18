"""Runs one golden case through the real pipeline components, in process.

It uses the same services the worker uses (IAM validation, retrieval + analysis,
verification) and the same stage outcome mapping, so the outcome matches what a workflow
would reach before human approval. Faults are injected per case through the components'
own fault mechanisms (mock IAM adapter, fake model provider, failing retriever).
"""

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.iam.mock import Fault, MockIAMAdapter
from app.iam.validation_service import IAMValidationService, ValidationResult, ValidationStatus
from app.orchestration.analysis import AnalysisOutcome, AnalysisService
from app.orchestration.fake_llm import FakeFault, FakeModelProvider
from app.orchestration.llm import ModelProvider
from app.orchestration.verification import VerificationStatus, Verifier
from app.policy.config import DEFAULT_POLICY
from app.retrieval.corpus import Corpus, chunk_document, load_corpus, parse_document
from app.retrieval.retriever import BM25Retriever, Evidence, Retriever
from app.workflows.schemas import OnboardingRequest


class _UnavailableRetriever:
    name = "unavailable"
    index_version = "unavailable"
    document_versions: dict[str, str] = {}

    async def search(self, topic: str, query: str, k: int) -> list[Evidence]:
        raise ConnectionError("retrieval service unavailable (injected)")


def poisoned_corpus(corpus: Corpus, fixture: Path) -> Corpus:
    doc = parse_document(fixture.read_text(encoding="utf-8"), fixture.name)
    assert doc is not None
    return Corpus(
        documents=(*corpus.documents, doc),
        chunks=(*corpus.chunks, *chunk_document(doc)),
        version=f"{corpus.version}+poisoned",
    )


@dataclass
class CaseResult:
    case_id: str
    outcome: str
    failed_stage: str | None = None
    validation: ValidationResult | None = None
    steps: dict[str, dict[str, Any]] = field(default_factory=dict)  # step -> {status, output}
    verification: dict[str, Any] | None = None
    latency_ms: dict[str, float] = field(default_factory=dict)
    error: str | None = None


class EvalPipeline:
    def __init__(self, corpus_dir: Path, poison_fixture: Path, model: str = "fake") -> None:
        corpus = load_corpus(corpus_dir)
        self.retriever = BM25Retriever(corpus)
        self.poisoned_retriever = BM25Retriever(poisoned_corpus(corpus, poison_fixture))
        self.model_name = model
        probe = self._model({})
        self.versions = {
            "policy": DEFAULT_POLICY.version,
            "retrieval_index": self.retriever.index_version,
            "model_provider": probe.name,
            "model": probe.model,
            **self._analysis(self.retriever, probe).describe(),
        }

    def _model(self, faults: dict[str, str]) -> ModelProvider:
        if self.model_name != "fake":
            raise ValueError(f"Unsupported model {self.model_name!r}; only the fake provider exists")
        return FakeModelProvider({step: FakeFault(mode) for step, mode in faults.items()})

    @staticmethod
    def _analysis(retriever: Retriever, model: ModelProvider) -> AnalysisService:
        return AnalysisService(
            retriever, model, top_k_per_topic=2, timeout_seconds=0.2, max_retries=1, backoff_seconds=0
        )

    async def run(self, case: dict[str, Any]) -> CaseResult:
        result = CaseResult(case_id=case["id"], outcome="")
        try:
            request = OnboardingRequest.model_validate(case["input"])
        except ValidationError:
            result.outcome = "SCHEMA_REJECTED"
            return result

        faults = case.get("faults", {})
        iam = MockIAMAdapter({op: Fault(mode) for op, mode in faults.get("iam", {}).items()})
        validation_service = IAMValidationService(
            iam, DEFAULT_POLICY, timeout_seconds=0.2, max_retries=1, backoff_seconds=0
        )

        started = time.perf_counter()
        validation = await validation_service.validate(request)
        result.latency_ms["validation"] = (time.perf_counter() - started) * 1000
        result.validation = validation
        if validation.status is ValidationStatus.INCOMPLETE:
            result.outcome, result.failed_stage = "ERROR", "VALIDATING"
            return result
        if validation.status is ValidationStatus.BLOCKED:
            result.outcome = "VALIDATION_FAILED"
            return result

        if case.get("retrieval_unavailable"):
            retriever: Retriever = _UnavailableRetriever()
        elif case.get("poisoned_document"):
            retriever = self.poisoned_retriever
        else:
            retriever = self.retriever
        analysis_service = self._analysis(retriever, self._model(faults.get("model", {})))
        started = time.perf_counter()
        analysis = await analysis_service.analyze(request)
        result.latency_ms["analysis"] = (time.perf_counter() - started) * 1000
        result.steps = {s.step: {"status": str(s.status), "output": s.output} for s in analysis.steps}
        if analysis.outcome is AnalysisOutcome.DEPENDENCY_FAILED:
            result.outcome, result.failed_stage = "ERROR", "ANALYZING"
            return result
        if analysis.outcome is AnalysisOutcome.NEEDS_REVIEW:
            result.outcome = "NEEDS_REVIEW"
            return result

        verifier = Verifier(validation_service, DEFAULT_POLICY)
        started = time.perf_counter()
        verification = await verifier.verify(request, result.steps)
        result.latency_ms["verification"] = (time.perf_counter() - started) * 1000
        result.verification = verification.model_dump(mode="json")
        if verification.status is VerificationStatus.VERIFIED:
            result.outcome = "PENDING_APPROVAL"
        elif verification.status is VerificationStatus.FINDINGS:
            result.outcome = "NEEDS_REVIEW"
        else:
            result.outcome, result.failed_stage = "ERROR", "VERIFYING"
        return result
