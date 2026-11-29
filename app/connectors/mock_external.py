"""A pretend Jira, ERP or CMMS that fails on request. Like a plain create call, it does NOT
reject repeats by itself: send the same data twice and you get two records."""
from app.connectors.outbox import Rejected, Unreachable


class Crash(BaseException):
    """Stands in for the server stopping mid-call."""


class MockSystem:
    def __init__(self, prefix="JIRA"):
        self.prefix = prefix
        self.records = {}  # external_id -> {"op_id", "payload"}
        self.create_faults = []  # used one per call, in order
        self.search_down = 0  # number of searches that will fail
        self.search_lag = 0  # number of searches that miss a record that exists

    def create(self, op_id, payload):
        fault = self.create_faults.pop(0) if self.create_faults else None
        if fault == "reject":
            raise Rejected("the system refused the data")
        if fault == "lost_before_save":
            raise Unreachable("timed out")
        external_id = f"{self.prefix}-{len(self.records) + 1}"
        self.records[external_id] = {"op_id": op_id, "payload": payload}
        if fault == "lost_after_save":
            raise Unreachable("timed out")
        if fault == "crash_after_save":
            raise Crash
        return external_id

    def find(self, op_id):
        if self.search_down:
            self.search_down -= 1
            raise Unreachable("search is down")
        if self.search_lag:
            self.search_lag -= 1
            return None
        return next((i for i, r in self.records.items() if r["op_id"] == op_id), None)
