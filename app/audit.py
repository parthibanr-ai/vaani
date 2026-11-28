import json
import logging
import time
import uuid

log = logging.getLogger("vaani.audit")


def record(store, user_id: str, event: str, detail: dict):
    entry = {"ts": time.time(), "user": user_id, "event": event, "detail": detail}
    store.put("audit", f"{int(entry['ts'] * 1000)}-{uuid.uuid4().hex[:8]}", entry)
    log.info(json.dumps(entry, ensure_ascii=False, default=str))


def recent(store, limit=50):
    return sorted(store.all("audit").values(), key=lambda e: e["ts"], reverse=True)[:limit]
