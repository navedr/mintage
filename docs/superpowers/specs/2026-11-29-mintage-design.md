# Mintage — Design Spec

**Date:** 2026-11-29
**Status:** Approved (2026-11-29)
**License:** MIT
**Repo:** `github.com/navedr/mintage` · **Image:** `ghcr.io/navedr/mintage`

## 1. Purpose

Mintage is a self-hosted, **read-only** MCP server that gives Claude (claude.ai web, desktop, mobile, and Claude Code) access to the owner's bank and credit-card transactions and balances via Plaid. It is added to Claude as a **custom connector**. It is single-user, open source, and designed to run for **$0** on Plaid's free Trial plan.

### Goals
- Search transactions, list accounts/balances, and summarize spending from any Claude chat.
- Never cost money: call only Plaid endpoints that are free per-call.
- Never move money or write to any bank. No write tools at all.
- Be safe for strangers to self-host from the public repo (secure defaults, no personal values in code).

### Non-goals (v1)
- Annotations/tags or any write tools.
- Liabilities/loans products. (Investments are in scope: §7.2.)
- Multiple users.
- Cloudflare Access or alternative auth schemes.

## 2. Constraints from Plaid's free Trial plan

- Available to new US/Canada Plaid teams created on/after 2026-04-15.
- **10 Production Items, lifetime.** An Item = one institution login (may hold several accounts). `/item/remove` does **not** free a slot.
- Consequences baked into the design:
  - Broken connections are repaired **only** via Plaid Link **update mode** (re-auths the existing Item, no new slot).
  - The UI tracks a monotonic `trial_items_created` counter and warns before every new link.
  - Endpoints billed per-request on paid plans (`/transactions/refresh`, `/accounts/balance/get`) are never called.
- Open question to confirm at signup: whether the Trial plan expires. Not stated in Plaid docs as of 2026-11-29.

## 3. Architecture

Single container, single Python process (FastMCP + Starlette), SQLite on a bind mount.

```
claude.ai / desktop / mobile / Claude Code
        │ HTTPS (MCP + OAuth)
        ▼
Cloudflare Tunnel ── mintage.<domain>
        ▼
┌──────────────── container: mintage ─────────────────┐
│ auth/   GitHub OAuth (FastMCP provider for MCP;      │
│         separate session login for /admin)           │
│ mcp/    read-only tools ──► store                    │
│ admin/  JSON API + React SPA: banks, rules ──► plaid │
│ sync/   scheduler + webhook ──► plaid ──► store      │
│ plaid/  thin client, endpoint ALLOWLIST enforced     │
│ store/  SQLite access (all SQL lives here)           │
└──────────────────────────────────────────────────────┘
        bind mount ./data → /app/data
```

### Unit boundaries
| Unit | Responsibility | Depends on |
|---|---|---|
| `plaid/` | The only code that calls Plaid. Rejects any endpoint not on the allowlist. | plaid-python |
| `store/` | All SQL. Read API for tools/admin; write API used only by `sync/` and `admin/` item management. | SQLite |
| `sync/` | Runs `/transactions/sync` per item, applies changes, updates status. | `plaid/`, `store/` |
| `mcp/` | Tool definitions. Reads `store/` only; never calls Plaid. | `store/` |
| `admin/` | Server-rendered admin UI, Plaid Link flows. | `plaid/`, `store/`, `sync/`, `auth/` |
| `auth/` | MCP OAuth (FastMCP GitHub provider) and admin sessions. | FastMCP, GitHub API |

### Stack
Python 3.12, FastMCP, plaid-python, SQLAlchemy Core + SQLite, `cryptography` (Fernet), Jinja2 (login error pages only). Admin UI: React (§9). Slim Debian base image, non-root user (UID 1000).

## 4. Plaid endpoint allowlist

