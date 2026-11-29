import re

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import config
from app.auth import USERS
from app.connectors import ticketing
from app.live_session import live_config
from app.main import app, store
from app.prompt import LANGUAGES


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "ACCESS_CODE", "secret")
    return TestClient(app)


def test_static_and_users(client):
    assert "Vaani" in client.get("/").text
    assert {u["id"] for u in client.get("/api/users").json()} == {"ravi", "meena", "guest"}


def test_audit_is_supervisor_only(client):
    ok = {"x-access-code": "secret", "x-user": "meena"}
    assert client.get("/api/audit", headers=ok).status_code == 200
    assert client.get("/api/audit", headers={**ok, "x-user": "ravi"}).status_code == 403
    assert client.get("/api/audit", headers={**ok, "x-access-code": "no"}).status_code == 403


def test_websocket_rejects_wrong_code(client):
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"user": "ravi", "code": "wrong"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


def test_live_config_builds():
    declared = live_config(USERS["ravi"]).tools[0].function_declarations
    assert {"search_knowledge", "confirm_action"} <= {d.name for d in declared}


def test_tickets_need_access_code_and_list_newest_first(client):
    ids = [ticketing.raise_ticket(store, "ravi", "P-3", title, "", "high")["ticket_id"]
           for title in ("first", "second")]
    ok = {"x-access-code": "secret", "x-user": "ravi"}
    listed = client.get("/api/tickets", headers=ok).json()
    assert [t["ticket_id"] for t in listed[:2]] == ids[::-1]
    assert listed[0]["asset_name"] == "Pump 3"
    assert client.get("/api/tickets", headers={**ok, "x-access-code": "no"}).status_code == 403
    assert client.get("/api/tickets", headers={**ok, "x-user": "nobody"}).status_code == 403


def test_every_language_in_the_menu_is_known_to_the_server():
    page = (config.ROOT / "web" / "index.html").read_text()
    menu = page.split('<select id="language">')[1].split("</select>")[0]
    assert re.findall(r'value="(\w+)"', menu) == list(LANGUAGES)
