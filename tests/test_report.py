# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""The report's build, its graphs and its published copy (no database, no browser, no Node, no outputs/ folder: a stub
map in a temporary folder)."""
import ast
import datetime as dt
import getpass
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from urllib.parse import urlsplit

from tools import credits
from tools.report import build_report, export_graph_data, graphs, publish_report

BUILT = dt.date(2026, 12, 8)
STUB_MAP = "<!DOCTYPE html>\n<title>stub map</title>\n"
NUMBER = re.compile("[+−]?" r"\d+(?:[.,:]\d+)*")   # with its sign: "+159.4" must not pass for "−159.4"
FONT_HOSTS = {"fonts.googleapis.com", "fonts.gstatic.com"}
LINK_HOSTS = {"www.openstreetmap.org", "opendatacommons.org", "openfreemap.org", "www.openmaptiles.org", "www.usgs.gov",
              "efkopru.github.io", "github.com", "creativecommons.org"}
VIEWS = (("drive-time", "Drive time"), ("fire-stations", "Fire stations"), ("bridge-closure", "Bridge closure"))


class VisibleText(HTMLParser):
    """The text a reader sees (script and style left out), plus the alt, title, aria-label and tooltip texts. The labels
    of the graphs' axes (class "tick") are kept apart: they are values of a scale, not data."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.tick = False
        self.parts, self.ticks = [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        self.tick = dict(attrs).get("class") == "tick"
        self.parts.extend(value for name, value in attrs if name in ("alt", "title", "aria-label", "data-tip") and value)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1
        self.tick = False

    def handle_data(self, data):
        if not self.skip:
            (self.ticks if self.tick else self.parts).append(data)


def read_page(html: str) -> VisibleText:
    parser = VisibleText()
    parser.feed(html)
    parser.close()
    return parser


def visible_text(html: str) -> str:
    return "\n".join(read_page(html).parts)


def picked(value, keys) -> list:
    """The strings and numbers stored under the given keys anywhere in a JSON value."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in keys and isinstance(item, (str, int, float)) and not isinstance(item, bool):
                found.append(item)
            else:
                found += picked(item, keys)
    elif isinstance(value, list):
        for item in value:
            found += picked(item, keys)
    return found


def strings(value) -> list:
    """Every string in a JSON value (for names)."""
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return [value] if isinstance(value, str) else []


def shown_strings(value) -> list:
    """Every display string of graph-data.json: the values, single or listed, of the keys shown and *_shown."""
    if isinstance(value, dict):
        return [text for key, item in value.items()
                for text in (strings(item) if key == "shown" or key.endswith("_shown") else shown_strings(item))]
    return [text for item in value for text in shown_strings(item)] if isinstance(value, list) else []


def source_tokens(gallery: Path) -> set:
    """The number-like tokens of the source fields the page may show, plus the values the build formats itself
    (counts with thousands separators, whole minutes of a time budget, dates, figure numbers of the file names).
    SQL, queries, hashes, coordinates and ids stored in the same files do not count."""
    load = lambda path: json.loads(path.read_text(encoding="utf-8"))
    captions, provenance = load(gallery / "captions.json"), load(gallery / "provenance.json")
    texts = [captions["intro"], captions.get("context", "")]
    for image in captions["images"]:
        number = Path(image["file"]).name[:2]
        texts += [number, str(int(number)), image["step"], image["title"], image["caption"], image["alt"]]
    roads, stations = provenance["data"]["roads"], provenance["data"]["fire_stations"]
    texts += [roads["license"], roads["source"], build_report.day(roads["osm_base"]),
              build_report.days_in(stations["source_and_download"]), stations["used"],
              *provenance["software"].keys(), *provenance["software"].values()]
    for path in sorted((gallery / "figure-data").glob("*.json")):
        data = load(path)
        texts += [data.get(key, "") for key in ("title", "subtitle", "caption", "alt")]
        texts += picked(data.get("numbers", {}), {"display", "shown", "shown_mi"})
        texts += picked(data.get("displayed", {}), {"shown", "shown_mi", "osm_name", "municipality", "label"})
        texts += strings(data.get("names", {}))
        counts = picked(data.get("displayed", {}), {"listed"})
        if path.name.startswith("01-"):
            counts += picked(data.get("numbers", {}), {"value"})
        texts += [f"{int(value):,}" for value in counts if value == int(value)]
        budgets = picked(data.get("parameters", {}), {"budget_s", "threshold_s"})
        budgets += [band[1] for band in data.get("parameters", {}).get("bands_s", [])]
        texts += [str(int(seconds // 60)) for seconds in budgets if not seconds % 60]
    texts += shown_strings(load(build_report.GRAPH_DATA))
    hosted = build_report.hosted_checks(build_report.RECORD)
    texts += [build_report.day(hosted["date"]), *hosted["older"].values(), *hosted["newer"].values()]
    texts += [str(number) for number in range(1, len(build_report.GRAPHS) + 1)]
    texts += [credits.NOTICE, credits.LICENSE, credits.LICENSE_NAME]
    return {token for text in texts for token in NUMBER.findall(str(text))}


def declarations(block: str) -> dict:
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    return dict(re.findall(r"(--?[\w-]+|color-scheme)\s*:\s*([^;]+);", block))


def theme_blocks(page: str) -> tuple:
    light = re.search(r"^:root \{\n(.*?)\n\}", page, flags=re.S | re.M).group(1)
    dark = re.search(r'^:root\[data-theme="dark"\] \{\n(.*?)\n\}', page, flags=re.S | re.M).group(1)
    return declarations(light), declarations(dark)


def tone_block(page: str, tone: str) -> dict:
    return declarations(re.search(rf'^\[data-tone="{tone}"\] \{{\n(.*?)\n\}}', page, flags=re.S | re.M).group(1))


class ReportBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "out"
        cls.out.mkdir()
        (cls.out / build_report.MAP_FILE).write_text(STUB_MAP, encoding="utf-8", newline="\n")
        cls.report = build_report.build(cls.out, built=BUILT)
        cls.raw = cls.report.read_bytes()
        cls.html = cls.raw.decode("utf-8")
        cls.captions = json.loads((build_report.GALLERY / "captions.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_figure_is_copied_and_shown_with_its_alt_text(self):
        for image in self.captions["images"]:
            name = Path(image["file"]).name
            copy = self.out / build_report.FIGURE_DIR / name
            self.assertTrue(copy.is_file(), name)
            self.assertEqual(copy.read_bytes(), (build_report.GALLERY / image["file"]).read_bytes(), name)
            src = f"{build_report.FIGURE_DIR}/{name}"
            section = re.search(rf'<section class="figure" id="figure-{name[:2]}".*?</section>', self.html, flags=re.S).group(0)
            self.assertIn(f'<a class="shot" href="{src}"><img src="{src}" alt="{html.escape(image["alt"], quote=True)}"', section)
            for key in ("step", "title", "caption"):
                self.assertIn(html.escape(image[key], quote=True), section, f"{name}: {key}")
        self.assertEqual(self.html.count('<section class="figure"'), len(self.captions["images"]))

    def test_every_number_on_the_page_comes_from_a_source(self):
        text = visible_text(self.html)
        built = build_report.day(BUILT.isoformat())
        self.assertEqual(text.count(f"Report built {built}."), 2, "the build date is shown at the end, and in print at the top")
        found = NUMBER.findall(text.replace(f"Report built {built}.", ""))
        self.assertGreater(len(found), 100, "the page shows the figures' numbers")
        unknown = sorted(set(found) - source_tokens(build_report.GALLERY))
        self.assertEqual(unknown, [], "numbers on the page that no source holds")

    def test_prose_written_for_the_page_holds_no_digit(self):
        template = build_report.TEMPLATE.read_text(encoding="utf-8")
        prose = build_report.PLACEHOLDER.sub("", visible_text(template))
        self.assertIsNone(re.search(r"\d", prose), "template.html prose")
        for key, value in build_report.TEXT.items():
            self.assertIsNone(re.search(r"\d", value), f"TEXT[{key!r}]")

    def test_strings_in_the_build_script_hold_no_digit(self):
        """A number typed into any string of build_report.py could reach the page without a source. Only docstrings,
        error messages, format specs, regular expressions, heading tags, the encoding name and the figure numbers
        of the file names may hold digits."""
        tree = ast.parse(Path(build_report.__file__).read_text(encoding="utf-8"))
        allowed = set()
        for node in ast.walk(tree):
            body = getattr(node, "body", None)
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and body and isinstance(body[0], ast.Expr):
                allowed.add(id(body[0].value))
            elif isinstance(node, ast.FormattedValue) and node.format_spec is not None:
                allowed.update(id(part) for part in ast.walk(node.format_spec))
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                  and node.func.value.id == "re" and node.args):
                allowed.add(id(node.args[0]))
            elif isinstance(node, ast.Raise) and node.exc is not None:
                allowed.update(id(part) for part in ast.walk(node.exc))
        found = [node.value for node in ast.walk(tree)
                 if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in allowed
                 and re.search(r"\d", re.sub(r"</?h[1-6]\b|\butf-8\b", "", node.value))
                 and node.value not in build_report.FIGURES]
        self.assertEqual(found, [], "strings with digits in build_report.py")

    def test_interface_tokens_and_typefaces_equal_the_map_page(self):
        page = build_report.MAP_SOURCE.read_text(encoding="utf-8")
        light, dark = theme_blocks(page)
        self.assertIn("--ink", light)
        self.assertIn("--font-display", light)
        # The graphs wear three colors of the map; everything else in the two blocks is the map page's interface.
        for theme, shown, tone in zip((light, dark), theme_blocks(self.html), ("light", "dark")):
            series = {name: tone_block(page, tone)[name] for name in ("--within", "--beyond", "--net")}
            self.assertEqual(shown, {**theme, **series}, tone)
        font = re.search(r'<link rel="stylesheet" href="https://fonts\.googleapis\.com/[^"]*">', page).group(0)
        self.assertIn(font, self.html)

    def test_only_google_fonts_is_a_remote_host(self):
        for match in re.finditer(r'<(?:img|script|iframe|link|source|video|audio)\b[^>]*?\b(?:src|href)="([^"]*)"', self.html):
            url = match.group(1)
            if urlsplit(url).scheme in ("http", "https"):
                self.assertIn(urlsplit(url).hostname, FONT_HOSTS, url)
            else:
                self.assertFalse(url.startswith("//"), url)
        hosts = {urlsplit(url).hostname for url in re.findall(r"https?://[^\s\"'<>)]+", self.html)}
        self.assertLessEqual(hosts, FONT_HOSTS | LINK_HOSTS)
        self.assertNotIn("url(http", self.html.replace(" ", ""))

    def test_map_embed_view_buttons_and_full_screen_link(self):
        iframe = re.search(r"<iframe ([^>]*)></iframe>", self.html).group(1)
        self.assertIn(f'src="{build_report.MAP_FILE}#drive-time"', iframe)
        self.assertIn('loading="lazy"', iframe)
        self.assertRegex(iframe, r'title="[^"]+"')
        buttons = re.findall(r'<button type="button" data-map-view="([a-z-]+)">([^<]+)</button>', self.html)
        self.assertEqual(tuple(buttons), VIEWS)
        self.assertNotIn("aria-pressed", self.html, "the map's own control can change the view, so the buttons show no state")
        self.assertRegex(self.html, rf'<a class="button" id="map-full" href="{re.escape(build_report.MAP_FILE)}">Open the map full screen</a>')
        for number, view in build_report.MAP_VIEWS.items():
            section = re.search(rf'<section class="figure" id="figure-{number}".*?</section>', self.html, flags=re.S).group(0)
            self.assertIn(f'data-explore="{view}">Explore on the map</button>', section)
        for name, view in build_report.GRAPH_VIEWS.items():
            section = re.search(rf'<section class="graph" id="graph-{name}".*?</section>', self.html, flags=re.S).group(0)
            self.assertIn(f'data-explore="{view}">Explore on the map</button>', section)
        self.assertEqual(self.html.count("data-explore="), len(build_report.MAP_VIEWS) + len(build_report.GRAPH_VIEWS))
        self.assertIn('id="map-shield"', self.html)
        self.assertRegex(self.html, r"<noscript>[^<]*<p[^>]*>[^<]*need JavaScript")
        picture = re.search(r'<figure class="print-only map-picture">.*?</figure>', self.html, flags=re.S).group(0)
        self.assertIn(f'src="{build_report.FIGURE_DIR}/{build_report.MAP_PICTURE}"', picture)
        self.assertIn(f'href="{build_report.SITE}"', picture)

    def test_the_hosted_checks_come_from_the_validation_record(self):
        hosted = build_report.hosted_checks(build_report.RECORD)
        self.assertEqual(set(hosted["older"]), {"postgresql", "postgis", "pgrouting"})
        checks = re.search(r'<section class="part" id="checks".*?</section>', self.html, flags=re.S).group(0)
        for setup in ("older", "newer"):
            self.assertIn("PostgreSQL {postgresql} with PostGIS {postgis} and pgRouting {pgrouting}".format(**hosted[setup]), checks)
        self.assertIn(f"On {build_report.day(hosted['date'])}, GitHub ran", checks)
        self.assertIn("They do not load the Dallas network.", checks)
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder) / "VALIDATION.md"
            record.write_text("# Validation record\n", encoding="utf-8")
            with self.assertRaises(build_report.BuildError):
                build_report.hosted_checks(record)

    def test_output_has_lf_line_ends_and_no_local_paths_or_account_names(self):
        self.assertNotIn(b"\r", self.raw)
        self.assertIsNone(re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]", self.html), "a drive path")
        for fragment in ("file:", "/Users/", "/home/", str(build_report.ROOT), build_report.ROOT.as_posix()):
            self.assertNotIn(fragment, self.html)
        for name in {getpass.getuser(), Path.home().name}:
            if len(name) >= 3:
                self.assertIsNone(re.search(rf"\b{re.escape(name)}\b", self.html, flags=re.I), "an account name")

    def test_a_missing_map_stops_the_build(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(build_report.BuildError) as caught:
                build_report.build(Path(folder), built=BUILT)
            self.assertIn("build the map first with tools/interactive_map/build_page.py", str(caught.exception))
            self.assertFalse((Path(folder) / build_report.REPORT_FILE).exists())


class GraphTests(unittest.TestCase):
    """The four graphs: their numbers against the figures and the map, and the drawing against the numbers."""

    @classmethod
    def setUpClass(cls):
        load = lambda path: json.loads(path.read_text(encoding="utf-8"))
        cls.data = load(build_report.GRAPH_DATA)
        cls.meta = {record["name"]: record["value"] for record in load(build_report.ROOT / "docs" / "data" / "meta.json")[1:]}
        cls.figure = lambda self, name: load(build_report.GALLERY / "figure-data" / f"{name}.json")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / build_report.MAP_FILE).write_text(STUB_MAP, encoding="utf-8", newline="\n")
            cls.html = build_report.build(Path(folder), built=BUILT).read_text(encoding="utf-8")

    def section(self, name: str) -> str:
        return re.search(rf'<section class="graph" id="graph-{name}".*?</section>', self.html, flags=re.S).group(0)

    def test_the_curves_are_the_published_maps(self):
        """The graphs and the map's time slider read the same curves."""
        reach, stations = dict(self.data["reach"]), dict(self.data["stations"])
        self.assertEqual(reach.pop("budget_seconds"), self.meta["scenarios.closure"]["budget_seconds"])
        self.assertEqual(reach, self.meta["scenarios.closure"]["curve"])
        for key in ("budget_seconds", "threshold_seconds", "total"):
            self.assertEqual(stations.pop(key), self.meta["scenarios.stations"][key])
        self.assertEqual(stations, self.meta["scenarios.stations"]["curve"])
        self.assertEqual(self.data["network_built_at"], self.meta["snapshot"]["network_built_at"])

    def test_the_road_classes_add_up_to_the_figures_totals(self):
        network, fire = self.figure("02-dallas-network"), self.figure("05-fire-station-reach")
        rows, city = self.data["classes"], self.data["city"]
        for row in (*rows, city):
            for pair in (("posted", "default"), ("within", "beyond")):
                self.assertAlmostEqual(sum(row[part]["meters"] for part in pair), row["meters"], delta=0.01)
                self.assertAlmostEqual(sum(row[part]["share"] for part in pair), 1, places=5)
        total = lambda *path: sum(row[path[0]] if len(path) == 1 else row[path[0]][path[1]] for row in rows)
        self.assertAlmostEqual(total("meters"), network["numbers"]["city_m"]["value"], delta=0.5)
        self.assertAlmostEqual(total("posted", "meters"), network["numbers"]["source_posted_maxspeed"]["value"]["length_m"], delta=0.5)
        self.assertAlmostEqual(total("within", "meters"), fire["displayed"]["within_4_min"]["value_m"], delta=0.5)
        self.assertEqual(city["shown"], network["numbers"]["city_m"]["display"])
        self.assertTrue(network["numbers"]["source_posted_maxspeed"]["display"].startswith(city["posted"]["share_shown"] + " · "))
        self.assertEqual(city["within"]["share_shown"], fire["displayed"]["share_within_4_min"]["shown"])
        recorded = fire["context"]["by_highway_class"]
        for row in rows:
            self.assertAlmostEqual(row["meters"], sum(float(recorded[highway]["city_m"]) for highway in row["highway"]), delta=0.5)
        self.assertEqual(sorted(highway for row in rows for highway in row["highway"]), sorted(recorded))

    def test_a_class_without_a_place_in_the_graphs_stops_the_export(self):
        rows = export_graph_data.class_rows({"motorway": {"posted maxspeed": 30.0, "class median": 10.0}}, {"motorway": 25.0})
        self.assertEqual([(row["key"], row["posted"]["share_shown"], row["within"]["share_shown"]) for row in rows], [("freeway", "75%", "62%")])
        with self.assertRaises(export_graph_data.ExportError):
            export_graph_data.class_rows({"bridleway": {"class median": 10.0}}, {})
        with self.assertRaises(export_graph_data.ExportError):
            export_graph_data.expect("a total", 100.0, 101.0)

    def test_axis_steps_are_round_and_cover_the_scale(self):
        self.assertEqual(graphs.ticks(1671.2), [0, 500, 1000, 1500])
        self.assertEqual(graphs.ticks(100), [0, 25, 50, 75, 100])
        self.assertEqual(graphs.ticks(2549.3), [0, 1000, 2000])
        self.assertEqual(graphs.ticks(0.8), [0, 0.2, 0.4, 0.6000000000000001, 0.8])

    def test_the_lines_and_the_axis_labels_share_one_scale(self):
        curves = {"reach": [[meters / build_report.MILE_M for meters in self.data["reach"][run]["meters"]] for run in ("open", "closed")],
                  "stations": [[100 * meters / self.data["stations"]["total"]["meters"] for meters in self.data["stations"]["meters"]]]}
        for name, lines in curves.items():
            section = self.section(name)
            axis = re.search(r'<div class="y-axis".*?</div>', section, flags=re.S).group(0)
            ticks = [(float(at), float(re.sub(r"[^\d.]", "", text))) for at, text in re.findall(r'bottom:([\d.]+)%">([^<]+)<', axis)]
            scale = ticks[-1][0] / ticks[-1][1]
            for at, value in ticks:
                self.assertAlmostEqual(at, value * scale, places=2)
            drawn = [[100 - float(point.split(",")[1]) for point in path[1:].split(" L")]
                     for path in re.findall(r'<path class="line"[^>]* d="([^"]+)"', section)][::-1]
            self.assertEqual(len(drawn), len(lines), name)
            for path, values in zip(drawn, lines):
                self.assertEqual(len(path), len(values))
                for y, value in zip(path, values):
                    self.assertAlmostEqual(y, value * scale, places=1)
            minutes = re.findall(r'left:([\d.]+)%">(\d+)<', re.search(r'<div class="x-axis".*?</div>', section, flags=re.S).group(0))
            self.assertEqual([(round(float(left), 1), int(text)) for left, text in minutes], [(12.5 * k, k) for k in range(9)])

    def test_the_bars_have_the_lengths_of_their_classes(self):
        longest = max(row["meters"] for row in self.data["classes"])
        for name, parts, whole in (("classes", ("within", "beyond"), None), ("speeds", ("posted", "default"), longest)):
            rows = re.findall(r'<div class="bar-row".*?<span class="bar-name">([^<]+)</span><span class="bar">(.*?)</span><b class="bar-value">([^<]+)</b>',
                              self.section(name), flags=re.S)
            self.assertEqual([row[0] for row in rows], [row["label"] for row in self.data["classes"]])
            for (_, bars, value), row in zip(rows, self.data["classes"]):
                widths = [float(width) for width in re.findall(r"width:([\d.]+)%", bars)]
                self.assertEqual(value, row[parts[0]]["share_shown"])
                for width, part in zip(widths, parts):
                    self.assertAlmostEqual(width, 100 * row[part]["meters"] / (whole or row["meters"]), places=2)

    def test_every_graph_has_a_table_and_a_text_for_screen_readers(self):
        self.assertEqual(self.html.count('<section class="graph"'), len(build_report.GRAPHS))
        for number, name in enumerate(build_report.GRAPHS, 1):
            section = self.section(name)
            self.assertIn(f">Graph {number} · ", section)
            self.assertRegex(section, r'role="img"[^>]* aria-label="[^"]{80,}"')
            self.assertRegex(section, r'<details class="numbers"><summary>Show the numbers</summary><table><caption class="sr-only">[^<]+</caption>')
            self.assertGreaterEqual(section.count('<th scope="row"'), 8)

    def test_the_readings_are_the_shown_values_of_every_step(self):
        readings = json.loads(re.search(r'<script type="application/json" id="graph-data">(.*?)</script>', self.html, flags=re.S).group(1))
        self.assertEqual(set(readings), {"reach", "stations"})
        reach, stations = self.data["reach"], self.data["stations"]
        self.assertEqual([row["shown"] for row in readings["reach"]["rows"]], [reach["open"]["shown"], reach["closed"]["shown"], reach["lost_shown"]])
        self.assertEqual([row["shown"] for row in readings["stations"]["rows"]], [stations["share_shown"], stations["shown"], stations["beyond_shown"]])
        self.assertEqual([len(line) for line in readings["reach"]["heights"]], [len(reach["open"]["meters"])] * 2)


def bookmarks(pdf: bytes) -> list[str]:
    """The titles of a PDF's bookmarks: every object with a title except the document information."""
    titles = []
    for body in re.findall(rb"(?<!\d)\d+ 0 obj\b(.*?)\bendobj", pdf, flags=re.S):
        title = re.search(rb"/Title (?:\(((?:\\.|[^\\)])*)\)|<([0-9A-Fa-f]+)>)", body)
        if title and b"/Producer" not in body:
            titles.append(bytes.fromhex(title.group(2).decode()).decode("utf-16") if title.group(2)
                          else re.sub(rb"\\(.)", rb"\1", title.group(1)).decode("latin-1"))
    return titles


class PublishedReportTests(unittest.TestCase):
    """docs/report/ holds the report that GitHub Pages serves, with its PDF; both must stay in step with the sources."""

    docs = publish_report.DOCS

    def test_the_published_page_is_what_the_sources_give(self):
        record = publish_report.read_record(self.docs)
        with tempfile.TemporaryDirectory() as folder:
            docs = Path(folder) / "docs"
            (docs / "report").mkdir(parents=True)
            (docs / "index.html").write_text(STUB_MAP, encoding="utf-8", newline="\n")
            page = build_report.build(docs / "report", dt.date.fromisoformat(record["built"]), layout=build_report.PUBLISHED)
            self.assertEqual((self.docs / "index.html").read_bytes(), page.read_bytes(),
                             "run tools/report/publish_report.py and print_report.mjs after a change to the report or its sources")
            for copy in sorted((docs / "report" / "figures").glob("*.png")):
                self.assertEqual((self.docs / "figures" / copy.name).read_bytes(), copy.read_bytes(), copy.name)
        self.assertEqual(record["html_sha256"], publish_report.sha256(self.docs / "index.html"))

    def test_the_pdf_was_printed_from_the_published_page(self):
        record = publish_report.read_record(self.docs)
        pdf = (self.docs / build_report.PDF_FILE).read_bytes()
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertEqual(record["pdf"], {"file": build_report.PDF_FILE, "sha256": hashlib.sha256(pdf).hexdigest(), "pages": record["pdf"]["pages"],
                                         "printed_from_sha256": record["html_sha256"]}, "run node tools/report/print_report.mjs")
        self.assertGreaterEqual(record["pdf"]["pages"], 10)
        self.assertTrue((self.docs / "figures" / build_report.MAP_PICTURE).read_bytes().startswith(b"\xff\xd8\xff"))
        for private in (b"file:/", b"127.0.0.1", b"localhost"):
            self.assertNotIn(private, pdf)

    def test_the_pdfs_bookmarks_are_the_pages_headings(self):
        """The browser makes them from the headings as painted, so a heading painted twice or a space lost at a line's
        end shows here."""
        page = (self.docs / "index.html").read_text(encoding="utf-8")
        headings = [html.unescape(re.sub(r"<[^>]+>", "", heading)) for heading in re.findall(r"<h[1-6]\b[^>]*>(.*?)</h[1-6]>", page, flags=re.S)]
        self.assertGreaterEqual(len(headings), 10)
        self.assertCountEqual(bookmarks((self.docs / build_report.PDF_FILE).read_bytes()), headings)

    def test_the_published_page_finds_the_map_the_pdf_and_the_record(self):
        page = (self.docs / "index.html").read_text(encoding="utf-8")
        self.assertIn('src="../index.html#drive-time"', page)
        self.assertIn("var MAP = '../index.html';", page)
        self.assertTrue((self.docs / ".." / "index.html").resolve().is_file())
        self.assertIn(f'<a class="button" href="{build_report.PDF_FILE}">Download the PDF</a>', page)
        self.assertIn('href="https://github.com/efkopru/postgres-routing-network/blob/main/VALIDATION.md"', page)
        self.assertNotIn(build_report.MAP_FILE, page)

    def test_the_date_stays_while_nothing_else_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            docs = Path(folder) / "docs" / "report"
            docs.mkdir(parents=True)
            (docs.parent / "index.html").write_text(STUB_MAP, encoding="utf-8", newline="\n")
            _, first = publish_report.publish(docs, BUILT)
            _, again = publish_report.publish(docs)
            self.assertEqual((first["built"], again), (BUILT.isoformat(), first))
            (docs / "index.html").write_bytes(b"changed")
            _, later = publish_report.publish(docs)
            self.assertEqual(later["built"], dt.date.today().isoformat())


class MissingSourceTests(unittest.TestCase):
    """A gallery copy (with placeholder PNGs) in which one source file or one value is missing."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.gallery = root / "gallery"
        (self.gallery / "png").mkdir(parents=True)
        shutil.copytree(build_report.GALLERY / "figure-data", self.gallery / "figure-data")
        for name in ("captions.json", "provenance.json"):
            shutil.copyfile(build_report.GALLERY / name, self.gallery / name)
        for png in (build_report.GALLERY / "png").glob("*.png"):
            (self.gallery / "png" / png.name).write_bytes(b"png")
        self.out = root / "out"
        self.out.mkdir()
        (self.out / build_report.MAP_FILE).write_text(STUB_MAP, encoding="utf-8", newline="\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_the_gallery_copy_builds(self):
        build_report.build(self.out, built=BUILT, gallery=self.gallery)
        self.assertTrue((self.out / build_report.REPORT_FILE).is_file())

    def test_a_missing_figure_data_file_stops_the_build(self):
        (self.gallery / "figure-data" / "05-fire-station-reach.json").unlink()
        with self.assertRaises(build_report.BuildError) as caught:
            build_report.build(self.out, built=BUILT, gallery=self.gallery)
        self.assertIn("05-fire-station-reach.json", str(caught.exception))
        self.assertFalse((self.out / build_report.REPORT_FILE).exists())

    def test_a_missing_value_stops_the_build(self):
        path = self.gallery / "figure-data" / "04-drive-time.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["numbers"]["cumulative_8_min_m"]["display"]
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(build_report.BuildError) as caught:
            build_report.build(self.out, built=BUILT, gallery=self.gallery)
        self.assertIn("04-drive-time.json", str(caught.exception))
        self.assertIn("cumulative_8_min_m.display", str(caught.exception))

    def test_a_missing_figure_stops_the_build(self):
        (self.gallery / "png" / "02-dallas-network.png").unlink()
        with self.assertRaises(build_report.BuildError) as caught:
            build_report.build(self.out, built=BUILT, gallery=self.gallery)
        self.assertIn("02-dallas-network.png", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