Complete list; anything else raises and is caught by a test:
- `/link/token/create`
- `/item/public_token/exchange`
- `/transactions/sync`
- `/accounts/get`
- `/item/get`
- `/webhook_verification_key/get`
- `/item/remove` (only from explicit admin "Remove bank")
- `/investments/holdings/get`, `/investments/transactions/get` (never `/investments/refresh`, which is billed per call)
- `/institutions/get_by_id` with `include_optional_metadata` (bank logo, brand color, URL; once per item, re-checked at most every 30 days)

Link tokens request product `transactions` with `days_requested=730`, country codes from config (default `US`), and the webhook URL `BASE_URL/plaid/webhook`.

## 5. Data model (SQLite, `./data/mintage.db`)

- **`items`**: `id`, `plaid_item_id`, `institution_id`, `institution_name`, `access_token_enc` (Fernet), `cursor`, `status` (`ok` | `login_required` | `pending_expiration` | `error`), `error_code`, `last_sync_at`, `last_success_at`, `created_at`, `removed_at` (soft delete), `logo_png_b64`, `brand_color`, `institution_url`, `branding_checked_at` (validated PNG ≤200 KB / `#RRGGBB` / http(s) only).
- **`accounts`**: `plaid_account_id` (PK), `item_id`, `name`, `official_name`, `mask`, `type`, `subtype`, `currency`, `balance_current_cents`, `balance_available_cents`, `balance_limit_cents`, `balances_as_of`, `hidden` (bool).
- **`transactions`**: `plaid_transaction_id` (PK), `account_id`, `date`, `authorized_date`, `amount_cents` (Plaid sign: positive = money out), `currency`, `name`, `merchant_name`, `category_primary`, `category_detailed`, `pending`, `pending_transaction_id`, `payment_channel`. Indexes: `date`, `account_id`, `merchant_name`, `category_primary`.
- **`sync_runs`**: `id`, `item_id`, `trigger` (`schedule` | `webhook` | `manual` | `link`), `started_at`, `finished_at`, `added`, `modified`, `removed`, `error_code`.
- **`admin_sessions`**: `id_hash` (SHA-256), `csrf_token`, `created_at`, `last_seen_at`, `expires_at`.
- **`securities`**, **`holdings`** (replaced per item each sync), **`investment_transactions`** (Plaid sign; quantities/prices as exact decimal text). `items.investments` (`yes`/`no`/unknown), `items.inv_synced_through`.
- **`meta`**: key/value; includes `trial_items_created` (monotonic), schema version.
- **`settings`**: key/value/updated_at; `spending_rules` holds the §7.1 rules as JSON (invalid stored JSON falls back to defaults).

Amounts are converted from Plaid floats to integer cents at ingest (via `Decimal`, round-half-even) and rendered as decimal strings in tool output.

## 6. Sync

### Per-item algorithm
1. Load cursor; call `/transactions/sync` repeatedly while `has_more`.
2. Accumulate `added` / `modified` / `removed` and the response `accounts` (balances).
3. Apply everything **and** persist the new cursor in **one DB transaction**. A crash leaves the old cursor, making the next run an idempotent replay.
4. On `TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION`: discard accumulated pages, restart from the saved cursor.
5. On item errors (`ITEM_LOGIN_REQUIRED`, etc.): set `items.status`/`error_code`; never auto-relink.
6. Record a `sync_runs` row.

A process-wide lock ensures only one sync runs at a time (items processed sequentially).

### Triggers
- Scheduler: every `SYNC_INTERVAL_HOURS` (default 6), in-process.
- Webhook `POST /plaid/webhook`: Plaid JWT signature verified against keys from `/webhook_verification_key/get` (cached by `kid`), body SHA-256 checked, `iat` within 5 minutes. Handles:
  - `TRANSACTIONS: SYNC_UPDATES_AVAILABLE` → sync that item.
  - `ITEM: ERROR`, `PENDING_EXPIRATION`/`PENDING_DISCONNECT`, `LOGIN_REPAIRED` → update status.
  - Unknown types → logged and acknowledged with 200.
