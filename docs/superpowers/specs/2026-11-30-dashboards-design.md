# Mintage dashboards — v1 design

Status: proposed, 2026-11-30. Builds on `2026-11-29-mintage-design.md`.

## Goal

A first **Overview** dashboard in the admin UI, built only from data Mintage already stores, so the owner
can look at their money before connecting live banks. It also starts recording daily balance snapshots
so a later net-worth-over-time chart has history to draw from.

Non-goals for this round: net-worth-over-time chart, custom date ranges, per-panel filters, drill-down
into transactions, saved/custom dashboards, exports.

## Page

- Route `/admin/dashboard`. The sidebar's disabled "Dashboards" slot becomes a working link labelled
  "Overview" (it stays the first item).
- Landing: `/admin` opens the Overview when at least one bank is linked; with no banks it opens Banks,
  as today.
- One period picker for the whole page: **This month · Last 3 months · Last 12 months · Year to date**
  (default: Last 3 months). Ranges are computed in the browser and sent as `start`/`end` dates.
- Pending transactions are excluded everywhere (same as the `spending_summary` tool default).
- Every amount uses the spending rules from Settings, exactly like the MCP tools, so the dashboard and
  Claude always agree.

## Panels

1. **Cash flow**: three figures for the period: money out, money in, net. Below them, a bar chart of
   in vs out per month for the **12 months ending at the period's end** (a one-month period would
   otherwise be a single bar).
2. **Spending breakdown**: horizontal ranked bars of spending by category (top 8 + "Everything else"),
   next to a list of the top 10 merchants with amount and transaction count.
3. **Transactions by account**: for each account, money out and money in for the period, with the
   transaction count; accounts with no activity in the period are hidden.
4. **Balances now**: assets (depository + investment) vs liabilities (credit + loan), grouped by
   account type and then bank, plus a single net-worth figure. Shows each bank's "as of" time.
5. **Portfolio**: total value, top 10 holdings by value (+ "Everything else"), and a split by security
   type (equity, ETF, mutual fund, cash, …). Shows the holdings "as of" date.

Each panel has its own empty state (e.g. "No investment accounts linked") and never blocks the others.

## Currency

The response is grouped by currency. The page shows the currency with the most transactions (USD for
the owner) and adds a one-line note when amounts in other currencies were left out. No FX conversion.

## API

`GET /admin/api/dashboard?start=YYYY-MM-DD&end=YYYY-MM-DD` behind the existing admin session and
`api_guard`. It is read-only, calls no Plaid endpoint, and reuses `queries.summarize`,
`visible_accounts` and `holding_rows`. Validation: both dates required, `start <= end`, and a range of
at most 5 years; otherwise 400.

Response (amounts are integer cents, money out positive within "out" fields):

```json
{
  "period": {"start": "...", "end": "..."},
  "currencies": [{
    "currency": "USD",
    "cash_flow": {"out_cents": 0, "in_cents": 0, "net_cents": 0,
                  "months": [{"month": "2026-09", "out_cents": 0, "in_cents": 0}]},
    "categories": {"groups": [{"key": "FOOD_AND_DRINK", "total_cents": 0, "count": 0}],
                   "other_cents": 0},
    "merchants": [{"key": "...", "total_cents": 0, "count": 0}],
    "accounts": [{"account_id": "...", "name": "...", "mask": "...", "institution": "...",
                  "out_cents": 0, "in_cents": 0, "count": 0}]
  }],
  "balances": {"as_of": "...", "assets_cents": 0, "liabilities_cents": 0, "net_worth_cents": 0,
               "groups": [{"type": "depository", "total_cents": 0,
                           "accounts": [{"name": "...", "institution": "...", "balance_cents": 0}]}]},
  "portfolio": {"as_of": "...", "value_cents": 0,
                "holdings": [{"name": "...", "ticker": "...", "value_cents": 0}], "other_cents": 0,
                "by_type": [{"type": "etf", "value_cents": 0}]}
}
```

Balances and portfolio are point-in-time and ignore the period. Their totals are per currency
internally; v1 reports the main currency and notes any others the same way.

## Balance snapshots (recording only)

- New table `balance_snapshots(account_id, date, current_cents, available_cents, limit_cents,
  currency, captured_at)` with primary key `(account_id, date)`; it is created by `init_db` like the other
  tables and works on SQLite and Postgres through `dialect.upsert`.
- After every successful `/accounts/get` during sync, upsert one row per account for today's date (UTC);
  a later sync the same day overwrites that day's row.
- Removing a bank deletes its snapshots along with its accounts.
- Nothing reads it yet; it exists so a future chart has history.

## Front end

- Recharts through shadcn's `chart` component (the shadcn chart wrapper is built on Recharts).
- Styled in the existing banknote palette and type (Schibsted Grotesk; Gloock for the big figures),
  built with the frontend-design skill. Charts work at 390px wide (stacked panels) and in both themes.
- Data comes from one TanStack Query keyed by the period.

## Testing

- pytest: the dashboard endpoint (rules applied, pending excluded, 12-month window, other-currency
  grouping, empty DB, date validation, auth required) and snapshot recording (insert, same-day
  overwrite, cascade on bank removal).
- vitest: the Overview page renders every panel from a fixture and shows empty states.
- Manual: the deployed Sandbox data on butler.
