"""Write once to an external system, even when a call times out or the server stops.

The rule: only an operation that has never been sent is sent without looking first. Once a call
has gone out and the answer is unknown, search by operation ID before sending again.

Not used by the voice flow yet. One worker process only: the lock does not span servers.
"""
import threading
import time

COLLECTION = "outbox"
MAX_SENDS = 3
MAX_FAILED_SEARCHES = 3
ABSENT_SEARCHES_NEEDED = 2  # a search index can lag behind a write
DELAY_SECONDS = 5  # doubles after each unsettled try
FINISHED = ("done", "failed", "needs_person")


class Rejected(Exception):
    """The external system clearly refused: nothing was written."""


class Unreachable(Exception):
    """No usable answer: the write may or may not have happened."""


_lock = threading.Lock()


def submit(store, system, op_id, payload, now=None):
    """Save the intent, then try once. Safe to call again with the same op_id."""
    with _lock:
        intent = store.get(COLLECTION, op_id)
        if intent is None:
            intent = {"payload": payload, "state": "pending", "sends": 0, "absent": 0,
                      "failed_searches": 0, "next_try": 0, "external_id": "", "note": ""}
            store.put(COLLECTION, op_id, intent)  # on record before anything leaves
        elif intent["payload"] != payload:
            raise ValueError(f"operation {op_id} was already used for different data")
        return _advance(store, system, op_id, intent, time.time() if now is None else now)


def retry_due(store, system, now=None):
    """Move every unfinished operation that is due. Run on a timer and after a restart."""
    now = time.time() if now is None else now
    with _lock:
        return {op_id: _advance(store, system, op_id, intent, now)
                for op_id, intent in store.all(COLLECTION).items()
                if intent["state"] not in FINISHED and intent["next_try"] <= now}


def _advance(store, system, op_id, intent, now):
    def save(**changes):
        intent.update(changes)
        store.put(COLLECTION, op_id, intent)
        return dict(intent)

    def later(**changes):
        tries = intent["sends"] + intent["absent"] + intent["failed_searches"]
        return save(next_try=now + DELAY_SECONDS * 2 ** min(tries, 6), **changes)

    if intent["state"] in FINISHED or intent["next_try"] > now:
        return dict(intent)

    if intent["state"] == "unknown":
        try:
            found = system.find(op_id)
        except Unreachable:
            failed = intent["failed_searches"] + 1
            if failed >= MAX_FAILED_SEARCHES:
                return save(state="needs_person", failed_searches=failed,
                            note="cannot search the external system")
            return later(failed_searches=failed)
        if found:
            return save(state="done", external_id=found, note="found by search, not sent again")
        absent = intent["absent"] + 1
        if absent < ABSENT_SEARCHES_NEEDED:
            return later(absent=absent)
        if intent["sends"] >= MAX_SENDS:
            return save(state="needs_person", absent=absent, note="sent too many times")

    # Marked unknown BEFORE the call: if the server stops now, the next run searches first.
    save(state="unknown", sends=intent["sends"] + 1, absent=0, failed_searches=0)
    try:
        external_id = system.create(op_id, intent["payload"])
    except Rejected as exc:
        return save(state="failed", note=str(exc))
    except Unreachable as exc:
        return later(note=str(exc))
    return save(state="done", external_id=external_id, note="")
