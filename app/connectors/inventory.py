"""Mock inventory system (stands in for an ERP stock API)."""
import time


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


def create_purchase_request(store, user_id, part_id, quantity):
    request_id = f"PR-{store.next_number('purchase', 301)}"
    store.put("purchase_requests", request_id, {
        "part_id": part_id, "quantity": quantity, "status": "submitted",
        "created_by": user_id, "created_at": time.time(),
    })
    return {"request_id": request_id}
