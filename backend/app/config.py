"""Configuration, loaded from environment variables (or a local .env file).

Every secret lives here and only here — nothing secret is ever sent to the frontend.
"""
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "dev"  # dev | prod

    # Postgres connection for the least-privilege role `invoiceflow_app`.
    database_url: str

    # Supabase project
    supabase_url: str = ""                      # https://<ref>.supabase.co
    supabase_service_role_key: str = ""         # storage + admin user creation (backend only)
    # Legacy HS256 projects set this; newer projects use asymmetric keys via JWKS.
    supabase_jwt_secret: str = ""
    storage_bucket: str = "invoices"

    # Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    # gemini | mock (offline: returns ground truth for bundled samples)
    extractor: str = "gemini"
    # local filesystem storage when Supabase isn't configured (dev/tests only)
    local_storage_dir: str = ".storage"

    # HMAC key for bank account numbers (32+ random bytes, hex or base64)
    bank_hmac_key: str = Field(min_length=32)

    # Signing key for short-lived SSE stream tokens
    stream_token_secret: str = Field(min_length=32)

    # Comma-separated list of allowed frontend origins
    cors_origins: str = "http://localhost:5173"

    # Upload limits
    max_upload_mb: int = 10
    max_pdf_pages: int = 10
    upload_rate_limit: str = "10/minute"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
