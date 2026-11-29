"""Repeats, retries and interruptions must never write twice or lose half a write."""
import asyncio

import pytest

from app import auth
from app.connectors import ticketing
from app.knowledge.local import LocalKnowledge
from app.store import MemoryStore, seed
from app.tools.registry import ToolRouter

TICKET = {"asset_id": "P-3", "title": "Seal leak", "priority": "high", "part_id": "MS-45"}


@pytest.fixture
def store():
    s = MemoryStore()
    seed(s)
    return s


def router(store, user="ravi", emit=None):
    async def quiet(_event):
        pass

    return ToolRouter(store, LocalKnowledge(store), auth.USERS[user], emit or quiet)


async def save(r, name, args):
    proposal = await r.dispatch(name, args)
    return proposal, await r.confirm_by_tap(proposal["action_id"])


def hear_yes(r):
    r.gate.on_model_output()
    r.gate.on_model_turn_end()
    r.gate.on_user_speech("haan")


def test_repeated_confirm_reports_the_first_save(store):
    async def flow():
        r = router(store)
        proposal, first = await save(r, "raise_ticket", TICKET)
        again = await r.dispatch("confirm_action", {"action_id": proposal["action_id"]})
        assert again["status"] == "done" and again["ticket_id"] == first["ticket_id"]
        assert "Nothing new" in again["message"]
        assert await r.confirm_by_tap(proposal["action_id"]) is None
        assert len(store.all("tickets")) == 1

    asyncio.run(flow())


def test_tap_and_voice_together_write_once(store):
    async def flow():
        r = router(store)
        proposal = await r.dispatch("raise_ticket", TICKET)
        hear_yes(r)
        voice = asyncio.create_task(r.dispatch("confirm_action", {"action_id": proposal["action_id"]}))
        await asyncio.sleep(0.1)  # voice is still waiting for the transcript to settle
        tapped = await r.confirm_by_tap(proposal["action_id"])
        assert (await voice)["ticket_id"] == tapped["ticket_id"]
        assert len(store.all("tickets")) == 1

    asyncio.run(flow())


def test_interruption_after_the_write_keeps_ticket_and_reorder(store):
    async def flow():
        async def drop(event):
            if event["type"] != "pending":
                raise asyncio.CancelledError  # tool call cancelled while reporting the result

        r = router(store, emit=drop)
        proposal = await r.dispatch("raise_ticket", TICKET)
        with pytest.raises(asyncio.CancelledError):
            await r.confirm_by_tap(proposal["action_id"])
        assert len(store.all("tickets")) == 1 and len(store.all("purchase_requests")) == 1
        again = await r.dispatch("confirm_action", {"action_id": proposal["action_id"]})
        assert again["status"] == "done" and again["purchase_request_id"] == "PR-301"

    asyncio.run(flow())


@pytest.mark.parametrize("title", ["Seal leak", "Pump seal leaking again", "Leakage at the seal"])
def test_similar_open_ticket_is_named_before_raising_another(store, title):
    async def flow():
        _, first = await save(router(store), "raise_ticket", TICKET)
        # a new session, as after a dropped connection or a second technician
        proposal = await router(store, "meena").dispatch("raise_ticket", {**TICKET, "title": title})
        assert first["ticket_id"] in proposal["summary"] and "already open" in proposal["summary"]
        assert first["ticket_id"] in proposal["must_say"]
        assert len(store.all("tickets")) == 1

    asyncio.run(flow())


def test_a_second_ticket_is_possible_when_asked_after_the_warning(store):
    async def flow():
        await save(router(store), "raise_ticket", TICKET)
        _, second = await save(router(store), "raise_ticket", TICKET)
        assert second["status"] == "done" and len(store.all("tickets")) == 2

    asyncio.run(flow())


@pytest.mark.parametrize("change", [{"title": "Bearing noise", "part_id": "BR-6310"}, {"asset_id": "P-1"}])
def test_other_faults_and_equipment_are_not_flagged(store, change):
    async def flow():
        await save(router(store), "raise_ticket", TICKET)
        proposal = await router(store).dispatch("raise_ticket", {**TICKET, **change})
        assert "already open" not in proposal["summary"]

    asyncio.run(flow())


def test_resolved_tickets_are_not_flagged(store):
    async def flow():
        _, first = await save(router(store), "raise_ticket", TICKET)
        ticketing.resolve(store, "ravi", first["ticket_id"], "Replaced seal")
        proposal = await router(store).dispatch("raise_ticket", TICKET)
        assert "already open" not in proposal["summary"]

    asyncio.run(flow())


def test_ticket_raised_by_someone_else_after_the_read_back_stops_the_write(store):
    async def flow():
        mine = router(store)
        proposal = await mine.dispatch("raise_ticket", TICKET)
        await save(router(store, "meena"), "raise_ticket", TICKET)
        result = await mine.confirm_by_tap(proposal["action_id"])
        assert result["status"] == "not_executed" and "T-2041" in result["reason"]
        assert len(store.all("tickets")) == 1

    asyncio.run(flow())


def test_waiting_part_request_is_named_before_asking_again(store):
    async def flow():
        args = {"part_id": "BR-6310", "quantity": 2}
        _, first = await save(router(store), "request_part", args)
        proposal = await router(store).dispatch("request_part", args)
        assert first["request_id"] in proposal["summary"]

    asyncio.run(flow())
