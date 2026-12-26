# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Build the interactive Dallas drive-time map page from its source and its data.

Reads the page source (page/index.html in this folder, one HTML document with
inline CSS and JS and no data) and the four data files that export_map_data.py
wrote to outputs/dallas-map/data/, and writes:

    outputs/dallas-map/index.html        the page, next to data/; it fetches
                                         data/meta.json, data/context.json,
                                         data/network.json and data/reach.json
    outputs/dallas-drive-time-map.html   the single-file variant: the same page
                                         with the four files inlined, so it
                                         opens from disk without a server

In the single-file variant each data file sits in its own
<script type="application/json" id="data-NAME"> tag, with its text unchanged
except that every "<" is written as the JSON escape \\u003c. JSON allows "<"
only inside strings, so the parsed value is the same, and no text in the data
can end the script tag or open an HTML comment. The page's loader uses a tag
when it finds one and fetches the file otherwise.

Both outputs have LF line ends. Nothing here connects to a database.

    .venv\\Scripts\\python.exe -B tools/interactive_map/build_page.py
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
PAGE = Path(__file__).resolve().with_name("page") / "index.html"
OUT_DIR = ROOT / "outputs" / "dallas-map"
SINGLE_FILE = ROOT / "outputs" / "dallas-drive-time-map.html"

DATA_FILES = ("meta", "context", "network", "reach")
FORMAT = 1
MARKER = "<!-- inline-data: build_page.py puts the four data files here in the single-file variant -->"


class BuildError(Exception):
    """The page source or a data file is not what the build expects."""


def unix_lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_page(path: Path = PAGE) -> str:
    """The page source with LF line ends, after checking that it can take the data."""
    if not path.is_file():
        raise BuildError(f"page source not found: {path}")
    page = unix_lines(path.read_text(encoding="utf-8"))
    if not page.startswith("<!DOCTYPE html>"):
        raise BuildError(f"{path.name} must begin with <!DOCTYPE html>")
    if page.count(MARKER) != 1:
        raise BuildError(f"{path.name} must hold the inline-data marker exactly once, found {page.count(MARKER)}")
    for name in DATA_FILES:
        if f'id="data-{name}"' in page:
            raise BuildError(f'{path.name} already holds a data tag with id="data-{name}"; the source carries no data')
    return page


def read_data(folder: Path, name: str) -> str:
    """One data file as text with LF line ends, after checking its header record."""
    path = folder / f"{name}.json"
    if not path.is_file():
        raise BuildError(f"data file not found: {path} (run export_map_data.py first)")
    text = unix_lines(path.read_text(encoding="utf-8")).strip("\n")
    try:
        records = json.loads(text)
    except json.JSONDecodeError as error:
        raise BuildError(f"{path.name} is not valid JSON: {error}") from None
    header = records[0] if isinstance(records, list) and records else None
    if not isinstance(header, dict) or header.get("format") != FORMAT or header.get("file") != name:
        raise BuildError(f'{path.name} must be an array whose first record has "format": {FORMAT} and "file": "{name}"')
    return text


def script_safe(json_text: str) -> str:
    """JSON text that can sit inside a <script> element: the same value, without any "<"."""
    return json_text.replace("<", "\\u003c")


def data_tag(name: str, json_text: str) -> str:
    return f'<script type="application/json" id="data-{name}">\n{script_safe(json_text)}\n</script>'


def single_file(page: str, payloads: dict[str, str]) -> str:
    """The page with the data files inlined where the marker stands, in the order of DATA_FILES."""
    missing = [name for name in DATA_FILES if name not in payloads]
    if missing:
        raise BuildError(f"no data for {', '.join(missing)}")
    tags = "\n".join(data_tag(name, payloads[name]) for name in DATA_FILES)
    return page.replace(MARKER, tags)


def write_text(path: Path, text: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    path.write_bytes(data)
    return len(data)


def build(page_path: Path = PAGE, out_dir: Path = OUT_DIR, single_path: Path = SINGLE_FILE) -> dict[Path, int]:
    """Write the served page and the single-file variant; returns the size in bytes of each."""
    page = read_page(page_path)
    payloads = {name: read_data(out_dir / "data", name) for name in DATA_FILES}
    return {
        out_dir / "index.html": write_text(out_dir / "index.html", page),
        single_path: write_text(single_path, single_file(page, payloads)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Copy the map page next to its data and write the single-file variant.")
    parser.add_argument("--out", type=Path, default=OUT_DIR,
                        help="folder that holds data/ and receives index.html (default: outputs/dallas-map)")
    parser.add_argument("--single", type=Path, default=None,
                        help="path of the single-file variant (default: dallas-drive-time-map.html beside the --out folder)")
    args = parser.parse_args(argv)
    out_dir = args.out.resolve()
    single_path = args.single.resolve() if args.single else out_dir.parent / SINGLE_FILE.name
    try:
        written = build(PAGE, out_dir, single_path)
    except BuildError as error:
        print(f"build stopped: {error}", file=sys.stderr)
        return 1
    for path, size in written.items():
        shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
        print(f"wrote {shown.as_posix()} ({size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
