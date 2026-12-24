import asyncio
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from telegram import Chat, Message, Update

from prayer_reminder import db, sender
from prayer_reminder.bot import PerChatProcessor

TIMES = [("Dzuhur", "11:55"), ("Ashar", "15:22")]
DUE = datetime(2026, 12, 24, 4, 55, 1, tzinfo=UTC)  # 11:55 WIB


@pytest.fixture
def store(monkeypatch):
    """A stand-in for the database that counts what is read."""
    s = SimpleNamespace(subscribers=[(1, 10), (2, 10), (3, 20)], version=(1,), handled=set(), reads=[])

    def read(name, value):
        def fn(_conn, *args):
            s.reads.append(name)
            return value(*args)
        monkeypatch.setattr(db, name, fn)
    region = {"zona_kode": "WIB", "timezone": "Asia/Jakarta"}
    read("subscribers_version", lambda: s.version)
    read("active_subscriptions", lambda: s.subscribers)
    read("all_rules", dict)
    read("get_regions", lambda ids: {w: {**region, "label": f"D{w}"} for w in ids if w != 99})
    read("times_for_days", lambda ids, days: {(w, d): TIMES for w in ids for d in days})
    read("handled_since", lambda _since: s.handled)
    read("due_nightly", lambda _hour, limit: [
        {"chat_id": c, "wilayah_id": w, "besok": date(2026, 12, 25), "scheduled_for": DUE} for c, w in s.nightly][:limit])
    s.nightly = []
    s.pool = SimpleNamespace(connection=lambda: nullcontext(None))
    return s


def load(store, data, now=DUE):
    store.reads.clear()
    return [(m["chat_id"], m["kind"], m["ref"]) for m in sender._load_due(store.pool, data, now)]


def test_a_normal_minute_reads_almost_nothing(store):
    data = sender.SenderData()
    assert load(store, data) == [(c, "reminder_start", "2026-12-24:Dzuhur") for c in (1, 2, 3)]
    assert load(store, data, DUE + timedelta(minutes=10)) == []
    assert store.reads == ["subscribers_version", "due_nightly"]


def test_subscribers_are_read_again_when_one_changes(store):
    data = sender.SenderData()
    load(store, data)
    store.subscribers, store.version = [(1, 10), (4, 30)], (2,)
    assert [chat for chat, *_ in load(store, data)] == [1, 4]


def test_already_sent_reminders_are_left_out(store):
    store.handled = {(1, "reminder_start", "2026-12-24:Dzuhur")}
    assert [chat for chat, *_ in load(store, sender.SenderData())] == [2, 3]


def test_an_unknown_district_does_not_stop_the_others(store):
    store.subscribers = [(1, 99), (2, 10)]
    assert [chat for chat, *_ in load(store, sender.SenderData())] == [2]


def test_reminders_go_first_and_nightly_messages_fill_the_run(store, monkeypatch):
    monkeypatch.setattr(sender, "PER_RUN", 5)
    store.nightly = [(c, 10) for c in range(100, 110)]
    kinds = [kind for _chat, kind, _ref in load(store, sender.SenderData())]
    assert kinds == ["reminder_start"] * 3 + ["nightly_schedule"] * 2


def test_batches_keep_the_order_of_each_chat():
    messages = [{"chat_id": c, "n": n} for n, c in enumerate([1, 1, 2, 3, 1])]
    assert [[m["n"] for m in b] for b in sender.batches(messages, 2)] == [[0, 2], [1, 3], [4]]


def test_chats_do_not_wait_for_each_other_but_one_chat_keeps_its_order():
    done = []

    async def handle(name, seconds):
        await asyncio.sleep(seconds)
        done.append(name)

    async def run():
        processor = PerChatProcessor()

        def update(chat_id):
            return Update(1, message=Message(1, DUE, Chat(chat_id, "private")))
        await asyncio.gather(processor.process_update(update(1), handle("slow", .05)),
                             processor.process_update(update(1), handle("after slow", 0)),
                             processor.process_update(update(2), handle("other chat", 0)))
    asyncio.run(run())
    assert done == ["other chat", "slow", "after slow"]
