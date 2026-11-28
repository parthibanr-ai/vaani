import asyncio

import pytest

from app import audit, auth, config
from app.knowledge.local import LocalKnowledge
from app.store import MemoryStore, seed
from app.tools import confirm
from app.tools.registry import ToolRouter

TICKET = {"asset_id": "P-3", "title": "Seal leak", "priority": "high"}


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


def router(store, user="ravi"):
    events = []

    async def emit(event):
        events.append(event)

    r = ToolRouter(store, LocalKnowledge(store), auth.USERS[user], emit)
    r.events = events
    return r


def run(coro):
    return asyncio.run(coro)


def read_back(r):
    r.gate.on_model_output()
    r.gate.on_model_turn_end()


@pytest.mark.parametrize("text", [
    "haan", "Haan, bana do.", "हाँ",
    # phrases a real session rejected
    "हां। हां, रेज कर दो।", "हां, यस।", "Yes, proceed.", "हां, प्रोसीड कर दो।", "Yes, confirmed.",
    "हां, सेव कर दो।", "हां, इसे सेव कर लो", "yes save this tip", "haan log kar do",
    "யெஸ், ப்ரொசீட் பண்ணுங்க", "हां जी", "yes please", "aama", "ஆமா", "சரி, பண்ணுங்க", "OK go ahead",
])
def test_affirmative(text):
    assert confirm.classify(text) == "yes"


@pytest.mark.parametrize("text", ["no", "nahi", "नहीं", "haan nahi", "வேண்டாம்", "don't", "don’t do it"])
def test_negative(text):
    assert confirm.classify(text) == "no"


@pytest.mark.parametrize("text", [
    "", "hmm", "theek hai but priority low karo", "yes proceed but make it low", "हां लेकिन प्रायोरिटी लो", "बना दो। हाई प्रायोरिटी।", "which pump", "bana do", "ticket",
])
def test_unclear(text):
    assert confirm.classify(text) == "unclear"


async def propose_and_answer(r, answer):
    proposal = await r.dispatch("raise_ticket", TICKET)
    read_back(r)
    r.gate.on_user_speech(answer)
    return await r.dispatch("confirm_action", {"action_id": proposal["action_id"]})


def test_ticket_written_only_after_yes(store):
    r = router(store)
    result = run(propose_and_answer(r, "Haan."))
    assert result == {"status": "done", "ticket_id": "T-2041"}
    assert list(store.all("tickets")) == ["T-2041"]


@pytest.mark.parametrize("answer", ["nahi", "what is the part number"])
def test_no_write_without_yes(store, answer):
    result = run(propose_and_answer(router(store), answer))
    assert result["status"] == "not_executed"
    assert store.all("tickets") == {}


def test_yes_before_read_back_is_ignored(store):
    r = router(store)

    async def flow():
        p = await r.dispatch("raise_ticket", TICKET)
        r.gate.on_user_speech("haan ticket bana do")  # late transcript of the request itself
        return await r.dispatch("confirm_action", {"action_id": p["action_id"]})

    assert run(flow())["reason"] == "not_read_back_yet"
    assert store.all("tickets") == {}


def test_late_transcript_is_waited_for(store):
    r = router(store)

    async def flow():
        p = await r.dispatch("raise_ticket", TICKET)
        read_back(r)
        asyncio.get_running_loop().call_later(0.1, r.gate.on_user_speech, "haan")
        return await r.dispatch("confirm_action", {"action_id": p["action_id"]})

    assert run(flow())["status"] == "done"


def test_cannot_commit_twice_or_after_expiry(store, monkeypatch):
    r = router(store)

    async def flow():
        p = await r.dispatch("raise_ticket", TICKET)
        assert (await r.confirm_by_tap(p["action_id"]))["status"] == "done"
        assert await r.confirm_by_tap(p["action_id"]) is None
        p = await r.dispatch("raise_ticket", TICKET)
        monkeypatch.setattr(confirm, "TTL_SECONDS", -1)
        assert await r.confirm_by_tap(p["action_id"]) is None

    run(flow())
    assert len(store.all("tickets")) == 1


def test_roles_and_audit(store):
    guest = router(store, "guest")
    assert run(guest.dispatch("raise_ticket", TICKET))["error"] == "permission_denied"
    ravi = router(store)
    change = {"asset_id": "P-3", "field": "status", "value": "down"}
    assert run(ravi.dispatch("update_record", change))["error"] == "permission_denied"
    assert [e["event"] for e in audit.recent(store)] == ["denied", "denied"]


@pytest.mark.parametrize("args", [
    {**TICKET, "asset_id": "P-99"}, {**TICKET, "priority": "urgent"},
    {**TICKET, "extra": "x"}, {"asset_id": "P-3"},
])
def test_bad_arguments_rejected(store, args):
    assert run(router(store).dispatch("raise_ticket", args))["error"] == "invalid_arguments"


def test_search_cites_and_admits_not_found(store):
    r = router(store)
    found = run(r.dispatch("search_knowledge", {"query_english": "Pump 3 seal leak"}))
    ids = [p["source_id"] for p in found["passages"]]
    assert "SOP-114" in ids and "T-1987" in ids
    missing = run(r.dispatch("search_knowledge", {"query_english": "canteen holiday menu"}))
    assert missing["found"] is False


def test_low_stock_flag(store):
    parts = run(router(store).dispatch("check_stock", {"part": "seal"}))["parts"]
    assert parts[0]["quantity"] == 4 and parts[0]["low_stock"]


def test_results_state_what_must_be_said(store):
    r = router(store)
    found = run(r.dispatch("search_knowledge", {"query_english": "Pump 3 seal leak"}))
    assert "T-1987" in found["must_say"]
    stock = run(r.dispatch("check_stock", {"part": "MS-45"}))
    assert "4 x MS-45" in stock["must_say"] and "LOW" in stock["must_say"]
    assert "LOW" not in run(r.dispatch("check_stock", {"part": "BR-6310"}))["must_say"]


def test_ticket_result_offers_purchase_when_stock_low(store):
    r = router(store)

    async def flow():
        await r.dispatch("check_stock", {"part": "MS-45"})
        return await propose_and_answer(r, "haan")

    assert "purchase request" in run(flow())["must_say"]


def test_unknown_part_is_not_reported_as_out_of_stock(store):
    result = run(router(store).dispatch("check_stock", {"part": "separator element"}))
    assert not result["found"] and "no stock record" in result["must_say"]


def test_saved_tip_is_searchable_by_others(store):
    r = router(store)

    async def flow():
        p = await r.dispatch("save_field_note", {
            "asset_id": "C-1", "issue": "oil mist at breather", "fix": "replace separator element"})
        await r.confirm_by_tap(p["action_id"])

    run(flow())
    result = run(router(store, "guest").dispatch(
        "search_knowledge", {"query_english": "oil mist breather"}))
    assert result["passages"][0]["type"] == "field-contributed"
    assert result["passages"][0]["author"] == "ravi"


def test_access_code_fails_closed(monkeypatch):
    monkeypatch.setattr(config, "ACCESS_CODE", "")
    assert not auth.check_access_code("")
    monkeypatch.setattr(config, "ACCESS_CODE", "secret")
    assert auth.check_access_code("secret") and not auth.check_access_code("nope")
