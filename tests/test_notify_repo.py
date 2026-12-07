from mintage.store import notify_repo
from tests.push_fakes import add_device

NOW = "2026-11-29T12:00:00+00:00"


def test_upsert_by_endpoint_updates_instead_of_duplicating(engine, cipher):
    first = add_device(engine, cipher, types=["bills"])
    with engine.begin() as c:
        notify_repo.record_failure(c, first, reason="r", limit=5)
        again = notify_repo.upsert_device(c, endpoint="https://fcm.googleapis.com/fcm/send/device-1",
                                          keys_enc="new", name="Mac · Safari", session_id=7,
                                          now=NOW)
    assert again == first
    with engine.connect() as c:
        row = notify_repo.get_device(c, first)
        assert notify_repo.count_devices(c) == 1
    assert (row["keys_enc"], row["name"], row["session_id"], row["failures"]) == (
        "new", "Mac · Safari", 7, 0)
    assert notify_repo.device_types(row) == ["bills"]  # kept when not given


def test_new_device_gets_every_type_and_failures_disable_at_the_limit(engine, cipher):
    device = add_device(engine, cipher)
    with engine.begin() as c:
        assert notify_repo.device_types(notify_repo.get_device(c, device)) == list(
            notify_repo.TYPES)
        for n in range(1, 6):
            assert notify_repo.record_failure(c, device, reason="stopped", limit=5) == n
        assert notify_repo.active_devices(c) == []
        assert notify_repo.get_device(c, device)["disabled_reason"] == "stopped"
        notify_repo.record_success(c, device, NOW)
        assert notify_repo.get_device(c, device)["failures"] == 0
        assert notify_repo.set_types(c, device, ["digest"]) is True
        assert notify_repo.set_types(c, 999, ["digest"]) is False
        assert notify_repo.delete_device(c, device) is True
        assert notify_repo.delete_device(c, device) is False


def test_sent_keys_and_queue(engine):
    with engine.begin() as c:
        notify_repo.record_sent(c, key="conn:item:1:stale", type_="connection", now=NOW,
                                delivered=True)
        notify_repo.record_sent(c, key="conn:item:1:stale", type_="connection", now=NOW,
                                delivered=False)  # a second record of the same key is ignored
        notify_repo.record_sent(c, key="alert:large:t1", type_="alerts", now=NOW,
                                delivered=False)
        assert notify_repo.sent_keys(c, "conn:") == {"conn:item:1:stale"}
        assert notify_repo.existing_keys(c, ["alert:large:t1", "alert:large:t2"]) == {
            "alert:large:t1"}
        assert notify_repo.forget(c, {"conn:item:1:stale"}) == 1
        assert notify_repo.sent_keys(c, "conn:") == set()
        notify_repo.enqueue(c, key="k", type_="alerts", payload={"title": "t"}, due_at=NOW)
        rows = notify_repo.queued(c)
        assert [(r["key"], r["payload"]) for r in rows] == [("k", '{"title": "t"}')]
        notify_repo.delete_queued(c, [r["id"] for r in rows])
        assert notify_repo.queued(c) == []


def test_a_removed_devices_id_is_never_reused(engine, cipher):
    first = add_device(engine, cipher)
    with engine.begin() as c:
        notify_repo.delete_device(c, first)
    again = add_device(engine, cipher, endpoint="https://fcm.googleapis.com/fcm/send/device-2")
    assert again > first
