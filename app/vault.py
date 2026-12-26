"""Encrypt the caller's TMS key at rest.

The eval hook hands the key over once, at conversation creation, and a
restart between two turns has no other way to recover it. Storing it in the
clear in SQLite would be a secret at rest, so the value is encrypted with a
key derived from APP_SECRET. Without APP_SECRET the key is simply not
persisted, and a restart cannot resume the conversation.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os

from cryptography.fernet import Fernet, InvalidToken

log = logging.getLogger(__name__)


class Vault:
    """Symmetric encryption for one secret value."""

    def __init__(self, secret: str | None) -> None:
        self._fernet = (
            Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))
            if secret
            else None
        )

    @classmethod
    def from_env(cls) -> Vault:
        secret = os.environ.get("APP_SECRET", "").strip()
        if not secret:
            log.warning("APP_SECRET is not set: the TMS key will not be persisted")
        return cls(secret)

    @property
    def available(self) -> bool:
        return self._fernet is not None

    def encrypt(self, value: str | None) -> str | None:
        if self._fernet is None or not value:
            return None
        return self._fernet.encrypt(value.encode()).decode()

    def decrypt(self, blob: str | None) -> str | None:
        if self._fernet is None or not blob:
            return None
        try:
            return self._fernet.decrypt(blob.encode()).decode()
        except InvalidToken:
            return None
