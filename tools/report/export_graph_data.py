# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Write graph-data.json, the numbers behind the report's four graphs.

    reach      road within reach of City Hall by time limit, with the I-35E bridges open and closed
    stations   in-city road near a fire station by time limit
    classes    in-city road by road class: its length, the part with a posted speed limit, and the part
               within 4 modeled minutes of a fire station

The two curves are read from docs/data/meta.json, the numbers of the published map, so a graph and the map's
time slider cannot differ. The lengths by road class and speed source are queried from the Dallas database,
and the lengths within 4 minutes by class are the ones figure 05 recorded. Every total is compared with the
value a figure recorded (portfolio-screenshots/figure-data/) before the file is written; one that is off by
more than 0.5 m (about 1.6 feet) stops the export.

The database is only read: the queries fill session TEMP tables in a transaction that is rolled back.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe -B tools\\report\\export_graph_data.py
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.figures import kit  # noqa: E402
from tools.interactive_map import export_map_data as maps  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().with_name("graph-data.json")
MAP_NUMBERS = ROOT / "docs" / "data" / "meta.json"
FIGURE_DATA = ROOT / "portfolio-screenshots" / "figure-data"
FORMAT = 1
TOLERANCE_M = 0.5

# The graphs' road classes in OpenStreetMap's order of importance: (key, label, highway values).
CLASSES = (
    ("freeway", "Freeway lanes", ("motorway",)),
    ("ramp", "Freeway ramps", ("motorway_link",)),
    ("primary", "Primary roads", ("trunk", "primary")),
    ("secondary", "Secondary roads", ("secondary",)),
    ("tertiary", "Tertiary roads", ("tertiary",)),
    ("unclassified", "Unclassified roads", ("unclassified",)),
    ("residential", "Residential streets", ("residential", "living_street")),
    ("link", "Other ramps and links", ("trunk_link", "primary_link", "secondary_link", "tertiary_link")),
)
POSTED = "posted maxspeed"      # osm.road_segments.speed_source of a tagged limit; every other source is a default

Q_BY_SOURCE = """SELECT ec.highway, rs.speed_source, sum(ec.len_in)
FROM ec JOIN osm.road_segments rs ON rs.id = ec.id
WHERE ec.len_in > 0
GROUP BY ec.highway, rs.speed_source
ORDER BY ec.highway, rs.speed_source"""


class ExportError(RuntimeError):
    """A source is missing or a total does not match the recorded value."""


def load(path: Path):
    if not path.is_file():
        raise ExportError(f"source not found: {path.relative_to(ROOT).as_posix()}")
    return json.loads(path.read_text(encoding="utf-8"))


def length(meters: float) -> dict:
    return {"meters": round(meters, 3), "shown": f"{kit.miles(meters)} mi"}


def part(meters: float, whole: float, digits: int = 0) -> dict:
    """A part of a length, with its share in whole percent (one decimal for the city's totals, as on the figures)."""
    return {**length(meters), "share": round(meters / whole, 6), "share_shown": f"{100 * meters / whole:.{digits}f}%"}


def city_total(rows) -> dict:
    """All classes together."""
    whole = math.fsum(row["meters"] for row in rows)
    return {**length(whole), **{key: part(math.fsum(row[key]["meters"] for row in rows), whole, 1)
                                for key in ("posted", "default", "within", "beyond")}}


def by_class(rows) -> dict:
    """{highway: {speed source: meters}} from the query's rows."""
    lengths: dict[str, dict[str, float]] = {}
    for highway, source, meters in rows:
        lengths.setdefault(highway, {})[source] = float(meters)
    return lengths


def class_rows(lengths: dict, within: dict) -> list[dict]:
    """The classes that have road, each with its length, the posted and default parts and the part near a station."""
    known = {highway for _, _, highways in CLASSES for highway in highways}
    unknown = sorted((set(lengths) | set(within)) - known)
    if unknown:
        raise ExportError(f"road classes without a place in the graphs: {', '.join(unknown)}")
    rows = []
    for key, label, highways in CLASSES:
        sources = [lengths[highway] for highway in highways if highway in lengths]
        total = math.fsum(meters for source in sources for meters in source.values())
        if not total:
            continue
        posted = math.fsum(source.get(POSTED, 0.0) for source in sources)
        near = math.fsum(within[highway] for highway in highways if highway in within)
        rows.append({"key": key, "label": label, "highway": [h for h in highways if h in lengths], **length(total),
                     "posted": part(posted, total), "default": part(total - posted, total),
                     "within": part(near, total), "beyond": part(total - near, total)})
    return rows


