# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""The interactive map's page source and its build step (no database, no browser)."""
import contextlib
import io
import json
from pathlib import Path
import re
import tempfile
import unittest

from tools.interactive_map import build_page, publish_pages

PAGE = build_page.PAGE
# Hosts the page loads from: the map library, the typefaces and the three basemap services.
REMOTE_HOSTS = {"cdnjs.cloudflare.com", "fonts.googleapis.com", "fonts.gstatic.com",
                "tiles.openfreemap.org", "basemap.nationalmap.gov", "imagery.nationalmap.gov"}
# Hosts the page only links to: in its credits, and the published report.
LINK_HOSTS = {"openfreemap.org", "www.openmaptiles.org", "www.openstreetmap.org", "www.usgs.gov", "efkopru.github.io", "creativecommons.org"}
APPEARANCES = ("auto", "light", "dark")
BASEMAPS = ("light", "dark", "imagery")
# Every map color role; each basemap tone has to define all of them.
TONE_ROLES = ("map", "key-ink", "key-muted", "band-1", "band-2", "band-3", "band-4", "within", "beyond", "reached", "lost", "closed",
              "trip-open", "trip-closed", "limit", "limit-opacity", "limit-opacity-imagery", "net", "net-outside", "net-minor",
              "net-minor-outside", "water", "water-line", "casing", "casing-imagery", "mark", "mark-ring", "route-ring", "route-ring-imagery")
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
        cls.script = cls.scripts[-1][1]

    def block(self, selector: str) -> str:
        """The declarations of the first rule of the style sheet with this selector."""
        return re.search(re.escape(selector) + r" \{(.*?)\n\}", self.css, flags=re.S).group(1)

    def tokens(self, selector: str) -> dict:
        return dict(re.findall(r"--([a-z0-9-]+): ([^;]+);", self.block(selector)))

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
        urls = re.findall(r"https?://[^\s\"'<>)]+", re.sub(r"<!--.*?-->", "", self.page, flags=re.S))
        self.assertEqual({re.match(r"https?://([^/]+)", url).group(1) for url in urls}, REMOTE_HOSTS | LINK_HOSTS)
        self.assertTrue(all(url.startswith("https://") for url in urls))
        for url in urls:                                   # a host of the credits is linked, never loaded from
            if re.match(r"https://([^/]+)", url).group(1) in LINK_HOSTS:
                self.assertIn(f'href="{url}"', self.page, url)
        library = [url for url in urls if "cdnjs.cloudflare.com" in url]
        self.assertEqual(sorted(library), [
            "https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.css",
            "https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js",
        ])

    def test_scripts_are_the_appearance_script_the_map_library_and_one_inline_script_after_the_data_marker(self):
        self.assertEqual(len(self.scripts), 3)
        (first_attrs, first_body), (library_attrs, library_body), (inline_attrs, inline_body) = self.scripts
        self.assertEqual(first_attrs, "")
        self.assertIn('src="https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/maplibre-gl.min.js"', library_attrs)
        self.assertEqual(library_body, "")
        self.assertRegex(library_attrs, r'integrity="sha512-[A-Za-z0-9+/]{86}==" crossorigin="anonymous"')
        stylesheet = re.search(r'<link rel="stylesheet" href="https://cdnjs[^>]*>', self.page).group(0)
        self.assertRegex(stylesheet, r'integrity="sha512-[A-Za-z0-9+/]{86}==" crossorigin="anonymous"')
        self.assertEqual(inline_attrs, "")
        self.assertLess(self.page.index(build_page.MARKER), self.page.index("<script src="))
        self.assertEqual(self.page.count(build_page.MARKER), 1)

    def test_the_appearance_is_set_before_the_first_paint(self):
        head_script = self.scripts[0][1]
        self.assertLess(self.page.index("<script>"), self.page.index('<link rel="stylesheet"'))
        self.assertLess(self.page.index("<script>"), self.page.index("<style>"))
        for needed in ("'dallas-map-appearance'", "'dallas-map-basemap'", "(prefers-color-scheme: dark)",
                       "'data-appearance'", "'data-theme'", "'data-tone'"):
            self.assertIn(needed, head_script)
        self.assertRegex(head_script, r"try \{[^}]*localStorage[^}]*\} catch")
        self.assertLess(len(head_script), 1500)

    def test_the_source_carries_no_data(self):
        self.assertNotIn('id="data-', self.page)
        self.assertNotIn("gzip_base64\":", self.page)
        self.assertLess(len(self.raw), 200_000)

    def test_the_loader_reads_inline_tags_first_and_relative_files_otherwise(self):
        script = self.script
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

    def test_a_hash_that_names_no_view_is_replaced_without_a_history_entry(self):
        self.assertIn("history.replaceState(history.state, '', '#' + state.view)", self.script)
        bind = self.script[self.script.index("function bindViews"):self.script.index("function tidyHash")]
        self.assertIn("tidyHash();", bind)

    def test_a_time_past_a_color_limit_never_reads_as_the_limit(self):
        self.assertIn("function tooltipTime(seconds, limits)", self.script)
        pick = self.script[self.script.index("function pickRecord"):self.script.index("function driveTimePanel")]
        self.assertIn("tooltipTime(record.seconds, M.scenarios.cityhall.cumulative.slice(0, -1).map(c => c.seconds).concat(state.limits['drive-time']))", pick)
        self.assertIn("tooltipTime(piece.seconds, [state.limits['fire-stations']])", pick)

    def test_every_view_has_a_time_limit_that_the_map_and_the_panel_follow(self):
        for name, view in (("driveTimePanel", "drive-time"), ("fireStationsPanel", "fire-stations"), ("bridgeClosurePanel", "bridge-closure")):
            panel = self.script[self.script.index(f"function {name}"):]
            self.assertIn(f"limitBlock('{view}'", panel[:panel.index("</section>")], view)
            self.assertIn(f"limitSpan('{view}')", panel[:panel.index("</section>")], view)
        block = self.script[self.script.index("function limitBlock"):self.script.index("function renderLimit")]
        self.assertIn('<input type="range" class="limit-range"', block)
        self.assertIn('aria-label="Time limit in modeled minutes"', block)
        self.assertIn("input.setAttribute('aria-valuetext'", self.script)
        # Each kind of line has its rule for a limit, and a new limit renews the layers' filters.
        for layers in ("casing('dt-casing', 'dt', within", "pieces('dt-bands', 'dt', within", "pieces('fs-within', 'fs', within",
                       "pieces('fs-beyond', 'fs', beyond", "pieces('bc-reached', 'bc', stillReached", "pieces('bc-lost', 'bc', lostAt"):
            self.assertIn(layers, self.script)
        self.assertIn("state.map.setFilter(layer.id, layer.filterAt(state.limits[view]))", self.script)

    def test_the_page_links_to_the_report_unless_the_report_embeds_it(self):
        self.assertIn('<p class="lede" id="report-link"><a href="https://efkopru.github.io/postgres-routing-network/report/">', self.page)
        self.assertIn("if (window.top !== window.self) $('report-link').hidden = true;", self.script)

    def test_a_browser_that_cannot_unpack_the_data_is_told_so(self):
        self.assertIn("This browser cannot unpack the road data", self.script)
        self.assertIn("throw error && error.shown ? error : withMessage(error, 'The road data did not load", self.script)

    def test_the_closure_legend_names_every_line_the_view_draws(self):
        panel = self.page[self.page.index("function bridgeClosurePanel"):self.page.index("function renderPanel")]
        for text in ("'Road still within '", "'Road lost with the bridges closed'", "'Trip, bridges open'", "'Trip, bridges closed'",
                     "'Other roads, beyond '", "'Dallas city limit'"):
            self.assertIn(text, panel)
        # Lost road and the trip with the bridges closed share a color, so that trip is dashed on the map and in its key.
        self.assertEqual(self.tokens('[data-tone="light"]')["lost"], self.tokens('[data-tone="light"]')["trip-closed"])
        self.assertIn("keyLine('var(--trip-closed)', 'route dashed')", panel)
        closed_trip = self.script[self.script.index("id: 'bc-route-closed'"):self.script.index("line('bc-route-open'")]
        self.assertIn("'line-dasharray': [2, 0.9]", closed_trip)

    def test_the_page_uses_no_dialogs_or_other_browser_extras(self):
        for refused in (r"\balert\(", r"\bconfirm\(", r"\bprompt\(", r"window\.open", r"sessionStorage",
                        r"geolocation", r"clipboard", r"\bdownload\b", r"XMLHttpRequest", r"new WebSocket", r"serviceWorker"):
            self.assertIsNone(re.search(refused, self.script), refused)

    def test_storage_holds_only_the_two_choices_and_every_use_is_guarded(self):
        uses = re.findall(r"[^\n]*localStorage[^\n]*", self.page)
        self.assertEqual(len(uses), 4)
        for line in uses:
            self.assertTrue("try {" in line or "appearance" in line or "basemap" in line, line)
        self.assertRegex(self.script, r"function stored\(key\) \{ try \{ return window\.localStorage\.getItem\(key\); \} catch")
        self.assertRegex(self.script, r"function store\(key, value\) \{ try \{ window\.localStorage\.setItem\(key, value\); \} catch")
        self.assertEqual(set(re.findall(r"'(dallas-map-[a-z]+)'", self.page)), {"dallas-map-appearance", "dallas-map-basemap"})

    def test_how_its_computed_is_a_closed_details_block(self):
        match = re.search(r'<details class="method" id="method">\s*<summary>(.*?)</summary>(.*?)</details>', self.page, flags=re.S)
        self.assertIsNotNone(match)
        self.assertNotIn("<details open", self.page)
        self.assertIn("How it's computed", match.group(1))
        self.assertEqual(match.group(2).count('<p class="note">'), 2)
        self.assertIn('id="software"', match.group(2))
        self.assertIn(".method > summary:focus-visible { outline:", self.css)
        self.assertRegex(self.css, r"\.method > summary \{[^}]*cursor: pointer;")
        self.assertIn(".method[open] > summary::after", self.css)
        self.assertLess(self.page.index("</details>"), self.page.index('id="credits"'))     # the credits stay outside

    def test_the_appearance_and_basemap_radio_groups_exist(self):
        self.assertIn('role="radiogroup" aria-labelledby="appearance-label"', self.page)
        for name in APPEARANCES:
            self.assertIn(f'<input type="radio" name="appearance" id="appearance-{name}" value="{name}">', self.page)
        self.assertIn("const APPEARANCES = ['auto', 'light', 'dark'];", self.script)
        self.assertIn("const BASEMAPS = ['light', 'dark', 'imagery'];", self.script)
        self.assertIn('<legend class="sr-only">Basemap</legend>', self.script)
        self.assertIn('<input type="radio" name="basemap" id="basemap-\' + name + \'"', self.script)
        self.assertIn("'top-left'", self.script)
        self.assertIn("matchMedia('(prefers-color-scheme: dark)')", self.script)
        for name in ("setAppearance", "setBasemap", "get appearance()", "get theme()", "get basemap()", "get basemapMode()"):
            self.assertIn(name, self.script)

    def test_the_interface_has_a_light_and_a_dark_set_of_tokens(self):
        light, dark = self.tokens(":root"), self.tokens(':root[data-theme="dark"]')
        self.assertIn("color-scheme: light;", self.block(":root"))
        self.assertIn("color-scheme: dark;", self.block(':root[data-theme="dark"]'))
        expected_light = {"page": "#ffffff", "ink": "#101126", "muted": "#43505d", "faint": "#6b7884", "hair": "#d9e1e8", "raised": "#f2f5f8"}
        expected_dark = {"page": "#11161c", "ink": "#e9eef3", "muted": "#b3bec9", "faint": "#8794a1", "hair": "#27313b", "raised": "#1a2129"}
        for name, color in expected_light.items():
            self.assertEqual(light.get(name), color, name)
        for name, color in expected_dark.items():
            self.assertEqual(dark.get(name), color, name)
        # Every color token of the light set has a dark value.
        self.assertEqual({name for name in light if not name.startswith("font-")}, set(dark))
        self.assertIn('<html lang="en" data-appearance="auto" data-theme="light" data-tone="light">', self.page)

    def test_both_basemap_tones_define_every_map_color(self):
        light, dark = self.tokens('[data-tone="light"]'), self.tokens('[data-tone="dark"]')
        self.assertEqual(set(light), set(TONE_ROLES))
        self.assertEqual(set(dark), set(TONE_ROLES))
        for role in TONE_ROLES:
            if role not in ("limit-opacity", "limit-opacity-imagery", "casing", "casing-imagery"):
                self.assertRegex(light[role], r"^#[0-9a-f]{6}$", role)
                self.assertRegex(dark[role], r"^#[0-9a-f]{6}$", role)
        for role in ("band-1", "band-2", "band-3", "band-4", "within", "beyond", "reached", "closed", "mark"):
            self.assertNotEqual(light[role], dark[role], role)
        # The page reads each role of each tone, so no color of a line is written in the script.
        for role in TONE_ROLES:
            if not role.startswith("key-"):
                self.assertIn(f"token('{role}')", self.script, role)
        self.assertIsNone(re.search(r"'line-color': '#", self.script))

    def test_the_time_ramp_gets_darker_step_by_step_in_both_tones(self):
        def lightness(color: str) -> float:
            channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
            return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
        for selector in ('[data-tone="light"]', '[data-tone="dark"]'):
            tokens = self.tokens(selector)
            ramp = [lightness(tokens[f"band-{i}"]) for i in (1, 2, 3, 4)]
            self.assertEqual(ramp, sorted(ramp, reverse=True), selector)
            self.assertEqual(len(set(ramp)), 4, selector)

    def test_the_credits_name_the_basemap_sources(self):
        credits = self.script[self.script.index("$('credits').innerHTML"):self.script.index("$('credits').hidden = false")]
        for text in ("OpenFreeMap", "OpenMapTiles", "data from OpenStreetMap", "USDA and USGS", "The National Map", "Orthoimagery",
                     "U.S. Geological Survey, National Geospatial Program",
                     'href="https://openfreemap.org/"', 'href="https://www.usgs.gov/programs/national-geospatial-program/national-map"'):
            self.assertIn(text, credits)
        self.assertIn("'USDA, USGS The National Map: Orthoimagery'", self.script)
        self.assertIn("Road data ' + esc(M.credits.map)", self.script)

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

    def test_the_map_style_takes_glyphs_sprite_and_text_layers_only_from_the_basemap_styles(self):
        script = self.script
        self.assertIn("style.glyphs = base.light.glyphs;", script)
        self.assertIn("style.sprite = base.light.sprite;", script)
        self.assertIn("style.sources.openmaptiles = base.light.sources.openmaptiles;", script)
        self.assertNotIn("type: 'symbol'", script)
        self.assertNotIn("queryRenderedFeatures", script)
        self.assertNotIn("setStyle(", script)
        self.assertEqual(set(re.findall(r"type: '(geojson|vector|raster|image|video)'", script)), {"geojson", "raster"})
        self.assertIn("maxzoom: 16", script)                 # the cached imagery ends at level 16

    def test_a_basemap_that_cannot_load_is_not_an_error(self):
        script = self.script
        self.assertIn("function toCanvas(reason)", script)
        self.assertIn("function imageryFailed()", script)        # imagery that does not load is withdrawn
        self.assertIn("if (!state.baseStyles) toCanvas(", script)
        self.assertEqual(script.count("console.warn("), 1)
        self.assertIn("STYLE_TIMEOUT_MS = 4000", script)
        self.assertIn("canvasOnly: true", script)

    def test_motion_respects_the_reduced_motion_setting(self):
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        self.assertIn("matchMedia('(prefers-reduced-motion: reduce)')", self.script)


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



