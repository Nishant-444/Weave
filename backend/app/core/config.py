from functools import lru_cache
from typing import Annotated, List, Optional, Union
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
import json
import re
from urllib.parse import unquote, urlsplit


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    app_name: str = "Weave RAG API"
    app_env: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    # NoDecode lets the validator below read plain addresses as well as JSON
    cors_origins: Annotated[List[str], NoDecode] = Field(
        default=["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:3000"]
    )
    # sign-in
    clerk_jwt_key: Optional[str] = Field(default=None, description="Clerk's public key (PEM), which checks session tokens")
    clerk_issuer: Optional[str] = Field(default=None, description="Clerk's Frontend API URL")
    clerk_authorized_parties: Annotated[List[str], NoDecode] = Field(
        default=[], description="Addresses of the pages whose session tokens are accepted"
    )
    clerk_webhook_secret: Optional[SecretStr] = Field(
        default=None, description="Signing secret of Clerk's webhook, which reports deleted accounts"
    )
    local_user_id: Optional[str] = Field(
        default=None, description="Development only: every request acts as this user, without signing in"
    )

    # limits, where 0 turns one off. Days follow Pacific time.
    questions_per_user_day: int = Field(default=50, ge=0, description="Questions per user per day")
    questions_per_guest: int = Field(default=3, ge=0, description="Questions per guest, in total")
    ai_requests_per_day: int = Field(default=450, ge=0, description="AI requests per day, for everyone together")
    guest_ai_requests_per_day: int = Field(default=200, ge=0, description="How many of those guests can use together")
    ai_requests_per_minute: int = Field(default=12, ge=0, description="AI requests per minute, for everyone together")
    guest_uploads_per_day: int = Field(default=20, ge=0, description="Uploads per day, for all guests together")
    documents_per_user: int = Field(default=50, ge=0, description="Documents per user")
    uploads_per_user_day: int = Field(default=50, ge=0, description="Uploads per user and day, deleted files included")

    max_upload_mb: int = Field(default=20, ge=1, description="Largest accepted upload in MB")
    database_url: str = Field(
        repr=False,  # holds the password
        description="PostgreSQL / Supabase connection string with pgvector support",
    )
    sql_database_url: Optional[str] = Field(
        default=None,
        repr=False,  # holds the password
        description="The same database with a login of its own, which runs AI-written SQL. Weave creates the login.",
    )
    
    # api
    gemini_api_key: SecretStr = Field(description="Google Gemini API key")
    gemini_model_name: str = Field(default="gemini-3.5-flash-lite", description="Primary Gemini model name")
    groq_api_key: Optional[SecretStr] = Field(default=None, description="Groq API key for quota fallback")
    groq_model_name: str = Field(default="openai/gpt-oss-120b", description="Fallback Groq model name")

    # embedding model
    embedding_model: str = Field(
        default="all-MiniLM-L6-v2",
        description="Local embedding model name, as listed by fastembed",
    )
    embedding_dimension: int = Field(
        default=384,
        description="Vector dimension matching the embedding model",
    )

    # chunks
    chunk_size: int = Field(default=1500, description="Approximate characters per chunk")
    chunk_overlap: int = Field(default=200, description="Character overlap between chunks")

    @field_validator("clerk_jwt_key")
    @classmethod
    def restore_newlines(cls, v: Optional[str]) -> Optional[str]:
        """Dashboards and .env files often hold the key on one line, with \\n for each line break."""
        return v.replace("\\n", "\n") if v else None

    @model_validator(mode="after")
    def local_user_only_in_development(self) -> "Settings":
        if self.local_user_id and self.app_env != "development":
            raise ValueError("LOCAL_USER_ID lets everyone in without signing in, so it needs APP_ENV=development")
        return self

    @property
    def sql_user(self) -> Optional[str]:
        """The login in SQL_DATABASE_URL."""
        return unquote(urlsplit(self.sql_database_url).username or "") if self.sql_database_url else None

    @property
    def sql_password(self) -> Optional[str]:
        return unquote(urlsplit(self.sql_database_url).password or "") if self.sql_database_url else None

    @model_validator(mode="after")
    def ai_sql_has_its_own_login(self) -> "Settings":
        if not self.sql_database_url:
            if self.app_env != "development":
                raise ValueError("SQL_DATABASE_URL is required, unless APP_ENV=development")
            return self
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", self.sql_user) or not self.sql_password:
            raise ValueError("SQL_DATABASE_URL needs a user name of a-z, 0-9 and _, and a password")
        if self.sql_user == unquote(urlsplit(self.database_url).username or ""):
            raise ValueError("SQL_DATABASE_URL needs another user than DATABASE_URL")
        return self

    @field_validator("cors_origins", "clerk_authorized_parties", mode="before")
    @classmethod
    def assemble_addresses(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            if v.startswith("[") and v.endswith("]"):
                try:
                    return [str(item).rstrip("/") for item in json.loads(v)]
                except Exception:
                    pass
            return [item.strip().rstrip("/") for item in v.split(",") if item.strip()]
        elif isinstance(v, list):
            return v
        raise ValueError(f"must be a string or list, got {type(v).__name__}")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,  # the input holds passwords and API keys
    )


@lru_cache
def get_settings() -> Settings:
    """Singleton getter for cached settings."""
    return Settings()
