# Mintage dashboards — v1 design

Status: proposed, 2026-11-30. Builds on `2026-11-29-mintage-design.md`.

## Goal

A first **Overview** dashboard and a bank-style **Transactions** page in the admin UI, built only from data Mintage already stores, so the owner
can look at their money before connecting live banks. It also starts recording daily balance snapshots
so a later net-worth-over-time chart has history to draw from.

Non-goals for this round: running balance column, editing or re-categorising transactions, net-worth-over-time chart, custom date ranges, per-panel filters, drill-down
into transactions, saved/custom dashboards, exports.

## Page

- The Overview is the landing page: `/admin` redirects to `/admin/dashboard`. With no bank linked it
  shows one message linking to Banks instead of empty panels.
- Navigation (owner's direction): top level is **Overview** and **Transactions**; Banks, Accounts,
  Sync history and Spending rules move under **Settings**, at `/admin/settings/banks`,
  `/admin/settings/accounts`, `/admin/settings/history`, `/admin/settings/rules` (`/admin/settings`
  redirects to Banks). Desktop sidebar: Overview, Transactions, then a "Settings" heading with the four
  pages indented under it. Phone: three tabs (Overview, Transactions, Settings); the Settings pages
  show a small sub-menu of the four.
- One period picker for the whole page: **This month · Last 3 months · Last 12 months · Year to date**
  (default: Last 3 months). Ranges are computed in the browser and sent as `start`/`end` dates.
- Pending transactions are excluded everywhere (same as the `spending_summary` tool default).
- Every spending and income amount (except panel 3) uses the spending rules from Settings, exactly like the MCP tools, so the dashboard and
  Claude always agree.

## Panels

1. **Cash flow**: three figures for the period: money out, money in, net. Below them, a bar chart of
   in vs out per month for the **12 months ending at the period's end** (a one-month period would
   otherwise be a single bar).
2. **Spending breakdown**: horizontal ranked bars of spending by category (top 8 + "Everything else"),
   next to a list of the top 10 merchants with amount and transaction count.
3. **Transactions by account**: for each account, all money out and money in for the period (raw
   amounts, transfers and card payments included, so it matches the bank's own view; spending rules
   do not apply here) with the transaction count; accounts with no activity in the period are hidden.
4. **Balances now**: assets (depository + investment) vs liabilities (credit + loan), grouped by
   account type and then bank, plus a single net-worth figure. Shows each bank's "as of" time.
5. **Portfolio**: total value, top 10 holdings by value (+ "Everything else"), and a split by security
   type (equity, ETF, mutual fund, cash, …). Shows the holdings "as of" date.

Account names in panels 3 and 4 link to the Transactions page filtered to that account.

Each panel has its own empty state (e.g. "No investment accounts linked") and never blocks the others.

## Transactions page

The owner's view of transactions as their bank or card website shows them.

- Route `/admin/transactions`; second item in the navigation.
- Controls: an account picker ("All accounts", or one account grouped under its bank, e.g.
  "Chase ••1234"; hidden accounts are not offered), the same period picker as the Overview, and a search
  box (merchant or description, debounced). Filters live in the URL query (`?account=&period=&q=`) so
  links from the Overview and the browser back button work.
- List, newest first, 50 rows per page with "Load more": date; description (merchant name, with the
  bank's original text under it when it differs); category; account (only when "All accounts" is
  selected); amount, with money in and money out styled differently. Pending rows carry a "Pending" tag
  and are included. On narrow screens each row stacks into two lines.
- No running balance column (it could only be estimated).
- Empty states: no banks linked; no transactions in this period; no search matches.

`GET /admin/api/transactions?start&end&account_id&q&offset` reuses `queries.search_transactions`
(the same query behind the `search_transactions` MCP tool), with `include_pending=true` and a fixed
limit of 50. It returns the rows plus `total` for "Load more". Validation as for the dashboard
endpoint; an unknown or hidden `account_id` returns an empty list.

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

Balances and portfolio are point-in-time and ignore the period. Each reports only its main currency
(the currency most of its accounts or holdings use) and lists any others in `other_currencies` so the
page can add the same one-line note.

## Balance snapshots (recording only)

- New table `balance_snapshots(account_id, date, current_cents, available_cents, limit_cents,
  currency, captured_at)` with primary key `(account_id, date)`; it is created by `init_db` like the other
  tables and works on SQLite and Postgres through `dialect.upsert`.
- After every successful `/accounts/get` during sync, upsert one row per account for today's date (UTC);
  a later sync the same day overwrites that day's row.
- Removing a bank keeps its snapshots, exactly as its accounts and transactions are kept (a removed
  bank is marked, not deleted); like them, they are never shown.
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
- pytest: the transactions endpoint (account filter, search, paging, pending included, hidden
  accounts excluded).
- vitest: the Transactions page renders rows, pending tags and "Load more"; the Overview page renders every panel from a fixture and shows empty states.
- Manual: the deployed Sandbox data on butler.
