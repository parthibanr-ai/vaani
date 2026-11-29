"""Bridge between the browser WebSocket and a Gemini Live session."""
import asyncio
import json
import logging

from fastapi import WebSocket, WebSocketDisconnect
from google.genai import types

from app import audit, config
from app.prompt import system_instruction
from app.tools.registry import DECLARATIONS

log = logging.getLogger("vaani.live")
MAX_FAILURES = 3


def live_config(user, handle=None, language="hi", asset=None):
    return types.LiveConnectConfig(
        response_modalities=["AUDIO"],
        system_instruction=system_instruction(user, language, asset),
        tools=[types.Tool(function_declarations=DECLARATIONS)],
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        session_resumption=types.SessionResumptionConfig(handle=handle),
        context_window_compression=types.ContextWindowCompressionConfig(
            sliding_window=types.SlidingWindow()),
    )


class Bridge:
    def __init__(self, ws: WebSocket, client, router, language="hi", asset=None):
        self.ws, self.client, self.router = ws, client, router
        self.language, self.asset = language, asset
        self.session = None
        self.handle = None
        self.tool_tasks: dict[str, asyncio.Task] = {}
        self.said = ""
        self._send_lock = asyncio.Lock()

    async def emit(self, event):
        async with self._send_lock:
            await self.ws.send_text(json.dumps(event, ensure_ascii=False, default=str))

    async def run(self):
        tasks = [asyncio.create_task(self._from_browser()), asyncio.create_task(self._from_model())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except WebSocketDisconnect:
            pass
        finally:
            for task in [*tasks, *self.tool_tasks.values()]:
                task.cancel()

    async def _from_browser(self):
        while True:
            message = await self.ws.receive()
            if message["type"] == "websocket.disconnect":
                return
            try:
                if message.get("bytes"):
                    if self.session:
                        await self.session.send_realtime_input(audio=types.Blob(
                            data=message["bytes"], mime_type="audio/pcm;rate=16000"))
                elif message.get("text"):
                    await self._control(json.loads(message["text"]))
            except json.JSONDecodeError:
                continue
            except Exception:  # a dropped model connection must not end the browser session
                log.warning("could not forward browser message", exc_info=True)

    async def _control(self, data):
        kind = data.get("type")
        if kind == "confirm":
            result = await self.router.confirm_by_tap(data.get("action_id", ""))
            if result and self.session:
                await self.session.send_realtime_input(
                    text=f"[App notice] The user tapped Confirm. Result: {json.dumps(result)}")
        elif kind == "cancel":
            result = await self.router.cancel(data.get("action_id", ""))
            if result["status"] == "cancelled" and self.session:
                await self.session.send_realtime_input(
                    text="[App notice] The user tapped Cancel. Nothing was written.")
        elif kind == "asset":
            asset_id = str(data.get("id", ""))
            doc = self.router.store.get("assets", asset_id) if asset_id else None
            self.asset = {"id": asset_id, **doc} if doc else None
            if self.asset and self.session:
                await self.session.send_realtime_input(
                    text=f"[App notice] The user selected {doc['name']} ({asset_id}). If they do "
                         "not name equipment, they mean this one. Acknowledge in a few words.")
        elif kind == "text" and self.session:
            text = str(data.get("text", "")).strip()[:1000]
            if text:
                await self.session.send_realtime_input(text=text)
                audit.record(self.router.store, self.router.user.id, "utterance",
                             {"text": text, "via": "tap"})

    async def _from_model(self):
        failures = 0
        while True:
            try:
                async with self.client.aio.live.connect(
                        model=config.LIVE_MODEL,
                        config=live_config(self.router.user, self.handle, self.language,
                                           self.asset)) as session:
                    self.session = session
                    await self.emit({"type": "ready"})
                    reconnect = False
                    while not reconnect:
                        async for message in session.receive():
                            failures = 0
                            if await self._handle(message):
                                reconnect = True
                                break
            except WebSocketDisconnect:
                raise
            except Exception as exc:
                failures += 1
                log.warning("live session error: %s", exc, exc_info=True)
                if failures >= MAX_FAILURES:
                    await self.emit({"type": "error",
                                     "message": "Voice service unavailable. Check server logs."})
                    return
                await asyncio.sleep(failures)
            finally:
                self.session = None

    async def _handle(self, message) -> bool:
        """Process one server message. Returns True when we should reconnect."""
        update = message.session_resumption_update
        if update and update.resumable and update.new_handle:
            self.handle = update.new_handle
        if message.tool_call:
            for call in message.tool_call.function_calls:
                self.tool_tasks[call.id] = asyncio.create_task(self._run_tool(call))
        if message.tool_call_cancellation:
            for call_id in message.tool_call_cancellation.ids or []:
                task = self.tool_tasks.pop(call_id, None)
                if task:
                    task.cancel()
        content = message.server_content
        if content:
            await self._content(content)
        return bool(message.go_away and self.handle)

    async def _content(self, content):
        gate = self.router.gate
        if content.interrupted:
            gate.on_model_turn_end()
            await self.emit({"type": "interrupted"})
        heard = content.input_transcription
        if heard and heard.text:
            self.said += heard.text
            gate.on_user_speech(heard.text)
            await self.emit({"type": "transcript", "role": "user", "text": heard.text})
        spoken = content.output_transcription
        if spoken and spoken.text:
            gate.on_model_output()
            await self.emit({"type": "transcript", "role": "vaani", "text": spoken.text})
        for part in (content.model_turn.parts or []) if content.model_turn else []:
            if part.inline_data and part.inline_data.data:
                gate.on_model_output()
                async with self._send_lock:
                    await self.ws.send_bytes(part.inline_data.data)
        if content.turn_complete:
            gate.on_model_turn_end()
            if self.said.strip():
                audit.record(self.router.store, self.router.user.id, "utterance",
                             {"text": self.said.strip()})
                self.said = ""
            await self.emit({"type": "turn_complete"})

    async def _run_tool(self, call):
        try:
            result = await self.router.dispatch(call.name, call.args)
        except Exception:
            log.exception("tool %s failed", call.name)
            result = {"error": "tool_failed", "message": "Say the system is unavailable."}
        finally:
            self.tool_tasks.pop(call.id, None)
        if self.session:
            await self.session.send_tool_response(function_responses=types.FunctionResponse(
                id=call.id, name=call.name, response=result))
