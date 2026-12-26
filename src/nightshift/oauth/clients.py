import re
from typing import Any
from urllib.parse import SplitResult, urlsplit

from pydantic import BaseModel, Field, ValidationError

from nightshift import limits
from nightshift.errors import Invalid

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
SECRET_METHODS = ("client_secret_basic", "client_secret_post")
MAX_REDIRECT_URI = 1000
HOST = re.compile(r"[a-z0-9.-]+|[0-9a-f:.]+")
UNNAMED = "Unnamed app"


class InvalidRedirectUri(Invalid):
    pass


class ClientMetadata(BaseModel):
    client_id: str | None = None
    client_name: str | None = None
    redirect_uris: list[str] = Field(min_length=1, max_length=10)
    response_types: list[str] = ["code"]
    token_endpoint_auth_method: str | None = None
    token_endpoint_auth_methods_supported: list[str] | None = None


def parse_registration(body: bytes) -> dict[str, Any]:
    metadata = _parse(body)
    method = metadata.token_endpoint_auth_method or "client_secret_basic"
    if method != "none" and method not in SECRET_METHODS:
        raise Invalid("token_endpoint_auth_method must be none, client_secret_basic or client_secret_post.")
    return _stored(metadata, method)


def parse_document(body: bytes, url: str) -> dict[str, Any]:
    metadata = _parse(body)
    if metadata.client_id != url:
        raise Invalid("The app's metadata document names a different client_id.")
    methods = metadata.token_endpoint_auth_methods_supported or [metadata.token_endpoint_auth_method or "none"]
    if "none" not in methods:
        raise Invalid("The app requires a sign-in method Nightshift doesn't support.")
    return _stored(metadata, "none")


def redirect_uri_matches(registered: list[str], requested: str) -> bool:
    if requested in registered:
        return True
    target = _split_redirect_uri(requested)
    if target is None or not _is_loopback(target):
        return False
    return any(
        _is_loopback(candidate) and _without_port(candidate) == _without_port(target)
        for candidate in map(urlsplit, registered)
    )


def redirect_host(redirect_uri: str) -> str:
    return urlsplit(redirect_uri).hostname or ""


def _parse(body: bytes) -> ClientMetadata:
    try:
        metadata = ClientMetadata.model_validate_json(body)
    except ValidationError as error:
        raise Invalid("The client metadata isn't valid. It needs 1 to 10 redirect_uris.") from error
    if "code" not in metadata.response_types:
        raise Invalid("response_types must include code.")
    if any(_split_redirect_uri(uri) is None for uri in metadata.redirect_uris):
        raise InvalidRedirectUri("Every redirect URI must use https, or http on localhost, with no fragment.")
    return metadata


def _stored(metadata: ClientMetadata, method: str) -> dict[str, Any]:
    printable = "".join(character for character in metadata.client_name or "" if character.isprintable())
    return {
        "client_name": " ".join(printable.split())[: limits.NAME] or UNNAMED,
        "redirect_uris": metadata.redirect_uris,
        "token_endpoint_auth_method": method,
    }


def _split_redirect_uri(uri: str) -> SplitResult | None:
    if len(uri) > MAX_REDIRECT_URI or not uri.isascii() or not uri.isprintable() or set(uri) & set(' \\#"<>'):
        return None
    try:
        parts = urlsplit(uri)
        _ = parts.port
    except ValueError:
        return None
    if not HOST.fullmatch(parts.hostname or "") or "@" in parts.netloc or parts.netloc.endswith(":"):
        return None
    return parts if parts.scheme == "https" or _is_loopback(parts) else None


def _is_loopback(parts: SplitResult) -> bool:
    return parts.scheme == "http" and parts.hostname in LOOPBACK_HOSTS


def _without_port(parts: SplitResult) -> tuple[str | None, str, str]:
    return parts.hostname, parts.path, parts.query
