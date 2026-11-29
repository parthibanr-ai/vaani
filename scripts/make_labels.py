"""Write web/labels.html: one printable QR label per piece of equipment.

  python -m scripts.make_labels [https://your-site]

Each code is a link, so a phone's own camera opens Vaani with the equipment already chosen.
Needs requirements-dev.txt (segno).
"""
import html
import json
import sys

import segno

from app import config

SITE = "https://siddhi-vaani.web.app"


def main(site=SITE):
    assets = json.loads((config.DATA_DIR / "seed" / "assets.json").read_text())
    labels = "".join(
        f'<figure>{segno.make(f"{site}/?asset={asset_id}", error="q").svg_inline(scale=5, border=4, dark="#000", light="#fff")}'
        f"<figcaption><strong>{html.escape(a['name'])}</strong><br>{asset_id} · {html.escape(a['plant'])}</figcaption></figure>"
        for asset_id, a in sorted(assets.items()))
    (config.ROOT / "web" / "labels.html").write_text(f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Vaani equipment labels</title>
  <link rel="icon" href="icon-192.png">
  <style>
    body {{ margin: 16px; font-family: system-ui, sans-serif; background: #fff; color: #000; }}
    main {{ display: flex; flex-wrap: wrap; gap: 16px; }}
    figure {{ margin: 0; padding: 12px; border: 1px solid #000; text-align: center; break-inside: avoid; }}
    @media print {{ p {{ display: none; }} }}
  </style>
</head>
<body>
  <p><a href="./">Back to Vaani</a>. Print this page and fix each label to its equipment.</p>
  <main>{labels}</main>
</body>
</html>
""")
    print(f"wrote web/labels.html for {len(assets)} assets -> {site}")


if __name__ == "__main__":
    main(*sys.argv[1:])