class PublishedCopyTests(unittest.TestCase):
    """docs/ holds the map that GitHub Pages serves; it must stay in step with the page source."""

    docs = publish_pages.DOCS

    def test_the_published_page_is_the_page_source(self):
        self.assertEqual((self.docs / "index.html").read_bytes(), PAGE.read_bytes(),
                         "run tools/interactive_map/publish_pages.py after changing the page")

    def test_the_published_data_files_have_their_headers_and_lf_line_ends(self):
        for name in build_page.DATA_FILES:
            raw = (self.docs / "data" / f"{name}.json").read_bytes()
            self.assertNotIn(b"\r", raw, name)
            header = json.loads(raw.decode("utf-8"))[0]
            self.assertEqual((header.get("format"), header.get("file")), (build_page.FORMAT, name))

    def test_pages_serves_the_files_as_they_are(self):
        self.assertTrue((self.docs / ".nojekyll").is_file())

    def test_the_published_data_states_its_license(self):
        records = json.loads((self.docs / "data" / "meta.json").read_text(encoding="utf-8"))
        credits = next(record["value"] for record in records[1:] if record.get("name") == "credits")
        self.assertIn("Open Database License (ODbL) 1.0", credits["statement"])
        self.assertIn("offered under the same license", credits["statement"])

    def test_the_published_curves_pass_through_the_figures_recorded_values(self):
        """The time slider and the report's graphs read these curves; at the recorded minutes they are the figures' numbers."""
        records = json.loads((self.docs / "data" / "meta.json").read_text(encoding="utf-8"))
        hall, stations, closure = (next(record["value"] for record in records[1:] if record["name"] == f"scenarios.{name}")
                                   for name in ("cityhall", "stations", "closure"))
        folder = build_page.ROOT / "portfolio-screenshots" / "figure-data"
        reach, fire, bridges = (json.loads((folder / f"{name}.json").read_text(encoding="utf-8"))
                                for name in ("04-drive-time", "05-fire-station-reach", "06-bridge-closure"))
        step = hall["curve"]["step_seconds"]
        curves = {"reach": hall["curve"], "stations": stations["curve"], "open": closure["curve"]["open"], "closed": closure["curve"]["closed"]}
        for name, curve in curves.items():
            self.assertEqual(len(curve["meters"]), hall["budget_seconds"] // step + 1, name)
            self.assertEqual(len(curve["shown"]), len(curve["meters"]), name)
            self.assertEqual(curve["meters"][0], 0, name)
            self.assertEqual(curve["meters"], sorted(curve["meters"]), name)
        for minutes in (2, 4, 6, 8):
            recorded = reach["numbers"][f"cumulative_{minutes}_min_m"]
            self.assertAlmostEqual(hall["curve"]["meters"][minutes * 60 // step], recorded["value"], places=1)
            self.assertEqual(hall["curve"]["shown"][minutes * 60 // step], recorded["display"])
        at = stations["threshold_seconds"] // step
        self.assertEqual((stations["curve"]["shown"][at], stations["curve"]["beyond_shown"][at], stations["curve"]["share_shown"][at]),
                         (stations["within"]["shown"], stations["beyond"]["shown"], fire["displayed"]["share_within_4_min"]["shown"]))
        for name in ("open", "closed"):
            self.assertEqual(curves[name]["shown"][-1], bridges["numbers"][f"reach_{name}_m"]["display"])
        self.assertEqual(curves["open"]["shown"], hall["curve"]["shown"])
        self.assertEqual(closure["curve"]["lost_shown"][-1], closure["lost"]["shown"])
        for opened, closed, lost in zip(curves["open"]["shown"], curves["closed"]["shown"], closure["curve"]["lost_shown"]):
            tenths = [round(float(text.split()[0].replace(",", "")) * 10) for text in (opened, closed, lost)]
            self.assertEqual(tenths[0] - tenths[1], tenths[2], f"{opened} less {closed}")

    def test_publish_copies_the_page_and_the_data_files(self):
        with tempfile.TemporaryDirectory() as folder:
            texts = sample_data(Path(folder))
            written = publish_pages.publish(PAGE, Path(folder) / "data", Path(folder) / "docs")
            docs = Path(folder) / "docs"
            self.assertEqual((docs / "index.html").read_bytes(), PAGE.read_bytes())
            for name in build_page.DATA_FILES:
                self.assertEqual((docs / "data" / f"{name}.json").read_text(encoding="utf-8"), texts[name])
            self.assertIn(docs / ".nojekyll", written)

    def test_publish_stops_before_writing_when_a_data_file_is_missing(self):
        with tempfile.TemporaryDirectory() as folder:
            sample_data(Path(folder), reach=None)
            with self.assertRaises(build_page.BuildError):
                publish_pages.publish(PAGE, Path(folder) / "data", Path(folder) / "docs")
            self.assertFalse((Path(folder) / "docs").exists())


if __name__ == "__main__":
    unittest.main()
