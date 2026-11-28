"""Publish web/ to Firebase Hosting (no Node or Firebase CLI needed).

  python -m scripts.deploy_hosting

/api/** is rewritten to the Cloud Run service; the voice WebSocket goes to Cloud Run directly.
"""
import gzip
import hashlib
import time

import google.auth
from google.auth.transport.requests import AuthorizedSession

from app import config

SITE = "siddhi-vaani"
API = "https://firebasehosting.googleapis.com/v1beta1"


def main():
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    session = AuthorizedSession(credentials.with_quota_project(config.PROJECT))

    def call(method, url, ok=(), **kwargs):
        response = session.request(method, url, timeout=120, **kwargs)
        if response.status_code in ok:
            return None
        if not response.ok:
            raise SystemExit(f"{method} {url} -> {response.status_code}\n{response.text}")
        return response.json() if response.content else {}

    if call("GET", f"{API}/projects/{config.PROJECT}/sites/{SITE}", ok=(404,)) is None:
        call("POST", f"{API}/projects/{config.PROJECT}/sites?siteId={SITE}", json={})
        print("created site", SITE)

    files, blobs = {}, {}
    for path in sorted((config.ROOT / "web").iterdir()):
        body = gzip.compress(path.read_bytes(), mtime=0)
        digest = hashlib.sha256(body).hexdigest()
        files[f"/{path.name}"], blobs[digest] = digest, body

    version = call("POST", f"{API}/sites/{SITE}/versions", json={"config": {
        "headers": [{"glob": "**", "headers": {"Cache-Control": "no-cache"}}],
        "rewrites": [{"glob": "/api/**",
                      "run": {"serviceId": "vaani", "region": "us-central1"}}],
    }})["name"]
    upload = call("POST", f"{API}/{version}:populateFiles", json={"files": files})
    for digest in upload.get("uploadRequiredHashes", []):
        response = session.post(f"{upload['uploadUrl']}/{digest}", data=blobs[digest], timeout=120,
                                headers={"Content-Type": "application/octet-stream"})
        response.raise_for_status()
    call("PATCH", f"{API}/{version}?update_mask=status", json={"status": "FINALIZED"})
    call("POST", f"{API}/sites/{SITE}/releases?versionName={version}", json={})
    time.sleep(3)
    print(f"published https://{SITE}.web.app")


if __name__ == "__main__":
    main()
