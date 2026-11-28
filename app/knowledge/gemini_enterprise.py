"""Grounding through a Discovery Engine search app (the search service Gemini Enterprise uses).

Verified against a Cloud Storage data store with a plain search app and no Gemini Enterprise
subscription. A licensed Gemini Enterprise app has NOT been tested.
Source IDs come from the uploaded file names (see scripts/export_for_ge.py).
Field tips are matched from our own store as well, so a new tip is findable at once.
"""
import re
from pathlib import PurePosixPath

from google.api_core.client_options import ClientOptions
from google.cloud import discoveryengine_v1 as de

from app import config
from app.knowledge.base import Passage
from app.knowledge.local import LocalKnowledge, load_documents


class GeminiEnterpriseKnowledge:
    def __init__(self, store, client=None):
        if not (config.PROJECT and config.GE_ENGINE_ID):
            raise ValueError("Set GOOGLE_CLOUD_PROJECT and GE_ENGINE_ID")
        endpoint = ("discoveryengine.googleapis.com" if config.GE_LOCATION == "global"
                    else f"{config.GE_LOCATION}-discoveryengine.googleapis.com")
        self.client = client or de.SearchServiceClient(
            client_options=ClientOptions(api_endpoint=endpoint))
        self.serving_config = (
            f"projects/{config.PROJECT}/locations/{config.GE_LOCATION}/collections/"
            f"default_collection/engines/{config.GE_ENGINE_ID}/servingConfigs/default_config")
        self.titles = {d.source_id: d for d in load_documents()}
        self.tips = LocalKnowledge(store)
        self.tips.documents = []  # search field notes only

    def search(self, query, limit=3):
        # Segments, not snippets: snippets cut procedures short and can drop safety steps.
        spec = de.SearchRequest.ContentSearchSpec(
            extractive_content_spec=de.SearchRequest.ContentSearchSpec.ExtractiveContentSpec(
                max_extractive_segment_count=3))
        response = self.client.search(request=de.SearchRequest(
            serving_config=self.serving_config, query=query, page_size=limit,
            content_search_spec=spec), timeout=8)
        passages = self.tips.search(query, limit)
        for result in list(response.results)[:limit]:
            passage = self._passage(result.document)
            if passage:
                passages.append(passage)
        return passages[:limit]

    def _passage(self, document):
        data = type(document).to_dict(document).get("derived_struct_data") or {}
        source_id = PurePosixPath(data.get("link", "")).stem or document.id
        pieces = [s.get("content", "") for s in data.get("extractive_segments", [])]
        text = re.sub(r"<[^>]+>", "", "\n".join(pieces)).strip()
        if not text:
            return None  # nothing to ground on
        known = self.titles.get(source_id)
        title = known.title if known else data.get("title", source_id)
        return Passage(source_id, title, known.type if known else "document", text)
