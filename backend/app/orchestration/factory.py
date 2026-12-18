from pathlib import Path

from app.config import Settings
from app.iam.validation_service import IAMValidationService
from app.orchestration.analysis import AnalysisService
from app.orchestration.fake_llm import FakeFault, FakeModelProvider
from app.orchestration.llm import ModelProvider
from app.orchestration.verification import Verifier
from app.policy.config import DEFAULT_POLICY
from app.retrieval.corpus import load_corpus
from app.retrieval.retriever import BM25Retriever, Retriever


def build_retriever(settings: Settings) -> Retriever:
    return BM25Retriever(load_corpus(Path(settings.corpus_dir)))


def build_model(settings: Settings) -> ModelProvider:
    # Only "fake" exists; Settings refuses it in production.
    return FakeModelProvider({s: FakeFault(f) for s, f in settings.model_fake_faults.items()})


def build_analysis_service(
    settings: Settings, *, retriever: Retriever | None = None, model: ModelProvider | None = None
) -> AnalysisService:
    return AnalysisService(
        retriever or build_retriever(settings),
        model or build_model(settings),
        top_k_per_topic=settings.retrieval_top_k_per_topic,
        timeout_seconds=settings.model_timeout_seconds,
        max_retries=settings.model_max_retries,
    )


def build_verifier(validation: IAMValidationService) -> Verifier:
    return Verifier(validation, DEFAULT_POLICY)
