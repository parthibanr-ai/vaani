"""Mock ticketing system (stands in for Jira / ServiceNow)."""
import time

from app.connectors import records
from app.tools.confirm import words

STATUSES = ("open", "in_progress", "waiting_part", "resolved")
SHIFT_SECONDS = 12 * 3600


def raise_ticket(store, user_id, asset_id, title, description, priority):
    ticket_id = f"T-{store.next_number('ticket', 2041)}"
    now = time.time()
    store.put("tickets", ticket_id, {
        "asset_id": asset_id, "title": title, "description": description,
        "priority": priority, "status": "open", "created_by": user_id, "created_at": now,
        "history": [{"status": "open", "by": user_id, "at": now}],
    })
    # isolation recorded just before the ticket belongs to it
    for record_id, record in store.all("safety_records").items():
        if (not record["ticket_id"] and record["asset_id"] == asset_id
                and record["user"] == user_id and now - record["at"] < SHIFT_SECONDS):
            store.put("safety_records", record_id, {**record, "ticket_id": ticket_id})
    return {"ticket_id": ticket_id}


# words that say nothing about which fault it is
COMMON = set("a an the on at in of and is for from to with again high low medium pump compressor "
             "issue problem fault".split())


def _keywords(title):
    """Rough stems, so that leak, leaking and leakage match."""
    found = set()
    for word in words(title):
        if word in COMMON or word.isdigit():
            continue
        for ending in ("age", "ing", "s"):
            if word.endswith(ending) and len(word) - len(ending) >= 3:
                word = word[:-len(ending)]
                break
        found.add(word)
    return found


def similar_open(store, asset_id, title):
    """Unresolved tickets on this equipment that look like the same fault, oldest first.
    A word match, so it can miss a fault described in different words."""
    wanted = _keywords(title)
    found = [(doc["created_at"], ticket_id, doc["title"])
             for ticket_id, doc in store.all("tickets").items()
             if doc["asset_id"] == asset_id and doc["status"] != "resolved"
             and wanted & _keywords(doc["title"])]
    return [(ticket_id, existing) for _, ticket_id, existing in sorted(found)]


def update(store, ticket_id, **changes):
    ticket = {**store.get("tickets", ticket_id), **changes}
    store.put("tickets", ticket_id, ticket)
    return ticket


def set_status(store, user_id, ticket_id, status):
    history = store.get("tickets", ticket_id).get("history", [])
    update(store, ticket_id, status=status,
           history=[*history, {"status": status, "by": user_id, "at": time.time()}])
    return {"ticket_id": ticket_id, "ticket_status": status}


def resolve(store, user_id, ticket_id, fix):
    """Close the ticket and keep what fixed it as a tip the next person can search."""
    ticket = store.get("tickets", ticket_id)
    note = records.save_field_note(store, user_id, ticket["asset_id"],
                                   f"{ticket['title']} (ticket {ticket_id})", fix)
    set_status(store, user_id, ticket_id, "resolved")
    update(store, ticket_id, resolution=fix, resolved_by=user_id, resolved_at=time.time())
    return {"ticket_id": ticket_id, "ticket_status": "resolved", **note}


def record_safety_steps(store, user_id, asset_id, steps):
    """What the user SAYS they did. It is a record of their statement, not proof."""
    open_ids = [t["ticket_id"] for t in listing(store, asset_id=asset_id)
                if t["status"] != "resolved"]
    record_id = f"S-{store.next_number('safety', 1)}"
    store.put("safety_records", record_id, {
        "asset_id": asset_id, "steps": steps, "user": user_id, "at": time.time(),
        "ticket_id": open_ids[0] if open_ids else "",
    })
    return {"record_id": record_id}


def listing(store, created_by=None, asset_id=None, limit=50):
    """Newest first, with asset name, purchase status, safety records and photo flag."""
    assets, purchases = store.all("assets"), store.all("purchase_requests")
    safety, photos = store.all("safety_records").values(), set(store.all("photos"))
    tickets = []
    for ticket_id, doc in store.all("tickets").items():
        if created_by and doc["created_by"] != created_by:
            continue
        if asset_id and doc["asset_id"] != asset_id:
            continue
        request = purchases.get(doc.get("purchase_request_id", ""))
        tickets.append({
            "ticket_id": ticket_id, **doc,
            "asset_name": assets.get(doc["asset_id"], {}).get("name", doc["asset_id"]),
            "purchase_status": request["status"] if request else "",
            "safety": [s["steps"] for s in safety if s["ticket_id"] == ticket_id],
            "has_photo": ticket_id in photos,
        })
    return sorted(tickets, key=lambda t: t["created_at"], reverse=True)[:limit]
