# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Regenerate the local review gallery (portfolio-screenshots/index.html) from captions.json.

The viewer dialog and its script are kept from the current page; only the
header, the cards and the footer are rewritten, so the gallery always lists
exactly the figures described in captions.json. The credit comes from tools/credits.py.
"""
from __future__ import annotations

import html
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import credits  # noqa: E402

GALLERY = ROOT / "portfolio-screenshots"


def esc(value: str) -> str:
    return html.escape(value, quote=True)


def main() -> None:
    captions = json.loads((GALLERY / "captions.json").read_text(encoding="utf-8"))
    current = (GALLERY / "index.html").read_text(encoding="utf-8")
    viewer = current[current.index("  <dialog id=\"image-viewer\""):]
    cards = []
    for index, image in enumerate(captions["images"]):
        file, title = image["file"], image["title"]
        loading = 'fetchpriority="high"' if index == 0 else 'loading="lazy"'
        cards.append(f"""    <article class="card">
      <button class="preview" type="button" data-index="{index}" aria-label="Enlarge figure {index + 1}: {esc(title)}">
        <img src="{esc(file)}" width="{captions['width']}" height="{captions['height']}" alt="{esc(image['alt'])}" {loading}>
        <span class="preview-label" aria-hidden="true">View image</span>
      </button>
      <div class="card-copy">
        <div class="card-number">{index + 1:02d} / {esc(image['step'].upper())}</div>
        <h2>{esc(title)}</h2>
        <p class="caption">{esc(image['caption'])}</p>
        <div class="card-links"><a href="{esc(file)}" target="_blank" rel="noopener">Open full size <span class="sr-only">in a new tab: {esc(title)}</span></a><a href="{esc(file)}" download>Download PNG <span class="sr-only">for {esc(title)}</span></a></div>
      </div>
    </article>
""")
    page = f"""<!DOCTYPE html>
<!-- {credits.CODE_NOTICE} ({credits.REPOSITORY}). Copies must keep this notice.
     SPDX-License-Identifier: BSD-2-Clause AND CC-BY-4.0
     The first license covers the code, the second the text and the pictures. -->
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>Road Network Building | Portfolio Figures</title>
  <meta name="author" content="{credits.AUTHOR}">
  <meta name="copyright" content="{credits.NOTICE}">
  <link rel="stylesheet" href="gallery.css">
</head>
<body>
  <a class="skip-link" href="#screenshots">Skip to figures</a>
  <header class="masthead">
    <div class="eyebrow">DALLAS, TEXAS / POSTGRESQL + POSTGIS + PGROUTING</div>
    <h1>Road Network Building</h1>
    <p class="byline">By {credits.AUTHOR}</p>
    <p class="intro">{esc(captions['intro'])}</p>
    <div class="collection-meta" aria-label="Collection specifications">
      <span class="badge">OpenStreetMap roads</span>
      <span>{captions['width']} × {captions['height']} px</span>
      <span>16:9 PNG</span>
    </div>
  </header>

  <main id="screenshots" class="gallery" aria-label="Portfolio figure gallery">
{chr(10).join(cards)}  </main>

  <footer class="page-footer">
    <p><strong>{esc(credits.NOTICE)}.</strong> You may reuse a figure under <a rel="license" href="{credits.LICENSE_URL}">{credits.LICENSE}</a>, which requires you to credit {credits.AUTHOR}, link to <a href="{credits.REPOSITORY}">the project</a> and say what you changed. Keep the road data credit as well. <a href="{credits.TERMS}">Terms and ready-made credit lines</a>.</p>
    <p>{esc(captions['context'])}</p>
  </footer>

{viewer}"""
    (GALLERY / "index.html").write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {len(cards)} cards to portfolio-screenshots/index.html")


if __name__ == "__main__":
    main()
