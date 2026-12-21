"""Credential storage tests: namespacing, safe errors and no-secret reprs."""

from __future__ import annotations

import pytest

from app.security.credential_manager import (
    SERVICE_NAME,
    CredentialError,
    CredentialManager,
    InMemoryCredentialStore,
    KeyringCredentialStore,
    create_default_store,
)


def test_in_memory_store_crud_and_safe_repr():
    store = InMemoryCredentialStore()
    assert store.get_secret("svc", "k") is None
    store.set_secret("svc", "k", "super-secret-value")
    assert store.get_secret("svc", "k") == "super-secret-value"
    assert "super-secret-value" not in repr(store)
    store.delete_secret("svc", "k")
    assert store.get_secret("svc", "k") is None
    store.delete_secret("svc", "missing")  # deleting a missing key is harmless
    assert len(store) == 0
    store.set_secret("svc", "k", "v")
    store.clear()
    assert store.get_secret("svc", "k") is None


def test_credential_manager_namespaces_and_clears():
    store = InMemoryCredentialStore()
    manager = CredentialManager(store)
    assert manager.has_client_secret() is False
    assert manager.get_session_json() is None

    manager.save_client_secret("client-secret-123")
    manager.save_session_json('{"access_token":"abc"}')

    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == "client-secret-123"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") == '{"access_token":"abc"}'
    assert manager.has_client_secret() is True
    assert manager.get_client_secret() == "client-secret-123"
    assert manager.get_session_json() == '{"access_token":"abc"}'
    assert "client-secret-123" not in repr(manager)
    assert "InMemoryCredentialStore" in repr(manager)

    manager.clear_session()
    assert manager.get_session_json() is None
    assert manager.has_client_secret() is True

    manager.clear_all()
    assert manager.has_client_secret() is False
    assert manager.get_client_secret() is None


def test_keyring_store_uses_service_and_tolerates_missing_delete():
    class PasswordDeleteError(Exception):
        pass

    class FakeKeyring:
        def __init__(self):
            self.data: dict[tuple[str, str], str] = {}

        def get_password(self, service, username):
            return self.data.get((service, username))

        def set_password(self, service, username, password):
            self.data[(service, username)] = password

        def delete_password(self, service, username):
            if (service, username) not in self.data:
                raise PasswordDeleteError("not found")
            del self.data[(service, username)]

    fake = FakeKeyring()
    store = KeyringCredentialStore(fake)
    store.set_secret(SERVICE_NAME, "k", "top-secret")
    assert fake.data[(SERVICE_NAME, "k")] == "top-secret"
    assert store.get_secret(SERVICE_NAME, "k") == "top-secret"
    store.delete_secret(SERVICE_NAME, "k")
    store.delete_secret(SERVICE_NAME, "k")  # missing entry tolerated
    assert store.get_secret(SERVICE_NAME, "k") is None


def test_keyring_store_wraps_failures_without_leaking_values():
    class BrokenKeyring:
        def get_password(self, *args):
            raise RuntimeError("vault locked with super-secret-value")

        def set_password(self, *args):
            raise RuntimeError("vault locked")

        def delete_password(self, *args):
            raise RuntimeError("vault locked")

    store = KeyringCredentialStore(BrokenKeyring())
    calls = (
        lambda: store.get_secret(SERVICE_NAME, "k"),
        lambda: store.set_secret(SERVICE_NAME, "k", "super-secret-value"),
        lambda: store.delete_secret(SERVICE_NAME, "k"),
    )
    for call in calls:
        with pytest.raises(CredentialError) as excinfo:
            call()
        assert excinfo.value.code == "credential_store_error"
        assert "super-secret-value" not in str(excinfo.value)


def test_credential_manager_wraps_store_failures_safely():
    class BrokenStore:
        def get_secret(self, service, key):
            raise RuntimeError("vault down with secret=super-secret-value")

        def set_secret(self, service, key, value):
            raise RuntimeError("vault down")

        def delete_secret(self, service, key):
            raise RuntimeError("vault down")

    manager = CredentialManager(BrokenStore())
    with pytest.raises(CredentialError) as excinfo:
        manager.get_client_secret()
    assert excinfo.value.code == "credential_store_error"
    assert "super-secret-value" not in str(excinfo.value)
    with pytest.raises(CredentialError):
        manager.save_client_secret("super-secret-value")
    with pytest.raises(CredentialError):
        manager.clear_session()


def test_create_default_store_honours_memory_backend(monkeypatch):
    monkeypatch.setenv("TIKFOLLOW_CREDENTIAL_BACKEND", "memory")
    store = create_default_store()
    assert isinstance(store, InMemoryCredentialStore)
    manager = CredentialManager()
    manager.save_client_secret("very-secret-value")
    assert manager.get_client_secret() == "very-secret-value"
    manager.clear_all()

    monkeypatch.delenv("TIKFOLLOW_CREDENTIAL_BACKEND", raising=False)
    # Construction imports keyring but performs no credential operation.
    assert isinstance(create_default_store(), KeyringCredentialStore)
