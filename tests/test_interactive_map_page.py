"""The interactive map's page source and its build step (no database, no browser)."""
import contextlib
import io
import json
from pathlib import Path
import re
import tempfile
import unittest

from tools.interactive_map import build_page

PAGE = build_page.PAGE
REMOTE_HOSTS = {"cdnjs.cloudflare.com", "fonts.googleapis.com", "fonts.gstatic.com"}
VIEWS = ("drive-time", "fire-stations", "bridge-closure")


def sample_data(folder: Path, **replace) -> dict:
    """Four small data files in the exporter's layout: an array with one record per line."""
    texts = {
        "meta": '[\n{"format": 1, "file": "meta"},\n{"name": "credits", "value": "a </script> b <!-- c <script> d"}\n]\n',
        "context": '[\n{"format":1,"file":"context"},\n{"kind":"river","name":null,"lines":[[[-96.8,32.7],[-96.7,32.8]]]}\n]\n',
        "network": '[\n{"format":1,"file":"network","edges":1},\n{"name":"mph","dtype":"u8","length":1,"gzip_base64":"H4sIAA+/=="}\n]\n',
        "reach": '[\n{"format":1,"file":"reach"},\n{"name":"open_edge","dtype":"u32","length":0,"gzip_base64":""}\n]\n',
    }
    texts.update(replace)
    (folder / "data").mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        if text is not None:
            (folder / "data" / f"{name}.json").write_bytes(text.encode("utf-8"))
    return texts


def inlined(html: str) -> dict:
    """The text of each data tag of a single-file page."""
    found = re.findall(r'<script type="application/json" id="data-([a-z]+)">\n(.*?)\n</script>', html, flags=re.S)
    return dict(found)


class PageSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = PAGE.read_bytes()
        cls.page = cls.raw.decode("utf-8")
        cls.css = re.search(r"<style>(.*?)</style>", cls.page, flags=re.S).group(1)
        cls.scripts = re.findall(r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", cls.page, flags=re.S)

    def test_it_is_one_utf8_document_with_lf_line_ends(self):
        self.assertTrue(self.page.startswith("<!DOCTYPE html>\n"))
        self.assertNotIn(b"\r", self.raw)
        self.assertTrue(self.page.endswith("</html>\n"))
        self.assertEqual(self.page.count("<html"), 1)

    def test_a_short_description_follows_the_title(self):
        match = re.search(r'<title>Dallas Drive-Time Map</title>\n<meta name="description" content="([^"]+)">\n', self.page)
        self.assertIsNotNone(match)
        self.assertLessEqual(len(match.group(1)), 170)

    def test_the_viewport_and_the_one_screen_height(self):
        self.assertIn('<meta name="viewport" content="width=device-width, initial-scale=1">', self.page)
        self.assertNotIn("viewport-fit", self.page)
        self.assertIsNone(re.search(r"\d(?:s|l|d)?vh\b", self.page))
        self.assertRegex(self.css, r"html, body \{ height: 100%;")

    def test_remote_resources_come_only_from_the_allowed_hosts_at_pinned_versions(self):
        urls = re.findall(r"https?://[^\s\"'<>)]+", self.page)
        self.assertEqual({re.match(r"https?://([^/]+)", url).group(1) for url in urls}, REMOTE_HOSTS)
        self.assertTrue(all(url.startswith("https://") for url in urls))
        library = [url for url in urls if "cdnjs.cloudflare.com" in url]
        self.assertEqual(sorted(library), [
            "https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.css",
            "https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js",
        ])

    def test_scripts_are_the_map_library_and_one_inline_script_after_the_data_marker(self):
        self.assertEqual(len(self.scripts), 2)
        (library_attrs, library_body), (inline_attrs, inline_body) = self.scripts
        self.assertIn('src="https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js"', library_attrs)
        self.assertEqual(library_body, "")
        self.assertEqual(inline_attrs, "")
        self.assertLess(self.page.index(build_page.MARKER), self.page.index("<script"))
        self.assertEqual(self.page.count(build_page.MARKER), 1)

    def test_the_source_carries_no_data(self):
        self.assertNotIn('id="data-', self.page)
        self.assertNotIn("gzip_base64\":", self.page)
        self.assertLess(len(self.raw), 200_000)

    def test_the_loader_reads_inline_tags_first_and_relative_files_otherwise(self):
        script = self.scripts[1][1]
        self.assertIn("$('data-' + name)", script)
        self.assertIn("fetch('data/' + name + '.json')", script)
        for name in build_page.DATA_FILES:
            self.assertRegex(script, rf"(loadRecords|decodeFile)\('{name}'\)")

    def test_the_three_views_are_radio_buttons_and_hash_names(self):
        for view in VIEWS:
            self.assertIn(f'<input type="radio" name="view" id="view-{view}" value="{view}"', self.page)
        self.assertIn("const VIEWS = ['drive-time', 'fire-stations', 'bridge-closure'];", self.page)
        self.assertIn("window.addEventListener('hashchange'", self.page)
        self.assertEqual(self.page.count(" checked>"), 1)

    def test_the_closure_legend_names_every_line_the_view_draws(self):
        panel = self.page[self.page.index("function bridgeClosurePanel"):self.page.index("function renderPanel")]
        for text in ("'Road still within '", "'Road lost with the bridges closed'", "'Trip, bridges open'", "'Trip, bridges closed'",
                     "'Other roads, beyond '", "'Dallas city limit'"):
            self.assertIn(text, panel)

    def test_the_page_uses_no_dialogs_storage_or_other_browser_extras(self):
        script = self.scripts[1][1]
        for refused in (r"\balert\(", r"\bconfirm\(", r"\bprompt\(", r"window\.open", r"localStorage", r"sessionStorage",
                        r"geolocation", r"clipboard", r"\bdownload\b", r"XMLHttpRequest", r"new WebSocket", r"serviceWorker"):
            self.assertIsNone(re.search(refused, script), refused)

    def test_the_theme_is_light_only_with_the_figure_palette_as_tokens(self):
        root = re.search(r":root \{(.*?)\n\}", self.css, flags=re.S).group(1)
        self.assertIn("color-scheme: light;", root)
        self.assertNotIn("prefers-color-scheme", self.page)
        self.assertNotIn("data-theme", self.page)
        tokens = dict(re.findall(r"(--[a-z0-9-]+): (#[0-9a-f]{6});", root))
        expected = {"--ink": "#101126", "--muted": "#43505d", "--faint": "#6b7884", "--hair": "#d9e1e8", "--map": "#f2f5f8",
                    "--water": "#d3e2ee", "--water-line": "#a9c3da", "--road": "#c5cdd5", "--road-major": "#9ba8b4",
                    "--blue": "#257de0", "--orange": "#f47230", "--critical": "#dc3c3d",
                    "--band-1": "#0e3d7e", "--band-2": "#1b64be", "--band-3": "#338ced", "--band-4": "#6aabf1"}
        for name, color in expected.items():
            self.assertEqual(tokens.get(name), color, name)

    def test_the_palette_is_the_figures_palette(self):
        kit = (Path(build_page.ROOT) / "tools" / "figures" / "kit.py").read_text(encoding="utf-8")
        root = re.search(r":root \{(.*?)\n\}", self.css, flags=re.S).group(1)
        tokens = dict(re.findall(r"(--[a-z0-9-]+): (#[0-9a-f]{6});", root))
        palette = dict(re.findall(r'"([a-z_]+)": "(#[0-9a-f]{6})"', kit))
        for key, token in (("ink", "--ink"), ("muted", "--muted"), ("faint", "--faint"), ("hair", "--hair"), ("map", "--map"),
                           ("water", "--water"), ("water_line", "--water-line"), ("road", "--road"),
                           ("road_major", "--road-major"), ("blue", "--blue"), ("orange", "--orange"), ("critical", "--critical")):
            self.assertEqual(tokens[token], palette[key], key)
        bands = re.search(r'"bands": \[([^\]]+)\]', kit).group(1)
        self.assertEqual(re.findall(r"#[0-9a-f]{6}", bands), [tokens[f"--band-{i}"] for i in (1, 2, 3, 4)])

    def test_no_text_is_smaller_than_12_px(self):
        sizes = [float(size) for size in re.findall(r"font-size: ([0-9.]+)px", self.css)]
        sizes += [float(size) for size in re.findall(r"font: (?:\d+ )?([0-9.]+)px", self.css)]
        self.assertGreater(len(sizes), 20)
        self.assertGreaterEqual(min(sizes), 12)

    def test_fonts_have_fallback_stacks(self):
        self.assertRegex(self.css, r'--font-display: "Barlow Semi Condensed", .+sans-serif;')
        self.assertRegex(self.css, r'--font-body: "Public Sans", .+sans-serif;')
        self.assertIn("family=Barlow+Semi+Condensed", self.page)
        self.assertIn("family=Public+Sans", self.page)
        self.assertIn("font-variant-numeric: tabular-nums", self.css)

    def test_the_map_style_has_no_glyphs_sprite_or_text_layer(self):
        script = self.scripts[1][1]
        self.assertNotIn("glyphs", script)
        self.assertNotIn("sprite", script)
        self.assertNotIn("type: 'symbol'", script)
        self.assertNotIn("queryRenderedFeatures", script)
        self.assertEqual(set(re.findall(r"type: '(geojson|vector|raster|image|video)'", script)), {"geojson"})

    def test_motion_respects_the_reduced_motion_setting(self):
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        self.assertIn("matchMedia('(prefers-reduced-motion: reduce)')", self.scripts[1][1])


class InlineDataTests(unittest.TestCase):
    def test_script_safe_text_parses_to_the_same_value_and_cannot_end_a_script_element(self):
        value = [{"name": "a</script><script>alert(1)</script>", "note": "<!-- x --> 1 < 2 > 0 & " + chr(0x2028)}, "</SCRIPT", "<"]
        for text in (json.dumps(value), json.dumps(value, ensure_ascii=False)):
            safe = build_page.script_safe(text)
            self.assertNotIn("<", safe)
            self.assertEqual(json.loads(safe), value)

    def test_plain_json_is_left_as_it_is(self):
        text = '[\n{"format":1,"file":"reach"},\n{"name":"open_f","dtype":"u16","length":2,"gzip_base64":"H4sI+/=="}\n]'
        self.assertEqual(build_page.script_safe(text), text)

    def test_a_data_tag_names_its_file_and_keeps_one_record_per_line(self):
        tag = build_page.data_tag("meta", '[\n{"format": 1, "file": "meta"}\n]')
        self.assertEqual(tag, '<script type="application/json" id="data-meta">\n[\n{"format": 1, "file": "meta"}\n]\n</script>')

    def test_the_single_file_holds_the_four_files_in_order_where_the_marker_stood(self):
        page = f"<!DOCTYPE html>\n<body>\n<main></main>\n{build_page.MARKER}\n<script>run()</script>\n</body>\n"
        payloads = {name: f'[\n{{"format": 1, "file": "{name}"}}\n]' for name in build_page.DATA_FILES}
        html = build_page.single_file(page, payloads)
        self.assertNotIn(build_page.MARKER, html)
        self.assertEqual([name for name, _ in re.findall(r'id="data-([a-z]+)">\n(.*?)\n</script>', html, flags=re.S)],
                         list(build_page.DATA_FILES))
        self.assertEqual(inlined(html), payloads)
        self.assertTrue(html.startswith("<!DOCTYPE html>\n<body>\n<main></main>\n<script type="))
        self.assertTrue(html.endswith("</script>\n<script>run()</script>\n</body>\n"))

    def test_the_single_file_needs_all_four_files(self):
        with self.assertRaisesRegex(build_page.BuildError, "no data for reach"):
            build_page.single_file(build_page.MARKER, {name: "[]" for name in build_page.DATA_FILES[:3]})


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.out = Path(self.temp.name) / "dallas-map"
        self.single = Path(self.temp.name) / "dallas-drive-time-map.html"

    def test_build_copies_the_page_and_writes_the_single_file(self):
        texts = sample_data(self.out)
        written = build_page.build(PAGE, self.out, self.single)
        source = PAGE.read_text(encoding="utf-8")
        self.assertEqual((self.out / "index.html").read_bytes(), source.encode("utf-8"))
        html = self.single.read_bytes()
        self.assertNotIn(b"\r", html)
        self.assertEqual(written, {self.out / "index.html": len(source.encode("utf-8")), self.single: len(html)})
        tags = inlined(html.decode("utf-8"))
        self.assertEqual(list(tags), list(build_page.DATA_FILES))
        for name in build_page.DATA_FILES:
            self.assertEqual(json.loads(tags[name]), json.loads(texts[name]), name)
            self.assertEqual(len(tags[name].split("\n")), len(texts[name].strip("\n").split("\n")), name)
        # Text that would end a script element is escaped, and nothing but the data was added to the page.
        self.assertNotIn("a </script> b", html.decode("utf-8"))
        rest = re.sub(r'<script type="application/json" id="data-[a-z]+">\n.*?\n</script>\n?', "", html.decode("utf-8"), flags=re.S)
        self.assertEqual(rest, source.replace(build_page.MARKER + "\n", ""))

    def test_windows_line_ends_in_a_data_file_do_not_reach_the_output(self):
        sample_data(self.out, context='[\r\n{"format":1,"file":"context"},\r\n{"kind":"city_limit","polygons":[]}\r\n]\r\n')
        build_page.build(PAGE, self.out, self.single)
        self.assertNotIn(b"\r", self.single.read_bytes())

    def test_a_missing_data_file_stops_the_build_before_anything_is_written(self):
        sample_data(self.out, reach=None)
        with self.assertRaisesRegex(build_page.BuildError, r"reach\.json.*export_map_data\.py"):
            build_page.build(PAGE, self.out, self.single)
        self.assertFalse((self.out / "index.html").exists())
        self.assertFalse(self.single.exists())

    def test_a_data_file_must_be_json_with_the_expected_header(self):
        for bad in ('[\n{"format": 1, "file": "meta"},\n', '{"format": 1, "file": "meta"}', "[]",
                    '[\n{"format": 2, "file": "meta"}\n]', '[\n{"format": 1, "file": "reach"}\n]'):
            sample_data(self.out, meta=bad)
            with self.assertRaises(build_page.BuildError, msg=bad):
                build_page.read_data(self.out / "data", "meta")

    def test_the_page_source_must_be_able_to_take_the_data(self):
        folder = Path(self.temp.name)
        cases = {
            "no-doctype.html": f"<html>\n{build_page.MARKER}\n</html>\n",
            "no-marker.html": "<!DOCTYPE html>\n<html></html>\n",
            "two-markers.html": f"<!DOCTYPE html>\n{build_page.MARKER}\n{build_page.MARKER}\n",
            "with-data.html": f'<!DOCTYPE html>\n{build_page.MARKER}\n<script type="application/json" id="data-meta">[]</script>\n',
        }
        for name, text in cases.items():
            (folder / name).write_text(text, encoding="utf-8", newline="\n")
            with self.assertRaises(build_page.BuildError, msg=name):
                build_page.read_page(folder / name)
        with self.assertRaisesRegex(build_page.BuildError, "not found"):
            build_page.read_page(folder / "missing.html")

    def test_the_command_reports_a_failed_build_with_exit_code_1(self):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            code = build_page.main(["--out", str(self.out)])
        self.assertEqual(code, 1)
        self.assertIn("build stopped: data file not found", errors.getvalue())

    def test_the_command_writes_both_files_and_says_so(self):
        sample_data(self.out)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = build_page.main(["--out", str(self.out)])
        self.assertEqual(code, 0)
        self.assertTrue((self.out / "index.html").is_file())
        self.assertTrue(self.single.is_file())
        self.assertEqual(len(output.getvalue().strip().splitlines()), 2)
        self.assertRegex(output.getvalue(), r"wrote .*dallas-drive-time-map\.html \([\d,]+ bytes\)")


if __name__ == "__main__":
    unittest.main()
