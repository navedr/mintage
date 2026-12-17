"""All timestamps are ISO-8601 UTC strings; dates are 'YYYY-MM-DD'; money is integer cents."""

from sqlalchemy import (
    Boolean,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

metadata = MetaData()

items = Table(
    "items", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("plaid_item_id", String, nullable=False, unique=True),
    Column("institution_id", String),
    Column("institution_name", String, nullable=False),
    Column("access_token_enc", Text, nullable=False),
    Column("cursor", Text),
    Column("status", String, nullable=False, default="ok"),
    Column("error_code", String),
    Column("last_sync_at", String),
    Column("last_success_at", String),
    Column("created_at", String, nullable=False),
    Column("removed_at", String),
    Column("logo_png_b64", Text),
    Column("brand_color", String),
    Column("institution_url", String),
    Column("branding_checked_at", String),
    Column("investments", String),  # "yes" | "no" | NULL = unknown
    Column("inv_synced_through", String(10)),
)

email_accounts = Table(
    "email_accounts", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("address", String, nullable=False),
    Column("refresh_token_enc", Text),  # NULL once removed
    Column("status", String, nullable=False, default="ok"),  # ok | needs_reconnect
    Column("error_code", String),
    Column("hidden", Boolean, nullable=False, default=False),
    Column("created_at", String, nullable=False),
    Column("removed_at", String),
)

accounts = Table(
    "accounts", metadata,
    Column("plaid_account_id", String, primary_key=True),
    Column("item_id", Integer, ForeignKey("items.id"), nullable=False),
    Column("name", String, nullable=False),
    Column("official_name", String),
    Column("mask", String),
    Column("type", String),
    Column("subtype", String),
    Column("currency", String),
    Column("balance_current_cents", Integer),
    Column("balance_available_cents", Integer),
    Column("balance_limit_cents", Integer),
    Column("balances_as_of", String),
    Column("hidden", Boolean, nullable=False, default=False),
)

balance_snapshots = Table(
    "balance_snapshots", metadata,
    Column("account_id", String, ForeignKey("accounts.plaid_account_id"), primary_key=True),
    Column("date", String(10), primary_key=True),      # UTC day of the sync, YYYY-MM-DD
    Column("current_cents", Integer),
    Column("available_cents", Integer),
    Column("limit_cents", Integer),
    Column("currency", String),
    Column("captured_at", String, nullable=False),     # ISO timestamp of the sync that wrote it
)

transactions = Table(
    "transactions", metadata,
    Column("plaid_transaction_id", String, primary_key=True),
    Column("account_id", String, ForeignKey("accounts.plaid_account_id"), nullable=False),
    Column("date", String(10), nullable=False),
    Column("authorized_date", String(10)),
    Column("amount_cents", Integer, nullable=False),  # Plaid sign: positive = money out
    Column("currency", String),
    Column("name", String),
    Column("merchant_name", String),
    Column("category_primary", String),
    Column("category_detailed", String),
    Column("pending", Boolean, nullable=False, default=False),
    Column("pending_transaction_id", String),
    Column("payment_channel", String),
    Index("ix_txn_date", "date"),
    Index("ix_txn_account", "account_id"),
    Index("ix_txn_merchant", "merchant_name"),
    Index("ix_txn_category", "category_primary"),
)

sync_runs = Table(
    "sync_runs", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("item_id", Integer, ForeignKey("items.id"), nullable=False),
    Column("trigger", String, nullable=False),
    Column("started_at", String, nullable=False),
    Column("finished_at", String),
    Column("added", Integer, nullable=False, default=0),
    Column("modified", Integer, nullable=False, default=0),
    Column("removed", Integer, nullable=False, default=0),
    Column("error_code", String),
)

admin_sessions = Table(
    "admin_sessions", metadata,
    Column("id_hash", String, primary_key=True),
    Column("csrf_token", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("last_seen_at", String, nullable=False),
    Column("expires_at", String, nullable=False),
    # Added later, so nullable (init_db adds them to existing databases):
    Column("id", Integer),  # surrogate id for the devices API; NULL on rows from before
    Column("remembered", Boolean),  # unused: "Remember this device" is gone; kept for old DBs
    Column("device_name", String),  # e.g. "iPhone · Safari", never the raw User-Agent
    Column("role", String),  # "owner" or "viewer"; NULL (from before roles) is not accepted
    Column("google_email", String),  # NULL for GitHub; checked against the settings on every use
)

meta = Table(
    "meta", metadata,
    Column("key", String, primary_key=True),
    Column("value", String, nullable=False),
)

settings = Table(
    "settings", metadata,
    Column("key", String, primary_key=True),
    Column("value", Text, nullable=False),
    Column("updated_at", String, nullable=False),
)

securities = Table(
    "securities", metadata,
    Column("security_id", String, primary_key=True),
    Column("name", String),
    Column("ticker_symbol", String),
    Column("type", String),
    Column("subtype", String),
    Column("is_cash_equivalent", Boolean),
    Column("close_price", String),          # decimal text
    Column("close_price_as_of", String(10)),
    Column("currency", String),
    Column("updated_at", String, nullable=False),
)

holdings = Table(
    "holdings", metadata,
    Column("account_id", String, ForeignKey("accounts.plaid_account_id"), primary_key=True),
    Column("security_id", String, ForeignKey("securities.security_id"), primary_key=True),
    Column("quantity", String, nullable=False),        # decimal text
    Column("institution_price", String),               # decimal text
    Column("institution_price_as_of", String(10)),
    Column("institution_value_cents", Integer),
    Column("cost_basis_cents", Integer),
    Column("currency", String),
    Column("as_of", String, nullable=False),
)

investment_transactions = Table(
    "investment_transactions", metadata,
    Column("investment_transaction_id", String, primary_key=True),
    Column("account_id", String, ForeignKey("accounts.plaid_account_id"), nullable=False),
    Column("security_id", String, ForeignKey("securities.security_id")),
    Column("date", String(10), nullable=False),
    Column("name", String),
    Column("type", String),
    Column("subtype", String),
    Column("quantity", String),
    Column("price", String),
    Column("amount_cents", Integer, nullable=False),   # Plaid sign: positive = cash out
    Column("fees_cents", Integer),
    Column("currency", String),
    Column("cancel_transaction_id", String),
    Index("ix_invtxn_date", "date"),
    Index("ix_invtxn_account", "account_id"),
)

dismissed_alerts = Table(
    "dismissed_alerts", metadata,
    Column("alert_key", String, primary_key=True),     # "<kind>:<transaction id>"
    Column("dismissed_at", String, nullable=False),
)

push_devices = Table(
    "push_devices", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("session_id", Integer),  # sign-in that turned it on; the device outlives it
    Column("name", String, nullable=False),  # derived from the User-Agent, e.g. "iPhone · Safari"
    Column("endpoint", Text, nullable=False, unique=True),
    Column("keys_enc", Text, nullable=False),  # Fernet: JSON {"p256dh": ..., "auth": ...}
    Column("types", Text, nullable=False),  # JSON list of enabled notification types
    Column("created_at", String, nullable=False),
    Column("last_success_at", String),
    Column("failures", Integer, nullable=False, default=0),
    Column("disabled_reason", String),  # shown in Settings; NULL = active
    sqlite_autoincrement=True,  # a removed device's id is never reused by another
)

notifications_sent = Table(
    "notifications_sent", metadata,
    Column("key", String, primary_key=True),  # e.g. "alert:large:<txn id>", "digest:2026-W49"
    Column("type", String, nullable=False),
    Column("sent_at", String, nullable=False),
    Column("delivered", Boolean, nullable=False),  # False: baseline, muted or type turned off
)

notification_queue = Table(
    "notification_queue", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("key", String, nullable=False),
    Column("type", String, nullable=False),
    Column("payload", Text, nullable=False),  # JSON of the message
    Column("due_at", String, nullable=False),  # when quiet hours end
)
