"""Mock ticketing system (stands in for Jira / ServiceNow)."""
import time


def raise_ticket(store, user_id, asset_id, title, description, priority):
    ticket_id = f"T-{store.next_number('ticket', 2041)}"
    store.put("tickets", ticket_id, {
        "asset_id": asset_id, "title": title, "description": description,
        "priority": priority, "status": "open", "created_by": user_id, "created_at": time.time(),
    })
    return {"ticket_id": ticket_id}
