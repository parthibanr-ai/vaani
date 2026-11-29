"""Show safe retries against a mock external system.  python -m scripts.demo_outbox"""
import uuid

from app.connectors import outbox
from app.connectors.mock_external import Crash, MockSystem
from app.store import MemoryStore

SCENARIOS = [
    ("Jira: reply lost AFTER the issue was created", "JIRA", ["lost_after_save"], 0),
    ("ERP: request lost BEFORE it arrived", "PR", ["lost_before_save"], 0),
    ("CMMS: server stops in the middle of the call", "WO", ["crash_after_save"], 0),
    ("Jira: reply lost and search is down", "JIRA", ["lost_after_save"], 99),
]


def main():
    for title, prefix, faults, search_down in SCENARIOS:
        store, system = MemoryStore(), MockSystem(prefix)
        system.create_faults, system.search_down = list(faults), search_down
        op_id = uuid.uuid4().hex
        print(f"\n{title}")
        try:
            intent = outbox.submit(store, system, op_id, {"title": "Seal leak"}, now=0)
            print(f"  first try : {intent['state']} {intent['note']}")
        except Crash:
            print("  first try : server stopped")
        for step in range(1, 7):
            for intent in outbox.retry_due(store, system, now=step * 10_000).values():
                print(f"  retry {step}   : {intent['state']} {intent['external_id']} "
                      f"{intent['note'] if intent['state'] != 'unknown' else ''}")
        final = store.get(outbox.COLLECTION, op_id)
        print(f"  RESULT    : {final['state']}, sent {final['sends']} time(s), "
              f"{len(system.records)} record(s) in the external system")


if __name__ == "__main__":
    main()
