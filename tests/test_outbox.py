"""One confirmed action must become one external record, whatever the network does."""
import threading

import pytest

from app.connectors import outbox
from app.connectors.mock_external import Crash, MockSystem
from app.store import MemoryStore

DATA = {"asset_id": "P-3", "title": "Seal leak"}


def settle(store, system, rounds=12):
    """Run the retry timer far enough into the future each time."""
    for i in range(1, rounds + 1):
        outbox.retry_due(store, system, now=i * 10_000)
    return store.get(outbox.COLLECTION, "op-1")


def run(*faults, **settings):
    store, system = MemoryStore(), MockSystem()
    system.create_faults = list(faults)
    for name, value in settings.items():
        setattr(system, name, value)
    first = outbox.submit(store, system, "op-1", DATA, now=0)
    return store, system, first


def test_normal_write():
    store, system, first = run()
    assert first["state"] == "done" and first["external_id"] == "JIRA-1"
    outbox.submit(store, system, "op-1", DATA, now=1)
    assert len(system.records) == 1


def test_timeout_after_the_record_was_saved_is_not_sent_again():
    store, system, first = run("lost_after_save")
    assert first["state"] == "unknown" and not first["external_id"]
    intent = settle(store, system)
    assert (intent["state"], intent["external_id"], intent["sends"]) == ("done", "JIRA-1", 1)
    assert len(system.records) == 1


def test_timeout_before_saving_is_sent_again_after_two_empty_searches():
    store, system, _ = run("lost_before_save")
    outbox.retry_due(store, system, now=10_000)
    assert system.records == {}  # one empty search is not enough
    intent = settle(store, system)
    assert (intent["state"], intent["sends"]) == ("done", 2) and len(system.records) == 1


def test_a_lagging_search_index_does_not_cause_a_second_record():
    store, system, _ = run("lost_after_save", search_lag=1)
    assert settle(store, system)["state"] == "done" and len(system.records) == 1


def test_server_stopping_mid_call_is_recovered_without_a_second_record():
    store, system = MemoryStore(), MockSystem()
    system.create_faults = ["crash_after_save"]
    with pytest.raises(Crash):
        outbox.submit(store, system, "op-1", DATA, now=0)
    assert store.get(outbox.COLLECTION, "op-1")["state"] == "unknown"
    assert settle(store, system)["external_id"] == "JIRA-1" and len(system.records) == 1


def test_clear_rejection_is_not_retried():
    store, system, first = run("reject")
    assert first["state"] == "failed"
    assert settle(store, system)["sends"] == 1 and system.records == {}


def test_search_outage_hands_over_to_a_person_without_resending():
    store, system, _ = run("lost_after_save", search_down=99)
    intent = settle(store, system)
    assert (intent["state"], intent["sends"]) == ("needs_person", 1) and len(system.records) == 1


def test_repeated_loss_stops_after_a_limit():
    store, system, _ = run(*["lost_before_save"] * 9)
    intent = settle(store, system, rounds=30)
    assert (intent["state"], intent["sends"]) == ("needs_person", outbox.MAX_SENDS)


def test_waits_before_retrying():
    store, system, _ = run("lost_after_save")
    assert outbox.retry_due(store, system, now=1) == {}


def test_simultaneous_submits_write_once():
    store, system = MemoryStore(), MockSystem()
    threads = [threading.Thread(target=outbox.submit, args=(store, system, "op-1", DATA))
               for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(system.records) == 1


def test_an_operation_id_cannot_be_reused_for_other_data():
    store, system, _ = run()
    with pytest.raises(ValueError):
        outbox.submit(store, system, "op-1", {**DATA, "title": "Other"})
