export type ItemStatus = "ok" | "login_required" | "pending_expiration" | "error";

export interface Item {
  id: number;
  institution: string;
  status: ItemStatus;
  error_code: string | null;
  last_success_at: string | null;
  account_count: number;
  logo: string | null; // data:image/png;base64,... from the API, or null
  brand_color: string | null; // "#RRGGBB" or null
  investments: "yes" | "no" | null;
}

export interface Account {
  id: string;
  institution: string;
  name: string;
  mask: string | null;
  type: string | null;
  subtype: string | null;
  hidden: boolean;
}

export interface SyncRun {
  finished_at: string | null;
  institution: string;
  trigger: string;
  added: number;
  modified: number;
  removed: number;
  error_code: string | null;
}

/** A viewer gets only items and accounts (and no runs); the rest is for the settings pages. */
export interface Overview {
  plaid_env: string;
  slots_used: number;
  slots_cap: number;
  items: Item[];
  accounts: Account[];
  runs: SyncRun[];
}

export interface CategoryRow {
  primary: string | null;
  detailed: string;
  count: number;
  example: string | null;
  spending: boolean;
  income: boolean;
  default_spending: boolean;
  default_income: boolean;
}

export interface SettingsPayload {
  categories: CategoryRow[];
  net_refunds: boolean;
  never_count: string[];
  always_count: string[];
}

export interface SettingsUpdate {
  categories: { primary: string | null; detailed: string; spending: boolean; income: boolean }[];
  net_refunds: boolean;
  never_count: string[];
  always_count: string[];
}

export type LinkTokenRequest = { mode: "add" } | { mode: "update"; item_id: number };

export interface TxnRow {
  id: string;
  date: string; // YYYY-MM-DD
  amount_cents: number; // positive = money out
  currency: string | null;
  name: string;
  merchant_name: string | null;
  category_primary: string | null;
  category_detailed: string | null;
  pending: boolean;
  account_id: string;
  account_name: string;
  account_mask: string | null;
  institution: string;
}

export interface TxnPage {
  total: number;
  rows: TxnRow[];
}

export interface DashPeriod { start: string; end: string }
export interface CashFlowMonth { month: string; out_cents: number; in_cents: number }
export interface CashFlow {
  out_cents: number;
  in_cents: number;
  net_cents: number;
  months: CashFlowMonth[];
}
export interface TotalRow { key: string; total_cents: number; count: number }
export interface AccountFlow {
  account_id: string;
  name: string;
  mask: string | null;
  institution: string;
  out_cents: number;
  in_cents: number;
  count: number;
}
export interface CurrencyBlock {
  currency: string;
  count: number;
  cash_flow: CashFlow;
  categories: { groups: TotalRow[]; other_cents: number };
  merchants: TotalRow[];
  accounts: AccountFlow[];
}
export interface BalanceAccount {
  account_id: string;
  name: string;
  mask: string | null;
  institution: string;
  balance_cents: number;
  as_of: string | null; // when the bank last reported this balance
}
export interface BalanceGroup {
  type: string;
  kind: "asset" | "liability";
  total_cents: number;
  accounts: BalanceAccount[];
}
export interface Balances {
  currency: string;
  other_currencies: string[];
  as_of: string | null;
  assets_cents: number;
  liabilities_cents: number;
  net_worth_cents: number;
  groups: BalanceGroup[];
}
export interface Holding {
  security_id: string;
  name: string;
  ticker: string | null;
  value_cents: number;
}
export interface Portfolio {
  currency: string;
  other_currencies: string[];
  as_of: string | null;
  value_cents: number;
  holdings: Holding[];
  other_cents: number;
  by_type: { type: string; value_cents: number }[];
}
export interface Dashboard {
  period: DashPeriod;
  currencies: CurrencyBlock[];
  balances: Balances;
  portfolio: Portfolio;
}

/* ---- Insights (admin/insights_api.py + mintage/insights/*.py) ---- */

/** Accounts a recurring item or merchant was charged to, most recently used first. */
export interface AccountRef {
  account_id: string;
  name: string;
  mask: string | null;
}

export type NetWorthRange = "3m" | "1y" | "2y";
export interface NetWorthPoint {
  date: string; // YYYY-MM-DD
  cash_minus_debts_cents: number;
  net_worth_cents: number | null; // null before the first balance snapshot
  estimated: boolean;
}
export interface NetWorth {
  currency: string;
  other_currencies: string[];
  first_snapshot: string | null;
  points: NetWorthPoint[];
}

