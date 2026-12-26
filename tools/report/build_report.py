# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Build the Dallas road network report: the results, four graphs, the interactive map and the six figures.

Writes, into outputs/ (or the folder given with --out), the local copy:

    dallas-report.html                the report; it opens from disk
    report-figures/                   copies of the six figures and the map's picture, so the folder is self-contained
    dallas-road-network-report.pdf    a copy of the published PDF, once print_report.mjs has made it

The local report embeds dallas-drive-time-map.html from the same folder, the single-file map that
tools/interactive_map/build_page.py builds, and the build stops if that file is missing. publish_report.py
builds the published copy in docs/report/ with the same functions (see Layout).

Every number on the page comes from these files and is never typed by hand:

    portfolio-screenshots/figure-data/0N-*.json   the numbers each figure shows, with their display strings
    portfolio-screenshots/captions.json            figure headings, captions and alt texts
    portfolio-screenshots/provenance.json          data sources, the OpenStreetMap snapshot, software versions
    tools/report/graph-data.json                   the graphs' numbers, written by export_graph_data.py
    VALIDATION.md                                  the date and the versions of the hosted database checks
    tools/credits.py                               the author, the year and the license of the credit

Reader-facing prose lives in template.html and in TEXT below; neither holds a digit, so a number on the
page can only come from a source (tests/test_report.py checks both). The labels of the graphs' axes are the
one exception: graphs.py computes them. The interface colors, the graphs' colors and the typefaces are read from the map page source, tools/interactive_map/page/index.html, so the two pages
cannot drift apart. The build stops with a clear message when a source or a value it needs is missing.
Nothing here connects to a database. Text output has LF line ends.

    .venv\\Scripts\\python.exe -B tools\\report\\build_report.py [--out FOLDER]
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
from pathlib import Path
import re
import shutil
import sys
from typing import NamedTuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools import credits  # noqa: E402
from tools.report import graphs  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path(__file__).resolve().with_name("template.html")
GALLERY = ROOT / "portfolio-screenshots"
MAP_SOURCE = ROOT / "tools" / "interactive_map" / "page" / "index.html"
GRAPH_DATA = Path(__file__).resolve().with_name("graph-data.json")
RECORD = ROOT / "VALIDATION.md"
OUT_DIR = ROOT / "outputs"
DOCS_DIR = ROOT / "docs" / "report"

SITE, REPOSITORY = credits.SITE, credits.REPOSITORY
PDF_FILE = "dallas-road-network-report.pdf"
MAP_PICTURE = "interactive-map.jpg"     # a picture of the map for print, taken by print_report.mjs


class Layout(NamedTuple):
    """A copy of the report: its file, the folder of its pictures, and where it finds the map and the record."""
    report: str
    figures: str
    map: str
    record: str


LOCAL = Layout("dallas-report.html", "report-figures", "dallas-drive-time-map.html", "../VALIDATION.md")
PUBLISHED = Layout("index.html", "figures", "../index.html", REPOSITORY + "/blob/main/VALIDATION.md")
REPORT_FILE, FIGURE_DIR, MAP_FILE = LOCAL.report, LOCAL.figures, LOCAL.map
FIGURES = tuple(f"{number:02d}" for number in range(1, 7))
# Figures with a matching view on the interactive map.
MAP_VIEWS = {"04": "drive-time", "05": "fire-stations", "06": "bridge-closure"}
MILE_M = 1609.344
MONTHS = ("Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec.")
PLACEHOLDER = re.compile(r"\{\{([a-z_]+)\}\}")

