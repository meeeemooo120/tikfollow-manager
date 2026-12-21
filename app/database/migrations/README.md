# Database migrations

- Phase 1 created the schema with `Base.metadata.create_all`; `schema.version`
  in `app_settings` is `1`.
- Phase 2 (discovery engine) added **no schema changes** — only new rows in
  `data_sources` / `provider_capabilities` (`authorized_file_import`) and new
  settings keys (`discovery.file_path`, `discovery.last_run`).
- Phase 3 (Follow/Unfollow operation management) added **no schema changes**
  either. It reuses `operation_logs` with additional stable `event_type`s
  (`status_checked`, `removed_from_queue`) and adds two settings keys
  (`operations.follow_queue_paused`, `operations.unfollow_queue_paused`).
- Phase 4 (official TikTok connector) added **no schema changes**. It adds
  three non-secret settings keys (`official.client_key`,
  `official.redirect_uri`, `official.scopes`) and stores the Client Secret and
  OAuth session in **Windows Credential Manager** (service `TikFollowManager`,
  keys `official_tiktok.client_secret` / `official_tiktok.session`) — never in
  this database. Effective `official_tiktok` capabilities are resynced at every
  startup by `ConnectorService.sync_capabilities()` after seeding.
- Phase 5 (testing & delivery: export, backup/restore, logging, installer) added
  **no schema changes** either. Backups are binary copies of this database in
  `%LOCALAPPDATA%\TikFollowManager\backups\` (SQLite Online Backup API, with
  `pre_restore_*.db` safety copies taken automatically before each restore);
  exports are CSV/JSON files in `%LOCALAPPDATA%\TikFollowManager\exports\`; the
  rotating log is `%LOCALAPPDATA%\TikFollowManager\logs\tikfollow.log`.
- All of the above are handled by the idempotent seed and `SettingsService`.
- Before shipping any schema change to existing installations, add a numbered
  migration module here (or introduce Alembic) and bump the version.
- The database file lives at `%LOCALAPPDATA%\TikFollowManager\tikfollow.db`
  (override with `TIKFOLLOW_DATA_DIR` or `--data-dir`).
