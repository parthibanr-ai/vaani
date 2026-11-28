import asyncio
import json
import logging

from fastapi import FastAPI, Header, HTTPException, WebSocket
from fastapi.staticfiles import StaticFiles
from google import genai

from app import audit, auth, config
from app.knowledge import create_provider
from app.live_session import Bridge
from app.prompt import LANGUAGES
from app.store import create_store
from app.tools.registry import ToolRouter

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
MAX_SESSIONS = 5  # caps cost on a public URL
MAX_SESSION_SECONDS = 600  # an open microphone is billed, so sessions end themselves

app = FastAPI(title="Vaani")
store = create_store()
knowledge = create_provider(store)
active_sessions = 0


@app.get("/api/users")
def users():
    return [{"id": u.id, "name": u.name, "role": u.role} for u in auth.USERS.values()]


@app.get("/api/audit")
def audit_log(x_access_code: str = Header(""), x_user: str = Header("")):
    user = auth.USERS.get(x_user)
    if not auth.check_access_code(x_access_code) or not user or user.role != "supervisor":
        raise HTTPException(403, "Supervisor access only")
    return audit.recent(store, 100)


@app.websocket("/ws")
async def voice(ws: WebSocket):
    global active_sessions
    await ws.accept()
    # Credentials come in the first message so they never appear in URL logs.
    try:
        start = json.loads(await ws.receive_text())
        user = auth.USERS.get(start.get("user", ""))
        language = start.get("language", "hi")
        language = language if language in LANGUAGES else "hi"
        allowed = user is not None and auth.check_access_code(start.get("code", ""))
    except Exception:
        allowed = False
    if not allowed:
        await ws.close(code=4401, reason="Wrong access code or user")
        return
    if active_sessions >= MAX_SESSIONS:
        await ws.close(code=4429, reason="Too many active sessions")
        return
    active_sessions += 1
    try:
        router = ToolRouter(store, knowledge, user, emit=None)
        bridge = Bridge(ws, genai.Client(), router, language)
        router.emit = bridge.emit
        audit.record(store, user.id, "session_start", {"model": config.LIVE_MODEL})
        try:
            await asyncio.wait_for(bridge.run(), MAX_SESSION_SECONDS)
        except asyncio.TimeoutError:
            await ws.close(code=4408, reason="Session limit reached. Start again.")
    except ValueError as exc:  # genai.Client without credentials
        await ws.close(code=1011, reason=str(exc)[:120])
    finally:
        active_sessions -= 1


app.mount("/", StaticFiles(directory=config.ROOT / "web", html=True), name="web")
