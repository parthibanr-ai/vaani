"""Keyword search over the sample files. For offline tests and as a declared fallback;
the demo is meant to run on the Gemini Enterprise provider."""
import math
import re
from collections import Counter

from app import config
from app.knowledge.base import Passage, field_note_passages

STOPWORDS = set(
    "a an and are as at be by do does for from how i if in is it its my of on or the then "
    "this that to was we what when where which with you your fix problem issue".split()
)
MIN_COVERAGE = 0.5  # share of query words a passage must contain to count as found


def tokens(text):
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in words if w not in STOPWORDS]


def load_documents():
    docs = []
    for path in sorted((config.DATA_DIR / "knowledge").glob("*.md")):
        header, body = path.read_text().split("\n---\n", 1)
        meta = dict(line.split(": ", 1) for line in header.splitlines())
        docs.append(Passage(meta["id"], meta["title"], meta["type"], body.strip()))
    return docs


class LocalKnowledge:
    def __init__(self, store):
        self.store = store
        self.documents = load_documents()

    def search(self, query, limit=3):
        terms = set(tokens(query))
        corpus = self.documents + field_note_passages(self.store)
        if not terms or not corpus:
            return []
        bags = [Counter(tokens(f"{p.source_id} {p.title} {p.text}")) for p in corpus]
        df = Counter(t for bag in bags for t in bag)
        scored = []
        for passage, bag in zip(corpus, bags):
            hit = terms & bag.keys()
            if len(hit) / len(terms) < MIN_COVERAGE:
                continue
            score = sum(math.log(1 + len(corpus) / df[t]) * (1 + math.log(bag[t])) for t in hit)
            scored.append((score, passage))
        scored.sort(key=lambda s: s[0], reverse=True)
        return [p for _, p in scored[:limit]]
