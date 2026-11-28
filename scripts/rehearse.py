"""Play WAV files turn by turn into a running Vaani server, as the browser would.

  python -m scripts.rehearse http://127.0.0.1:8001 ravi data/hi.wav data/yes.wav
  LANG_CODE=ta python -m scripts.rehearse ... data/ta.wav data/ta_ticket.wav data/ta_yes.wav
"""
import asyncio
import json
import os
import sys
import wave

import websockets

from app import config


async def main(url, user, files):
    ws_url = url.replace("http", "ws", 1) + "/ws"
    async with websockets.connect(ws_url, max_size=None) as ws:
        await ws.send(json.dumps({"user": user, "code": config.ACCESS_CODE, "language": os.getenv("LANG_CODE", "hi")}))
        assert json.loads(await ws.recv())["type"] == "ready"
        for path in files:
            with wave.open(path) as w:
                data = w.readframes(w.getnframes()) + bytes(64000)

            async def send():
                for i in range(0, len(data), 3200):
                    await ws.send(data[i:i + 3200])
                    await asyncio.sleep(0.1)

            sender = asyncio.create_task(send())
            heard, said, audio = "", "", 0
            while True:
                m = await asyncio.wait_for(ws.recv(), 60)
                if isinstance(m, bytes):
                    audio += len(m)
                    continue
                e = json.loads(m)
                if e["type"] == "transcript":
                    heard += e["text"] if e["role"] == "user" else ""
                    said += e["text"] if e["role"] == "vaani" else ""
                elif e["type"] == "sources":
                    print("  sources:", [p["source_id"] for p in e["items"]])
                elif e["type"] == "pending":
                    print("  PENDING:", e["summary"])
                elif e["type"] == "action_result":
                    print("  RESULT:", e["status"], e.get("result", ""))
                elif e["type"] == "error":
                    raise SystemExit(e["message"])
                elif e["type"] == "turn_complete" and audio and sender.done():
                    break
            print(f"> {path}\n  heard: {heard}\n  said: {said}\n  ({audio / 48000:.0f}s)")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
