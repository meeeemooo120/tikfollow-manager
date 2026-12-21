"""Secure storage for OAuth secrets and tokens (PRD §12).

Production uses the **Windows Credential Manager** through the ``keyring``
package. No TikTok password is ever stored, and no secret is logged or
included in error messages. Tests (and an explicit development override)
use an in-memory store so they never touch the real credential vault.

The ``TIKFOLLOW_CREDENTIAL_BACKEND=memory`` environment variable selects the
in-memory backend; any other value uses the system keyring.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

SERVICE_NAME = "TikFollowManager"
_MEMORY_BACKEND_ENV = "TIKFOLLOW_CREDENTIAL_BACKEND"


class CredentialError(Exception):
    """The credential backend is unavailable. Never carries secret values."""

    def __init__(self, code: str = "credential_store_error", message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@runtime_checkable
class CredentialStore(Protocol):
    def get_secret(self, service: str, key: str) -> str | None: ...

    def set_secret(self, service: str, key: str, value: str) -> None: ...

    def delete_secret(self, service: str, key: str) -> None: ...


class InMemoryCredentialStore:
    """Process-local store used by tests and the explicit dev override."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def get_secret(self, service: str, key: str) -> str | None:
        return self._data.get((service, key))

    def set_secret(self, service: str, key: str, value: str) -> None:
        self._data[(service, key)] = value

    def delete_secret(self, service: str, key: str) -> None:
        self._data.pop((service, key), None)

    def clear(self) -> None:
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)

    def __repr__(self) -> str:
        # Never expose stored values.
        return f"InMemoryCredentialStore(entries={len(self._data)})"


class KeyringCredentialStore:
    """Windows Credential Manager backend via ``keyring``.

    ``keyring_module`` can be injected for tests; production imports the real
    ``keyring`` package lazily so no credential backend is touched at import.
    """

    def __init__(self, keyring_module: Any | None = None) -> None:
        if keyring_module is None:
            import keyring as keyring_module  # imported lazily on purpose
        self._keyring = keyring_module

    def get_secret(self, service: str, key: str) -> str | None:
        try:
            return self._keyring.get_password(service, key)
        except Exception as exc:  # backend/OS failure; never leak values
            raise CredentialError("credential_store_error") from exc

    def set_secret(self, service: str, key: str, value: str) -> None:
        try:
            self._keyring.set_password(service, key, value)
        except Exception as exc:
            raise CredentialError("credential_store_error") from exc

    def delete_secret(self, service: str, key: str) -> None:
        try:
            self._keyring.delete_password(service, key)
        except Exception as exc:
            # Missing entries are treated as already deleted.
            if exc.__class__.__name__ == "PasswordDeleteError":
                return
            raise CredentialError("credential_store_error") from exc


def create_default_store() -> CredentialStore:
    """Return the in-memory store only when explicitly requested (tests/dev)."""
    backend = os.environ.get(_MEMORY_BACKEND_ENV, "").strip().lower()
    if backend == "memory":
        return InMemoryCredentialStore()
    return KeyringCredentialStore()


class CredentialManager:
    """Namespaced access to the official connector's secrets and tokens."""

    SERVICE = SERVICE_NAME
    KEY_CLIENT_SECRET = "official_tiktok.client_secret"
    KEY_SESSION = "official_tiktok.session"

    def __init__(self, store: CredentialStore | None = None) -> None:
        # ``store`` may legitimately be empty (and falsy via __len__), so test
        # for None explicitly instead of using ``or``.
        self._store: CredentialStore = store if store is not None else create_default_store()

    @property
    def store(self) -> CredentialStore:
        return self._store

    def __repr__(self) -> str:
        return f"CredentialManager(store={type(self._store).__name__})"

    # ------------------------------------------------------------ raw access
    def _get(self, key: str) -> str | None:
        try:
            return self._store.get_secret(self.SERVICE, key)
        except CredentialError:
            raise
        except Exception as exc:
            raise CredentialError("credential_store_error") from exc

    def _set(self, key: str, value: str) -> None:
        try:
            self._store.set_secret(self.SERVICE, key, value)
        except CredentialError:
            raise
        except Exception as exc:
            raise CredentialError("credential_store_error") from exc

    def _delete(self, key: str) -> None:
        try:
            self._store.delete_secret(self.SERVICE, key)
        except CredentialError:
            raise
        except Exception as exc:
            raise CredentialError("credential_store_error") from exc

    # ---------------------------------------------------------- client secret
    def has_client_secret(self) -> bool:
        return bool(self._get(self.KEY_CLIENT_SECRET))

    def get_client_secret(self) -> str | None:
        return self._get(self.KEY_CLIENT_SECRET)

    def save_client_secret(self, secret: str) -> None:
        self._set(self.KEY_CLIENT_SECRET, secret)

    def clear_client_secret(self) -> None:
        self._delete(self.KEY_CLIENT_SECRET)

    # --------------------------------------------------------------- session
    def get_session_json(self) -> str | None:
        return self._get(self.KEY_SESSION)

    def save_session_json(self, payload: str) -> None:
        self._set(self.KEY_SESSION, payload)

    def clear_session(self) -> None:
        self._delete(self.KEY_SESSION)

    def clear_all(self) -> None:
        self.clear_session()
        self.clear_client_secret()


__all__ = [
    "CredentialError",
    "CredentialManager",
    "CredentialStore",
    "InMemoryCredentialStore",
    "KeyringCredentialStore",
    "SERVICE_NAME",
    "create_default_store",
]
