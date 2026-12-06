"""Symmetric encryption for integration credentials (Fernet). Secrets are never returned to the frontend."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


def _fernet() -> Fernet:
    s = get_settings()
    if s.encryption_key and s.encryption_key.get_secret_value():
        return Fernet(s.encryption_key.get_secret_value().encode())
    if s.is_production:
        raise RuntimeError("ENCRYPTION_KEY must be set in production")
    # Development only: derive a stable key from SECRET_KEY.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(s.secret_key.get_secret_value().encode()).digest()))


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("credentials could not be decrypted") from exc
