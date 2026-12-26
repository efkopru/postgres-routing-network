# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Copy the built map into docs/, the folder GitHub Pages publishes.

GitHub Pages serves docs/ from the main branch at
https://efkopru.github.io/postgres-routing-network/. This script copies the page
source and the four data files that export_map_data.py left in
outputs/dallas-map/data/, after the same checks build_page.py makes, and writes
an empty .nojekyll so that Pages serves the files as they are:

    docs/index.html          the page source, unchanged; it fetches its data by relative path
    docs/data/<name>.json    meta, context, network and reach, unchanged apart from LF line ends
    docs/.nojekyll

Run it whenever the page or its data change, and commit docs/ with the change.
A unit test fails while docs/index.html differs from the page source.

    .venv\\Scripts\\python.exe -B tools/interactive_map/publish_pages.py
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.interactive_map import build_page  # noqa: E402

ROOT = build_page.ROOT
DOCS = ROOT / "docs"
DATA = build_page.OUT_DIR / "data"
URL = "https://efkopru.github.io/postgres-routing-network/"


def publish(page_path: Path = build_page.PAGE, data_dir: Path = DATA, docs: Path = DOCS) -> dict[Path, int]:
    """Write the page, the four data files and .nojekyll into docs; returns the size in bytes of each."""
    page = build_page.read_page(page_path)
    texts = {name: build_page.read_data(data_dir, name) for name in build_page.DATA_FILES}
    written = {docs / "index.html": build_page.write_text(docs / "index.html", page)}
    for name, text in texts.items():
        target = docs / "data" / f"{name}.json"
        written[target] = build_page.write_text(target, text + "\n")
    written[docs / ".nojekyll"] = build_page.write_text(docs / ".nojekyll", "")
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copy the map page and its data into docs/ for GitHub Pages.")
    parser.add_argument("--data", type=Path, default=DATA, help="folder that holds the four data files (default: outputs/dallas-map/data)")
    parser.add_argument("--docs", type=Path, default=DOCS, help="folder GitHub Pages publishes (default: docs)")
    args = parser.parse_args(argv)
    try:
        written = publish(build_page.PAGE, args.data.resolve(), args.docs.resolve())
    except build_page.BuildError as error:
        print(f"publish stopped: {error}", file=sys.stderr)
        return 1
    for path, size in written.items():
        shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
        print(f"wrote {shown.as_posix()} ({size:,} bytes)")
    print(f"commit docs/ and push main; GitHub Pages serves it at {URL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
