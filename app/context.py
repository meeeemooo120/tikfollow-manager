"""Application context: wires paths, database, translator and services.

The UI receives one :class:`AppContext` and never creates database sessions
directly. Tests build isolated contexts pointing at temporary data folders and
an in-memory credential store.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.config import AppPaths, resolve_paths
from app.core.i18n import Translator
from app.core.operation_manager import OperationManager
from app.core.search_manager import SearchManager
from app.database.database import Database
from app.database.seed import seed_defaults
from app.providers.transport import HttpTransport
from app.security.credential_manager import (
    CredentialManager,
    CredentialStore,
    create_default_store,
)
from app.services.account_service import AccountService
from app.services.backup_service import BackupService
from app.services.connector_service import ConnectorService
from app.services.dashboard_service import DashboardService
from app.services.export_service import ExportService
from app.services.keyword_service import KeywordService
from app.services.operation_query_service import OperationQueryService
from app.services.provider_service import ProviderService
from app.services.settings_service import SettingsService


@dataclass
class AppContext:
    paths: AppPaths
    database: Database
    translator: Translator
    settings: SettingsService
    keywords: KeywordService
    dashboard: DashboardService
    providers: ProviderService
    operations: OperationQueryService
    accounts: AccountService
    search: SearchManager
    operation_manager: OperationManager
    connector: ConnectorService
    exports: ExportService
    backups: BackupService

    def close(self) -> None:
        self.database.dispose()


def create_context(
    data_dir: str | Path | None = None,
    *,
    db_url: str | None = None,
    seed: bool = True,
    credential_store: CredentialStore | None = None,
    http_transport: HttpTransport | None = None,
) -> AppContext:
    """Build a ready-to-use application context backed by SQLite."""
    paths = resolve_paths(data_dir)
    database = Database(db_url or paths.sqlite_url())
    database.create_all()
    if seed:
        with database.session() as session:
            seed_defaults(session)

    settings = SettingsService(database)
    keywords = KeywordService(database)
    providers = ProviderService(database)
    translator = Translator(language=settings.get_language())

    # Secure secrets/tokens: Windows Credential Manager in production, an
    # isolated in-memory store in tests / explicit development override.
    credential_manager = CredentialManager(credential_store or create_default_store())
    connector = ConnectorService(
        database,
        settings,
        providers,
        credential_manager,
        transport=http_transport,
    )

    return AppContext(
        paths=paths,
        database=database,
        translator=translator,
        settings=settings,
        keywords=keywords,
        dashboard=DashboardService(database),
        providers=providers,
        operations=OperationQueryService(database),
        accounts=AccountService(database),
        search=SearchManager(database, settings, keyword_service=keywords),
        operation_manager=OperationManager(
            database,
            settings=settings,
            providers=providers,
            # Official connector hook: currently always returns None because
            # TikTok's official APIs provide no Follow/Unfollow execution.
            executor_resolver=connector.executor_for,
        ),
        connector=connector,
        exports=ExportService(database, paths.exports_dir),
        backups=BackupService(database, paths.backup_dir),
    )