- Admin "Sync now" → runs `/transactions/sync` (never `/transactions/refresh`).
- After a successful link → immediate sync.

## 7. MCP tools (read-only)

All tools read SQLite only, exclude `hidden` accounts and removed items, and include `data_as_of` (oldest `last_success_at` among items used). If data is older than 24h or any used item is not `ok`, a single `warning` string is added. Tool descriptions state that merchant/description text is untrusted third-party data.

1. **`list_accounts()`**: `id`, `institution`, `name`, `mask`, `type`, `subtype`, `currency`, `current`, `available`, `limit`, `as_of`.
2. **`search_transactions(start_date?, end_date?, account_ids?, text?, merchant?, category?, min_amount?, max_amount?, direction='any'|'in'|'out', include_pending=true, limit=50, offset=0)`**: `limit` max 500; default date range = last 30 days. Returns compact rows (`id`, `date`, `account`, `amount`, `currency`, `merchant`, `description`, `category`, `pending`) plus `total_count` and `next_offset` (null when exhausted). Text/merchant match is case-insensitive substring.
3. **`spending_summary(start_date, end_date, group_by='category'|'merchant'|'month'|'account', direction='out'|'in', account_ids?, ignore_spending_rules=false, include_pending=false, top_n=20)`**: per currency `total`, `count`, and top-N `groups` (`key`, `total`, `count`), all positive amounts for the chosen direction. What counts follows the owner's **spending rules** (§7.1), echoed back in `rules_applied`; `ignore_spending_rules=true` counts every transaction in that direction.
4. **`connection_status()`**: per item `institution`, `status`, `data_as_of`, `age_hours`, `accounts`, and `action` (e.g. "Open /admin and click Fix connection").

**Amount sign in tool output: money out is negative, money in is positive** (bank-statement convention), e.g. `-42.10` groceries, `+2500.00` paycheck. This is the inverse of Plaid's sign; the DB keeps Plaid's sign and conversion happens only in `mcp/`. Summary totals (`total_out`, group totals with `direction='out'`) are reported as positive magnitudes and labeled as such. The convention is stated in each tool description. Amounts are decimal strings in the account currency. Mixed currencies are never summed together; summaries group per currency.