# Reader-facing prose written here. No digits: every number is a field filled from a source.
TEXT = {
    "description": "A report on routing the Dallas street network with PostGIS and pgRouting: key findings, graphs, "
                   "an interactive map of modeled drive times, the figures, the method, its checks and its limits.",
    "summary": "The Dallas, Texas street network from OpenStreetMap as a directed graph in PostgreSQL: how it is built, what "
               "its travel times rest on, and what routing and drive-time reach show on it. Lengths are in miles, speeds in "
               "mph, and all times are modeled free-flow times.",
    "snapshot": "Geofabrik Texas extract of {snapshot} · modeled free-flow times",
    "built": "Report built {date}.",
    "byline": "By {author}",
    "reuse": "<strong>{notice}.</strong> You may quote, copy or adapt the text, the graphs and the figures of this report under "
             "<a rel=\"license\" href=\"{license_url}\">{license}</a>, {license_name}. The license requires you to credit "
             "{author}, link to this report, name the license and say what you changed. Keep the road data credit as well.",
    "terms": "Terms and ready-made credit lines: <a href=\"{terms}\">CREDITS.md</a>",
    "cite": "Cite this report as: <span class=\"citation\">{citation}</span>",
    "graph_credit": "Graph: {notice}. Road data: {road_data}.",
    "figure_step": "Figure {number} · {step}",
    "figure_link": "Figure {number}",
    "graph_step": "Graph {number} · {step}",
    "graph_link": "Graph {number}",
    "explore": "Explore on the map",
    "list_and": "{head} and {last}",

    "tile_road": "of road inside the Dallas city limits, part of a directed graph of {edges} edges that reaches past them",
    "tile_connected": "of that road length lies in the largest strongly connected component",
    "tile_one_way": "longer for the modeled trip back across the Trinity River: one-way streets rule out retracing the way out",
    "tile_reach": "of road within {budget} modeled minutes of City Hall",
    "tile_fire": "of in-city road within {threshold} modeled minutes of a fire station",
    "tile_closure": "of the {budget}-minute reach when the {corridor} Trinity River bridges close, and {delta} on the trip south",

    "q_size": "How large is the graph?",
    "a_size": "{ways} OpenStreetMap ways across the Dallas-area extract became {edges} edges of a directed graph, "
              "joined at {vertices} vertices; {city} of drivable road on {city_edges} of those edges lie inside the "
              "city limits, counting each side of a divided road.",
    "q_bridges": "Do bridges stay separate from the roads below?",
    "a_bridges": "Yes: {shared} segment ends where two different OSM nodes share a coordinate, and all {crossings} in-city "
                 "crossings without a shared vertex involve a bridge or tunnel. Beside City Hall, street bridges cross the "
                 "freeway and its ramps {box_crossings} times with no junction.",
    "q_speeds": "Where do the speeds come from?",
    "a_speeds": "{posted} of in-city road length has a posted limit in OpenStreetMap; the other {default} uses a default for "
                "its road class. Posted limits cover {freeway} of freeway lane miles but {residential} of residential miles.",
    "q_connected": "Is the graph connected?",
    "a_connected": "{share} of in-city road length lies in the largest strongly connected component.",
    "q_one_way": "Do one-way streets matter?",
    "a_one_way": "Between two corners across the Trinity River the fastest modeled trip takes {out_time} over {out_length}, "
                 "{one_way} of it on one-way streets including the {viaduct}; the trip back cannot retrace it and takes "
                 "{back_time} over {back_length}.",
    "q_reach": "How far do {budget} modeled minutes reach?",
    "a_reach": "From the network node nearest City Hall: {lengths} of road within {minutes} modeled minutes; {outside} of "
               "it lie outside the city limits. The farthest point reached is {farthest} away in a straight line, on "
               "{farthest_road}. Counting only whole edges would give {whole} at {budget} minutes, {shortfall} less.",
    "q_fire": "How much road is near a fire station?",
    "a_fire": "One routing call from all {stations} numbered City of Dallas fire stations: {within} of the {total} in-city "
              "miles ({share}) lie within {threshold} modeled minutes of the nearest station.",
    "q_closure": "What does a closure change?",
    "a_closure": "Closing the {segments} open segments of the {corridor} Trinity River bridges, inside a rolled-back "
                 "transaction, changes the modeled trip from City Hall to the {end} by {delta}, from {open_length} to "
                 "{closed_length}, and the {budget}-minute reach from {open_reach} to {closed_reach} ({lost}, "
                 "{lost_share}); {far_bank} of the road lost lies south of the river.",

    "k_way_edges": "routable edges cut from one OpenStreetMap way where it shares nodes with cross streets",
    "k_box_crossings": "crossings of street bridges over the freeway and its ramps with no shared node",
    "k_crossing_junctions": "junctions at those crossings",
    "k_extract_edges": "edges across the Dallas-area extract, from {ways} OpenStreetMap ways",
    "k_edges": "edges of the directed graph, which reaches past the city limits, joined at {vertices} vertices",
    "k_city": "of road inside the city limits, on {city_edges} edges",
    "k_connected": "of in-city road length in the largest strongly connected component",
    "k_posted": "of in-city road length with a posted speed limit; the rest uses a default for its class",
    "k_out": "out over the one-way {viaduct}, {length}",
    "k_back": "back via {street}, {length}",
    "k_gap": "longer for the trip back ({share}), from unrounded times",
    "k_one_way": "of the trip out on one-way streets",
    "k_reach": "of road within {budget} modeled minutes of City Hall, partial blocks included",
    "k_outside": "of it outside the Dallas city limits",
    "k_whole": "less road ({whole}) when only whole edges count",
    "k_farthest": "to the farthest point reached, in a straight line, on {road}",
    "k_fire_share": "of in-city road within {threshold} modeled minutes of the nearest station",
    "k_fire_within": "of the {total} in-city miles",
    "k_stations": "numbered City of Dallas fire stations, the origins of one routing call",
    "k_beyond": "beyond {threshold} minutes, {freeway} of it freeway lanes",
    "k_trip": "on the modeled trip from City Hall to the {end}, {open_time} min before and {closed_time} min after "
              "the closure, from unrounded times",
    "k_reach_lost": "of City Hall's {budget}-minute reach: {open_reach} before, {closed_reach} after ({share})",
    "k_far_bank": "of the lost road lies south of the river",
    "miles": "{value} mi",

    "g_reach_step": "Drive-time reach",
    "g_reach_title": "Closing the {corridor} bridges takes away {early} of reach at {threshold} modeled minutes and {lost} at {budget}",
    "g_reach_caption": "Road within reach of City Hall by modeled minute, with the {corridor} {river} bridges open and closed. "
                       "The shaded strip is the road lost.",
    "g_stations_step": "Fire stations",
    "g_stations_title": "{share} of in-city road is within {threshold} modeled minutes of a fire station, and {most} within {budget}",
    "g_stations_caption": "Share of the {total} of road inside the city limits by modeled minutes from the nearest of the "
                          "{stations} City of Dallas stations. It is road length near a station, not a response time.",
    "g_stations_mark": "<b>{share}</b> within {threshold} min",
    "g_classes_step": "Fire stations, by road class",
    "g_classes_title": "Freeway lanes are the exception: {freeway} within {threshold} modeled minutes, against {residential} of "
                       "residential streets",
    "g_classes_caption": "In-city road of each class, split at {threshold} modeled minutes from the nearest station. Freeway "
                         "lanes are entered only by ramps in their direction, and {express} of closed express lanes count as beyond.",
    "g_speeds_step": "Speeds",
    "g_speeds_title": "Speed limits are posted on {freeway} of freeway lane miles but on {residential} of residential miles",
    "g_speeds_caption": "In-city road length by class. Where OpenStreetMap records no limit, the model uses a default for the "
                        "class: {default} of the city's road length.",
    "l_open": "Bridges open", "l_closed": "Bridges closed", "l_lost": "Lost",
    "l_share": "Share", "l_within": "Within {threshold} modeled minutes", "l_beyond": "Beyond",
    "l_near": "Within the time", "l_far": "Beyond it",
    "l_posted": "Posted limit", "l_default": "Default for the road class",
    "h_minutes": "Modeled minutes", "h_class": "Road class", "h_length": "In-city length", "h_posted": "Posted",
    "x_hall": "modeled minutes from City Hall", "x_station": "modeled minutes from the nearest station", "x_miles": "miles of road",
    "tip_near": "{name}: {part} of {length} within {threshold} modeled minutes",
    "tip_posted": "{name}: {part} of {length} with a posted limit",
    "numbers": "Show the numbers",

    "setup": "PostgreSQL {postgresql} with PostGIS {postgis} and pgRouting {pgrouting}",
    "hosted": "On {date}, GitHub ran the example queries, the SQL tests and the database integration check on two setups, each "
              "from an empty database with a small synthetic road network: {older}, and {newer}. They run again with every "
              "change to the code. They do not load the Dallas network.",

    "neighbor_limit": "Only City of Dallas stations are origins of the fire-station figure, so times near the city "
                      "limits can be overstated where a neighboring city's station is closer: {station}, in "
                      "{municipality}, lies {distance} miles in a straight line from the largest shaded area beyond "
                      "{threshold} modeled minutes.",
    "src_roads": "<b>Road data</b> © OpenStreetMap contributors, Open Database License (ODbL) {version}: "
                 "<a class=\"url\" href=\"https://www.openstreetmap.org/copyright\">openstreetmap.org/copyright</a> and "
                 "<a class=\"url\" href=\"https://opendatacommons.org/licenses/odbl/\">opendatacommons.org/licenses/odbl</a>.",
    "src_snapshot": "<b>OpenStreetMap snapshot</b> Geofabrik Texas extract {extract}, with OpenStreetMap data as of {date}.",
    "src_stations": "<b>Fire stations</b> {source}; {used}.",
    "src_basemaps": "<b>Basemaps of the interactive map</b> <a href=\"https://openfreemap.org/\">OpenFreeMap</a>, "
                    "<a href=\"https://www.openmaptiles.org/\">© OpenMapTiles</a>, data from OpenStreetMap; USDA and USGS, "
                    "<a href=\"https://www.usgs.gov/programs/national-geospatial-program/national-map\">The National Map</a>: "
                    "Orthoimagery.",
    "src_software": "<b>Software</b> {versions}.",
    "src_fonts": "<b>Typefaces</b> Barlow Semi Condensed and Public Sans, served by Google Fonts.",
}


