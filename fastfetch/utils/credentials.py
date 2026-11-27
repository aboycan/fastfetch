"""Secret storage for per-download credentials (Authorization, Cookie, ...).

Uses the OS credential facility through `keyring` (Windows Credential
Manager on Windows). Without keyring, secrets live only in memory for the
current session and are never written to disk or the database.
"""

from __future__ import annotations

import json

from fastfetch.utils.logger import get_logger

log = get_logger("credentials")
SERVICE = "FastFetch"


class CredentialStore:
    def __init__(self, use_keyring: bool = True):
        self._memory: dict[str, str] = {}
        self._keyring = None
        if use_keyring:
            try:
                import keyring
                from keyring.backends.fail import Keyring as FailKeyring
                if not isinstance(keyring.get_keyring(), FailKeyring):
                    self._keyring = keyring
            except Exception:
                self._keyring = None

    @property
    def persistent(self) -> bool:
        return self._keyring is not None

    def set(self, key: str, secret: dict[str, str]) -> None:
        if not secret:
            self.delete(key)
            return
        blob = json.dumps(secret)
        if self._keyring is not None:
            try:
                self._keyring.set_password(SERVICE, key, blob)
                return
            except Exception as exc:
                log.warning("OS credential store unavailable (%s); keeping secret in memory only", type(exc).__name__)
        self._memory[key] = blob

    def get(self, key: str) -> dict[str, str]:
        blob = self._memory.get(key)
        if blob is None and self._keyring is not None:
            try:
                blob = self._keyring.get_password(SERVICE, key)
            except Exception:
                blob = None
        if not blob:
            return {}
        try:
            return json.loads(blob)
        except ValueError:
            return {}

    def delete(self, key: str) -> None:
        self._memory.pop(key, None)
        if self._keyring is not None:
            try:
                self._keyring.delete_password(SERVICE, key)
            except Exception:
                pass

    def clear_memory(self) -> None:
        self._memory.clear()
