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
