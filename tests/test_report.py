"""The report page's build (no database, no browser, no Node, no outputs/ folder: a stub map in a temporary folder)."""
import ast
import datetime as dt
import getpass
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from urllib.parse import urlsplit

from tools.report import build_report

BUILT = dt.date(2026, 12, 8)
STUB_MAP = "<!DOCTYPE html>\n<title>stub map</title>\n"
NUMBER = re.compile("[+−]?" r"\d+(?:[.,:]\d+)*")   # with its sign: "+159.4" must not pass for "−159.4"
FONT_HOSTS = {"fonts.googleapis.com", "fonts.gstatic.com"}
LINK_HOSTS = {"www.openstreetmap.org", "opendatacommons.org", "openfreemap.org", "www.openmaptiles.org", "www.usgs.gov"}
VIEWS = (("drive-time", "Drive time"), ("fire-stations", "Fire stations"), ("bridge-closure", "Bridge closure"))


class VisibleText(HTMLParser):
    """The text a reader sees (script and style left out), plus the alt, title and aria-label texts."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        self.parts.extend(value for name, value in attrs if name in ("alt", "title", "aria-label") and value)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def visible_text(html: str) -> str:
    parser = VisibleText()
    parser.feed(html)
    parser.close()
    return "\n".join(parser.parts)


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
    return {token for text in texts for token in NUMBER.findall(str(text))}


def declarations(block: str) -> dict:
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    return dict(re.findall(r"(--?[\w-]+|color-scheme)\s*:\s*([^;]+);", block))


def theme_blocks(page: str) -> tuple:
    light = re.search(r"^:root \{\n(.*?)\n\}", page, flags=re.S | re.M).group(1)
    dark = re.search(r'^:root\[data-theme="dark"\] \{\n(.*?)\n\}', page, flags=re.S | re.M).group(1)
    return declarations(light), declarations(dark)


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
        self.assertEqual(text.count(built), 1, "the build date is shown once")
        found = NUMBER.findall(text.replace(built, ""))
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
        self.assertEqual(theme_blocks(self.html), (light, dark))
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
        self.assertEqual(self.html.count("data-explore="), len(build_report.MAP_VIEWS))
        self.assertIn('id="map-shield"', self.html)
        self.assertRegex(self.html, r"<noscript>[^<]*<p[^>]*>[^<]*dallas-drive-time-map\.html")
        self.assertRegex(self.html, r'<p class="print-only">[^<]*dallas-drive-time-map\.html')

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
