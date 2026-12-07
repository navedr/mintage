from sqlalchemy import inspect


def columns(engine, table):
    return {c["name"] for c in inspect(engine).get_columns(table)}


def test_notification_tables_exist(engine):
    assert columns(engine, "push_devices") == {
        "id", "session_id", "name", "endpoint", "keys_enc", "types", "created_at",
        "last_success_at", "failures", "disabled_reason"}
    assert columns(engine, "notifications_sent") == {"key", "type", "sent_at", "delivered"}
    assert columns(engine, "notification_queue") == {"id", "key", "type", "payload", "due_at"}
