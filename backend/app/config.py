from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "test", "staging", "production"]

# Environments where the header-based dev identity may be enabled (threat model T5).
DEV_IDENTITY_ENVS: frozenset[str] = frozenset({"local", "test"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: AppEnv = "local"
    database_url: SecretStr
    log_level: str = "INFO"
    dev_identity_enabled: bool = False

    @model_validator(mode="after")
    def _dev_identity_only_in_local_envs(self) -> "Settings":
        if self.dev_identity_enabled and self.app_env not in DEV_IDENTITY_ENVS:
            raise ValueError(
                f"DEV_IDENTITY_ENABLED is not allowed when APP_ENV={self.app_env}; "
                f"allowed only in {sorted(DEV_IDENTITY_ENVS)}"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # values come from the environment
