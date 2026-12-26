import hmac
from base64 import urlsafe_b64encode

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr

from nightshift.errors import Invalid


def seal(secret: SecretStr, text: str) -> str:
    return _box(secret).encrypt(text.encode()).decode()


def unseal(secret: SecretStr, sealed: str) -> str:
    try:
        return _box(secret).decrypt(sealed).decode()
    except InvalidToken as error:
        raise Invalid("The saved key can't be read any more. Add it again.") from error


def _box(secret: SecretStr) -> Fernet:
    key = hmac.digest(secret.get_secret_value().encode(), b"nightshift wake-up keys", "sha256")
    return Fernet(urlsafe_b64encode(key))
