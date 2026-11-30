# Mintage insights — design

Status: approved in chat 2026-11-30. Builds on `2026-11-30-dashboards-design.md`.

## Goal

Seven additions, all computed from data Mintage already stores (no new Plaid calls, no paid
endpoints):

1. Net worth over time (with a 2-year estimate for cash and debts)
2. Spending trends
3. Recurring charges and subscriptions
4. Investment performance
5. Merchant drill-down
6. Unusual activity ("Worth a look")
7. Spending breakdown by category with drill-down

Plus read-only Claude connector tools for 1, 3, 4 and 6.

Non-goals: budgets, forecasting, editing/re-categorising transactions, price history for
investments, new Plaid products, notifications.

## Information architecture

- **Overview** (landing): existing panels, plus **Net worth over time** (first panel, above Cash
  flow) and **Worth a look** (after Cash flow).
- **Spending** `/admin/spending`: category breakdown + trends; category detail at
  `/admin/spending/:category` (primary category code, e.g. `FOOD_AND_DRINK`).
- **Recurring** `/admin/recurring`.
- **Investments** `/admin/investments`.
- **Merchant** `/admin/merchants/:key` (key = URL-encoded merchant display name); not in the menu.
  Every merchant name in the app (Overview top merchants, Spending, Recurring, Worth a look,
  Transactions rows) links here.
- **Transactions**, **Settings** unchanged.
- Desktop sidebar: Overview, Spending, Recurring, Investments, Transactions, then the Settings
  heading with its four pages.
