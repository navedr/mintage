from mintage.store import email_repo

NOW = "2026-12-02T00:00:00+00:00"


def test_upsert_inserts_then_replaces_token(engine):
    with engine.begin() as c:
        first = email_repo.upsert_account(c, address="Me@Example.com", refresh_token_enc="t1",
                                          now=NOW)
        email_repo.set_status(c, first, "needs_reconnect", "invalid_grant")
        again = email_repo.upsert_account(c, address="me@example.com", refresh_token_enc="t2",
                                          now=NOW)
    assert again == first
    with engine.connect() as c:
        row = email_repo.get_active(c, first)
    assert row["address"] == "me@example.com" and row["refresh_token_enc"] == "t2"
    assert row["status"] == "ok" and row["error_code"] is None


def test_hidden_and_removed_accounts(engine):
    with engine.begin() as c:
        a = email_repo.upsert_account(c, address="a@example.com", refresh_token_enc="ta", now=NOW)
        b = email_repo.upsert_account(c, address="b@example.com", refresh_token_enc="tb", now=NOW)
        d = email_repo.upsert_account(c, address="d@example.com", refresh_token_enc="td", now=NOW)
        assert email_repo.set_hidden(c, b, True) is True
        assert email_repo.set_hidden(c, 999, True) is False
        email_repo.mark_removed(c, d, NOW)
    with engine.connect() as c:
        assert [r["id"] for r in email_repo.active_accounts(c)] == [a, b]
        assert [r["id"] for r in email_repo.visible_accounts(c)] == [a]
        assert email_repo.get_active(c, d) is None
    with engine.begin() as c:  # a removed address can be connected again as a new row
        again = email_repo.upsert_account(c, address="d@example.com", refresh_token_enc="t",
                                          now=NOW)
    assert again != d


def test_removed_account_loses_its_token(engine):
    from sqlalchemy import select

    from mintage.store.schema import email_accounts
    with engine.begin() as c:
        a = email_repo.upsert_account(c, address="a@example.com", refresh_token_enc="ta", now=NOW)
        email_repo.mark_removed(c, a, NOW)
    with engine.connect() as c:
        row = c.execute(select(email_accounts).where(email_accounts.c.id == a)).mappings().one()
    assert row["refresh_token_enc"] is None and row["removed_at"] == NOW
