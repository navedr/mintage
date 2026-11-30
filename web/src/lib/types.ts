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
