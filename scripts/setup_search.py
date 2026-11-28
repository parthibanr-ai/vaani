"""Create the data store and search app for the sample knowledge. Safe to re-run.

  gcloud storage cp data/ge_upload/*.txt gs://<project>-knowledge/
  python -m scripts.setup_search
"""
import time

import google.auth
import requests
from google.auth.transport.requests import AuthorizedSession

from app import config

STORE_ID, ENGINE_ID = "vaani-knowledge", "vaani-search"
ROOT = "https://discoveryengine.googleapis.com/v1"
COLLECTION = f"projects/{config.PROJECT}/locations/global/collections/default_collection"


def call(session, method, path, **kwargs):
    response = session.request(method, f"{ROOT}/{path}", timeout=60, **kwargs)
    if response.status_code == 409:
        print("  already exists")
        return None
    if not response.ok:
        raise SystemExit(f"{method} {path} -> {response.status_code}\n{response.text}")
    return response.json()


def wait(session, operation):
    while operation and "name" in operation and not operation.get("done"):
        time.sleep(5)
        try:
            operation = call(session, "GET", operation["name"])
        except requests.ConnectionError:
            print("  connection dropped, checking again", flush=True)
    if operation and "error" in operation:
        raise SystemExit(f"operation failed: {operation['error']}")
    return operation


def main():
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    session = AuthorizedSession(credentials.with_quota_project(config.PROJECT))
    print("data store")
    wait(session, call(session, "POST", f"{COLLECTION}/dataStores?dataStoreId={STORE_ID}", json={
        "displayName": "Vaani sample knowledge", "industryVertical": "GENERIC",
        "solutionTypes": ["SOLUTION_TYPE_SEARCH"], "contentConfig": "CONTENT_REQUIRED"}))
    print("import documents (the first import can take 15 minutes or more)", flush=True)
    documents = f"{COLLECTION}/dataStores/{STORE_ID}/branches/default_branch/documents"
    if call(session, "GET", documents).get("documents"):
        print("  already imported")
    else:
        wait(session, call(session, "POST", f"{documents}:import", json={
            "gcsSource": {"inputUris": [f"gs://{config.PROJECT}-knowledge/*.txt"],
                          "dataSchema": "content"}, "reconciliationMode": "FULL"}))
    print("search app")
    wait(session, call(session, "POST", f"{COLLECTION}/engines?engineId={ENGINE_ID}", json={
        "displayName": "Vaani search", "solutionType": "SOLUTION_TYPE_SEARCH",
        "industryVertical": "GENERIC", "dataStoreIds": [STORE_ID],
        "searchEngineConfig": {"searchTier": "SEARCH_TIER_ENTERPRISE"}}))
    print(f"done: set GE_ENGINE_ID={ENGINE_ID}")


if __name__ == "__main__":
    main()