def expect(what: str, value: float, recorded: float) -> None:
    if abs(value - recorded) > TOLERANCE_M:
        raise ExportError(f"{what}: {value:,.3f} m here, {recorded:,.3f} m recorded")
    print(f"  ok  {what}: {value:,.3f} m | {recorded:,.3f} m")


def export() -> dict:
    meta = {record["name"]: record["value"] for record in load(MAP_NUMBERS)[1:]}
    hall, stations, closure = (meta[f"scenarios.{name}"] for name in ("cityhall", "stations", "closure"))
    network, fire, bridges = (load(FIGURE_DATA / f"{name}.json")
                              for name in ("02-dallas-network", "05-fire-station-reach", "06-bridge-closure"))

    conn = kit.connect(readonly=False)      # TEMP tables only, rolled back
    conn.autocommit = False
    try:
        cur = conn.cursor()
        postgres, postgis, pgrouting, _ = maps.fetch(cur, maps.Q_VERSIONS)[0]
        built_at = maps.network_state(cur)["state"][1]
        maps.read_city(cur)                 # fills the TEMP table ec: every edge with its length inside the city limits
        lengths = by_class(maps.fetch(cur, Q_BY_SOURCE))
    finally:
        conn.rollback()
        conn.close()
    if built_at != meta["snapshot"]["network_built_at"]:
        raise ExportError("the database holds another network than the one behind the published map")

    recorded = fire["context"]["by_highway_class"]
    classes = class_rows(lengths, {highway: float(entry["within_m"]) for highway, entry in recorded.items()})
    total = math.fsum(meters for source in lengths.values() for meters in source.values())
    print("totals (here | recorded by the figures):")
    expect("figure 02 · in-city road", total, network["numbers"]["city_m"]["value"])
    expect("figure 02 · in-city road with a posted limit", math.fsum(row["posted"]["meters"] for row in classes),
           network["numbers"]["source_posted_maxspeed"]["value"]["length_m"])
    for highway, entry in recorded.items():
        expect(f"figure 05 · in-city {highway}", math.fsum(lengths[highway].values()), float(entry["city_m"]))
    expect("figure 05 · in-city road within 4 min", math.fsum(row["within"]["meters"] for row in classes),
           fire["displayed"]["within_4_min"]["value_m"])
    expect("figure 06 · 8-minute reach, bridges open", closure["curve"]["open"]["meters"][-1], bridges["numbers"]["reach_open_m"]["value"])
    expect("figure 06 · 8-minute reach, bridges closed", closure["curve"]["closed"]["meters"][-1], bridges["numbers"]["reach_closed_m"]["value"])

    return {
        "format": FORMAT, "credit": kit.credits.CONTENT_CREDIT, "generated_utc": maps.now_utc(), "network_built_at": built_at,
        "software": {"PostgreSQL": postgres, "PostGIS": postgis, "pgRouting": pgrouting},
        "reach": {"budget_seconds": closure["budget_seconds"], **closure["curve"]},
        "stations": {"budget_seconds": stations["budget_seconds"], "threshold_seconds": stations["threshold_seconds"],
                     "total": stations["total"], **stations["curve"]},
        "classes": classes, "city": city_total(classes),
        "sources": {"reach": "docs/data/meta.json, scenarios.closure.curve", "stations": "docs/data/meta.json, scenarios.stations.curve",
                    "classes": "length and speed source from the database; within 4 minutes from figure-data/05-fire-station-reach.json, "
                               "context.by_highway_class", "speed_source_sql": " ".join(Q_BY_SOURCE.split())},
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        data = export()
    except ExportError as error:
        print(f"export stopped: {error}", file=sys.stderr)
        return 1
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT).as_posix()} ({OUT.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
