import pytest
from pydantic import SecretStr, ValidationError

from nightshift.config import Settings


def settings_for(public_url: str) -> Settings:
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        public_url=public_url,
        owner_password=SecretStr("p" * 12),
        secret_key=SecretStr("s" * 32),
    )


def test_public_url_loses_its_trailing_slash():
    assert settings_for("https://night.example.com/").mcp_url == "https://night.example.com/mcp"


@pytest.mark.parametrize(
    "url", ["localhost:8000", "night.example.com", "ftp://night.example.com", "https://a.com/b", ""]
)
def test_public_url_must_be_a_full_address(url):
    with pytest.raises(ValidationError, match="full address"):
        settings_for(url)
