"""Purchase approval, ticket lifecycle and the other field workflows."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from app import audit, auth, config, main
from app.connectors import inventory, ticketing
from app.knowledge.local import LocalKnowledge
from app.store import MemoryStore, seed
from app.tools import confirm
from app.tools.registry import ToolRouter

TICKET = {"asset_id": "P-3", "title": "Seal leak", "priority": "high", "part_id": "MS-45"}


@pytest.fixture
def store(monkeypatch):
    s = MemoryStore()
    seed(s)
    monkeypatch.setattr(main, "store", s)
    return s


@pytest.fixture
def client(monkeypatch, store):
    monkeypatch.setattr(config, "ACCESS_CODE", "secret")
    return TestClient(main.app)


def as_user(user):
    return {"x-access-code": "secret", "x-user": user}


def router(store, user="ravi"):
    events = []

    async def emit(event):
        events.append(event)

    r = ToolRouter(store, LocalKnowledge(store), auth.USERS[user], emit)
    r.events = events
    return r


def do(r, name, args):
    """Propose by voice, then confirm by tap."""
    async def flow():
        proposal = await r.dispatch(name, args)
        assert proposal["status"] == "needs_confirmation", proposal
        return await r.confirm_by_tap(proposal["action_id"])

    return asyncio.run(flow())


def call(r, name, args):
    return asyncio.run(r.dispatch(name, args))


def test_low_stock_ticket_sends_one_request_for_approval(store):
    r = router(store)
    first = do(r, "raise_ticket", TICKET)
    assert first["purchase_request_id"] == "PR-301"
    assert "sent to Meena for approval" in first["must_say"]
    request = store.get("purchase_requests", "PR-301")
    assert (request["quantity"], request["status"], request["source"]) == (6, "pending_approval", "system")
    second = do(r, "raise_ticket", {**TICKET, "asset_id": "P-1"})
    assert second["purchase_request_id"] == "PR-301" and "already" in second["must_say"]
    assert list(store.all("purchase_requests")) == ["PR-301"]
    assert store.get("tickets", first["ticket_id"])["status"] == "open"  # 4 left: the job goes ahead


def test_asking_about_stock_creates_nothing(store):
    result = call(router(store), "check_stock", {"part": "MS-45"})
    assert "Do not offer to buy" in result["must_say"]
    assert store.all("purchase_requests") == {}


def test_part_seen_low_is_used_only_if_it_fits_the_equipment(store):
    r = router(store)
    call(r, "check_stock", {"part": "AF-09"})  # compressor filter
    no_part = {k: v for k, v in TICKET.items() if k != "part_id"}
    assert "purchase_request_id" not in do(r, "raise_ticket", no_part)
    call(r, "check_stock", {"part": "MS-45"})
    assert do(r, "raise_ticket", no_part)["purchase_request_id"] == "PR-301"


def test_out_of_stock_waits_for_part_until_received(store):
    store.put("stock", "MS-45", {**store.get("stock", "MS-45"), "quantity": 0})
    ticket_id = do(router(store), "raise_ticket", TICKET)["ticket_id"]
    assert store.get("tickets", ticket_id)["status"] == "waiting_part"
    assert store.get("purchase_requests", "PR-301")["urgent"]
    assert inventory.decide(store, "meena", "PR-301", "received") is None  # not approved yet
    assert inventory.decide(store, "meena", "PR-301", "approve")["status"] == "approved"
    inventory.decide(store, "meena", "PR-301", "received")
    assert store.get("tickets", ticket_id)["status"] == "open"
    assert store.get("stock", "MS-45")["quantity"] == 10


def test_only_a_supervisor_can_approve_and_never_by_voice(store, client):
    do(router(store), "raise_ticket", TICKET)
    url = "/api/purchases/PR-301/decision"
    for user in ("ravi", "guest"):
        assert client.post(url, json={"decision": "approve"}, headers=as_user(user)).status_code == 403
    assert call(router(store, "meena"), "decide_purchase", {})["error"].startswith("unknown tool")
    assert client.post(url, json={"decision": "approve"}, headers=as_user("meena")).status_code == 200
    assert client.post(url, json={"decision": "reject"}, headers=as_user("meena")).status_code == 409
    [ticket] = client.get("/api/tickets", headers=as_user("ravi")).json()
    assert ticket["purchase_status"] == "approved"  # the technician sees the outcome


def test_technician_can_ask_for_parts(store):
    result = do(router(store), "request_part", {"part_id": "BR-6310", "quantity": 2})
    assert result["sent_to"] == "Meena" and "not ordered yet" in result["must_say"]
    assert store.get("purchase_requests", result["request_id"])["status"] == "pending_approval"


def test_resolving_a_ticket_teaches_the_next_search(store):
    r = router(store)
    ticket_id = do(r, "raise_ticket", {"asset_id": "C-1", "title": "Oil mist at breather",
                                       "priority": "low"})["ticket_id"]
    do(r, "resolve_ticket", {"ticket_id": ticket_id, "fix": "Replaced separator element"})
    found = call(router(store, "guest"), "search_knowledge", {"query_english": "oil mist breather"})
    assert "Replaced separator element" in found["passages"][0]["text"]
    again = call(r, "resolve_ticket", {"ticket_id": ticket_id, "fix": "x"})
    assert "already resolved" in again["message"]
    assert "unknown ticket" in call(r, "resolve_ticket", {"ticket_id": "T-1", "fix": "x"})["message"]


def test_ticket_visibility_and_screen_permissions(store, client):
    mine = do(router(store), "raise_ticket", TICKET)["ticket_id"]
    theirs = do(router(store, "meena"), "raise_ticket", {**TICKET, "asset_id": "P-1"})["ticket_id"]
    listed = lambda user: {t["ticket_id"] for t in client.get("/api/tickets", headers=as_user(user)).json()}
    assert listed("ravi") == {mine} and listed("meena") == {mine, theirs} and listed("guest") == set()
    post = lambda user, ticket, what, body: client.post(
        f"/api/tickets/{ticket}/{what}", json=body, headers=as_user(user)).status_code
    assert post("ravi", mine, "status", {"status": "in_progress"}) == 403
    assert post("meena", mine, "status", {"status": "in_progress"}) == 200
    assert post("meena", mine, "status", {"status": "resolved"}) == 422
    assert post("ravi", theirs, "resolve", {"fix": "done"}) == 403
    assert post("ravi", mine, "resolve", {"fix": "  "}) == 422
    assert post("ravi", mine, "resolve", {"fix": "Replaced seal"}) == 200
    assert post("ravi", mine, "resolve", {"fix": "again"}) == 409


def test_photo_upload_is_checked(store, client):
    ticket_id = do(router(store), "raise_ticket", TICKET)["ticket_id"]
    url, jpeg = f"/api/tickets/{ticket_id}/photo", b"\xff\xd8\xff" + b"0" * 100
    assert client.post(url, content=jpeg, headers=as_user("guest")).status_code == 403
    assert client.post(url, content=b"<svg/>", headers=as_user("ravi")).status_code == 415
    assert client.post(url, content=jpeg + b"0" * 500_000, headers=as_user("ravi")).status_code == 413
    assert client.post(url, content=jpeg, headers=as_user("ravi")).status_code == 200
    assert client.get(url, headers=as_user("ravi")).content == jpeg
    assert client.get(url, headers=as_user("guest")).status_code == 403


def test_safety_steps_attach_to_the_ticket(store):
    r = router(store)
    do(r, "record_safety_steps", {"asset_id": "P-3", "steps": "LOTO applied"})  # before the ticket
    ticket_id = do(r, "raise_ticket", TICKET)["ticket_id"]
    do(r, "record_safety_steps", {"asset_id": "P-3", "steps": "Pressure zero"})  # after it
    [ticket] = ticketing.listing(store)
    assert ticket["ticket_id"] == ticket_id
    assert sorted(ticket["safety"]) == ["LOTO applied", "Pressure zero"]
    assert "denied" in [e["event"] for e in (call(router(store, "guest"), "record_safety_steps",
                        {"asset_id": "P-3", "steps": "x"}), audit.recent(store))[1]]


def test_status_lookup_and_shift_summary(store):
    r = router(store)
    ticket_id = do(r, "raise_ticket", TICKET)["ticket_id"]
    mine = call(r, "list_tickets", {"scope": "mine"})
    assert mine["tickets"][0]["status"] == "open" and mine["tickets"][0]["purchase_status"]
    assert not call(router(store, "guest"), "list_tickets", {"scope": "mine"})["found"]
    do(r, "log_fault", {"asset_id": "P-3", "symptom": "drip", "severity": "low"})
    summary = call(r, "shift_summary", {})
    assert summary["open_tickets"][0]["ticket_id"] == ticket_id
    assert summary["faults_logged_last_12h"] and summary["purchases_outstanding"]


def test_seed_adds_new_fields_without_overwriting():
    s = MemoryStore()
    s.put("stock", "MS-45", {"quantity": 99})
    seed(s)
    part = s.get("stock", "MS-45")
    assert part["quantity"] == 99 and part["fits"] == ["P-1", "P-2", "P-3"]


@pytest.mark.parametrize("text,verdict", [
    ("yes close it", "yes"), ("हां, क्लोज़ कर दो", "yes"), ("ஆமா, க்ளோஸ் பண்ணுங்க", "yes"),
    ("close it", "unclear"), ("हां, बंद करो", "unclear"),
])
def test_closing_words(text, verdict):
    assert confirm.classify(text) == verdict


def test_older_submitted_request_counts_as_outstanding(store):
    store.put("purchase_requests", "PR-300", {"part_id": "MS-45", "quantity": 2, "status": "submitted"})
    assert do(router(store), "raise_ticket", TICKET)["purchase_request_id"] == "PR-300"
    assert list(store.all("purchase_requests")) == ["PR-300"]