- Phones (owner's choice): a **side drawer**. The top bar shows the wordmark and a menu button;
  the drawer lists every page (same order as the sidebar, Settings pages under a heading), the
  appearance switch and Log out. It closes on navigation, on Escape and on backdrop tap, traps
  focus while open, and restores focus to the menu button. The phone tab strip and the Settings
  sub-menu are removed (the drawer replaces both); the phone "Appearance" section at the foot of
  Settings moves into the drawer.

All period-based pages reuse the existing period picker and `?period=` URL state.

## 1. Net worth over time

Two series on one chart (owner's choice):

- **Cash minus debts**: depository balances minus credit and loan balances, daily for up to the
  last 2 years. Days before the first snapshot are an **estimate**: for each depository and credit
  account, step backwards from the earliest known balance through that account's non-pending
  transactions (Plaid sign, positive = money out):
  - depository: `balance(before day d) = balance(after) + Σ amount on day d`
  - credit: `owed(before day d) = owed(after) − Σ amount on day d`
  - loan: held at its earliest known balance (loans rarely carry transactions).
  The estimate never goes back before the account's oldest stored transaction.
- **Net worth** (including investments): from snapshots only, starting with the first snapshot
  date; it grows daily.
- The estimated stretch is drawn dashed and labelled "Estimated from transactions"; a caption
  states that investments have no history before the first snapshot.
- Hidden accounts and removed banks are excluded; main currency only (others noted), as on the
  Overview.
- Range control: 3 months, 1 year, 2 years (default 1 year). Weekly points beyond 6 months
  (last day of each ISO week) to keep the series small.

API: `GET /admin/api/net-worth?range=3m|1y|2y` →
`{currency, other_currencies, first_snapshot, points: [{date, cash_minus_debts_cents,
net_worth_cents|null, estimated: bool}]}`.

## 2 & 7. Spending page (breakdown, trends, category drill-down)

`/admin/spending`, period picker (default last 3 months):

- **By category**: ranked bars of primary categories for the period (spending rules applied),
  each with share of total and **vs usual**: this period's monthly average against the average of
  the 6 full months before the period (shown as "+18% vs usual" / "−5%"; omitted when there's no
  history).
- **Monthly trend**: stacked bars of the top 6 categories (+ "Everything else") for the 12 months
  ending at the period end.
- **Year over year**: this month vs the same month last year, and year-to-date vs the same span
  last year, as two figures with the difference.

Category detail `/admin/spending/:category`:
- 24-month bar chart for that category; sub-categories (Plaid detailed) ranked for the period;
  top 10 merchants for the period; a link to Transactions filtered to the category.

API: `GET /admin/api/spending?start&end` and `GET /admin/api/spending/:category?start&end`.

## 3. Recurring

Detection over the last 13 months of non-pending transactions, grouped by merchant key
`coalesce(merchant_name, name)` and direction (outflow / inflow), per currency:

- At least 3 occurrences.
- Cadence from the median gap between consecutive dates: weekly 7±2, every 2 weeks 14±3,
  monthly 30±5, quarterly 91±10, yearly 365±20 days; at least 70% of gaps must fit the cadence.
  (Yearly needs 3 occurrences, so only 2+ years of data shows them; accept that.)
- Amounts: every occurrence within ±20% of the median amount (bills that vary more are left out).
- Active if the last occurrence is within 1.5× the cadence of today; inactive ones are listed
  under "Stopped" for 90 days after the expected date, then dropped.
- Output per item: merchant, category, cadence, typical (median) amount, monthly equivalent
  (weekly ×52/12, every 2 weeks ×26/12, quarterly /3, yearly /12), last date and amount, next
  expected date, accounts, and **price change** when the latest amount differs from the previous
  one by ≥5% and ≥$1.
- Page: total monthly cost of active outflows, list of outflows (sortable by monthly cost or next
  date), a separate "Income" list (paychecks, interest), and "Stopped".

API: `GET /admin/api/recurring`.

## 4. Investments

- **Holdings**: per holding (aggregated by security across accounts and per account on expand):
  value, cost basis, gain/loss in $ and % (blank when Plaid has no cost basis), share of
  portfolio.
- **Allocation**: by account and by security type.
- **Income and costs**: dividends, interest and fees per month for the period, with totals.
- **Contributions**: cash deposits and withdrawals per month.
- Period picker applies to the income/costs/contributions sections; holdings are point-in-time.

API: `GET /admin/api/investments?start&end`.

## 5. Merchant page

For one merchant key: total spent all time and in the last 12 months, number of transactions,
average amount, how often (median days between purchases), first and last date, a 24-month bar
chart, the accounts used, and its transactions (reusing the Transactions list, filtered by exact
merchant).

API: `GET /admin/api/merchants/:key`; the transactions endpoint gains `merchant=` (exact match on
`coalesce(merchant_name, name)`).

## 6. Worth a look (unusual activity)

Over the last 30 days of non-pending outflows (spending rules not applied — a suspicious charge
matters whatever its category):

- **Large for this merchant**: amount > 3× the merchant's median over the prior 12 months, with at
  least 3 prior transactions and amount ≥ $20.
- **New merchant**: first-ever transaction at this merchant key and amount ≥ $50.
- **Possible duplicate**: same merchant key, same amount, same account, within 2 days (excluding
  merchants detected as recurring with a weekly cadence).
- **Price increase**: a recurring charge whose latest amount went up (from #3).

Each item: date, merchant, amount, account, the reason in plain words ("3.4× your usual at Shell").
**Looks fine** dismisses it permanently: a new table `dismissed_alerts(alert_key PRIMARY KEY,
dismissed_at)`, where `alert_key` is `"<kind>:<transaction id>"`. The Overview panel shows up to
5 with a link to the full list (a section at the top of the Transactions page,
`/admin/transactions?alerts=1`).

API: `GET /admin/api/alerts`, `POST /admin/api/alerts/:key/dismiss` (CSRF-checked like other
mutations).

## Claude connector tools (read-only)

- `net_worth_history(range)` — the same series as #1, with the estimate flagged.
- `recurring_charges(include_income=false, include_stopped=false)` — #3.
- `unusual_activity(include_dismissed=false)` — #6 (dismissing stays in the admin UI).
- `investment_performance(start_date, end_date)` — #4.

Same conventions as the existing tools: money as decimal strings with money out negative,
`rules_applied` where rules apply, warnings for stale or broken connections.

## Shared rules

- Hidden accounts and removed banks never appear; pending transactions are excluded from every
  calculation (they stay visible on Transactions).
- Main currency per section with an "Amounts in X aren't included" note, as on the Overview.
- All new SQL stays SQLite + Postgres compatible; `store/dialect.py` remains the only dialect
  import. Heavy logic (backfill, recurring, alerts) lives in pure Python modules over row lists so
  it's unit-testable without a database.
- Same look: banknote palette, Schibsted Grotesk, `Figure` for headline amounts, both themes,
  360–1280px without horizontal overflow, charts with text alternatives.

## Testing

- pytest: backfill arithmetic (depository and credit signs, loan hold, cut-off at oldest
  transaction, weekly thinning), recurring detection (each cadence, tolerance edges, price change,
  stopped), alerts (each kind, thresholds, dismissal), spending trends (vs usual, YoY), merchant
  stats, investments (gain/loss with missing cost basis), every new endpoint (auth, validation,
  no Plaid calls), every new tool.
- vitest: each new page renders from a fixture with empty states; drawer open/close/focus;
  merchant links.
- Manual: deployed data, phone and desktop, both themes.
