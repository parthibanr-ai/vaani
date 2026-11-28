"""Drives the Bridge with a fake Live session and the Gemini Enterprise provider with a fake client."""
import asyncio
import json

from google.cloud import discoveryengine_v1 as de
from google.genai import types

from app import config
from app.auth import USERS
from app.knowledge.gemini_enterprise import GeminiEnterpriseKnowledge
from app.knowledge.local import LocalKnowledge
from app.live_session import Bridge
from app.store import MemoryStore, seed
from app.tools.registry import ToolRouter


def content(**kwargs):
    return types.LiveServerMessage(server_content=types.LiveServerContent(**kwargs))


def tool_call(name, args, call_id):
    return types.LiveServerMessage(tool_call=types.LiveServerToolCall(
        function_calls=[types.FunctionCall(id=call_id, name=name, args=args)]))


class FakeSession:
    def __init__(self):
        self.responses = asyncio.Queue()

    async def send_tool_response(self, function_responses):
        await self.responses.put(function_responses)


class FakeSocket:
    def __init__(self):
        self.events = []

    async def send_text(self, text):
        self.events.append(json.loads(text))

    async def send_bytes(self, data):
        self.events.append({"type": "audio"})


def test_spoken_ticket_flow_through_bridge():
    async def flow():
        store = MemoryStore()
        seed(store)
        router = ToolRouter(store, LocalKnowledge(store), USERS["ravi"], emit=None)
        socket = FakeSocket()
        bridge = Bridge(socket, None, router)
        router.emit = bridge.emit
        bridge.session = session = FakeSession()

        await bridge._handle(content(input_transcription=types.Transcription(text="Ticket bana do")))
        await bridge._handle(tool_call(
            "raise_ticket", {"asset_id": "P-3", "title": "Seal leak", "priority": "high"}, "1"))
        proposal = (await session.responses.get()).response
        assert store.all("tickets") == {}
        await bridge._handle(content(output_transcription=types.Transcription(text="Shall I raise it?")))
        await bridge._handle(content(turn_complete=True))
        # tool call arrives before the transcript of "haan", as can happen live
        await bridge._handle(tool_call("confirm_action", {"action_id": proposal["action_id"]}, "2"))
        await bridge._handle(content(input_transcription=types.Transcription(text="Haan.")))
        done = (await session.responses.get()).response
        assert done == {"status": "done", "ticket_id": "T-2041"}
        assert [e["type"] for e in socket.events if e["type"] in ("pending", "action_result")] == [
            "pending", "action_result"]

    asyncio.run(flow())


def test_gemini_enterprise_results_become_cited_passages(monkeypatch):
    monkeypatch.setattr(config, "PROJECT", "demo")
    monkeypatch.setattr(config, "GE_ENGINE_ID", "engine")
    document = de.Document(id="abc", derived_struct_data={
        "link": "gs://bucket/SOP-114.txt", "extractive_segments": [{"content": "<b>Isolate</b> the pump"}]})

    class FakeClient:
        def search(self, request, timeout):
            return de.SearchResponse(results=[de.SearchResponse.SearchResult(document=document)])

    store = MemoryStore()
    seed(store)
    [passage] = GeminiEnterpriseKnowledge(store, client=FakeClient()).search("pump seal leak")
    assert (passage.source_id, passage.text) == ("SOP-114", "Isolate the pump")
