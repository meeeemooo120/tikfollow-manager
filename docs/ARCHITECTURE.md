# TikFollow Manager — Architecture (Phases 1–5)

This document describes the foundation (Phase 1), the discovery engine
(Phase 2), Follow/Unfollow operation management (Phase 3), the official
TikTok connector (Phase 4) and delivery: export, backup/restore, logging and
packaging (Phase 5).

The API research behind Phase 4 is documented separately in
`docs/OFFICIAL_TIKTOK_API.md` (verified against developers.tiktok.com on
2026-12-21).

## 1. Layers

```text
PySide6 UI (app/ui)
  pages ── DiscoverPage ── SearchWorker(QThread) ── progress/finished signals
         ── QueuePage(s) ── History logs panel ── UnfollowReasonDialog
         ── SettingsPage connector card ── OAuthLoopbackServer (QTcpServer)
                                        └─ _ConnectorTask(QThread)
        │  calls services through AppContext only
        ▼
Application Services (app/services)
  SettingsService · KeywordService · DashboardService · ProviderService
  OperationQueryService · AccountService · ConnectorService (Phase 4)
  ExportService · BackupService (Phase 5)
        │
        ├───────────────────────────────┬─────────────────────────────────┐
        ▼                               ▼                                 ▼
Core (app/core)                 Providers (app/providers)        Security (app/security)
  SearchManager (discovery)       BaseProvider / capability spec   CredentialManager
  AccountClassifier               OfficialTikTokProvider           KeyringCredentialStore
  ScoringEngine                   AuthorizedFileImportAdapter       (Windows Credential
  DuplicateDetector · text_utils  OfficialTikTokConnector           Manager via keyring)
  OperationManager (Phase 3)      (Login Kit OAuth + Display API)  OAuthLoopbackServer
  Translator (ar/en, RTL/LTR)     transport.py (urllib)            InMemoryCredentialStore
        │                               │
        └───────────────┬───────────────┘
                        ▼
Database (app/database)
  SQLAlchemy 2.0 ORM models + Database (engine/session/transaction)
                        ▼
SQLite file: %LOCALAPPDATA%\TikFollowManager\tikfollow.db
Secrets/tokens: Windows Credential Manager, service "TikFollowManager"
```

