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