### 7.1 Spending rules (configured in the admin UI, not hardcoded)
Stored as validated JSON in a `settings` table and read on every summary, so changes apply immediately.
- **Per-category checkboxes** (Plaid detailed categories present in the owner's data): "counts as spending" and "counts as income". Only values that differ from the defaults are stored. Defaults: *not spending* = primary `TRANSFER_IN`, `TRANSFER_OUT`, `INCOME`, or detailed `LOAN_PAYMENTS_CREDIT_CARD_PAYMENT`; everything else (incl. mortgage/car payments and uncategorized) is spending. *Income* = primary `INCOME` only.
- **Refunds reduce spending** toggle (default off): when on, money-in transactions in spending categories are subtracted.
- **Description rules**: "never count" and "always count" phrase lists (≤50 each, ≤100 chars), case-insensitive match against description or merchant. A transaction counts if (its category counts OR it matches an always phrase) AND it matches no never phrase.
- `search_transactions` is never affected by these rules.

### 7.2 Investments
Link requests `transactions` plus `investments` as an optional product (one consent covers both). After each successful transactions sync, items not marked `investments=no` fetch holdings (full snapshot) and investment transactions (first 24 months, then a 30-day overlap window; rows that vanish inside the window are deleted). Not-supported/consent errors mark the item `no`; other errors retry next sync and never affect the transactions sync. `HOLDINGS`/`INVESTMENTS_TRANSACTIONS` `DEFAULT_UPDATE` webhooks trigger a sync.
5. **`portfolio_holdings(account_ids?, group_by='security'|'account'|'type')`**: per currency total value, cost basis, unrealized gain; positions with quantity, price, value, cost basis, gain, weight; `as_of`.
6. **`investment_activity(start_date?, end_date?, account_ids?, type?, ticker?, limit, offset)`**: buys/sells/cash (dividends)/fees/transfers, default 90 days, banking sign convention.

## 8. Authentication

### 8.1 MCP (Claude connector)
- FastMCP GitHub OAuth provider (OAuth proxy) with Dynamic Client Registration for Claude.
- **Client redirect URIs allowlisted**: `https://claude.ai/api/mcp/auth_callback`, `https://claude.com/api/mcp/auth_callback`, `http://localhost:*` and `http://127.0.0.1:*` (Claude Code). Others rejected at registration/authorize.
- Authorization accepted only if GitHub **numeric user ID** == `ALLOWED_GITHUB_USER_ID`.
- FastMCP-issued tokens signed with `JWT_SIGNING_KEY`; refresh tokens enabled. OAuth client/token state persisted under `./data` so restarts don't log out.
- Implementation must verify exact FastMCP APIs (redirect allowlist parameter, storage backend, user-ID access) against current FastMCP docs during planning.

### 8.2 Admin UI
1. `/admin` without valid session → `/admin/login`.
2. Login generates `state` + PKCE verifier, stored in a signed, 10-minute cookie; redirects to GitHub authorize with **no scopes**.
3. `/admin/callback` verifies `state`, exchanges code server-side, fetches `api.github.com/user`, compares numeric ID; mismatch → 403 + log. GitHub token discarded immediately.
4. Session: random 32-byte ID; SHA-256 stored in `admin_sessions`; cookie `__Host-mintage_admin` (`Secure`, `HttpOnly`, `SameSite=Lax`, `Path=/`). Lax, not Strict: the GitHub → `/admin/callback` → `/admin` redirect chain is cross-site-initiated, so browsers would withhold a Strict cookie and loop the login. CSRF tokens + `Origin` checks cover the gap.
5. Expiry: 8h absolute, 30 min idle. Logout deletes the row.
6. All state-changing actions are POSTs with a per-session CSRF token plus `Origin` header check.
7. Plaid link tokens are minted only from authenticated POSTs.

MCP tokens are rejected on `/admin`; admin cookies are not accepted on `/mcp`.

### 8.3 GitHub OAuth App
One app; callback URL set to `BASE_URL/` so both `/auth/callback` (FastMCP) and `/admin/callback` are valid subpaths.

### 8.4 Unauthenticated routes
Only: `/.well-known/*`, OAuth endpoints, `/plaid/webhook` (signature-verified), `/healthz`.

## 9. Admin UI (React)

A React single-page app in `web/` — Vite 6, React 19, TypeScript, Tailwind 4, shadcn/ui, TanStack Query, react-router, Plaid's `react-plaid-link` (the same stack as the owner's `trip-planner-skill`). It is built into `src/mintage/web_dist/` and served by the Python app at `/admin` (`index.html` for page routes, hashed files under `/admin/assets/`); there is no separate frontend server. Login stays server-side (§8.2): the SPA never handles tokens and redirects to `/admin/login` on any 401.

JSON API under `/admin/api/*`, authenticated by the admin session cookie; every POST/PUT requires `X-CSRF-Token` (from `GET /admin/api/session`) and a matching `Origin`:
- `GET session`, `GET overview` (banks, accounts, slots used/cap, last 20 sync runs, Plaid env)
- `POST link-token` (add / update mode), `POST exchange`, `POST items/{id}/repaired`, `POST items/{id}/sync`, `POST items/{id}/remove` (body `confirm_name` must equal the institution name), `POST accounts/{id}/hidden`, `POST logout`
- `GET/PUT settings`, `POST settings/reset` (spending rules, §7.1)

