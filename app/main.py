import asyncio
import base64
import json
import logging

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket
from fastapi.staticfiles import StaticFiles
from google import genai

from app import audit, auth, config
from app.connectors import inventory, ticketing
from app.knowledge import create_provider
from app.live_session import Bridge
from app.prompt import LANGUAGES
from app.store import create_store
from app.tools.registry import ToolRouter

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
MAX_SESSIONS = 5  # caps cost on a public URL
MAX_SESSION_SECONDS = 600  # an open microphone is billed, so sessions end themselves
MAX_PHOTO_BYTES = 500_000  # base64 of this still fits one Firestore document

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


def current_user(x_access_code: str = Header(""), x_user: str = Header("")):
    """Demo identity: the access code is checked, the chosen user is taken on trust."""
    user = auth.USERS.get(x_user)
    if not user or not auth.check_access_code(x_access_code):
        raise HTTPException(403, "Wrong access code or user")
    return user


def allowed(user, action):
    if not user.can(action):
        audit.record(store, user.id, "denied", {"tool": action})
        raise HTTPException(403, "Your role does not allow this")


def existing_ticket(ticket_id):
    ticket = store.get("tickets", ticket_id)
    if not ticket:
        raise HTTPException(404, "No such ticket")
    return ticket


def own_or_supervisor(user, ticket):
    if ticket["created_by"] != user.id and not user.can("decide_purchase"):
        raise HTTPException(403, "Not your ticket")


@app.get("/api/assets")
def assets():
    return [{"id": i, "name": a["name"]} for i, a in sorted(store.all("assets").items())]


@app.get("/api/tickets")
def tickets(user=Depends(current_user)):
    """Supervisors see everyone's tickets; others see their own."""
    mine = None if user.can("decide_purchase") else user.id
    return ticketing.listing(store, created_by=mine)


@app.post("/api/tickets/{ticket_id}/status")
def ticket_status(ticket_id: str, status: str = Body(embed=True), user=Depends(current_user)):
    allowed(user, "set_ticket_status")
    existing_ticket(ticket_id)
    if status not in ticketing.STATUSES or status == "resolved":
        raise HTTPException(422, "Unknown status; resolve a ticket with what fixed it")
    result = ticketing.set_status(store, user.id, ticket_id, status)
    audit.record(store, user.id, "executed", {"tool": "set_ticket_status", **result, "via": "screen"})
    return result


@app.post("/api/tickets/{ticket_id}/resolve")
def ticket_resolve(ticket_id: str, fix: str = Body(embed=True), user=Depends(current_user)):
    allowed(user, "resolve_ticket")
    own_or_supervisor(user, existing_ticket(ticket_id))
    fix = fix.strip()[:1000]
    if not fix:
        raise HTTPException(422, "Say what fixed it")
    if store.get("tickets", ticket_id)["status"] == "resolved":
        raise HTTPException(409, "Already resolved")
    result = ticketing.resolve(store, user.id, ticket_id, fix)
    audit.record(store, user.id, "executed", {"tool": "resolve_ticket", **result, "via": "screen"})
    return result


@app.post("/api/tickets/{ticket_id}/photo")
async def add_photo(ticket_id: str, request: Request, user=Depends(current_user)):
    allowed(user, "raise_ticket")
    own_or_supervisor(user, existing_ticket(ticket_id))
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "Photo is too large")
    if not data.startswith(b"\xff\xd8\xff"):
        raise HTTPException(415, "Send a JPEG photo")
    store.put("photos", ticket_id, {"jpeg": base64.b64encode(data).decode(), "by": user.id})
    audit.record(store, user.id, "photo_added", {"ticket_id": ticket_id, "bytes": len(data)})
    return {"ticket_id": ticket_id}


@app.get("/api/tickets/{ticket_id}/photo")
def get_photo(ticket_id: str, user=Depends(current_user)):
    own_or_supervisor(user, existing_ticket(ticket_id))
    photo = store.get("photos", ticket_id)
    if not photo:
        raise HTTPException(404, "No photo")
    return Response(base64.b64decode(photo["jpeg"]), media_type="image/jpeg",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@app.get("/api/purchases")
def purchases(user=Depends(current_user)):
    return inventory.requests(store, created_by=None if user.can("decide_purchase") else user.id)


@app.post("/api/purchases/{request_id}/decision")
def purchase_decision(request_id: str, decision: str = Body(embed=True),
                      user=Depends(current_user)):
    allowed(user, "decide_purchase")
    if decision not in inventory.DECISIONS:
        raise HTTPException(422, "Unknown decision")
    result = inventory.decide(store, user.id, request_id, decision)
    if not result:
        raise HTTPException(409, "This request cannot take that decision now")
    audit.record(store, user.id, "purchase_decision",
                 {"request_id": request_id, "decision": decision})
    return result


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
        asset_id = str(start.get("asset", ""))
        doc = store.get("assets", asset_id) if asset_id else None
        asset = {"id": asset_id, **doc} if doc else None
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
        bridge = Bridge(ws, genai.Client(), router, language, asset)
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
