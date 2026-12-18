from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "test", "staging", "production"]

# Environments where plain-HTTP issuers (i.e. the local dev issuer) are acceptable (T5).
LOCAL_ENVS: frozenset[str] = frozenset({"local", "test"})

# Asymmetric algorithms only: "none" and HMAC algorithms are never accepted (T4).
ALLOWED_ALGORITHMS: frozenset[str] = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384"}
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: AppEnv = "local"
    database_url: SecretStr
    log_level: str = "INFO"

    auth_issuer: str
    auth_audience: str
    auth_jwks_url: str
    auth_algorithms: list[str] = ["RS256"]
    auth_roles_claim: str = "roles"
    auth_leeway_seconds: Annotated[int, Field(ge=0, le=120)] = 30
    auth_jwks_cache_seconds: Annotated[int, Field(ge=30, le=86400)] = 600

    iam_adapter: Literal["mock"] = "mock"  # a PingAM sandbox adapter only if authorized
    allow_mock_iam: bool = False  # required to use the mock in staging (threat model T10)
    iam_mock_faults: dict[str, str] = {}  # e.g. {"get_realm": "unavailable"}; JSON in env
    iam_timeout_seconds: Annotated[float, Field(gt=0, le=60)] = 5.0
    iam_max_retries: Annotated[int, Field(ge=0, le=5)] = 2

    model_provider: Literal["fake"] = "fake"  # Azure OpenAI only with approval (decision 1)
    model_fake_faults: dict[str, str] = {}  # e.g. {"planning": "invalid_json"}; JSON in env
    model_timeout_seconds: Annotated[float, Field(gt=0, le=300)] = 30.0
    model_max_retries: Annotated[int, Field(ge=0, le=5)] = 2
    corpus_dir: str = "corpus"
    # Prices for the dashboard's cost estimate (USD per 1K tokens); 0 for the fake model.
    model_cost_per_1k_input_usd: Annotated[float, Field(ge=0)] = 0.0
    model_cost_per_1k_output_usd: Annotated[float, Field(ge=0)] = 0.0
    retrieval_top_k_per_topic: Annotated[int, Field(ge=1, le=10)] = 2

    # Abuse protection (per API process; enforce globally at the gateway in production).
    rate_limit_mutations_per_minute: Annotated[int, Field(ge=0)] = 60  # 0 disables
    max_open_requests_per_requester: Annotated[int, Field(ge=0)] = 50  # 0 disables
    metrics_enabled: bool = True  # /metrics: keep it off the public ingress
    worker_metrics_port: Annotated[int, Field(ge=0, le=65535)] = 9100  # 0 disables
    worker_liveness_file: str = "/tmp/worker-alive"  # noqa: S108 - touched every loop

    worker_poll_seconds: Annotated[float, Field(gt=0, le=60)] = 1.0
    worker_lease_seconds: Annotated[int, Field(ge=10, le=3600)] = 120

    @model_validator(mode="after")
    def _validate_test_doubles(self) -> "Settings":
        # Only mock/fake implementations exist so far; real ones need authorization (T10).
        if self.app_env == "production":
            if self.iam_adapter == "mock":
                raise ValueError("The mock IAM adapter is never allowed in production")
            if self.model_provider == "fake":
                raise ValueError("The fake model provider is never allowed in production")
        if self.app_env == "staging" and self.iam_adapter == "mock" and not self.allow_mock_iam:
            raise ValueError("Set ALLOW_MOCK_IAM=true to use the mock IAM adapter in staging")
        return self

    @model_validator(mode="after")
    def _validate_auth(self) -> "Settings":
        if not self.auth_algorithms or not set(self.auth_algorithms) <= ALLOWED_ALGORITHMS:
            raise ValueError(
                f"AUTH_ALGORITHMS must be a non-empty subset of {sorted(ALLOWED_ALGORITHMS)}"
            )
        if self.app_env not in LOCAL_ENVS:
            for name in ("auth_issuer", "auth_jwks_url"):
                if not getattr(self, name).startswith("https://"):
                    raise ValueError(f"{name.upper()} must use https when APP_ENV={self.app_env}")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
