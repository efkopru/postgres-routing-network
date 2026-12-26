# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Write the published copy of the report into docs/report/, which GitHub Pages serves.

GitHub Pages serves docs/ from the main branch, so the report is at
https://efkopru.github.io/postgres-routing-network/report/, beside the map it embeds:

    docs/report/index.html            the report, built from the same sources as the local copy
    docs/report/figures/0N-*.png      copies of the six figures
    docs/report/report.json           the date the report was built and the SHA-256 of index.html

print_report.mjs then adds the picture of the map for print, the PDF and the PDF's record in report.json:

    .venv\\Scripts\\python.exe -B tools\\report\\publish_report.py
    node tools\\report\\print_report.mjs
    .venv\\Scripts\\python.exe -B tools\\report\\build_report.py      # the local copy takes the new PDF along

A unit test fails while docs/report/ differs from what this script writes, or while the PDF was printed from
another version of the page. Without --date the date of the last build is kept when nothing else changed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.report import build_report  # noqa: E402

DOCS = build_report.DOCS_DIR
RECORD_FILE = "report.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_record(docs: Path) -> dict:
    path = docs / RECORD_FILE
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def publish(docs: Path = DOCS, built: dt.date | None = None) -> tuple[Path, dict]:
    """Build the published copy; returns the page's path and its record."""
    record = read_record(docs)
    page = docs / build_report.PUBLISHED.report
    if built is None:
        # Built again with the last date first: when that gives the same page, nothing changed and the date stays.
        before = sha256(page) if page.is_file() else None
        if before and record.get("html_sha256") == before and record.get("built"):
            build_report.build(docs, dt.date.fromisoformat(record["built"]), layout=build_report.PUBLISHED)
            if sha256(page) == before:
                return page, record
        built = dt.date.today()
    docs.mkdir(parents=True, exist_ok=True)
    build_report.build(docs, built, layout=build_report.PUBLISHED)
    record = {"built": built.isoformat(), "html_sha256": sha256(page), **({"pdf": record["pdf"]} if "pdf" in record else {})}
    (docs / RECORD_FILE).write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8", newline="\n")
    return page, record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write the report into docs/report/ for GitHub Pages.")
    parser.add_argument("--date", type=dt.date.fromisoformat, help="the build date shown on the report, YYYY-MM-DD")
    args = parser.parse_args(argv)
    try:
        page, record = publish(DOCS, args.date)
    except build_report.BuildError as error:
        print(f"publish stopped: {error}", file=sys.stderr)
        return 1
    print(f"wrote {build_report.shown_path(page)}, built {record['built']}")
    if record.get("pdf", {}).get("printed_from_sha256") != record["html_sha256"]:
        print("the PDF is missing or older than the page: run node tools/report/print_report.mjs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
