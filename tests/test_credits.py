# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""The author's credit stands on every page, document, picture, data file and code file of the project, and says the
same everywhere (no database, no browser)."""
import json
from pathlib import Path
import re
import unittest
import xml.etree.ElementTree as ElementTree
import zlib

from tools import credits

ROOT = Path(__file__).resolve().parents[1]
GALLERY = ROOT / "portfolio-screenshots"
REPORT = ROOT / "docs" / "report"
HEADER = f"{credits.CODE_NOTICE} ({credits.REPOSITORY}). Copies must keep this notice."
CODE = sorted(path for pattern in ("*.py", "*.sql", "sql/*.sql", "tests/*.py", "tests/*.sql", "tools/**/*.py", "tools/**/*.mjs",
                                   "tools/**/*.css", "tools/**/*.html", "portfolio-screenshots/*.css", "portfolio-screenshots/*.html",
                                   "docs/**/*.html", ".github/workflows/*.yml") for path in ROOT.glob(pattern))
PAGES = {"map": ROOT / "docs" / "index.html", "report": REPORT / "index.html", "gallery": GALLERY / "index.html"}
DOCUMENTS = sorted([*ROOT.glob("*.md"), GALLERY / "README.md", *(ROOT / "tools").glob("*/README.md")])
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def packet_values(xmp: str) -> dict:
    """The credit fields of an XMP packet; it has to be well-formed."""
    root = ElementTree.fromstring(re.search(r"<x:xmpmeta.*</x:xmpmeta>", xmp, flags=re.S).group(0))
    spaces = {"dc": "http://purl.org/dc/elements/1.1/", "rights": "http://ns.adobe.com/xap/1.0/rights/", "cc": "http://creativecommons.org/ns#",
              "photoshop": "http://ns.adobe.com/photoshop/1.0/"}
    value = lambda name: "".join(root.find(f".//{name}", spaces).itertext()).strip()
    link = lambda name: root.find(f".//{name}", spaces).get(RDF + "resource")
    return {"title": value("dc:title"), "creator": value("dc:creator"), "rights": value("dc:rights"), "owner": value("rights:Owner"),
            "credit": value("photoshop:Credit"), "marked": value("rights:Marked"), "usage": value("rights:UsageTerms"), "statement": value("rights:WebStatement"),
            "license": link("cc:license"), "name": value("cc:attributionName"), "source": link("cc:attributionURL")}


class CreditTests(unittest.TestCase):
    def assert_packet(self, xmp: str, title: str, where: str):
        self.assertEqual(packet_values(xmp), {
            "title": title, "creator": credits.AUTHOR, "owner": credits.AUTHOR, "credit": credits.AUTHOR, "name": credits.AUTHOR, "marked": "True",
            "rights": f"{credits.NOTICE}, {credits.LICENSE}. Road data {credits.ROAD_DATA} (ODbL)",
            "usage": f"Reuse must credit {credits.AUTHOR}, link to the source and name the license, {credits.LICENSE}.",
            "statement": credits.TERMS, "license": credits.LICENSE_URL, "source": credits.REPOSITORY}, where)

    def test_the_license_and_the_citation_file_name_the_author(self):
        self.assertIn(f"\n{credits.CODE_NOTICE}\n", text(ROOT / "LICENSE"))
        citation = text(ROOT / "CITATION.cff")
        first, last = credits.AUTHOR.split()
        for line in ("cff-version: 1.2.0", f'title: "{credits.PROJECT}"', f"  - family-names: {last}", f"    given-names: {first}",
                     f"license: {credits.CODE_LICENSE}", f'repository-code: "{credits.REPOSITORY}"', f'url: "{credits.SITE}"'):
            self.assertIn(f"\n{line}\n", f"\n{citation}\n")
        self.assertRegex(citation, rf"(?m)^date-released: {credits.YEAR}-\d\d-\d\d$")

    def test_every_code_file_begins_with_the_notice(self):
        self.assertGreater(len(CODE), 45)
        for path in CODE:
            name, top = path.relative_to(ROOT).as_posix(), "\n".join(text(path).split("\n")[:4])
            self.assertIn(HEADER, top, name)
            self.assertIn("SPDX-License-Identifier: BSD-2-Clause" + (" AND CC-BY-4.0\n" if path.suffix == ".html" else ""), top, name)

    def test_every_document_names_the_author_and_leads_to_the_terms(self):
        self.assertGreaterEqual(len(DOCUMENTS), 12)
        for path in DOCUMENTS:
            name, body = path.relative_to(ROOT).as_posix(), text(path)
            self.assertIn(credits.AUTHOR, body, name)
            if path.name == "CREDITS.md":
                continue
            last = body.rstrip("\n").split("\n")[-1]
            self.assertTrue(last.startswith(f"{credits.NOTICE}, [{credits.LICENSE}]({credits.LICENSE_URL}). Reuse must credit {credits.AUTHOR}: "), name)
            target = re.search(r"\[CREDITS\.md\]\(([^)]+)\)\.$", last).group(1)
            self.assertEqual((path.parent / target).resolve(), ROOT / "CREDITS.md", name)

    def test_the_terms_cover_each_part_and_keep_the_credits_of_others(self):
        terms = text(ROOT / "CREDITS.md")
        for needed in (credits.NOTICE.replace(credits.AUTHOR, ""), f"**{credits.AUTHOR}**", f'"{credits.CODE_NOTICE}"', credits.LICENSE_NAME, credits.LICENSE_URL,
                       credits.DATA_LICENSE, credits.DATA_LICENSE_URL, credits.ROAD_DATA, "City of Dallas Open Data", "OpenFreeMap", "OpenMapTiles",
                       "The National Map", "MapLibre GL JS", "SIL Open Font License",
                       credits.citation(credits.PROJECT, credits.REPOSITORY), credits.citation(credits.REPORT, credits.SITE_REPORT),
                       credits.citation(credits.MAP, credits.SITE)):
            self.assertIn(needed, terms)
        self.assertIn(credits.citation(credits.PROJECT, credits.REPOSITORY), text(ROOT / "README.md"))

    def test_every_page_names_the_author_in_its_head_and_to_the_reader(self):
        for name, path in PAGES.items():
            page = text(path)
            self.assertIn(f'<meta name="author" content="{credits.AUTHOR}">', page, name)
            self.assertIn(f'<meta name="copyright" content="{credits.NOTICE}">', page, name)
            self.assertIn(f'<p class="byline">By {credits.AUTHOR}</p>', page, name)
            self.assertIn(f'<a rel="license" href="{credits.LICENSE_URL}">{credits.LICENSE}</a>', page, name)
        report, gallery = text(PAGES["report"]), text(PAGES["gallery"])
        for page in (report, gallery):
            self.assertIn(f'href="{credits.TERMS}"', page)
            self.assertIn(f"<strong>{credits.NOTICE}.</strong> You may", page)
        self.assertIn(credits.citation(credits.REPORT, credits.SITE_REPORT), report)
        self.assertEqual(report.count(f'<p class="graph-credit">Graph: {credits.NOTICE}. Road data: {credits.ROAD_DATA}.</p>'), report.count('<section class="graph"'))
        self.assertIn(f'@bottom-left {{ content: "{credits.REPORT} · {credits.NOTICE}";', report)

    def test_the_map_shows_the_author_beside_the_road_data(self):
        page = text(PAGES["map"])
        line = page[page.index("function setAttribution()"):page.index("function layoutCredits()")]
        self.assertLess(line.index("esc(M.credits.notice)"), line.index("esc(M.credits.map)"))
        records = json.loads(text(ROOT / "docs" / "data" / "meta.json"))
        shown = next(record["value"] for record in records[1:] if record["name"] == "credits")
        self.assertEqual((shown["author"], shown["notice"], shown["terms"], shown["map"]),
                         (credits.AUTHOR, credits.NOTICE, credits.TERMS, credits.ROAD_DATA))

    def test_every_data_file_carries_the_notice(self):
        for name in ("meta", "context", "network", "reach"):
            with open(ROOT / "docs" / "data" / f"{name}.json", encoding="utf-8") as handle:
                handle.readline()
                header = json.loads(handle.readline().rstrip().rstrip(","))
            self.assertEqual(header["credit"], credits.DATA_CREDIT, name)
        numbers = sorted((GALLERY / "figure-data").glob("*.json"))
        self.assertEqual(len(numbers), 6)
        for path in (*numbers, GALLERY / "provenance.json", ROOT / "tools" / "report" / "graph-data.json"):
            self.assertEqual(json.loads(text(path))["credit"], credits.CONTENT_CREDIT, path.name)
        captions = json.loads(text(GALLERY / "captions.json"))
        self.assertEqual((captions["author"], captions["credit"]), (credits.AUTHOR, f"{credits.NOTICE}, {credits.LICENSE}"))

    def test_every_figure_carries_the_credit_inside_the_file(self):
        pictures = sorted([*(GALLERY / "png").glob("*.png"), *(REPORT / "figures").glob("*.png")])
        self.assertEqual(len(pictures), 12)
        for path in pictures:
            fields = credits.png_text(path.read_bytes())
            self.assertEqual((fields["Author"], fields["Source"]), (credits.AUTHOR, credits.TERMS), path.name)
            self.assertTrue(fields["Copyright"].startswith(f"{credits.NOTICE}, {credits.LICENSE}. Road data {credits.ROAD_DATA}"), path.name)
            title = json.loads(text(GALLERY / "figure-data" / f"{path.stem}.json"))["title"]
            self.assertEqual(fields["Title"], title, path.name)
            self.assert_packet(fields[credits.XMP_KEY], title, path.name)

    def test_the_picture_of_the_map_and_the_pdf_carry_it_too(self):
        picture = (REPORT / "figures" / "interactive-map.jpg").read_bytes()
        mark = b"http://ns.adobe.com/xap/1.0/\0"
        start = picture.index(mark)
        self.assertEqual(picture[start - 4:start - 2], b"\xff\xe1")
        size = int.from_bytes(picture[start - 2:start], "big")
        self.assert_packet(picture[start + len(mark):start - 2 + size].decode("utf-8"), credits.MAP, "interactive-map.jpg")

        pdf = (REPORT / "dallas-road-network-report.pdf").read_bytes()
        trailer = re.search(rb"/Root (\d+) 0 R\s*/Info (\d+) 0 R\s*/Prev \d+>>\s*startxref\s*(\d+)\s*%%EOF\s*$", pdf)
        self.assertIsNotNone(trailer, "run node tools/report/print_report.mjs")
        root, info, table = (int(number) for number in trailer.groups())
        entries = {int(number): int(at) for number, at in re.findall(rb"(?m)^(\d+) 1\n(\d{10}) 00000 n $", pdf[table:])}
        read = lambda number: pdf[entries[number]:pdf.index(b"\nendobj", entries[number])]
        for number in entries:
            self.assertTrue(read(number).startswith(b"%d 0 obj\n" % number), number)
        self.assertIn(f"/Author ({credits.AUTHOR})".encode(), read(info))
        self.assertIn(f"/Title ({credits.REPORT})".encode(), read(info))
        metadata = read(int(re.search(rb"/Metadata (\d+) 0 R", read(root)).group(1)))
        stream = metadata[metadata.index(b"stream\n") + 7:metadata.rindex(b"\nendstream")]
        self.assertEqual(len(stream), int(re.search(rb"/Length (\d+)", metadata).group(1)))
        self.assert_packet(stream.decode("utf-8"), credits.REPORT, "the PDF")

    def test_writing_the_credit_leaves_the_pixels_and_is_done_once(self):
        chunk = lambda kind, body: len(body).to_bytes(4, "big") + kind + body + zlib.crc32(kind + body).to_bytes(4, "big")
        pixels = chunk(b"IDAT", zlib.compress(b"\0" + b"\x20\x40\x60"))
        plain = credits.PNG_START + chunk(b"IHDR", bytes([0, 0, 0, 1, 0, 0, 0, 1, 8, 2, 0, 0, 0])) + chunk(b"tEXt", b"Author\0somebody else") + pixels + chunk(b"IEND", b"")
        signed = credits.png(plain, "Roads & <bridges>")
        self.assertIn(pixels, signed)
        self.assertNotIn(b"somebody else", signed)
        self.assertEqual(credits.png(signed, "Roads & <bridges>"), signed)
        self.assertEqual([kind for kind, _ in credits.png_chunks(signed)], [b"IHDR", *[b"tEXt"] * 4, b"iTXt", b"IDAT", b"IEND"])
        self.assert_packet(credits.png_text(signed)[credits.XMP_KEY], "Roads & <bridges>", "a small picture")
        with self.assertRaises(ValueError):
            credits.png(b"GIF89a", "no PNG")


if __name__ == "__main__":
    unittest.main()
