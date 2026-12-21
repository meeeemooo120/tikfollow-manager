"""Backup / restore service tests (SQLite online backup + validation)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

import pytest

from app.database.database import Database
from app.database.models import DiscoveredAccount
from app.services.backup_service import BackupError, BackupService, REQUIRED_TABLES

T0 = datetime(2026, 12, 22, 12, 0, 0)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


def _account(context, username: str) -> int:
    with context.database.session() as session:
        account = DiscoveredAccount(username=username)
        session.add(account)
        session.flush()
        return account.id


def _usernames(context) -> list[str]:
    return sorted(item.username for item in context.accounts.list_discovered().items)


def _service(context, clock: Clock | None = None) -> BackupService:
    return BackupService(context.database, context.paths.backup_dir, clock=clock or Clock())


def _db_usernames(path) -> list[str]:
    with sqlite3.connect(str(path)) as connection:
        return sorted(row[0] for row in connection.execute("SELECT username FROM discovered_accounts"))


# --------------------------------------------------------------- creation
def test_create_backup_produces_valid_sqlite_with_all_tables(context):
    clock = Clock()
    service = _service(context, clock)
    assert service.list_backups() == []

    _account(context, "first.user")
    info = service.create_backup()

    assert info.name == "backup_20261222_120000.db"
    assert info.path.parent == context.paths.backup_dir
    assert info.path.is_file() and info.size_bytes > 0
    assert info.created_at == T0
    assert not list(context.paths.backup_dir.glob("*.tmp"))

    with sqlite3.connect(str(info.path)) as connection:
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert REQUIRED_TABLES <= tables
        assert connection.execute("SELECT username FROM discovered_accounts").fetchall() == [
            ("first.user",)
        ]
    # The live database is untouched.
    assert _usernames(context) == ["first.user"]


def test_list_backups_is_newest_first_and_names_are_unique(context):
    clock = Clock()
    service = _service(context, clock)
    _account(context, "first.user")
    first = service.create_backup()
    clock.advance(seconds=5)
    _account(context, "second.user")
    second = service.create_backup()
    same_second = service.create_backup()  # same clock second → suffixed name

    names = [backup.name for backup in service.list_backups()]
    assert same_second.name == "backup_20261222_120005_2.db"
    assert names.index(second.name) < names.index(first.name)  # newest timestamp first
    assert first.name == "backup_20261222_120000.db"
    assert set(names) == {first.name, second.name, same_second.name}
    assert _db_usernames(second.path) == ["first.user", "second.user"]
    assert _db_usernames(first.path) == ["first.user"]


def test_create_backup_prefix_cannot_escape_backup_directory(context):
    service = _service(context)
    info = service.create_backup(prefix="../../evil name!")
    assert info.path.parent == context.paths.backup_dir.resolve()
    assert info.path.is_file()
    assert "/" not in info.name and "\\" not in info.name and " " not in info.name
    assert not (context.paths.backup_dir.parent / "evil.db").exists()


def test_service_attached_to_context_creates_and_lists_backups(context):
    _account(context, "ctx.user")
    info = context.backups.create_backup()
    assert info.path.exists()
    listed = context.backups.list_backups()
    assert [backup.name for backup in listed] == [info.name]
    assert _db_usernames(info.path) == ["ctx.user"]


def test_backup_of_non_file_database_is_not_supported(tmp_path):
    memory_db = Database("sqlite://")
    memory_db.create_all()
    try:
        service = BackupService(memory_db, tmp_path / "backups")
        with pytest.raises(BackupError) as excinfo:
            service.create_backup()
        assert excinfo.value.code == "not_supported"
    finally:
        memory_db.dispose()


# ---------------------------------------------------------------- restore
def test_restore_replaces_database_creates_safety_backup_and_keeps_services_working(context):
    clock = Clock()
    service = _service(context, clock)
    _account(context, "keep.user")
    source_backup = service.create_backup()

    clock.advance(seconds=30)
    _account(context, "extra.user")
    _account(context, "third.user")
    assert _usernames(context) == ["extra.user", "keep.user", "third.user"]

    result = service.restore_backup(source_backup.name)

    assert result.restored_from == source_backup.name
    assert result.integrity_ok is True
    assert result.pre_restore_backup is not None
    assert result.pre_restore_backup.startswith("pre_restore_")
    assert _usernames(context) == ["keep.user"]  # restored data is live immediately

    # The automatic safety backup contains the pre-restore state.
    backups = {backup.name: backup for backup in service.list_backups()}
    assert result.pre_restore_backup in backups
    assert _db_usernames(backups[result.pre_restore_backup].path) == [
        "extra.user",
        "keep.user",
        "third.user",
    ]

    # Other services continue to work against the restored database.
    assert context.settings.get_language() == "ar"
    assert len(context.keywords.list_keywords()) == 15
    assert context.providers.list_capabilities()
    _account(context, "after.restore")
    assert _usernames(context) == ["after.restore", "keep.user"]
    # Restoring again still works (multiple restore cycles).
    second = service.restore_backup(source_backup.name)
    assert second.integrity_ok is True
    assert _usernames(context) == ["keep.user"]


def test_restore_and_delete_reject_missing_corrupt_and_foreign_files(context, tmp_path):
    service = _service(context)
    _account(context, "safe.user")
    good = service.create_backup()
    backup_dir = context.paths.backup_dir

    # Missing file.
    with pytest.raises(BackupError) as excinfo:
        service.restore_backup("backup_missing.db")
    assert excinfo.value.code == "backup_not_found"
    with pytest.raises(BackupError) as excinfo:
        service.delete_backup("backup_missing.db")
    assert excinfo.value.code == "backup_not_found"

    # Corrupt file.
    corrupt = backup_dir / "corrupt.db"
    corrupt.write_bytes(b"this is not a sqlite database")
    with pytest.raises(BackupError) as excinfo:
        service.restore_backup(corrupt.name)
    assert excinfo.value.code == "invalid_backup"
    assert _usernames(context) == ["safe.user"]  # nothing was touched

    # Valid SQLite file that is not a TikFollow Manager backup.
    foreign = backup_dir / "foreign.db"
    with sqlite3.connect(str(foreign)) as connection:
        connection.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
    with pytest.raises(BackupError) as excinfo:
        service.restore_backup(foreign.name)
    assert excinfo.value.code == "invalid_backup"

    # A broken backup must not create a pre-restore safety copy.
    backups_before = [
        backup.name for backup in service.list_backups() if backup.name.startswith("backup_")
    ]
    assert backups_before == [good.name]
    assert corrupt.exists() and foreign.exists()  # rejected files are left untouched


def test_backup_names_cannot_traverse_directories(context, tmp_path):
    service = _service(context)
    _account(context, "safe.user")
    service.create_backup()
    outside = tmp_path / "outside.db"
    outside.write_bytes(b"outside data")

    bad_names = [
        "",
        "..",
        "../outside.db",
        "..\\outside.db",
        "nested/backup.db",
        "/abs/backup.db",
        "C:\\temp\\backup.db",
        "backup.txt",
        "backup.db.bak",
    ]
    for name in bad_names:
        with pytest.raises(BackupError) as excinfo:
            service.restore_backup(name)
        assert excinfo.value.code == "invalid_backup_name", name
        with pytest.raises(BackupError) as excinfo:
            service.delete_backup(name)
        assert excinfo.value.code == "invalid_backup_name", name
    assert outside.read_bytes() == b"outside data"


def test_delete_backup_removes_only_the_selected_backup(context):
    clock = Clock()
    service = _service(context, clock)
    _account(context, "one.user")
    first = service.create_backup()
    clock.advance(seconds=5)
    second = service.create_backup()

    service.delete_backup(first.name)

    assert not first.path.exists()
    assert [backup.name for backup in service.list_backups()] == [second.name]
    assert context.paths.db_path.exists()  # live DB untouched
    assert _usernames(context) == ["one.user"]
    with pytest.raises(BackupError) as excinfo:
        service.delete_backup(first.name)
    assert excinfo.value.code == "backup_not_found"


def test_restore_pre_restore_backup_failure_does_not_block_restore(context, monkeypatch):
    service = _service(context)
    _account(context, "keep.user")
    good = service.create_backup()
    _account(context, "extra.user")

    calls = {"count": 0}
    original = service.create_backup

    def flaky_create(prefix="backup"):
        if prefix == "pre_restore":
            calls["count"] += 1
            raise BackupError("backup_failed")
        return original(prefix=prefix)

    monkeypatch.setattr(service, "create_backup", flaky_create)
    result = service.restore_backup(good.name)

    assert calls["count"] == 1
    assert result.pre_restore_backup is None
    assert _usernames(context) == ["keep.user"]  # restore still completed