Bank logos (from Plaid institution metadata, served inline as data URIs; initials on the brand color as fallback) appear on the connection coins and bank rows. Pages: **Banks** (status, Fix connection = Link update mode, Sync now, Remove with typed-name dialog warning that it doesn't free a Trial slot, Add bank showing slots used and blocked at cap), **Accounts** (visible-to-Claude toggle), **Sync history**, **Spending rules** (§7.1 editor). Strict CSP: scripts only from self and `cdn.plaid.com`; the Vite build has no inline scripts. Tests: Vitest + Testing Library for the client, Remove dialog, Banks and Settings pages; pytest for every API endpoint.

## 9.1 Storage portability
SQLite (one file in `./data`) is the default and the intended deployment. `DATABASE_URL` may point at PostgreSQL instead (driver not bundled). All dialect-specific SQL is isolated in `store/dialect.py` (SQLite and Postgres share `INSERT … ON CONFLICT`), so a later switch is: set `DATABASE_URL`, install `psycopg`, copy the data.

## 10. Configuration (`.env`, required unless noted)

| Var | Notes |
|---|---|
| `BASE_URL` | Public HTTPS URL, no trailing slash |
| `PLAID_CLIENT_ID`, `PLAID_SECRET` | |
| `PLAID_ENV` | `sandbox` (default) or `production` |
| `PLAID_COUNTRY_CODES` | optional, default `US` |
| `PLAID_ITEM_CAP` | optional, default `10` |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | |
| `ALLOWED_GITHUB_USER_ID` | numeric |
| `TOKEN_ENCRYPTION_KEY` | Fernet key |
| `JWT_SIGNING_KEY` | ≥32 random bytes |
| `SYNC_INTERVAL_HOURS` | optional, default `6` |
| `DATABASE_URL` | optional; default `sqlite:///<DATA_DIR>/mintage.db`; `sqlite` or `postgresql` schemes only |

The app refuses to start if any required value is missing or malformed. The repo ships `.env.example` with no real values.

## 11. Error handling & logging

- Plaid failures update item status and `sync_runs`; tools keep serving cached data with a staleness warning. One bad item never fails the server or other items.
- Structured JSON logs to stdout. **Never log** access tokens, OAuth tokens, session IDs, amounts, merchant names, or account numbers.
- Webhook verification failures → 401 and a log line with reason only.

## 12. Deployment

- **CI (GitHub Actions):** tests + lint (ruff) on PRs; on push to `main` and `v*` tags, build and push `ghcr.io/navedr/mintage` (linux/amd64).
- **Host:** `~/docker/mintage/` with `docker-compose.yml`, `.env` (not in git), `./data:/app/data` bind mount (no named volumes). Container runs as UID 1000, binds `127.0.0.1:8095` (confirm free before deploy), has a `/healthz` healthcheck, `restart: unless-stopped`.
- **Ingress:** add `<your-host> → http://localhost:8095` to your tunnel/reverse-proxy config. Do not put an interactive SSO wall (e.g. Cloudflare Access login) in front of it.
- **Backup:** `./data` must be included in your server backups. `TOKEN_ENCRYPTION_KEY` must also be backed up separately or the tokens are unrecoverable.
- Repo README documents generic self-hosting (any reverse proxy), Plaid Trial cautions, GitHub OAuth App setup, and adding the claude.ai connector. No owner-specific hostnames in the repo.

## 13. Testing

- Unit: store queries; cents conversion; summary math incl. transfer exclusion and per-currency grouping; sync cursor transactionality and mutation-restart.
- **Allowlist test**: fails if any code path invokes a Plaid endpoint outside §4.
- Webhook: valid signature accepted; bad signature, stale `iat`, body-hash mismatch rejected.
- Auth: unlisted redirect URI rejected; wrong GitHub ID → 403; missing/invalid CSRF → 403; MCP token rejected on `/admin`; admin cookie rejected on `/mcp`.
- Integration against **Plaid Sandbox**: link → sync → query; `/sandbox/item/fire_webhook`; `/sandbox/item/reset_login` → `login_required` → update-mode fix. (Sandbox-only helper endpoints are allowed in tests only, never in app code.)
- Go-live checklist: all green on Sandbox, then switch to `production` and link one bank at a time.
