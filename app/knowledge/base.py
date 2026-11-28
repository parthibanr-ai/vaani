from dataclasses import asdict, dataclass
from typing import Protocol


@dataclass
class Passage:
    source_id: str
    title: str
    type: str
    text: str
    author: str = ""

    def to_dict(self):
        return asdict(self)


class KnowledgeProvider(Protocol):
    def search(self, query: str, limit: int = 3) -> list[Passage]: ...


def field_note_passages(store) -> list[Passage]:
    passages = []
    for note_id, note in store.all("field_notes").items():
        asset = store.get("assets", note["asset_id"]) or {}
        name = asset.get("name", note["asset_id"])
        passages.append(Passage(
            note_id, f"Field-contributed tip for {name}", "field-contributed",
            f"{name} ({note['asset_id']}). Issue: {note['issue']}. Fix: {note['fix']}",
            note["author"],
        ))
    return passages