export type Cadence = "weekly" | "biweekly" | "twice_monthly" | "monthly" | "quarterly" | "yearly";
export interface RecurringItem {
  merchant: string;
  direction: "out" | "in";
  currency: string;
  category: string | null; // primary category code
  cadence: Cadence;
  typical_cents: number; // positive
  monthly_cents: number; // positive
  last_date: string;
  last_cents: number;
  previous_cents: number;
  next_date: string;
  status: "active" | "stopped";
  price_change_cents: number | null;
  accounts: AccountRef[];
  count: number;
  last_transaction_id: string;
}
export interface Recurring {
  currency: string;
  other_currencies: string[];
  monthly_out_cents: number;
  out: RecurringItem[];
  income: RecurringItem[];
  stopped: RecurringItem[];
}

export type AlertKind = "large" | "new_merchant" | "duplicate" | "price_increase";
export interface Alert {
  key: string; // "<kind>:<transaction id>"
  kind: AlertKind;
  date: string;
  merchant: string;
  amount_cents: number; // positive = money out
  currency: string;
  account_id: string;
  account_name: string;
  account_mask: string | null;
  reason: string; // a readable sentence
  dismissed: boolean;
}
export interface Alerts {
  items: Alert[];
  dismissed_count: number;
}

export interface SpendingCategory {
  key: string; // primary category code
  total_cents: number;
  share: number; // 0..1 of the period total
  usual_monthly_cents: number | null;
  vs_usual: number | null; // e.g. 0.25 = 25% above the usual monthly average
}
export interface SpendingSeries {
  key: string; // category code, or "Everything else"
  cents: number[]; // one per trend month
}
export interface YoyPair { current_cents: number; last_year_cents: number }
export interface Spending {
  currency: string;
  other_currencies: string[];
  total_cents: number;
  categories: SpendingCategory[];
  trend: { months: string[]; series: SpendingSeries[] }; // months are YYYY-MM
  yoy: { month: YoyPair; ytd: YoyPair };
}
export interface CategoryDetail {
  category: string;
  currency: string;
  other_currencies: string[];
  months: { month: string; cents: number }[];
  subcategories: TotalRow[];
  merchants: TotalRow[];
}

export interface MerchantMonth { month: string; out_cents: number; in_cents: number }
export interface Merchant {
  merchant: string;
  currency: string;
  other_currencies: string[];
  total_cents: number; // net money out
  total_12m_cents: number;
  count: number;
  average_cents: number;
  median_gap_days: number | null;
  first_date: string;
  last_date: string;
  months: MerchantMonth[];
  accounts: AccountRef[];
  category: string | null;
}

export interface InvestmentHolding {
  security_id: string;
  name: string;
  ticker: string | null;
  type: string;
  value_cents: number;
  cost_basis_cents: number | null;
  gain_cents: number | null;
  gain_pct: number | null;
  share: number;
  accounts: (AccountRef & { value_cents: number })[];
}
export interface InvestmentFigures {
  dividends_cents: number;
  interest_cents: number;
  fees_cents: number;
  deposits_cents: number;
  withdrawals_cents: number;
}
export interface Investments {
  currency: string;
  other_currencies: string[];
  as_of: string | null;
  value_cents: number;
  cost_basis_cents: number | null;
  gain_cents: number | null;
  holdings: InvestmentHolding[];
  by_account: (AccountRef & { institution: string; value_cents: number })[];
  by_type: { type: string; value_cents: number }[];
  months: ({ month: string } & InvestmentFigures)[];
  totals: InvestmentFigures;
}

export type EmailAccount = {
  id: number;
  address: string;
  status: "ok" | "needs_reconnect";
  error_code: string | null;
  hidden: boolean;
  created_at: string;
};
export type EmailAccounts = { enabled: boolean; accounts: EmailAccount[] };

export type NotifyType = "alerts" | "connection" | "bills" | "digest" | "refunds";

export type PushDevice = {
  id: number;
  name: string;
  types: NotifyType[];
  created_at: string;
  last_success_at: string | null;
  failures: number;
  disabled_reason: string | null;
  current: boolean; // this browser's own push subscription
};

export type NotificationsStatus =
  | { enabled: false }
  | { enabled: true; public_key: string; devices: PushDevice[] };

export type NotifySettings = {
  types: NotifyType[];
  bill_lead_days: 0 | 1 | 3;
  bill_time: string;
  digest_day: number; // 0 = Monday … 6 = Sunday
  digest_time: string;
  quiet_hours: { enabled: boolean; start: string; end: string };
  timezone: string | null;
  over_limit_cents: number | null;
  muted_accounts: string[];
  muted_merchants: string[];
};

export type AlertThresholds = {
  large_factor: number;
  new_merchant_min_cents: number;
  duplicate_min_cents: number;
};
export type AlertThresholdsPayload = AlertThresholds & { defaults: AlertThresholds };

/** "viewer" signed in with Google and may only look at the finance pages. */
export type Role = "owner" | "viewer";
export type SessionInfo = { csrf: string; role: Role };

export type PushSubscriptionBody = {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  types?: NotifyType[];
};
