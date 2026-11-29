"""Tiny document store: in-memory for local work, Firestore in the cloud."""
import copy
import json
import threading

from app import config


class MemoryStore:
    def __init__(self):
        self._data: dict[str, dict[str, dict]] = {}
        self._lock = threading.Lock()

    def get(self, collection, doc_id):
        with self._lock:
            return copy.deepcopy(self._data.get(collection, {}).get(doc_id))

    def put(self, collection, doc_id, doc):
        with self._lock:
            self._data.setdefault(collection, {})[doc_id] = copy.deepcopy(doc)

    def all(self, collection):
        with self._lock:
            return copy.deepcopy(self._data.get(collection, {}))

    def next_number(self, name, start):
        with self._lock:
            counters = self._data.setdefault("counters", {})
            value = counters.get(name, {"value": start - 1})["value"] + 1
            counters[name] = {"value": value}
            return value


class FirestoreStore:
    def __init__(self, project):
        from google.cloud import firestore

        self._fs = firestore
        self._db = firestore.Client(project=project or None)

    def get(self, collection, doc_id):
        return self._db.collection(collection).document(doc_id).get().to_dict()

    def put(self, collection, doc_id, doc):
        self._db.collection(collection).document(doc_id).set(doc)

    def all(self, collection):
        return {d.id: d.to_dict() for d in self._db.collection(collection).stream()}

    def next_number(self, name, start):
        ref = self._db.collection("counters").document(name)

        @self._fs.transactional
        def bump(tx):
            snap = ref.get(transaction=tx)
            value = (snap.to_dict()["value"] + 1) if snap.exists else start
            tx.set(ref, {"value": value})
            return value

        return bump(self._db.transaction())


def seed(store):
    """Load sample assets and stock. Existing values win; only missing fields are added."""
    for collection in ("assets", "stock"):
        items = json.loads((config.DATA_DIR / "seed" / f"{collection}.json").read_text())
        for doc_id, doc in items.items():
            existing = store.get(collection, doc_id) or {}
            if doc.keys() - existing.keys():
                store.put(collection, doc_id, {**doc, **existing})


def create_store():
    store = FirestoreStore(config.PROJECT) if config.STORE == "firestore" else MemoryStore()
    seed(store)
    return store
