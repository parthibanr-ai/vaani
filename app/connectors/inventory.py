"""Mock inventory and purchasing (stands in for an ERP)."""
import time

from app.connectors import ticketing

# ordered or about to be: do not order again ("submitted" is how older records say pending)
OUTSTANDING = ("pending_approval", "submitted", "approved")
DECISIONS = {"approve": ("pending_approval", "approved"),
             "reject": ("pending_approval", "rejected"),
             "received": ("approved", "received")}


def check_stock(store, query):
    q = query.strip().lower()
    words = [w for w in q.replace(",", " ").split() if len(w) > 2]
    matches = []
    for part_id, part in store.all("stock").items():
        name = part["name"].lower()
        if q == part_id.lower() or (words and all(w in name for w in words)):
            matches.append({"part_id": part_id, **part,
                            "low_stock": part["quantity"] < part["reorder_level"]})
    return matches


def fits(store, part_id, asset_id):
    part = store.get("stock", part_id) or {}
    return asset_id in part.get("fits", [asset_id])


def outstanding_request(store, part_id):
    for request_id, request in store.all("purchase_requests").items():
        if request["part_id"] == part_id and request["status"] in OUTSTANDING:
            status = request["status"].replace("submitted", "pending_approval")
            return {"request_id": request_id, **request, "status": status}
    return None


def create_purchase_request(store, user_id, part_id, quantity, approver,
                            source="technician", ticket_id=""):
    request_id = f"PR-{store.next_number('purchase', 301)}"
    part = store.get("stock", part_id)
    store.put("purchase_requests", request_id, {
        "part_id": part_id, "quantity": quantity, "status": "pending_approval",
        "created_by": user_id, "created_at": time.time(), "approver": approver,
        "source": source, "ticket_id": ticket_id, "urgent": part["quantity"] == 0,
    })
    return {"request_id": request_id}


def reorder_for_ticket(store, user_id, ticket_id, part_id, approver):
    """Fixed rule, no model involved: low stock raises one request that a person must approve."""
    part = store.get("stock", part_id)
    if part["quantity"] >= part["reorder_level"]:
        return None
    request = outstanding_request(store, part_id)
    created = request is None
    if created:
        quantity = 2 * part["reorder_level"] - part["quantity"]  # top up to twice the level
        request_id = create_purchase_request(store, user_id, part_id, quantity, approver,
                                             "system", ticket_id)["request_id"]
        request = {"request_id": request_id, **store.get("purchase_requests", request_id)}
    ticketing.update(store, ticket_id, part_id=part_id,
                     purchase_request_id=request["request_id"])
    if part["quantity"] == 0:
        ticketing.set_status(store, user_id, ticket_id, "waiting_part")
    return {**request, "created": created, "out_of_stock": part["quantity"] == 0}


def decide(store, user_id, request_id, decision):
    """Return the updated request, or None if it is not in a state that allows this decision."""
    request = store.get("purchase_requests", request_id)
    required, new_status = DECISIONS[decision]
    current = request and request["status"].replace("submitted", "pending_approval")
    if current != required:
        return None
    request.update(status=new_status, decided_by=user_id, decided_at=time.time())
    store.put("purchase_requests", request_id, request)
    if new_status == "received":
        part = store.get("stock", request["part_id"])
        part["quantity"] += request["quantity"]
        store.put("stock", request["part_id"], part)
        for ticket in ticketing.listing(store):
            if ticket["status"] == "waiting_part" and ticket.get("part_id") == request["part_id"]:
                ticketing.set_status(store, user_id, ticket["ticket_id"], "open")
    return {"request_id": request_id, **request}


def requests(store, created_by=None, limit=50):
    stock = store.all("stock")
    found = [{"request_id": request_id, **doc,
              "part_name": stock.get(doc["part_id"], {}).get("name", doc["part_id"])}
             for request_id, doc in store.all("purchase_requests").items()
             if not created_by or doc["created_by"] == created_by]
    return sorted(found, key=lambda r: r["created_at"], reverse=True)[:limit]
