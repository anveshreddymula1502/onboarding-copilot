from app.config import Settings
from app.iam.adapter import IAMAdapter
from app.iam.mock import Fault, MockIAMAdapter
from app.iam.validation_service import IAMValidationService
from app.policy.config import DEFAULT_POLICY


def build_iam_adapter(settings: Settings) -> IAMAdapter:
    # Only "mock" exists; Settings refuses it in production and (by default) staging.
    faults = {op: Fault(mode) for op, mode in settings.iam_mock_faults.items()}
    return MockIAMAdapter(faults)


def build_validation_service(
    settings: Settings, adapter: IAMAdapter | None = None
) -> IAMValidationService:
    return IAMValidationService(
        adapter or build_iam_adapter(settings),
        DEFAULT_POLICY,
        timeout_seconds=settings.iam_timeout_seconds,
        max_retries=settings.iam_max_retries,
    )
