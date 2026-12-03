from functools import lru_cache
from pathlib import Path
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolve the backend root directory (findmate-backend/)
BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Centralized application settings loaded from environment variables and .env."""

    # Application Metadata
    APP_NAME: str = "FINDMATE"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True

    # Database Configuration
    DATABASE_URL: str = "sqlite:///./findmate.db"

    # Security & JWT Authentication
    SECRET_KEY: SecretStr = Field(
        default=SecretStr("change-this-secret-key-in-production"),
        repr=False,
    )
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # File Upload Configuration
    MAX_UPLOAD_SIZE: int = 5242880  # 5 MB in bytes (5 * 1024 * 1024)
    UPLOAD_DIR: str = "uploads"

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached instance of the application settings."""
    return Settings()


# Reusable settings instance for importing across backend modules
settings = get_settings()