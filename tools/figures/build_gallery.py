"""Regenerate the local review gallery (portfolio-screenshots/index.html) from captions.json.

The viewer dialog and its script are kept from the current page; only the
header, the cards and the footer are rewritten, so the gallery always lists
exactly the figures described in captions.json.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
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
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light">
  <title>Road Network Building | Portfolio Figures</title>
  <link rel="stylesheet" href="gallery.css">
</head>
<body>
  <a class="skip-link" href="#screenshots">Skip to figures</a>
  <header class="masthead">
    <div class="eyebrow">DALLAS, TEXAS / POSTGRESQL + POSTGIS + PGROUTING</div>
    <h1>Road Network Building</h1>
    <p class="intro">{esc(captions['intro'])}</p>
    <div class="collection-meta" aria-label="Collection specifications">
      <span class="badge">OpenStreetMap roads</span>
      <span>{captions['width']} × {captions['height']} px</span>
      <span>16:9 PNG</span>
    </div>
  </header>

  <main id="screenshots" class="gallery" aria-label="Portfolio figure gallery">
{chr(10).join(cards)}  </main>

  <footer class="page-footer">{esc(captions['context'])}</footer>

{viewer}"""
    (GALLERY / "index.html").write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {len(cards)} cards to portfolio-screenshots/index.html")


if __name__ == "__main__":
    main()
