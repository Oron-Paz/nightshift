from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NIGHTSHIFT_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://nightshift:nightshift@127.0.0.1:54329/nightshift"
    public_url: str = "http://127.0.0.1:8000"
    owner_password: SecretStr = Field(min_length=12)
    secret_key: SecretStr = Field(min_length=32)
    rate_limit_per_minute: int = Field(default=60, ge=1)

    @field_validator("public_url")
    @classmethod
    def check_public_url(cls, value: str) -> str:
        url = value.rstrip("/")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or url != f"{parts.scheme}://{parts.netloc}":
            raise ValueError("give a full address without a path, such as https://nightshift.example.com")
        return url

    @property
    def mcp_url(self) -> str:
        return f"{self.public_url}/mcp"

    @property
    def is_https(self) -> bool:
        return self.public_url.startswith("https://")
