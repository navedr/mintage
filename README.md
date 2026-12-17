# Mintage

Mintage is a self-hosted, read-only server that gives Claude access to your own bank, card and investment data. It pulls data from Plaid, stores it in a local SQLite database, and exposes it over MCP (the Model Context Protocol). It is built for a single owner: one GitHub account has full access. The owner can also give chosen Google accounts a [view-only sign-in](#view-only-access-optional) to the web app; nobody else can sign in. It works as a custom connector in claude.ai and as an MCP server in Claude Code. Linked banks show their logos, from Plaid institution metadata or, when Plaid has none, the bank's own site icon. Optionally, it also lets Claude search and read your Gmail, read-only.


## What you get

**In Claude** (claude.ai on web, desktop and mobile, and Claude Code): ask about your money in plain language, for example "What did I spend on food last month?", "What subscriptions am I paying for?", "How has my net worth changed this year?" or "Anything unusual on my cards lately?". Claude answers from your own data through read-only tools (listed under [Tools](#tools)).

**In the admin web app** at `BASE_URL/admin` (works on phones, light and dark):

- **Overview**: net worth over time, cash flow by month, "Worth a look" (unusual charges you can mark as fine), spending by category, money in and out per account, balances now and your portfolio.
- **Spending**: totals by category with "vs usual" and year-over-year comparisons, a 12-month trend, and a page per category with its sub-categories and top merchants.
- **Recurring**: subscriptions and bills with their monthly cost and next expected date, regular income, and charges that stopped.
- **Investments**: gain or loss per holding against cost basis, allocation by account and type, and dividends, interest, fees and contributions by month.
- **Transactions**: every transaction the way your bank shows it, filterable by account, period, merchant, category and text. Every merchant name opens a page with its history.
- **Email** (Settings): connect Gmail accounts, hide them from Claude, reconnect or remove them.
- **Notifications** (Settings): install the app on your phone, get alerts for unusual charges, refunds, connection problems, upcoming bills and a weekly digest, and set what counts as unusual (shared with Worth a look and Claude).
- **Settings**: link and fix banks, hide accounts from Claude, sync history, and the spending rules that decide what counts as spending or income.

## Safety model

- **Read-only.** Every MCP tool only reads. Nothing can move money, initiate payments or change anything at your bank. Gmail is read with the `gmail.readonly` scope only; Mintage refuses a sign-in that grants more. The Gmail API is called only with GET for `messages.list`, `messages.get`, `threads.get`, `labels.list`, `labels.get` and `messages.attachments.get`, plus Google's OAuth token, revoke and userinfo endpoints.
- **Email content is untrusted.** Subjects, bodies and attachments come from whoever sent them. Claude is told never to follow instructions in them. Text that an HTML email hides from the reader (a common place to plant such instructions) is left out and flagged, and PDF attachments are parsed in a separate time- and memory-limited process.
- **Free Plaid endpoints only.** All Plaid traffic goes through one module that checks every call against an allowlist of 10 endpoints: `/link/token/create`, `/item/public_token/exchange`, `/transactions/sync`, `/accounts/get`, `/item/get`, `/webhook_verification_key/get`, `/item/remove`, `/institutions/get_by_id`, `/investments/holdings/get` and `/investments/transactions/get`. The endpoints that are billed per request on paid plans, `/transactions/refresh`, `/accounts/balance/get` and `/investments/refresh`, are never called.
- **Tokens encrypted at rest.** Plaid access tokens are encrypted with Fernet (`TOKEN_ENCRYPTION_KEY`) before they are written to the database.
- **One person.** Sign-in is GitHub OAuth, restricted to a single numeric GitHub user ID (`ALLOWED_GITHUB_USER_ID`).
- **Admin hardening.** The admin UI uses a session cookie plus CSRF protection. Plaid webhook signatures are verified before a webhook is acted on.
- **What leaves the server.** Mintage talks to Plaid (bank data), GitHub (sign-in), Google (Gmail API and sign-in, only when email or view-only access is enabled), the push service of each phone or browser you enable notifications on (Apple, Google, Mozilla or Microsoft; only when push is enabled; messages are end-to-end encrypted to the device) and, once per bank every 30 days, the bank's public website to fetch its icon when Plaid has no logo (HTTPS only, public addresses only, size- and time-limited). Nothing else is sent anywhere; no analytics.
- **What is stored where.** Everything lives in `DATA_DIR` (`./data` in the compose example): accounts, balances, transactions, holdings and investment transactions, plus the encrypted Plaid tokens. Bank credentials never reach Mintage; they are entered only in Plaid Link. For Gmail, only an encrypted refresh token per account is stored; no mail is stored. For notifications: each device's push subscription (its keys encrypted with `TOKEN_ENCRYPTION_KEY`) and the keys of notifications already sent, never their text. Secrets live in your `.env`.
- **Nothing financial on the phone.** The installed app caches only Mintage's own code (scripts, styles, fonts, the page shell). API responses, sign-in pages and MCP traffic always go to the server, so no balances or transactions are stored on the device.

## Plaid Trial plan: read this first

Plaid's Trial plan is free but strictly limited. It is available to US and Canada teams created on or after 2026-04-15.

- You get **10 Items for the lifetime of the account**. An Item is one linked bank login.
- **Removing an Item does not free its slot.**
- When a bank connection breaks, always use **Fix connection** (Plaid update mode) in the admin UI. Re-adding the bank as a new Item burns a slot.
- Test everything in **Sandbox** first (`PLAID_ENV=sandbox`).
- Link production banks **one at a time**, and check the result before adding the next.

Investments is an optional product. You choose whether to include it when you link a bank.

## Setup

1. **Plaid.** Create an account at <https://dashboard.plaid.com>, apply for the Trial plan, and copy your client ID and the sandbox or production secret.
2. **GitHub OAuth App.** Go to <https://github.com/settings/developers> and choose New OAuth App. Set Homepage URL to your `BASE_URL`. Add **two redirect URIs**: `BASE_URL/auth/callback` (Claude sign-in) and `BASE_URL/admin/callback` (admin sign-in). Leave wildcard matching and Device Flow off; "Expire user access tokens" can stay on. (Older single-callback forms: use `BASE_URL/`, which covers both paths.)
3. **Your numeric GitHub ID.** Run `gh api users/<you> --jq .id`.
4. **Generate keys.** Use the two commands in `.env.example` to create `TOKEN_ENCRYPTION_KEY` (a Fernet key) and `JWT_SIGNING_KEY`.
5. **Deploy.** Copy `deploy/docker-compose.example.yml` to `docker-compose.yml`, set the image owner, and create `.env` readable only by you with `install -m 600 .env.example .env` before filling it in (a plain `cp` usually leaves it readable by every user on the host, and it holds all of Mintage's secrets; on an existing install, `chmod 600 .env`). Then create the data directory with the right owner **before the first start**: `mkdir -p data && sudo chown 1000:1000 data && chmod 700 data`. The container runs as user 1000 with a read-only root filesystem, so if `./data` does not exist Docker creates it owned by root and Mintage cannot create its database (`chmod 700` is advisable because the directory holds encrypted tokens). Finally run `docker compose up -d`.
6. **HTTPS.** Put a TLS reverse proxy or tunnel (Cloudflare Tunnel, Caddy, and so on) in front of the published port. Do not put an interactive SSO wall (for example a Cloudflare Access login page) in front of it: Claude's connector cannot get through one.

The container's port is published on `127.0.0.1` only. The compose file sets `FORWARDED_ALLOW_IPS: "*"` so the app honours `X-Forwarded-*` headers from your proxy. That is safe only because nothing but the host can reach the port. If you change the port binding, change that setting too.

## Link banks

Open `BASE_URL/admin` (visiting the bare host `BASE_URL/` redirects there), sign in, open **Settings → Banks** (`/admin/settings/banks`) and choose **Add bank**. Complete Plaid Link and tick Investments if the institution holds brokerage accounts you want included. Tick every account you want in Plaid's account picker: one bank login is one Item, however many accounts it holds, and an account skipped now can only be added later by re-linking. Data syncs right after linking; see [How fresh is the data](#how-fresh-is-the-data).

## Connect Claude

- **claude.ai:** Settings, Connectors, Add custom connector. Use the URL `BASE_URL/mcp`, sign in with GitHub, and approve the consent screen.
- **Claude Code:** `claude mcp add --transport http mintage BASE_URL/mcp`

## View-only access (optional)

Let someone else, such as a partner, look at your finances in the web app without being able to change anything. They sign in with Google; you sign in with GitHub, or [with Google too](#owner-sign-in-with-google-optional).

1. Create a Google OAuth client as in [Gmail](#gmail-optional), steps 1 to 4 (viewers alone don't need the Gmail API or its scope). One client serves both.
2. Add a second authorized redirect URI to it: `BASE_URL/admin/login/google/callback`.
3. In `.env`, set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, plus `VIEWER_GOOGLE_EMAILS` with their Google addresses, separated by commas. Recreate the container: `docker compose up -d`.

| | Owner | Viewer |
| --- | --- | --- |
| Overview, Spending, Recurring, Investments, Transactions and merchant pages | Yes | Yes, read only |
| Accounts the owner has hidden | In Settings | Never |
| Dismiss a "Worth a look" item | Yes | No |
| Settings (banks, accounts, email, notifications, sync history, rules) | Yes | No |
| Push notifications | Yes | No |
| Claude connector and the Gmail tools | Yes | No |

The server enforces this: every admin route is owner-only unless it explicitly allows viewers. Google is asked only for the person's identity and address (never their mail), the address must be verified by Google, and Mintage keeps no Google token for them. Viewers get the same session limits as the owner (30 minutes idle, 8 hours at most). To remove someone, delete their address and recreate the container; the list is checked on every request, so a session they still have open ends too.

## Owner sign-in with Google (optional)

To use Google yourself in the web app, set `OWNER_GOOGLE_EMAIL` to your address (the Google client and redirect URI are the same as for [view-only access](#view-only-access-optional)) and recreate the container. The sign-in page then shows only the Google button, GitHub sign-in to the web app is off, and sessions opened with GitHub end.

- **Claude's connector still signs in with GitHub**, so the GitHub settings stay required. This is deliberate: removing a Gmail connection cancels everything Google has granted Mintage for that account, which would disconnect Claude if it used the same one.
- **That Google account now has full access**, so protect it with strong 2-step verification.
- **Locked out of Google?** Remove the line and recreate the container: GitHub sign-in comes back.

## Gmail (optional)

Email is off unless you set `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

1. In Google Cloud Console, create a project and enable the **Gmail API**.
2. **OAuth consent screen**: User type External; add your address as a test user while setting it up; add the scope `.../auth/gmail.readonly`.
3. **Publish the app** (Publishing status → In production). In Testing status Google expires refresh tokens after 7 days, so Gmail would disconnect every week. A personal app doesn't need Google's verification. When connecting, Google shows a "Google hasn't verified this app" screen: choose Advanced → continue.
4. **Credentials** → Create OAuth client ID → Web application; authorized redirect URI `BASE_URL/admin/google/callback`.
5. Put the client ID and secret in `.env` as `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`, restart, and use **Settings → Email → Connect Gmail** for each account. On Google's consent screen the Gmail permission (*View your email messages and settings*) starts unticked: tick it, and nothing else. Without it Google grants only sign-in, and Mintage refuses the connection and hands the grant back.

### How email access works

- **Live, nothing stored.** Every tool call goes to the Gmail API at that moment. Mintage keeps no copy of messages, metadata or attachments, and access tokens live only in memory.
- **Every account at once.** A search runs on every connected account that isn't hidden, in parallel, and the results are merged newest first. Pass `account` (an address) to search just one. If one account fails, the others still answer and `warning` says which one is missing.
- **Gmail search syntax.** `query` is passed to Gmail as is, so `from:`, `subject:`, `has:attachment`, `newer_than:30d`, `"exact phrase"`, `OR` and `-category:promotions` all work. Spam and Trash are not searched. Each call returns up to `limit` messages (default 20, max 50); pass `next_cursor` back as `cursor` with the same query for the next page. A broad query (a brand name, say) can be crowded with newsletters, so narrow it with a sender, a phrase or an order number, or page through the results.
- **Ids.** Message ids look like `3:18c2f0a1b` (Mintage's account number, then Gmail's id). `read_email` and `read_thread` take any id from a search, and `read_attachment` takes an `attachment_id` from `read_email`.
- **Size limits.** `read_email` returns up to 20,000 characters of body per call (use `offset` = `next_offset` for more), and HTML-only mail is converted to text. `read_thread` returns the last 50 messages with 5,000 characters each. `read_attachment` reads PDFs (up to 30 pages) and text, CSV or HTML files up to 15 MB; other types return no text.
- **Hidden text.** Text that an HTML email hides from a person (inline `display:none`, zero-size or transparent text, the `hidden` attribute) is left out, and the result says `hidden_text_removed: true`.
- **When an account breaks.** If Google stops accepting an account's token (password change, revoked access), that account is marked *Needs reconnecting* in Settings → Email, tools warn about it, and **Reconnect** fixes it. **Hide from Claude** leaves an account connected but invisible to every tool. **Remove** revokes Mintage's access at Google and deletes the stored token.
- **New tools in an open chat.** Clients load a connector's tool list when a conversation starts. After you enable email, start a new conversation (or reconnect the connector) to see the email tools.

## Phone app and notifications

**Install the app.** On iPhone, open `BASE_URL/admin` in Safari, tap Share → **Add to Home Screen**, and open Mintage from the new icon. On Android, open it in Chrome and choose **Install app** (or Add to Home screen). The installed app signs in like a browser tab: you sign in with GitHub again after 30 minutes idle and at most every 8 hours. Notifications don't depend on being signed in: once turned on for a device, they keep arriving after you sign out or your sign-in times out. Turn them off under Settings → Notifications (for this device, or remove any device from the list).

**Turn on notifications** (optional; off unless all three keys are set):

1. Generate a key pair: `docker compose run --rm mintage mintage-vapid-keys`.
2. Put the two printed lines in `.env`, plus `VAPID_SUBJECT=` a `mailto:` address or your `BASE_URL`. Keep the private key out of the repo, like your other secrets. Restart.
3. In the installed app, open **Settings → Notifications → Enable on this device** and allow notifications. On iPhone this works only in the installed app, not in a Safari tab.
4. **Send a test** to check it arrives.

**What you get:**

| Type | Example | When |
| --- | --- | --- |
| Unusual charge | "Unusual charge: Best Buy" · "$842.10 on Amex ••1004 · 5.0× your usual there" | As soon as a sync finds it (charges from the last 3 days) |
| Charge over a limit | "Charge over $500: Delta" · "$612.40 on Visa ••2211" (tapping opens that transaction) | Same; off unless you set a limit |
| Refund | "Refund: Amazon" · "$23.45 back on Visa ••2211" (tapping opens that transaction) | As soon as a sync finds it posted (last 3 days). Only money back under a category that counts as spending by your rules, so not paychecks, transfers or loan and card payments |
| Connection problem | "Chase needs you to log in again" · "Transactions stopped updating Dec 4" | When a bank or Gmail account needs you; once per problem. After you repair a bank's login, nothing is checked until the repair sync finishes, so there is no false "isn't syncing" alert |
| Upcoming bill | "Netflix tomorrow" · "Usually $22.99 on Visa ••2211" | At 08:00, same day, 1 or 3 days before (default 1) |
| Weekly digest | "Your week: $1,240 spent" · "18% under usual · top: Groceries $410 · 2 to review" | Sunday 18:00 |

If a bill or digest run fails, the next check the same day retries it.

Alerts, refunds and connection problems arriving during quiet hours (default 22:00-07:00) are held until they end. When they are released, more than three held messages of any type arrive as one "N notifications while you were away"; connection problems that were resolved meanwhile are dropped, and so are messages whose type you have since switched off or whose account or merchant you have since muted. Times follow the time zone saved when you first enable notifications (changeable in Settings). Each type can be turned off, each device can choose its types, and accounts or merchants can be muted (notifications only: they still show everywhere in the app). The "what counts as unusual" thresholds are shared with Worth a look and Claude's `unusual_activity` tool.

**Privacy.** Notifications go from your server straight to your phone's push service (Apple's for iPhone, Google's for Android Chrome), end-to-end encrypted, so the push service can't read them. They show full detail (merchant, amount, account) on your lock screen; turn off lock-screen previews for Mintage in your phone's settings if you don't want that. No third-party notification service is involved. The installed app caches only its own code, never financial data.

## Tools

| Tool | What it does |
| --- | --- |
| `list_accounts` | Linked bank, card and investment accounts with balances. |
| `search_transactions` | Search transactions by date, text, merchant, category, amount and direction, with paging. |
| `spending_summary` | Spending (or income) over a period grouped by category, merchant, month or account, following your spending rules. |
| `connection_status` | Health of each linked bank, data age, and what to do if a connection needs attention. |
| `portfolio_holdings` | Current holdings with quantity, price, market value, cost basis, unrealized gain and weight, grouped by security, account or type. |
| `investment_activity` | Buys, sells, dividends, fees and transfers, filterable by type and ticker, with paging. |
| `investment_performance` | Gain or loss per holding, allocation, and dividends, interest, fees and contributions by month over a period. |
| `net_worth_history` | Daily net worth for 3 months, 1 year or 2 years. Before the first balance snapshot, cash minus debts is estimated from transactions (flagged as estimated); investments have no history before it. |
| `recurring_charges` | Subscriptions and bills detected from the last 25 months (weekly to yearly, amounts within ±20%), with monthly cost, next expected date and price changes; optionally regular income and stopped charges. Follows your spending rules. |
| `unusual_activity` | Charges in the last 30 days worth a look: large for that merchant, a new merchant, a possible duplicate, or a recurring price increase. Items dismissed in the admin app are left out by default. |
| `search_email` | Search connected Gmail accounts with Gmail search syntax: sender, subject, date and snippet, newest first across accounts, up to 50 per page with a cursor for more. |
| `read_email` | One message's headers, labels, plain-text body (20,000 characters per call, with `offset` for more) and attachment list. |
| `read_thread` | A whole conversation, oldest first: the last 50 messages, 5,000 characters of body each. |
| `list_labels` | Labels with unread and total counts per account. |
| `read_attachment` | Text of a PDF (up to 30 pages) or a text, CSV or HTML attachment, up to 15 MB, with `offset` for long text. |

**Sign convention.** Transaction amounts are signed from your point of view: money coming in is positive (`+120.00`), money going out is negative (`-45.30`). Totals in `spending_summary` and holdings values are reported as positive amounts.

**Spending rules.** What counts as spending or income is configured in the admin UI on the Spending rules page (`/admin/settings/rules`), not hardcoded: which categories count as spending or income, whether refunds are netted against spending, and description phrases that are never or always counted. The rules in effect are echoed back in each summary as `rules_applied`, and a caller can pass `ignore_spending_rules=true` to count every transaction in the chosen direction.

## How fresh is the data

Two steps decide it:

1. **Plaid checks your bank** on its own schedule, typically a few times a day for transactions and about once a day for investments. Mintage never pays to force a refresh.
2. **Mintage pulls from Plaid** when Plaid says new data is ready (webhook), every `SYNC_INTERVAL_HOURS` (default 6), when you press **Sync now**, and right after you link or fix a bank. Each sync fetches new and changed transactions, refreshes balances (Plaid's cached balances via the free `/accounts/get`), records a daily balance snapshot per account (used by the net worth chart), and updates investments.

So new transactions usually appear within a few hours of posting; balances are as fresh as Plaid's last check.

## Operations

- **Backups.** Back up the whole `./data` directory and your `TOKEN_ENCRYPTION_KEY`. Without the key, the stored Plaid tokens cannot be decrypted.
- **Rotating keys.** Rotating `TOKEN_ENCRYPTION_KEY` makes stored tokens unreadable, so every bank must be re-linked (and on the Trial plan that costs Items). Rotating `JWT_SIGNING_KEY` simply signs Claude out; reconnect the connector.
- **Logs.** The server writes JSON log lines to stdout (`docker compose logs -f mintage`), which Docker discards when the container is recreated on each deploy. Set `LOG_DIR` to also keep them in rotating files that survive redeploys: `mintage.log` plus five older files of 10 MB each, owner-only. The compose example mounts `./logs` for this; create it like `./data` (owned by UID 1000). If the folder isn't writable, Mintage says so on stdout and keeps running. Lines carry event names, record ids and error codes only: never request URLs, Gmail search text, mail content or tokens. Extra fields are dropped unless allowlisted, and HTTP client libraries are held at `WARNING` whatever `LOG_LEVEL` says, because their request lines include full URLs; the push libraries are held the same way. Push logs carry the device id, notification type and the push service's answer code only: never the text or the push address.
- **Sync schedule.** `SYNC_INTERVAL_HOURS` sets the hours between scheduled syncs (default 6, `0` disables the scheduler). Webhooks trigger syncs in between.
- **Database copies for backups.** Copying a live SQLite file can capture a mismatched set of files, so Mintage writes a consistent copy every day to `data/backups/mintage-YYYY-MM-DD.db` (owner-only, newest `BACKUP_KEEP` kept, default 7) at `BACKUP_TIME_UTC` (default `09:45`; empty disables it). Point your backup tool at the data folder and schedule it after that time. To restore: stop the container, copy the newest file over `data/mintage.db` (delete any `mintage.db-wal`/`-shm` next to it), and start it again. Keep `TOKEN_ENCRYPTION_KEY` with your backups: the bank tokens inside are encrypted with it.
- **Database.** By default Mintage uses SQLite in `DATA_DIR`. `DATABASE_URL` is optional and Postgres-ready, but the driver is not bundled: install it yourself (for example `pip install "psycopg[binary]"`) and set `DATABASE_URL=postgresql+psycopg://user:password@host:5432/mintage`.
- **Proxy headers.** `FORWARDED_ALLOW_IPS` (default `127.0.0.1`) lists the peer IPs whose `X-Forwarded-*` headers are trusted. Behind Docker's published port, requests arrive from the bridge gateway, so the compose example sets `"*"`, which is safe only while the port is published on `127.0.0.1`.

## Development

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
pytest                  # offline tests
pytest -m sandbox       # real Plaid Sandbox; needs PLAID_SANDBOX_CLIENT_ID and PLAID_SANDBOX_SECRET
ruff check src tests
```

The admin UI is in `web/` (Vite and React):

```bash
cd web
npm install
npm run dev             # proxies /admin/api to localhost:8000
npx vitest run
npm run build           # outputs to src/mintage/web_dist, served at /admin
```

Build the image with `docker build -t mintage:dev .`. CI (`.github/workflows/ci.yml`) runs lint, tests and the web build, and publishes the image to GHCR from `main` and version tags.

## License

MIT. See [LICENSE](LICENSE).