- The UI never opens a session or writes SQL. Every page receives an `AppContext` and calls services.
- `AppContext` (`app/context.py`) is the composition root: paths → `Database` → `create_all()` → seed → services → `Translator` → `SearchManager` → `ConnectorService` → `OperationManager` → `ExportService` → `BackupService`. `AppPaths` also owns `backup_dir`, `exports_dir`, `logs_dir` (created on startup).
- `OperationManager` receives `executor_resolver=connector.executor_for`, which always returns `None` (TikTok's official APIs provide no Follow/Unfollow execution). In production the effective official capabilities for discovery/follow/unfollow are unauthorized, so no operation ever reaches `succeeded`.

## 2. Database schema (PRD §14)

| Table | Purpose | Key constraints |
|-------|---------|-----------------|
| `discovered_accounts` | Discovered accounts | `username` unique + NOCASE, `username = lower(username)`, non-blank; enum checks for `account_type`, `classification`; score 0–100; non-negative counts; `source_id` FK → `data_sources` (SET NULL) |
| `search_keywords` | Follow-back keywords | `keyword` unique + NOCASE, non-blank; `language IN ('ar','en')` |
| `data_sources` | Registered sources | `source_name` unique; valid `authorization_status` |
| `operation_queue` | Follow / Unfollow operations | `operation_type IN ('follow','unfollow')`; `status` in the 7 PRD states; FK → `discovered_accounts` (RESTRICT); **partial unique index** `uq_operation_queue_active_account` on `account_id` where status is active |
| `operation_logs` | Append-only transition/audit trail | FK → `operation_queue` (CASCADE); `previous_status` / `new_status` validated; `event_type`, `details` are stable codes |
| `app_settings` | Key/value settings | `setting_key` unique |
| `provider_capabilities` | Declared provider capabilities | unique (`provider_name`, `capability_name`); valid `authorization_status` |

No schema change was needed in Phases 2 or 3. Phase 3 reuses `operation_logs` for two additional non-status events: `status_checked` and `removed_from_queue`.

SQLite foreign keys are enabled with `PRAGMA foreign_keys=ON` on every connection. Timestamps are naive UTC; display converts to local time.

## 3. Seeding and settings

`seed_defaults(session)` is idempotent: inserts missing settings, the 15 approved keywords once (`seed.keywords_done`), and upserts provider manifests.

Settings keys used by later phases:

- Phase 2: `discovery.file_path`, `discovery.last_run`.
- Phase 3: `operations.follow_queue_paused`, `operations.unfollow_queue_paused` (`"true"`/`"false"`, default `"false"`).
- Phase 4: `official.client_key`, `official.redirect_uri` (default `http://localhost:8765/callback`), `official.scopes` (default `user.info.basic`). The Client Secret and OAuth session are never stored here — see section 7.2.

## 4. Provider capability contract

`ProviderCapabilitySpec` enforces: supported ⇒ `authorization_status == "authorized"` **and** `verified_at` present.

| Provider | `source_type` | Discover | Read | Follow | Unfollow |
|----------|---------------|:--------:|:----:|:------:|:--------:|
| `official_tiktok` | `official_api` | ✗ | ◐ own profile only | ✗ | ✗ |
| `authorized_file_import` | `local_file` | ✓ | ✗ | ✗ | ✗ |

- `ProviderService.is_capability_supported(name)` returns `True` only when the DB row is both `is_supported` and `authorized`. `is_operation_supported(type)` restricts this to Follow/Unfollow operations.
- `ConnectorService.sync_capabilities()` (Phase 4) writes the **effective** official capabilities into the DB on every change:
  - `discover_accounts`, `follow`, `unfollow`: always `is_supported=False`, `authorization_status='not_authorized'`, `verified_at=None`.
  - `read_account`: `is_supported=True, authorization_status='authorized', verified_at=<first verification time>` **only** when OAuth is connected and the granted scopes include `user.info.basic`; otherwise `is_supported=False` with `authorization_status='pending'` (configured) or `'not_authorized'`. Its note explicitly limits it to the authorized user's own profile; it never reads other accounts.
  - `data_sources.official_tiktok`: `enabled` = configured; `authorization_status` = `authorized` (connected with basic scope) / `pending` (configured) / `not_authorized`; `last_checked_at` = session `verified_at`; `last_error` = last stable error code.
- `adapter_skip_reason()` reports `unsupported` / `disabled` (or defensive `unauthorized`) without invoking the adapter.
- Phase 4 added no schema change; the new settings keys are `official.client_key`, `official.redirect_uri`, `official.scopes`. The Client Secret and OAuth session live in Windows Credential Manager, never in `app_settings`.
- No browser automation, private API, CAPTCHA bypass or token tricks exist anywhere in the code base.

## 5. Discovery pipeline (Phase 2, summary)

`SearchManager.run(criteria, progress_cb, cancel_event)`:

1. Resolve criteria from saved defaults + enabled keywords (filtered by languages).
2. Skip unusable adapters; call each usable adapter per keyword, containing errors per adapter.
3. Per batch, in one transaction: validate record, `normalize_username` (invalid → `invalid_skipped`), in-run duplicates via `DuplicateDetector` (skipped when `deduplicate=True`, otherwise reprocessed as an update — DB uniqueness still prevents duplicate rows), optional country filter, field cleaning (missing stays `None`), classify → score → insert/update.
4. Existing rows are refreshed with non-null incoming fields only; `first_seen_at`, `source_id` and first `discovery_keyword` are preserved.
5. Persist `SearchRunSummary` in `discovery.last_run`; status `cancelled` / `failed` / `completed`. Partial results survive cancellation.
6. Invariant: `results_received == inserted + updated + duplicates_skipped + invalid_skipped + filtered_out`.

Scoring weights: follow-back signal 30, profile clarity 15, public info 15, account type fit 15, freshness 10, activity signals 10, completeness 5. Classes: ≥80 high, ≥60 medium, ≥40 low, else unsuitable. Details are in `app/core/scoring_engine.py`.

## 6. Operation management (Phase 3)

### 6.1 States and transitions

```text
                 capability unauthorized
 add ─────────────────────────────────────────────► unsupported
  │                                                    │  │
  │ capability authorized                              │  │ refresh when capability becomes authorized
  ▼                                                    │  ▼
 queued ──(no executor)──► awaiting_authorized_provider│  queued ──► …
  │                              │                      │
  │ executor available           │ cancel               │ refresh & still unauthorized → status_checked log only
  ▼                              ▼                      │
 processing ──confirmation?──► succeeded / failed       │
  (started_at set)              (completed_at set)      │
                                                        ▼
         cancelled ◄── cancel (queued / awaiting only)  …
```

- `unsupported`: prepared list entry when no verified official capability exists. No executor is consulted. `completed_at`/`started_at` stay `None`.
- `queued`: capability authorized; created paused or before an executor runs.
- `awaiting_authorized_provider`: capability authorized but no executor registered (or paused handling leaves `queued` until resumed).
- `processing`: an executor is running (synchronous handler call).
- `succeeded`: **only** when the executor returns `ExecutionOutcome(confirmed=True)`.
- `failed`: any non-confirmed outcome, truthy non-outcome, missing confirmation, or exception; `error_message` holds a stable code (`provider_rejected`, `unconfirmed_result`, `executor_exception`, …).
- `cancelled`: only allowed from `queued` / `awaiting_authorized_provider`. `completed_at` stays `None` because nothing executed.

### 6.2 Conflict rules (`OperationManager._validate_new_operation`)

| Rule | Behaviour | Error code |
|------|-----------|------------|
| Active operation for the account (either type) | Rejected; check DB index backs this up | `already_in_queue` (same type) / `other_queue_conflict` (other type) |
| Same-type operation still visible in its queue (any status) | Rejected — no duplicate membership in one queue | `already_in_queue` |
| Other-type operation visible and unresolved (`unsupported`, `failed`, active) | Rejected — cancel or remove the previous entry first (history kept) | `other_queue_conflict` |
| Other-type operation `cancelled` or `succeeded` | Allowed (previous request cancelled / completed) | — |
| `succeeded` operation of the same type exists (even after removal) | Not re-run silently | `already_succeeded` |
| Unfollow without reason | Rejected | `reason_required` |
| Database `IntegrityError` from the partial unique index (race) | Converted to conflict | `already_in_queue` |

`retry_operation` only accepts `failed` operations; it logs `removed_from_queue` (`replaced_by_retry`) on the old row and creates a new operation (`created` log details `retry_of:<id>`) with the same type/reason.

### 6.3 Queue removal vs history (PRD §10.8)

- The operation row is **never deleted** by the manager.
- Removing a finished/unsupported entry from its queue appends a `removed_from_queue` log row (previous = new = current status, details `removed_by_user`). Queue pages query `list_operations(type, exclude_removed=True)`; the History page lists everything.
- Removing an active entry is rejected (`active_operation`); the user must cancel first (only possible for `queued`/`awaiting`).
- `retry_operation` also marks the old failed entry removed (`replaced_by_retry`).
- `remove_from_queue` is idempotent (does not duplicate the log event).

### 6.4 Transition logs

Every state change / check / removal is appended to `operation_logs` with a stable `event_type` and `details` code localised by the UI:

| event_type | Typical details |
|------------|-----------------|
| `created` | `capability_not_authorized`, `capability_authorized`, `retry_of:<id>` |
| `transition` | `execution_started`, `execution_confirmed`, `execution_failed`, `no_executor_available`, `cancelled_by_user`, `capability_now_supported`, `capability_unavailable` |
| `status_checked` | `capability_still_unsupported`, `capability_authorized` |
| `removed_from_queue` | `removed_by_user`, `replaced_by_retry` |

Result/error columns store codes (`confirmed_by_authorized_provider`, `provider_rejected`, …) or raw text for legacy/imported rows; the UI translates known codes via `message.<code>` and falls back to raw text.

### 6.5 Pause / resume

`set_queue_paused(type, paused)` / `is_queue_paused(type)` persist flags in `app_settings`. While paused:

- newly created authorized operations stay `queued` (never enter `awaiting` or `processing`),
- `execute_pending()` skips the queue,
- `remove_from_queue` / history / cancel of active awaiting operations remain available.

In production nothing executes anyway, so pausing mainly persists the user's intent for a future authorized executor and is fully covered by tests using an injected executor.

### 6.6 Executor contract (Phase 4 hook)

```python
@dataclass(frozen=True)
class OperationExecutionContext:
    operation_id: int; account_id: int; username: str
    profile_url: str | None; operation_type: str; reason: str | None

@dataclass(frozen=True)
class ExecutionOutcome:
    confirmed: bool = False
    result_message: str | None = None   # code shown in Result message
    error_message: str | None = None    # code shown in Error details

ExecutorResolver = Callable[[str], Callable[[OperationExecutionContext], ExecutionOutcome] | None]
```

`OperationManager(..., executor_resolver=...)` accepts a resolver per operation type. In production `AppContext` wires `executor_resolver=connector.executor_for`, and `ConnectorService.executor_for()` **always returns `None`**: TikTok's official APIs expose no Follow/Unfollow endpoint or scope, and the official connector implements none. Tests inject fake executors to verify the state machine; capability checks still gate execution, so a resolver alone never enables an unauthorized operation. Even if the `follow` capability row were manually set to authorized in the DB, the connector still returns `None`, so the operation stops at `awaiting_authorized_provider` and never reaches `succeeded` (tested).

`execute_pending(operation_type=None)` processes `queued` / `awaiting_authorized_provider` operations (skipping paused queues, never calling executors for unauthorized capabilities).

### 6.7 Queries & dashboard semantics

- `OperationQueryService.list_operations(operation_type=None, exclude_removed=False)` returns `OperationRowDTO` (now includes `queue_removed`). Removal detection is a single query over `operation_logs.event_type = 'removed_from_queue'`.
- `list_operation_logs(operation_id)` returns `OperationLogDTO` ordered by id for the History logs panel.
- Dashboard queue counts (`follow_queue_count`, `unfollow_queue_count`) count **non-removed queue entries of each type regardless of status**, matching what the queue pages display. Operation status counts (`succeeded`/`failed`/`unsupported`) still count all stored operations.

## 7. Official TikTok connector (Phase 4)

Source of truth for endpoints/scopes/API rules: `docs/OFFICIAL_TIKTOK_API.md`.
Implementation: `app/providers/official_connector.py`, `app/providers/transport.py`,
`app/security/credential_manager.py`, `app/security/oauth_loopback.py`,
`app/services/connector_service.py`, plus the connector card in `app/ui/settings.py`.

### 7.1 What is implemented (and what is not)

| Capability / action | Status |
|---------------------|--------|
| Login Kit for Desktop OAuth 2.0 + PKCE (`S256`) | implemented |
| Token exchange, refresh with **refresh-token rotation**, revoke | implemented |
| Display API `GET /v2/user/info/` for the **authorized user only** | implemented (fields requested only for granted scopes) |
| Own-profile read (`read_account`) | supported + authorized only while connected with `user.info.basic` |
| Account discovery / search | **not offered by TikTok** → always unsupported |
| Reading third-party accounts | **not offered by TikTok** → never attempted |
| Follow / Unfollow execution | **not offered by TikTok** → connector returns no executor; operations stay `unsupported` |

Documented endpoints: `https://www.tiktok.com/v2/auth/authorize/`,
`https://open.tiktokapis.com/v2/oauth/token/`,
`https://open.tiktokapis.com/v2/oauth/revoke/`,
`https://open.tiktokapis.com/v2/user/info/`. Allowed scopes: `user.info.basic`
(required by this app), `user.info.profile`, `user.info.stats`.

### 7.2 Configuration, credentials and network layer

- Config validation (`validate_client_key`, `validate_client_secret`, `validate_redirect_uri`, `parse_scopes`):
  - Redirect URI must be **loopback HTTP** (`http://localhost:PORT/path` or `http://127.0.0.1:PORT/path`), with an explicit port 1–65535, no query/fragment/userinfo, ≤512 chars. (TikTok's desktop rules also allow HTTPS loopback; this app's local listener serves plain HTTP, so HTTPS is rejected with `invalid_redirect_uri`.)
  - Scopes must be a subset of the three official Login Kit scopes and include `user.info.basic`.
- `app_settings`: `official.client_key`, `official.redirect_uri`, `official.scopes` (non-secret).
- Windows Credential Manager (`CredentialManager`, service `TikFollowManager`): `official_tiktok.client_secret` and `official_tiktok.session` (JSON: access/refresh tokens, open_id, scope, expiry times, verified_at, cached public display_name/username). `InMemoryCredentialStore` is used only when `TIKFOLLOW_CREDENTIAL_BACKEND=memory` (tests / explicit dev override). Reprs and error messages never contain secrets; `CredentialManager` wraps backend failures as `credential_store_error`.
- `UrllibHttpTransport` is the only real network path; it never logs headers/bodies and maps all network failures to a generic `network_error`. Tests inject `FakeTransport` via `ConnectorService.set_http_transport()` so the suite never touches the network.

### 7.3 OAuth flow mechanics

1. `ConnectorService.save_config()` validates and stores config; the secret is written to the credential store, never to settings.
2. `ConnectorService.start_oauth()` → `OfficialTikTokConnector.start_authorization(config)` generates a random `state` and a 64-char `code_verifier` (unreserved alphabet), computes `code_challenge = hex(SHA-256(code_verifier))` (TikTok's desktop PKCE definition), stores a single-use `PendingAuth`, and returns the authorization URL (no network call; the client secret never appears in the URL).
3. `SettingsPage._on_connector_login()` starts `OAuthLoopbackServer` on `127.0.0.1:<port from redirect_uri>` for the exact registered path, sets the waiting state (180 s timeout timer), then opens the URL with `QDesktopServices.openUrl`.
4. The browser redirects to `http://127.0.0.1:PORT/path?code=...&state=...` (or `?error=...`). The listener accepts only `GET` on the expected path, replies with a bilingual success page, closes its listener, and emits `callback_received` (deferred via `QTimer.singleShot(0, ...)` so the HTTP reply flushes first).
5. Callback with `error` → localised error (`oauth_denied` for `access_denied`); no token request. Otherwise `complete_oauth(code, state)` runs in a `_ConnectorTask(QThread)`:
   - `exchange_code` verifies `state` in constant time, clears the pending flow, validates `code`, POSTs the documented `authorization_code` form (including `code_verifier`), and parses tokens. Any failure → stable code (`oauth_flow_not_started`, `oauth_state_mismatch`, `oauth_code_missing`, `token_exchange_failed`, `network_error`), never including tokens/secrets.
   - Session gets `verified_at = now`; a best-effort Display API profile fetch caches `display_name`/`username` when `user.info.basic` was granted (failure does not discard valid tokens).
   - Session JSON is saved in the credential store; `sync_capabilities()` updates DB rows.

### 7.4 Connection check, refresh and disconnect

- `get_status()` is network-free. States: `not_configured` (missing/invalid config), `not_connected` (config OK, no session), `connected` (session present and either access or refresh token still valid), `expired` (access and refresh tokens expired or refresh rejected). `last_error` carries only a stable code.
- `check_connection()`:
  - refreshes the access token when it is expired (or within a 60 s leeway) or when Display API responds 401 `access_token_invalid`; the rotated refresh token is persisted immediately (TikTok invalidates the previous one);
  - on refresh rejection the session is marked expired locally and saved, so the UI asks for a fresh sign-in;
  - Display API uses only fields for scopes present in the session; a missing `user.info.basic` yields `insufficient_scope` (never a fabricated profile);
  - 429 / Retry-After → `rate_limited`; network failure → `network_error`; other API errors → `api_error`; in all failure cases the existing session is kept unless it truly expired, and `last_error` is reported to the UI; success clears `last_error`, updates `verified_at` and cached display name.
- `disconnect()`: best-effort `POST /v2/oauth/revoke/` with the access token; local session is **always** cleared from the credential store; the Client Secret and non-secret config are kept. Returns `DisconnectResult(revoked, error_code, status)`. Revocation failure is reported to the user but never blocks local cleanup.
- Closing the window (`MainWindow.closeEvent` → `SettingsPage.shutdown()`) stops the timeout timer, aborts any pending loopback listener and waits for an in-flight `_ConnectorTask`.

### 7.5 Network/UI threading and testability

- Network operations (`complete_oauth`, `check_connection`, `disconnect`) run in `_ConnectorTask(QThread)` and marshal results back via signals; UI state (`_connector_busy`, `_connector_waiting`) disables fields/buttons accordingly and shows localised feedback.
- Tests cover the full OAuth flow with a real `OAuthLoopbackServer` on `127.0.0.1` + real local HTTP request + `FakeTransport` for TikTok responses; the only unverified aspect is live interaction with TikTok's servers, because no real developer credentials are available in this environment.

## 8. UI architecture

- `MainWindow`: sidebar (`NavButton`s), header (title/subtitle, language button), `QStackedWidget` with six pages; `closeEvent` calls `shutdown()` (cancels/waits for a running discovery search).
- `apply_language`: sets `Qt.RightToLeft`/`LeftToRight` on window and app, updates static texts, calls `retranslate()` on every page. Arabic is RTL, English LTR; layouts mirror automatically. `formatting.ltr_text` prefixes a LRM before usernames/URLs so `@` and URL separators keep their order in RTL tables.
- **DiscoverPage**: banner, run card (file picker, start/stop, progress, summary), results card (table + classification filter + pagination + feedback), search defaults, enabled keyword chips, sources table. The results table has 8 columns: username, display name, account type, followers, relevance score (column 5 classification badge), source, and an actions column with `＋ Follow` and `＋ Unfollow`. Adds are delegated to `OperationManager`; errors (conflicts) appear in the inline feedback label. `＋ Unfollow` opens `UnfollowReasonDialog` (`app/ui/dialogs.py`): four PRD §9.3 presets + custom reason with required validation; returns a `reason.*` code or custom text (or `None` when cancelled).
- **QueuePage** (`AutoFollowPage` / `AutoUnfollowPage`): banner, controls card (non-wrapping title, pause/resume button with persisted state + paused badge/hint, search edit, status filter, select-all, bulk cancel/remove buttons, inline feedback), live table, empty states (no entries vs filtered-out), note. Follow columns: checkbox, username, profile URL, score, added date, status badge, status reason, actions. Unfollow columns: checkbox, username, profile URL, added reason, added date, status badge, actions.
  - Status badges use compact localised labels (`status_short.*`) with the full label in the tooltip and filter; columns have fixed widths so badges are never clipped when switching language.
  - Row actions depend on status: **Open** (always; opens canonical profile URL via `QDesktopServices`, no DB change), **Cancel** (queued/awaiting), **Refresh** (queued/awaiting/unsupported), **Retry** (failed), **Remove** (terminal statuses). Bulk actions operate on the checked rows; selections reset on refresh.
  - Every action calls `OperationManager`, then refreshes from SQLite and shows a localised feedback message.
- **OperationHistoryPage**: 8-column read-only table of all operations (including removed-from-queue entries) with localized result/error codes and full values in tooltips, plus a logs card showing `operation_logs` for the selected operation (auto-selects the newest row; logs columns: time, event, previous status, new status, details). Empty state hides the log table and shows a hint.
- **DashboardPage**: 8 live KPI cards, policy banner and the official connector readiness list (reflects effective DB capabilities: `read_account` shows authorized/supported when OAuth is connected, everything else stays unsupported).
- **SettingsPage**: language, search defaults, keyword CRUD, **official connector card**, provider capability card, local database card. The connector card shows a state badge (`not_configured` / `not_connected` / `connected` / `expired`), status lines (hint, authorized account, granted scopes, token expiry, last verification, last error code), inputs for Client Key, Client Secret (password echo; never repopulated; placeholder reflects whether a secret is stored), Redirect URI and Scopes, and buttons Save / Sign in with TikTok / Cancel waiting / Check connection / Disconnect. Inline feedback is transient and cleared on refresh. The provider capability card reflects the synced effective capabilities.
- **Shared widgets**: `Card`, `StatCard`, `Banner`, `Badge`, `DataTable`, `TablePanel`, `EmptyState`, `NavButton`, `badge_cell`, `clear_layout`, `repolish`. Theme adds styles for compact table action buttons (`tableActionButton`, `tableDangerAction`, `tableWarningAction`, `tableFollowAction`, `tableUnfollowAction`), bulk/pause buttons, `QDialog` and the connector card inputs.

## 9. Localization

- All strings live in `TRANSLATIONS["ar"]` and `TRANSLATIONS["en"]` (`app/core/i18n.py`).
- Tests enforce key parity, non-empty values, placeholder parity and coverage of dynamic keys: page titles/subtitles, stat cards, capabilities, statuses + short statuses, operation types, auth statuses, classifications, options, source names/types, skip reasons, provider errors, operation error codes, reasons, message codes, log events/details, banners, connector states and connector error codes.
- `Translator.tr(key, **kwargs)` formats safely, falls back to English then to the key. Stored reason/result/log codes are localised by helpers in `app/ui/formatting.py` (`localize_reason`, `localize_message`, `operation_status_reason`, `operation_error_text`, `localize_log_event`, `localize_log_detail`, `status_badge_text`, `connector_error_text`).

## 10. Data flow examples

- **Add to Follow queue from Discover:** results row button → `OperationManager.add_follow(account_id, reason="reason.added_from_discovery")` → capability check → `unsupported` row + `created` log → feedback label. Conflict → `OperationError.code` → localised inline error; no row/log created.
- **Add to Unfollow queue:** button → `UnfollowReasonDialog` → reason code/text → `add_unfollow` → conflict/reason validation → queue + log.
- **Cancel / Refresh / Remove / Retry:** row button → manager method → `operation_logs` append and/or status change → queue page `refresh()` reloads from SQLite → feedback label. History page still lists the operation afterwards.
- **Open account:** row button → `QDesktopServices.openUrl("https://www.tiktok.com/@username")`; no database access at all.
- **Pause/resume:** button → `set_queue_paused` → `app_settings` → `refresh()` re-reads flags; saved across restarts.
- **History logs:** navigate → `list_operations()` → table → auto-select row 0 → `list_operation_logs(id)` → logs table; selection changes re-query logs.
- **Connector sign-in:** Settings card → Save (validates, writes config + secret to Credential Manager, syncs capabilities) → Sign in (authorization URL + loopback listener + browser) → browser callback hits `127.0.0.1:PORT/path` → listener emits `(code, state, error)` → background `complete_oauth` exchanges code, saves session in Credential Manager, syncs DB capabilities → settings card refreshes to `connected` and provider card shows `read_account` authorized/supported.
- **Connector check / disconnect:** background `check_connection` (refresh if needed + Display API own profile) or `disconnect` (revoke best effort + clear local session + sync) → refresh card and show localised feedback.

## 11. Security & compliance stance

- **Official connector network scope:** the only outbound requests are the documented Login Kit token/refresh/revoke endpoints and the Display API own-profile endpoint, made with `urllib` when configured and explicitly triggered. Discovery never contacts TikTok; Follow/Unfollow execution does not exist.
- **No secrets in plaintext:** tokens and Client Secret live in Windows Credential Manager (`keyring`); `app_settings` holds only Client Key, Redirect URI and scopes. Reprs, logs, localised error messages and UI labels never contain tokens or secrets. The Client Secret input is a password field that is cleared after saving and never repopulated.
- **OAuth hardening:** PKCE `S256` (hex SHA-256 per TikTok desktop docs), random single-use `state` verified with `hmac.compare_digest`, single-use pending flow, loopback listener bound to `127.0.0.1` only on the registered port/path (single accepted callback, 404 for stray paths, 400 for malformed requests, request size cap, closes after first valid callback, 180 s timeout, aborted on cancel/close).
- **Capability honesty:** `read_account` is enabled only with a connected session granting `user.info.basic` and is labelled as own-profile-only. Discovery/Follow/Unfollow are never authorized. `ConnectorService.executor_for()` always returns `None`, so Follow/Unfollow cannot be marked successful even if a capability row is tampered with.
- **Success rule:** success in `OperationManager` still requires `ExecutionOutcome(confirmed=True)` from an executor; no such executor exists for Follow/Unfollow.
- **Manual profile opening:** `QDesktopServices.openUrl` on the canonical profile URL; no database access, no log entry, not counted as a follow/unfollow.
- **Revocation:** disconnect always clears local tokens even when TikTok revocation fails; the failure is surfaced to the user as a stable code.
- `schema.version` remains `1`; Phases 2–4 required no schema change. New settings keys in Phase 4: `official.client_key`, `official.redirect_uri`, `official.scopes`.

## 12. Delivery: export, backup/restore, logging and packaging (Phase 5)

Phase 5 added no schema change; `schema.version` stays `1`.

### 12.1 Export (`app/services/export_service.py`)

`ExportService(database, exports_dir, clock=...)` writes into `exports/` with unique timestamped names (`accounts_YYYYMMDD_HHMMSS.csv`, `operations_*.csv|json`, `tikfollow_all_*.json`; collisions get a `_2`, `_3` … suffix):

| Method | Content | Formats |
|--------|---------|---------|
| `export_accounts(fmt)` | Every discovered account (username, display name, profile URL, bio, country, type, followers/following, image URL, first/last seen, `source` name, keyword, score, classification) | `csv`, `json` |
| `export_operations(fmt)` | Every stored operation (including removed-from-queue entries) joined with username, with `in_queue = not queue_removed` | `csv`, `json` |
| `export_all_json()` | `{application, version, exported_at, accounts, operations, keywords, operation_logs}` | `json` only |

- CSV files are UTF-8 **with BOM** (Excel-friendly Arabic) and every string cell goes through `csv_safe()`: values starting with `=`, `+`, `-`, `@`, tab or CR are prefixed with `'` to neutralise spreadsheet formulas. JSON files are UTF-8 without BOM (`ensure_ascii=False`, raw values kept as data).
- `export_all_json()` **never** includes `app_settings`, credentials or OAuth tokens (verified by tests after a full connector flow).
- Unknown formats raise `ExportError("unsupported_format")`; any OS error → `ExportError("export_failed")` (temp file removed). Returns `ExportResult(kind, format, path, record_count, exported_at)`.

### 12.2 Backup and restore (`app/services/backup_service.py`)

- `create_backup(prefix="backup")` uses SQLite's **Online Backup API** (`sqlite3.Connection.backup`) from the live database into `backups/<prefix>_YYYYMMDD_HHMMSS.db` via a temp file + atomic `os.replace`; prefix is sanitised to `[a-z0-9_]` (path-traversal-safe); same-second collisions get `_2`, `_3`…; SQLite in-memory databases are rejected with `not_supported`. The file timestamp is aligned with the service clock.
- `list_backups()` lists `backup_*.db`, `pre_restore_*.db` (newest first) with name, path, size and creation time; any other file placed in the folder is ignored (never restored or deleted).
- `restore_backup(name)`:
  1. validate `name`: no path separators, no `..`, must end in `.db` (`invalid_backup_name`);
  2. file must exist (`backup_not_found`);
  3. open read-only and require `PRAGMA integrity_check == 'ok'` and all 7 tables of `REQUIRED_TABLES` (`invalid_backup` / `integrity_failed`);
  4. best-effort automatic safety copy `pre_restore_*.db` of the current database (failure does not block restore);
  5. `engine.dispose()`, SQLite backup from the selected file into the live DB path, `engine.dispose()` again, then a final integrity check against the live DB.
  - Returns `RestoreResult(restored_from, pre_restore_backup, integrity_ok)`. The live database is replaced in place, so all existing services/engine continue working; `SettingsPage` emits `data_restored` and `MainWindow._on_data_restored()` calls `refresh()` on every other page.
- `delete_backup(name)` uses the same name validation and removes only the selected `.db` file.
- Backups contain only database tables — OAuth tokens and the Client Secret remain solely in Windows Credential Manager.

### 12.3 Logging (`app/core/logging_setup.py`, `app/main.py`)

- `setup_logging(logs_dir, max_bytes=1_000_000, backup_count=3)` attaches a `RotatingFileHandler` writing UTF-8 to `logs/tikfollow.log` on logger `app` (propagate stays enabled; the root logger is untouched; any previous tagged handler is closed and replaced). `app/main.py` uses the explicit logger name `app.main` because the entry script runs as `__main__` in the frozen PyInstaller executable (otherwise its records would bypass the `app` logger). Handlers are tagged with `_tikfollow_file_handler`.
- `main()` calls `setup_logging(paths.logs_dir)` immediately after parsing `--data-dir`, logs startup, database readiness, startup failures (type + message only, never secrets) and exit code, and calls `shutdown_logging()` in `finally`. The logging format is `timestamp | level | logger | message`.
- The connector, credential manager and transport never log tokens, secrets, headers or bodies; tests assert secrets never appear in log files.

### 12.4 UI additions

- `SettingsPage` gained a **Backup & restore** card (create button, backups table name/created/size, empty state, restore/delete buttons enabled by selection, success/error feedback label, note) and an **Export data** card (format combo CSV/JSON, export accounts, export operations, export all JSON, open exports folder, feedback label, note). Destructive actions (restore, delete) ask via `ask_confirmation(...)` → `ConfirmDialog` (`danger=True` renders `dangerButton`). Feedback labels are transient and cleared on `refresh()` / language switch.
- `app/ui/formatting.py` maps `BackupError.code` / `ExportError.code` to localised messages (`backup_error_text`, `export_error_text`).

### 12.5 Packaging

- `build.spec` (PyInstaller, onedir, windowed) → `dist/TikFollowManager/TikFollowManager.exe`.
- `installer/TikFollowManager.iss` (Inno Setup 6): English + Arabic (`compiler:Languages\Arabic.isl`), `PrivilegesRequired=lowest` with override dialog, Start Menu shortcut, optional desktop icon, uninstall entry, installs the PyInstaller folder to `{autopf}\TikFollow Manager`, `CloseApplications=yes`. Output `dist/installer/TikFollowManager-Setup-2.0.0.exe`. Uninstall leaves user data untouched.
- `scripts/build_release.ps1`: runs pytest (unless `-SkipTests`), PyInstaller, portable ZIP (`dist/TikFollowManager-2.0.0-win64-portable.zip`), and ISCC when Inno Setup 6 is found.

## 13. Future extension points

- Future official capabilities (only if TikTok documents and authorizes them): implement a real `OperationExecutor` and gate it through `provider_capabilities` (`is_supported` + `authorized` + `verified_at`) and `ConnectorService.executor_for()`. Until then Follow/Unfollow remain `Unsupported`.
- Schema changes must go through `app/database/migrations/` with a bumped `schema.version`; Phases 2–5 required none.