class BuildError(Exception):
    """A source is missing or lacks a value the report needs."""


def shown_path(path: Path) -> str:
    """A path for messages: relative to the project when it lies inside it."""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def unix_lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def load_json(path: Path):
    if not path.is_file():
        raise BuildError(f"source not found: {shown_path(path)}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise BuildError(f"{shown_path(path)} is not valid JSON: {error}") from None


class Source:
    """One parsed source file; calling it with a key path returns the value or stops the build."""

    def __init__(self, name: str, data):
        self.name, self.data = name, data

    def __call__(self, *path):
        value = self.data
        for key in path:
            try:
                value = value[key]
            except (KeyError, IndexError, TypeError):
                value = None
            if value is None:
                break
        if value is None or value == "":
            raise BuildError(f"{self.name}: the value {'.'.join(str(key) for key in path)} is missing")
        return value


def hosted_checks(path: Path) -> dict:
    """The date and the software versions of the hosted database checks, from their table in VALIDATION.md."""
    if not path.is_file():
        raise BuildError(f"source not found: {shown_path(path)}")
    section = re.search(r"^## ([A-Z][a-z]+ \d{1,2}, \d{4}): hosted database checks$(.*?)(?=^## |\Z)",
                        unix_lines(path.read_text(encoding="utf-8")), flags=re.S | re.M)
    versions = dict((name.lower(), (older, newer)) for name, older, newer in
                    re.findall(r"^\| (PostgreSQL|PostGIS|pgRouting) \| ([\d.]+) \| ([\d.]+) \|$", section.group(2), flags=re.M)) if section else {}
    if len(versions) != len(("postgresql", "postgis", "pgrouting")):
        raise BuildError(f"{shown_path(path)}: the section on the hosted database checks or its version table was not found")
    date = dt.datetime.strptime(section.group(1), "%B %d, %Y").date()
    return {"date": date.isoformat(), "older": {name: pair[0] for name, pair in versions.items()},
            "newer": {name: pair[1] for name, pair in versions.items()}}


def load_sources(gallery: Path = GALLERY, graph_data: Path = GRAPH_DATA, record: Path = RECORD) -> dict:
    """The captions, the provenance, the graphs' numbers, the hosted checks and, per figure, its captions entry,
    its figure-data and its PNG."""
    captions = Source("captions.json", load_json(gallery / "captions.json"))
    provenance = Source("provenance.json", load_json(gallery / "provenance.json"))
    figures = {}
    for entry in captions("images"):
        file = Source("captions.json image", entry)("file")
        stem = Path(file).stem
        number = stem[:2]
        if number not in FIGURES or number in figures:
            raise BuildError(f"captions.json: unexpected figure {file}")
        png = gallery / file
        if not png.is_file():
            raise BuildError(f"figure not found: {shown_path(png)}")
        data_path = gallery / "figure-data" / f"{stem}.json"
        figures[number] = {
            "stem": stem, "png": png, "entry": Source(f"captions.json ({stem})", entry),
            "data": Source(f"figure-data/{stem}.json", load_json(data_path)),
        }
    missing = [number for number in FIGURES if number not in figures]
    if missing:
        raise BuildError(f"captions.json lists no figure {', '.join(missing)}")
    return {"captions": captions, "provenance": provenance, "figures": figures,
            "graphs": Source("graph-data.json", load_json(graph_data)), "hosted": hosted_checks(record)}


def count(value) -> str:
    """A raw count from a source, with thousands separators."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise BuildError(f"expected a whole number, found {value!r}")
    return f"{int(value):,}"


def whole_minutes(seconds) -> int:
    if not isinstance(seconds, (int, float)) or seconds <= 0 or seconds % 60:
        raise BuildError(f"expected a time budget in whole minutes, found {seconds!r} s")
    return int(seconds // 60)


def day(iso: str) -> str:
    """'2026-12-06...' as 'Dec. 6, 2026'."""
    try:
        date = dt.date.fromisoformat(iso[:10])
    except ValueError:
        raise BuildError(f"expected an ISO date, found {iso!r}") from None
    return f"{MONTHS[date.month - 1]} {date.day}, {date.year}"


def days_in(text: str) -> str:
    """Text with every ISO date written as 'Dec. 7, 2026'."""
    return re.sub(r"\b\d{4}-\d{2}-\d{2}\b", lambda match: day(match.group(0)), text)


def and_list(items) -> str:
    items = list(items)
    return TEXT["list_and"].format(head=", ".join(items[:-1]), last=items[-1]) if len(items) > 1 else items[0]


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def say(key: str, **fields) -> str:
    """A TEXT entry with its fields filled in; the fields are escaped, the entry is trusted markup."""
    return TEXT[key].format(**{name: esc(value) for name, value in fields.items()})


# ---------------------------------------------------------------- the values the page shows
def values(sources: dict) -> dict:
    """Every number and name the page shows, read from the sources (a missing one stops the build)."""
    fig = {number: figure["data"] for number, figure in sources["figures"].items()}
    f01, f02, f03, f04, f05, f06 = (fig[number] for number in FIGURES)
    n01 = lambda key: f01("numbers", key, "value")
    n02 = lambda key: f02("numbers", key, "display")
    n03 = lambda key: f03("numbers", key, "display")
    n04 = lambda key: f04("numbers", key, "display")
    n06 = lambda key: f06("numbers", key, "display")
    shown05 = lambda *key: f05("displayed", *key)
    budget = whole_minutes(f04("parameters", "budget_s"))
    bands = [whole_minutes(band[1]) for band in f04("parameters", "bands_s")]
    threshold = whole_minutes(f05("parameters", "threshold_s"))
    if whole_minutes(f06("numbers", "budget_minutes", "value") * 60) != budget:
        raise BuildError("figures 04 and 06 must share the drive-time budget")
    if f02("numbers", "crossings_tagged", "value") != f02("numbers", "crossings", "value"):
        raise BuildError("figure-data/02-dallas-network.json: the findings say all crossings involve a bridge or tunnel")
    corridor = f06("names", "displayed", "corridor (osm ref of the main lanes)").split("->")[-1].strip()
    return {
        "budget": budget, "bands": bands, "threshold": threshold, "corridor": corridor,
        "ways": count(n01("extract_included_ways")), "extract_edges": count(n01("extract_edges")),
        "way_edges": count(n01("focus_way_edges")), "box_crossings": count(n01("crossings_without_shared_vertex")),
        "crossing_junctions": count(n01("vertices_at_crossing_points")),
        "edges": n02("edges_total"), "vertices": n02("vertices_total"), "city": n02("city_m"),
        "city_edges": n02("city_edges"),
        "connected": n02("scc_share"), "posted": n02("source_posted_maxspeed"), "shared": n02("shared_coordinates"),
        "crossings": n02("crossings"),
        "out_time": n03("outbound_seconds"), "out_length": n03("outbound_trip_m"), "back_time": n03("return_seconds"),
        "back_length": n03("return_trip_m"), "gap": n03("gap_seconds"), "gap_share": n03("gap_percent"),
        "one_way": n03("outbound_one_way_percent"), "viaduct": f03("names", "outbound_river_crossing"),
        "back_street": f03("names", "return_river_crossing"),
        "reach": [n04(f"cumulative_{minutes}_min_m") for minutes in bands], "reach_total": n04(f"cumulative_{budget}_min_m"),
        "outside": n04(f"outside_city_{budget}min_m"),
        "farthest": n04("farthest_m"), "farthest_road": f04("names", "farthest", "ref").replace(" ", "\u00a0"),
        "whole": n04(f"whole_edges_{budget}_min_m"), "shortfall": n04(f"whole_edges_shortfall_{budget}_min_pct"),
        "fire_share": shown05(f"share_within_{threshold}_min", "shown"),
        "fire_within": shown05(f"within_{threshold}_min", "shown_mi"),
        "fire_total": shown05("total_in_city", "shown_mi"),
        "fire_beyond": shown05(f"beyond_{threshold}_min", "shown_mi"),
        "fire_freeway": shown05(f"beyond_{threshold}_min_motorway", "shown_mi"),
        "stations": count(shown05("stations", "listed")),
        "neighbor": shown05("neighbor_station", "osm_name"), "neighbor_town": shown05("neighbor_station", "municipality"),
        "neighbor_distance": shown05("neighbor_station", "shown_mi"),
        "trip_delta": n06("trip_delta_s"), "trip_open": n06("trip_open_s"), "trip_closed": n06("trip_closed_s"),
        "trip_open_length": n06("trip_open_m"), "trip_closed_length": n06("trip_closed_m"),
        "trip_end": f06("names", "trip", "end"), "segments": n06("segments_open_before"),
        "reach_open": n06("reach_open_m"), "reach_closed": n06("reach_closed_m"), "reach_delta": n06("reach_delta_m"),
        "reach_share": n06("reach_delta_pct"), "reach_lost": n06("reach_lost_m"), "far_bank": n06("lost_far_bank_pct"),
        **graph_values(sources["graphs"], budget, threshold),
    }


def graph_values(data: Source, budget: int, threshold: int) -> dict:
    """The names and numbers that the graphs' titles and the findings share."""
    for name in ("reach", "stations"):
        if whole_minutes(data(name, "budget_seconds")) != budget:
            raise BuildError(f"graph-data.json: {name} has another drive-time budget than the figures")
    if whole_minutes(data("stations", "threshold_seconds")) != threshold:
        raise BuildError("graph-data.json: stations has another threshold than figure 05")
    classes = {row["key"]: Source(f"graph-data.json ({row['key']})", row) for row in data("classes")}
    if "freeway" not in classes or "residential" not in classes:
        raise BuildError("graph-data.json: the classes freeway and residential are missing")
    return {
        "posted_all": data("city", "posted", "share_shown"), "default_all": data("city", "default", "share_shown"),
        **{f"{part}_{key}": classes[key](part, "share_shown") for key in ("freeway", "residential") for part in ("posted", "within")},
    }


def tiles(v: dict) -> list:
    return [
        (v["city"], say("tile_road", edges=v["edges"])),
        (v["connected"], say("tile_connected")),
        (v["gap"], say("tile_one_way")),
        (v["reach_total"], say("tile_reach", budget=v["budget"])),
        (v["fire_share"], say("tile_fire", threshold=v["threshold"])),
        (v["reach_delta"], say("tile_closure", budget=v["budget"], corridor=v["corridor"], delta=v["trip_delta"])),
    ]


def findings(v: dict) -> list:
    """Question, result and the figures and graphs that show it, in the DETAILS.md table's order."""
    return [
        (say("q_size"), say("a_size", ways=v["ways"], edges=v["edges"], vertices=v["vertices"], city=v["city"],
                            city_edges=v["city_edges"]), ["01", "02"], []),
        (say("q_speeds"), say("a_speeds", posted=v["posted_all"], default=v["default_all"], freeway=v["posted_freeway"],
                              residential=v["posted_residential"]), ["02"], ["speeds"]),
        (say("q_bridges"), say("a_bridges", shared=v["shared"], crossings=v["crossings"], box_crossings=v["box_crossings"]),
         ["01", "02"], []),
        (say("q_connected"), say("a_connected", share=v["connected"]), ["02"], []),
        (say("q_one_way"), say("a_one_way", out_time=v["out_time"], out_length=v["out_length"], one_way=v["one_way"],
                               viaduct=v["viaduct"], back_time=v["back_time"], back_length=v["back_length"]), ["03"], []),
        (say("q_reach", budget=v["budget"]),
         say("a_reach", lengths=and_list(v["reach"]), minutes=and_list(str(m) for m in v["bands"]), outside=v["outside"],
             farthest=v["farthest"], farthest_road=v["farthest_road"], whole=v["whole"], budget=v["budget"],
             shortfall=v["shortfall"]), ["04"], ["reach"]),
        (say("q_fire"), say("a_fire", stations=v["stations"], within=v["fire_within"], total=v["fire_total"],
                            share=v["fire_share"], threshold=v["threshold"]), ["05"], ["stations", "classes"]),
        (say("q_closure"), say("a_closure", segments=v["segments"], corridor=v["corridor"], end=v["trip_end"],
                               delta=v["trip_delta"], open_length=v["trip_open_length"],
                               closed_length=v["trip_closed_length"], budget=v["budget"], open_reach=v["reach_open"],
                               closed_reach=v["reach_closed"], lost=v["reach_delta"], lost_share=v["reach_share"],
                               far_bank=v["far_bank"]), ["06"], ["reach"]),
    ]


def key_numbers(v: dict) -> dict:
    """Two to four numbers per figure, each with a one-line label."""
    miles = lambda value: TEXT["miles"].format(value=value)
    return {
        "01": [(v["way_edges"], say("k_way_edges")), (v["box_crossings"], say("k_box_crossings")),
               (v["crossing_junctions"], say("k_crossing_junctions")),
               (v["extract_edges"], say("k_extract_edges", ways=v["ways"]))],
        "02": [(v["edges"], say("k_edges", vertices=v["vertices"])), (v["city"], say("k_city", city_edges=v["city_edges"])),
               (v["connected"], say("k_connected")), (v["posted"], say("k_posted"))],
        "03": [(v["out_time"], say("k_out", viaduct=v["viaduct"], length=v["out_length"])),
               (v["back_time"], say("k_back", street=v["back_street"], length=v["back_length"])),
               (v["gap"], say("k_gap", share=v["gap_share"])), (v["one_way"], say("k_one_way"))],
        "04": [(v["reach_total"], say("k_reach", budget=v["budget"])), (v["outside"], say("k_outside")),
               (v["shortfall"], say("k_whole", whole=v["whole"])), (v["farthest"], say("k_farthest", road=v["farthest_road"]))],
        "05": [(v["fire_share"], say("k_fire_share", threshold=v["threshold"])),
               (miles(v["fire_within"]), say("k_fire_within", total=v["fire_total"])),
               (v["stations"], say("k_stations")),
               (miles(v["fire_beyond"]), say("k_beyond", threshold=v["threshold"], freeway=miles(v["fire_freeway"])))],
        "06": [(v["trip_delta"], say("k_trip", end=v["trip_end"], open_time=v["trip_open"], closed_time=v["trip_closed"])),
               (v["reach_delta"], say("k_reach_lost", budget=v["budget"], open_reach=v["reach_open"],
                                      closed_reach=v["reach_closed"], share=v["reach_share"])),
               (v["far_bank"], say("k_far_bank"))],
    }


# ---------------------------------------------------------------- the graphs
GRAPHS = ("reach", "stations", "classes", "speeds")
GRAPH_VIEWS = {"reach": "bridge-closure", "stations": "fire-stations"}     # graphs with a view on the map


def reach_graph(data: Source, v: dict, river: str) -> dict:
    step, budget = data("reach", "step_seconds"), data("reach", "budget_seconds")
    opened, closed, lost = data("reach", "open"), data("reach", "closed"), data("reach", "lost_shown")
    miles = {name: [meters / MILE_M for meters in curve["meters"]] for name, curve in (("open", opened), ("closed", closed))}
    y_ticks = graphs.ticks(max(miles["open"]))
    top = max(miles["open"]) * 1.06
    title = say("g_reach_title", corridor=v["corridor"], early=lost[60 * v["threshold"] // step], threshold=v["threshold"],
                lost=lost[-1], budget=v["budget"])
    caption = say("g_reach_caption", corridor=v["corridor"], river=river)
    plot = graphs.line_graph(
        "reach", html.unescape(f"{title}. {caption}"),
        [{"values": miles["open"], "end": opened["shown"][-1], "color": "within"},
         {"values": miles["closed"], "end": closed["shown"][-1], "color": "beyond"}],
        step=step, budget=budget, top=top, y_ticks=y_ticks, x_title=TEXT["x_hall"],
        y_text=lambda value: TEXT["miles"].format(value=graphs.whole(value)) if value == y_ticks[-1] else graphs.whole(value))
    rows = [[str(minute), opened["shown"][at], closed["shown"][at], lost[at]] for minute, at in whole_steps(step, budget)]
    return {
        "title": title, "caption": caption, "plot": plot,
        "key": graphs.legend([(TEXT["l_open"], "within", "line"), (TEXT["l_closed"], "beyond", "line")]),
        "table": graphs.table(TEXT["g_reach_step"], [TEXT["h_minutes"], TEXT["l_open"], TEXT["l_closed"], TEXT["l_lost"]], rows, minutes=True),
        "reading": reading(step, top, [miles["open"], miles["closed"]],
                           [(TEXT["l_open"], "within", opened["shown"]), (TEXT["l_closed"], "beyond", closed["shown"]), (TEXT["l_lost"], "", lost)]),
    }


def stations_graph(data: Source, v: dict) -> dict:
    curve = data("stations")
    step, budget, threshold = curve["step_seconds"], curve["budget_seconds"], curve["threshold_seconds"]
    total = data("stations", "total", "meters")
    share = [graphs.SIZE * meters / total for meters in curve["meters"]]
    at = threshold // step
    title = say("g_stations_title", share=curve["share_shown"][at], threshold=v["threshold"], most=curve["share_shown"][-1], budget=v["budget"])
    caption = say("g_stations_caption", total=data("stations", "total", "shown"), stations=v["stations"])
    top = graphs.SIZE * 1.04
    plot = graphs.line_graph(
        "stations", html.unescape(f"{title}. {caption}"), [{"values": share, "end": curve["share_shown"][-1], "color": "within"}],
        step=step, budget=budget, top=top, y_ticks=graphs.ticks(graphs.SIZE), y_text=graphs.percent, x_title=TEXT["x_station"],
        mark={"seconds": threshold, "value": share[at], "text": say("g_stations_mark", share=curve["share_shown"][at], threshold=v["threshold"])})
    rows = [[str(minute), curve["share_shown"][k], curve["shown"][k], curve["beyond_shown"][k]] for minute, k in whole_steps(step, budget)]
    return {
        "title": title, "caption": caption, "plot": plot, "key": "",
        "table": graphs.table(TEXT["g_stations_step"], [TEXT["h_minutes"], TEXT["l_share"], TEXT["l_near"], TEXT["l_far"]], rows, minutes=True),
        "reading": reading(step, top, [share], [(TEXT["l_share"], "within", curve["share_shown"]), (TEXT["l_near"], "", curve["shown"]),
                                                (TEXT["l_far"], "", curve["beyond_shown"])]),
    }


def classes_graph(data: Source, v: dict, express: str) -> dict:
    classes, within = data("classes"), say("l_within", threshold=v["threshold"])
    title = say("g_classes_title", freeway=v["within_freeway"], threshold=v["threshold"], residential=v["within_residential"])
    caption = say("g_classes_caption", threshold=v["threshold"], express=express)
    rows = [{"name": row["label"], "value": row["within"]["share_shown"],
             "parts": [(graphs.SIZE * row["within"]["share"], "within"), (graphs.SIZE * row["beyond"]["share"], "beyond")],
             "tip": TEXT["tip_near"].format(name=row["label"], part=row["within"]["shown"], length=row["shown"], threshold=v["threshold"])}
            for row in classes]
    return {
        "title": title, "caption": caption, "plot": graphs.bar_graph(html.unescape(f"{title}. {caption}"), rows, value_title=TEXT["l_share"]),
        "key": graphs.legend([(within, "within", "bar"), (TEXT["l_beyond"], "beyond", "bar")]),
        "table": graphs.table(TEXT["g_classes_step"], [TEXT["h_class"], TEXT["h_length"], within, TEXT["l_share"]],
                              [[row["label"], row["shown"], row["within"]["shown"], row["within"]["share_shown"]] for row in classes]),
    }


def speeds_graph(data: Source, v: dict) -> dict:
    classes = data("classes")
    title = say("g_speeds_title", freeway=v["posted_freeway"], residential=v["posted_residential"])
    caption = say("g_speeds_caption", default=v["default_all"])
    longest = max(row["meters"] for row in classes) / MILE_M
    rows = [{"name": row["label"], "value": row["posted"]["share_shown"],
             "parts": [(row["posted"]["meters"] / MILE_M, "within"), (row["default"]["meters"] / MILE_M, "net")],
             "tip": TEXT["tip_posted"].format(name=row["label"], part=row["posted"]["shown"], length=row["shown"])} for row in classes]
    return {
        "title": title, "caption": caption,
        "plot": graphs.bar_graph(html.unescape(f"{title}. {caption}"), rows, axis=graphs.ticks(longest), top=longest,
                                 value_title=TEXT["h_posted"], axis_title=TEXT["x_miles"]),
        "key": graphs.legend([(TEXT["l_posted"], "within", "bar"), (TEXT["l_default"], "net", "bar")]),
        "table": graphs.table(TEXT["g_speeds_step"], [TEXT["h_class"], TEXT["h_length"], TEXT["l_posted"], TEXT["l_share"]],
                              [[row["label"], row["shown"], row["posted"]["shown"], row["posted"]["share_shown"]] for row in classes]),
    }


def whole_steps(step: int, budget: int) -> list:
    """(minute, index into a curve) of every whole minute up to the budget."""
    return [(minute, minute * 60 // step) for minute in range(budget // 60 + 1)]


def reading(step: int, top: float, lines: list, rows: list) -> dict:
    """What the page's script shows under the pointer: the height of each line in percent of the graph, and the shown values."""
    return {"step": step, "heights": [[round(graphs.SIZE * value / top, 2) for value in line] for line in lines],
            "rows": [{"name": name, "color": color, "shown": shown} for name, color, shown in rows]}


def draw_graphs(sources: dict, v: dict) -> dict:
    data = sources["graphs"]
    river = sources["figures"]["06"]["data"]("scenario", "selection_params", "river")
    express = TEXT["miles"].format(value=sources["figures"]["05"]["data"]("displayed", "closed_reversible_lanes", "shown_mi"))
    return dict(zip(GRAPHS, (reach_graph(data, v, river), stations_graph(data, v), classes_graph(data, v, express), speeds_graph(data, v))))


def graph_html(name: str, graph: dict) -> str:
    number = GRAPHS.index(name) + 1
    explore = (f'<div class="figure-foot"><button type="button" class="button needs-js" data-explore="{GRAPH_VIEWS[name]}">{say("explore")}</button></div>'
               if name in GRAPH_VIEWS else "")
    return "\n".join((
        f'      <section class="graph" id="graph-{name}" aria-labelledby="graph-{name}-title">',
        f'        <div class="graph-text"><p class="eyebrow">{say("graph_step", number=number, step=TEXT[f"g_{name}_step"])}</p>',
        f'        <h3 id="graph-{name}-title">{graph["title"]}</h3>',
        f'        <p class="caption">{graph["caption"]}</p>{graph["key"]}</div>',
        f'        <div class="drawn">{graph["plot"]}<p class="graph-credit">{say("graph_credit", notice=credits.NOTICE, road_data=credits.ROAD_DATA)}</p></div>',
        f'        <details class="numbers"><summary>{TEXT["numbers"]}</summary>{graph["table"]}</details>',
        f"        {explore}".rstrip(),
        "      </section>",
    ))


# ---------------------------------------------------------------- the map page's tokens
def map_theme(page: str) -> dict:
    """The interface tokens (light and dark declarations), the graphs' colors and the typeface link of the map page source."""
    light = re.search(r"^:root \{\n(.*?)\n\}", page, flags=re.S | re.M)
    dark = re.search(r'^:root\[data-theme="dark"\] \{\n(.*?)\n\}', page, flags=re.S | re.M)
    font = re.search(r'^<link rel="stylesheet" href="https://fonts\.googleapis\.com/[^"]*">$', page, flags=re.M)
    if not (light and dark and font):
        raise BuildError(f"{shown_path(MAP_SOURCE)}: the :root tokens, the dark tokens or the Google Fonts link were not found")

    def declarations(block: str) -> list:
        block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
        return [line.strip() for line in block.split("\n") if line.strip()]

    # The graphs wear the map's colors: within and open in blue, beyond and closed in orange, and a plain gray.
    def series(tone: str) -> list:
        block = re.search(rf'^\[data-tone="{tone}"\] \{{\n(.*?)\n\}}', page, flags=re.S | re.M)
        found = [line for line in declarations(block.group(1)) if re.match(r"--(?:within|beyond|net):", line)] if block else []
        if len(found) != len(("within", "beyond", "net")):
            raise BuildError(f"{shown_path(MAP_SOURCE)}: the map colors within, beyond and net of the {tone} basemap were not found")
        return found

    return {"light": declarations(light.group(1)) + series("light"), "dark": declarations(dark.group(1)) + series("dark"),
            "font": font.group(0)}


# ---------------------------------------------------------------- the page
def figure_html(number: str, figure: dict, keys: list, layout: Layout) -> str:
    entry = figure["entry"]
    label = str(int(number))   # the figure number, from the file name
    src = f"{layout.figures}/{figure['png'].name}"
    lines = [
        f'    <section class="figure" id="figure-{number}" aria-labelledby="figure-{number}-title">',
        f'      <p class="eyebrow">{say("figure_step", number=label, step=entry("step"))}</p>',
        f'      <h3 id="figure-{number}-title">{esc(entry("title"))}</h3>',
        f'      <a class="shot" href="{esc(src)}"><img src="{esc(src)}" alt="{esc(entry("alt"))}" '
        f'width="{figure["width"]}" height="{figure["height"]}" loading="lazy" decoding="async"></a>',
        f'      <p class="caption measure">{esc(entry("caption"))}</p>',
        '      <ul class="keys">',
        *(f"        <li><b>{esc(value)}</b><span>{label_html}</span></li>" for value, label_html in keys),
        "      </ul>",
    ]
    if number in MAP_VIEWS:
        lines += [
            '      <div class="figure-foot">',
            f'        <button type="button" class="button needs-js" data-explore="{MAP_VIEWS[number]}">{say("explore")}</button>',
            "      </div>",
        ]
    lines.append("    </section>")
    return "\n".join(lines)


def render(sources: dict, theme: dict, built: dt.date, template: str, layout: Layout = LOCAL, with_pdf: bool = True) -> str:
    captions, provenance = sources["captions"], sources["provenance"]
    width, height = str(int(captions("width"))), str(int(captions("height")))
    v = values(sources)
    keys = key_numbers(v)
    for figure in sources["figures"].values():
        figure["width"], figure["height"] = width, height

    tile_html = "\n".join(f"      <li class=\"tile\"><b>{esc(value)}</b><span>{label}</span></li>" for value, label in tiles(v))
    rows = []
    for question, answer, numbers, names in findings(v):
        links = ", ".join([f'<a href="#figure-{n}">{say("figure_link", number=int(n))}</a>' for n in numbers]
                          + [f'<a href="#graph-{name}">{say("graph_link", number=GRAPHS.index(name) + 1)}</a>' for name in names])
        rows.append(f'        <tr><th scope="row">{question}</th><td>{answer}</td><td>{links}</td></tr>')
    figures = "\n".join(figure_html(number, sources["figures"][number], keys[number], layout) for number in FIGURES)
    drawn = draw_graphs(sources, v)
    pairs = [GRAPHS[at:at + 2] for at in range(0, len(GRAPHS), 2)]     # side by side on a wide screen, two to a printed page
    graphs_html = "\n".join("\n".join(['    <div class="graph-row">', *(graph_html(name, drawn[name]) for name in pair), "    </div>"])
                            for pair in pairs)
    hosted = sources["hosted"]
    setups = {name: say("setup", **hosted[name]) for name in ("older", "newer")}

    license_version = re.search(r"ODbL (\S+?);", provenance("data", "roads", "license"))
    extract = re.search(r"(\S+\.osm\.pbf)", provenance("data", "roads", "source"))
    if not license_version or not extract:
        raise BuildError("provenance.json: data.roads must name the ODbL version and the .osm.pbf extract")
    software = provenance("software")
    versions = and_list(f"{esc(name)} {esc(version)}" for name, version in software.items())
    snapshot = day(provenance("data", "roads", "osm_base"))
    sources_html = "\n".join(f"      <li>{item}</li>" for item in (
        say("src_roads", version=license_version.group(1)),
        say("src_snapshot", extract=extract.group(1), date=snapshot),
        say("src_stations", source=days_in(provenance("data", "fire_stations", "source_and_download")),
            used=provenance("data", "fire_stations", "used")),
        say("src_basemaps"),
        TEXT["src_software"].format(versions=versions),
        say("src_fonts"),
    ))

    fields = {
        "description": esc(TEXT["description"]),
        "font_link": theme["font"],
        "tokens_light": "\n".join("  " + line for line in theme["light"]),
        "tokens_dark": "\n".join("  " + line for line in theme["dark"]),
        "tokens_print": "\n".join("    " + line for line in theme["light"]),
        "summary": esc(TEXT["summary"]),
        "snapshot": say("snapshot", snapshot=snapshot),
        "tiles": tile_html,
        "findings": "\n".join(rows),
        "figures": figures,
        "graphs": graphs_html,
        "graph_data": graphs.script_json({name: graph["reading"] for name, graph in drawn.items() if "reading" in graph}),
        "hosted": TEXT["hosted"].format(date=esc(day(hosted["date"])), **setups),
        "map": esc(layout.map), "map_picture": esc(f"{layout.figures}/{MAP_PICTURE}"), "record": esc(layout.record),
        "site": SITE, "site_report": credits.SITE_REPORT, "repository": REPOSITORY,
        "author": esc(credits.AUTHOR), "author_inverted": esc(credits.AUTHOR_INVERTED), "notice": esc(credits.NOTICE),
        "report_title": esc(credits.REPORT), "pdf_file": PDF_FILE, "citation_date": built.strftime("%Y/%m/%d"),
        "byline": say("byline", author=credits.AUTHOR),
        "terms": say("terms", terms=credits.TERMS),
        "reuse": say("reuse", notice=credits.NOTICE, author=credits.AUTHOR, license=credits.LICENSE,
                     license_name=credits.LICENSE_NAME, license_url=credits.LICENSE_URL),
        "cite": say("cite", citation=credits.citation(credits.REPORT, credits.SITE_REPORT)),
        "pdf_link": f'<a class="button" href="{PDF_FILE}">Download the PDF</a>' if with_pdf else "",
        "neighbor_limit": say("neighbor_limit", station=v["neighbor"], municipality=v["neighbor_town"],
                              distance=v["neighbor_distance"], threshold=v["threshold"]),
        "sources": sources_html,
        "built": say("built", date=day(built.isoformat())),
    }
    used = set(PLACEHOLDER.findall(template))
    if used != set(fields):
        raise BuildError(f"template.html placeholders do not match: {sorted(used ^ set(fields))}")
    return unix_lines(PLACEHOLDER.sub(lambda match: fields[match.group(1)], template))


def build(out_dir: Path = OUT_DIR, built: dt.date | None = None, gallery: Path = GALLERY,
          map_source: Path = MAP_SOURCE, template_path: Path = TEMPLATE, layout: Layout = LOCAL) -> Path:
    """Write the report and the copies of its pictures into out_dir; return the report's path."""
    out_dir = Path(out_dir)
    map_file = out_dir / layout.map
    if not map_file.is_file():
        raise BuildError(f"the map is missing: {shown_path(map_file)}; "
                         "build the map first with tools/interactive_map/build_page.py")
    sources = load_sources(gallery)
    if not map_source.is_file():
        raise BuildError(f"map page source not found: {shown_path(map_source)}")
    if not template_path.is_file():
        raise BuildError(f"template not found: {shown_path(template_path)}")
    theme = map_theme(unix_lines(map_source.read_text(encoding="utf-8")))
    # The local copy takes the PDF and the map's picture from the published one, where print_report.mjs puts them.
    local = layout != PUBLISHED
    pdf = DOCS_DIR / PDF_FILE
    page = render(sources, theme, built or dt.date.today(), unix_lines(template_path.read_text(encoding="utf-8")), layout,
                  with_pdf=not local or pdf.is_file())
    figure_dir = out_dir / layout.figures
    figure_dir.mkdir(parents=True, exist_ok=True)
    for number in FIGURES:
        png = sources["figures"][number]["png"]
        shutil.copyfile(png, figure_dir / png.name)
    if local:
        for source, target in ((pdf, out_dir / PDF_FILE), (DOCS_DIR / PUBLISHED.figures / MAP_PICTURE, figure_dir / MAP_PICTURE)):
            if source.is_file():
                shutil.copyfile(source, target)
    report = out_dir / layout.report
    report.write_bytes(page.encode("utf-8"))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build the local copy of the Dallas road network report.")
    parser.add_argument("--out", type=Path, default=OUT_DIR,
                        help="folder to write into; it must hold dallas-drive-time-map.html (default: outputs/)")
    args = parser.parse_args(argv)
    try:
        report = build(args.out)
    except BuildError as error:
        print(f"build_report: {error}", file=sys.stderr)
        return 1
    print(f"wrote {shown_path(report)} and {len(FIGURES)} figures in {shown_path(report.parent / FIGURE_DIR)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
