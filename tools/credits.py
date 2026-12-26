# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Whose work this is and how to credit it: the one place the other tools read these words from.

The figures, the map's data, the gallery and the report take the author, the notice and the reuse terms from
here. The terms themselves, for people, are in CREDITS.md; tests/test_credits.py fails when a page, a document,
a picture or a data file of the project does not carry the credit, or when one of them says something else.

Pictures also carry it inside the file, so that it stays with a copy: png() adds the credit to a PNG as text
fields and as an XMP packet, the block that picture software and search engines read. print_report.mjs puts the
same packet, credit.xmp, into the picture of the map and into the report's PDF.
"""
from __future__ import annotations

import html
from pathlib import Path
import zlib

AUTHOR = "Esad Kopru"
AUTHOR_INVERTED = "Kopru, Esad"         # as reference lists sort it
YEAR = 2026
NOTICE = f"© {YEAR} {AUTHOR}"
CODE_NOTICE = f"Copyright (c) {YEAR}, {AUTHOR}"

PROJECT = "Road Network Building with PostGIS and pgRouting"
MAP = "Dallas Drive-Time Map"
REPORT = "Dallas road network report"
REPOSITORY = "https://github.com/efkopru/postgres-routing-network"
SITE = "https://efkopru.github.io/postgres-routing-network/"
SITE_REPORT = SITE + "report/"
TERMS = REPOSITORY + "/blob/main/CREDITS.md"

# Documents, figures, graphs, and the words and pictures of the map and the report; the code is under LICENSE.
LICENSE = "CC BY 4.0"
LICENSE_NAME = "Creative Commons Attribution 4.0 International"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
CODE_LICENSE = "BSD-2-Clause"

ROAD_DATA = "© OpenStreetMap contributors"
DATA_LICENSE = "Open Database License (ODbL) 1.0"
DATA_LICENSE_URL = "https://opendatacommons.org/licenses/odbl/1-0/"

# What a figure's numbers and pictures say, and what a data file derived from the road data says.
CONTENT_CREDIT = f"{NOTICE}, {LICENSE} ({LICENSE_URL}). Reuse must credit {AUTHOR}: {TERMS}"
DATA_CREDIT = (f"{NOTICE}. Derived from OpenStreetMap data, {ROAD_DATA}, and offered under the {DATA_LICENSE} "
               f"({DATA_LICENSE_URL}). Copies must keep this notice: {TERMS}")

XMP_FILE = Path(__file__).resolve().with_name("credit.xmp")


def citation(title: str, url: str) -> str:
    """The reference to give for a part of the project."""
    return f"{AUTHOR_INVERTED} ({YEAR}). {title}. {url}"


def xmp(title: str) -> str:
    """The XMP packet of a picture or document with this title."""
    return XMP_FILE.read_text(encoding="utf-8").replace("{{title}}", html.escape(title, quote=False))


PNG_START = b"\x89PNG\r\n\x1a\n"
XMP_KEY = "XML:com.adobe.xmp"


def png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    """The (type, content) pairs of a PNG."""
    if not data.startswith(PNG_START):
        raise ValueError("not a PNG file")
    chunks, at = [], len(PNG_START)
    while at < len(data):
        size = int.from_bytes(data[at:at + 4], "big")
        chunks.append((data[at + 4:at + 8], data[at + 8:at + 8 + size]))
        at += size + 12
    return chunks


def png_text(data: bytes) -> dict[str, str]:
    """The uncompressed text fields of a PNG by keyword."""
    fields = {}
    for kind, body in png_chunks(data):
        if kind == b"tEXt":
            key, _, value = body.partition(b"\0")
            fields[key.decode("latin-1")] = value.decode("latin-1")
        elif kind == b"iTXt":
            key, _, rest = body.partition(b"\0")
            if rest[:1] == b"\0":                                       # not compressed
                fields[key.decode("latin-1")] = rest[2:].split(b"\0", 2)[2].decode("utf-8")
    return fields


def png(data: bytes, title: str) -> bytes:
    """The same picture with the credit written into the file; an earlier credit is replaced, the pixels stay."""
    fields = {"Title": title, "Author": AUTHOR, "Copyright": f"{NOTICE}, {LICENSE}. Road data {ROAD_DATA} (ODbL)",
              "Source": TERMS}
    added = [(b"tEXt", key.encode("latin-1") + b"\0" + value.encode("latin-1", "replace")) for key, value in fields.items()]
    added.append((b"iTXt", XMP_KEY.encode("latin-1") + b"\0\0\0\0\0" + xmp(title).encode("utf-8")))
    ours = {key.encode("latin-1") for key in (*fields, XMP_KEY)}
    kept = [chunk for chunk in png_chunks(data) if chunk[0] not in (b"tEXt", b"iTXt") or chunk[1].partition(b"\0")[0] not in ours]
    out = [PNG_START]
    for kind, body in (kept[0], *added, *kept[1:]):                     # right after the header
        out.append(len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big"))
    return b"".join(out)
