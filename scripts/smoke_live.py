"""Day-1 risk test against the real Live API.

  python -m scripts.smoke_live                      # typed Ravi question
  python -m scripts.smoke_live question.wav ...     # 16 kHz mono 16-bit WAV files
"""
import asyncio
import os
import sys
import time
import wave

from google import genai
from google.genai import types

from app import auth, config
from app.knowledge import create_provider
from app.live_session import live_config
from app.store import create_store
from app.tools.registry import ToolRouter


async def send_audio(session, path):
    with wave.open(path, "rb") as w:
        assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2), \
            f"{path}: need 16 kHz mono 16-bit"
        data = w.readframes(w.getnframes())
    data += bytes(16000 * 2 * 2)  # two seconds of silence ends the turn
    for i in range(0, len(data), 3200):
        await session.send_realtime_input(audio=types.Blob(
            data=data[i:i + 3200], mime_type="audio/pcm;rate=16000"))
        await asyncio.sleep(0.1)


async def answer(session, router, call):
    # runs beside the receive loop: confirm_action waits for the transcript
    result = await router.dispatch(call.name, call.args)
    print(f"  result: {call.name} -> {result.get('status', result.get('found', result.get('error')))}")
    await session.send_tool_response(function_responses=types.FunctionResponse(
        id=call.id, name=call.name, response=result))


async def turn(session, router, started):
    pending = []
    heard, said, audio, first = "", "", 0, None
    while True:
        async for m in session.receive():
            if m.tool_call:
                for call in m.tool_call.function_calls:
                    print(f"  tool: {call.name} {call.args}")
                    pending.append(asyncio.create_task(answer(session, router, call)))
            c = m.server_content
            if not c:
                continue
            fragment = (c.input_transcription and c.input_transcription.text) or ""
            heard += fragment
            if fragment:
                router.gate.on_user_speech(fragment)
            said += (c.output_transcription and c.output_transcription.text) or ""
            for part in (c.model_turn.parts or []) if c.model_turn else []:
                if part.inline_data:
                    router.gate.on_model_output()
                    first = first or time.monotonic() - started
                    audio += len(part.inline_data.data)
            if c.turn_complete and (said or audio):
                router.gate.on_model_turn_end()
                print(f"  heard: {heard}\n  said: {said}")
                print(f"  audio: {audio / 48000:.1f}s, first audio after {first or 0:.1f}s")
                return


async def main(files):
    store = create_store()
    user = auth.USERS["ravi"]

    async def emit(_event):
        pass

    router = ToolRouter(store, create_provider(store), user, emit)
    client = genai.Client()
    print(f"model={config.LIVE_MODEL} knowledge={config.KNOWLEDGE_PROVIDER}")
    try:
        async with client.aio.live.connect(model=config.LIVE_MODEL, config=live_config(user, language=os.getenv("LANG_CODE", "hi"))) as s:
            for item in files or ["Pump 3 ka seal leak ho raha hai, kya karein?"]:
                print(f"> {item}")
                started = time.monotonic()
                if item.endswith(".wav"):
                    sender = asyncio.create_task(send_audio(s, item))
                    await asyncio.wait_for(turn(s, router, started), 60)
                    await sender
                else:
                    await s.send_realtime_input(text=item)
                    await asyncio.wait_for(turn(s, router, started), 60)
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}: {exc}")
        print("Live-capable models visible to these credentials:")
        for model in client.models.list():
            if "live" in model.name or "audio" in model.name:
                print("  ", model.name)
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
