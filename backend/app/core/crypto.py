"""Symmetric encryption for secrets and email content at rest (Fernet: AES-128-CBC + HMAC)."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings


class EncryptionNotConfiguredError(RuntimeError):
    pass


class DecryptionError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _fernet(key: str) -> Fernet:
    return Fernet(key.encode())


class Encryptor:
    def __init__(self, settings: Settings) -> None:
        if settings.token_encryption_key is None:
            raise EncryptionNotConfiguredError(
                "TOKEN_ENCRYPTION_KEY is not set in backend/.env (needed to store Gmail tokens)."
            )
        self._fernet = _fernet(settings.token_encryption_key.get_secret_value())

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise DecryptionError("could not decrypt value (wrong TOKEN_ENCRYPTION_KEY?)") from exc

    def encrypt_optional(self, plaintext: str | None) -> str | None:
        return None if plaintext is None else self.encrypt(plaintext)

    def decrypt_optional(self, token: str | None) -> str | None:
        return None if token is None else self.decrypt(token)
