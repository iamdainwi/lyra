from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, model_validator
from typing import Optional, Self

class Settings(BaseSettings):
    app_name: str = "Lyra Backend"
    database_url: str
    ollama_base_url: str
    ollama_model: str = Field(alias="OLLAMA_LLM_MODEL")
    ollama_api_key: str
    # Login tokens are verified with one of these. Set SUPABASE_URL for projects on
    # asymmetric signing keys (the Supabase default), or SUPABASE_JWT_SECRET for
    # projects still on the legacy shared secret.
    supabase_url: Optional[str] = None
    supabase_jwt_secret: Optional[str] = None

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @model_validator(mode="after")
    def require_token_verification(self) -> Self:
        if not self.supabase_url and not self.supabase_jwt_secret:
            raise ValueError("Set SUPABASE_URL or SUPABASE_JWT_SECRET so login tokens can be verified")
        return self

settings = Settings()
