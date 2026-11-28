"""Mock CMMS: fault log, asset records, and field notes."""
import time

EDITABLE_FIELDS = ("status", "last_inspection", "remarks")


def log_fault(store, user_id, asset_id, symptom, severity):
    fault_id = f"F-{store.next_number('fault', 501)}"
    store.put("faults", fault_id, {
        "asset_id": asset_id, "symptom": symptom, "severity": severity,
        "logged_by": user_id, "logged_at": time.time(),
    })
    return {"fault_id": fault_id}


def update_record(store, user_id, asset_id, field, value):
    asset = store.get("assets", asset_id)
    asset.update({field: value, "updated_by": user_id, "updated_at": time.time()})
    store.put("assets", asset_id, asset)
    return {"asset_id": asset_id, "field": field, "value": value}


def save_field_note(store, user_id, asset_id, issue, fix):
    note_id = f"FN-{store.next_number('note', 1)}"
    store.put("field_notes", note_id, {
        "asset_id": asset_id, "issue": issue, "fix": fix,
        "author": user_id, "created_at": time.time(),
    })
    return {"note_id": note_id}
