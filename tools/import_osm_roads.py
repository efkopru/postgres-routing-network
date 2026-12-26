# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Import an Overpass road extract into routing.roads and rebuild the graph.

Input is the directory written by tools/fetch_osm.py. The import keeps the
routing contract unchanged (id, geom, speed_kph, one_way) and records every
mapping decision in a separate ``osm`` schema so it can be audited:

Connectivity
    OpenStreetMap ways are split only at nodes they share with another
    included way (or where a way revisits its own node). Shared node IDs are
    authoritative junctions, so a bridge that merely crosses a road below it
    is never joined to it. Segment IDs are ``way_id * 1000 + sequence``.

Direction (OSM ``oneway`` semantics)
    yes/true/1 -> FT, -1/reverse -> TF, no/false/0 -> B,
    reversible/alternating -> N (closed: direction depends on time of day).
    Untagged ``junction=roundabout|circular`` and untagged ``highway=motorway``
    are one-way by OSM convention (FT). Anything else untagged is B.
    Unrecognized values are reported and treated as B, the OSM default.

Speed (free-flow, km/h)
    A parseable ``maxspeed`` is used as posted (``mph`` converted). A bare
    number is km/h by OSM convention; US signs are in mph, so pass
    ``--bare-speed-unit mph`` for a US extract (each such road is noted). A
    posted value below 10 mph on a secondary or higher road is treated as a
    tagging error and replaced (noted). Otherwise the road takes the
    length-weighted median posted speed of its own highway class in the same
    extract, rounded to 5 mph, when at least 25 ways of that class are
    tagged; otherwise the Texas prima facie urban limit of 30 mph. Untagged
    freeway ramps (motorway_link) take a fixed 45 mph instead: tagged ramps
    mostly carry the mainline limit, which is not a realistic ramp speed.
    Every road records its speed source and any note.

Access
    Car access follows the OSM hierarchy motorcar > motor_vehicle > vehicle >
    access; ``no`` and ``private`` exclude the way. ``area=yes`` is excluded.

Run with the isolated database DSN in ROUTING_DSN (never an operational
database) and Python's -I flag because the inputs are downloaded data:

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe -I tools/import_osm_roads.py data/osm/dallas --bare-speed-unit mph --replace
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import sys
import time

MPH = 1.609344
TEXAS_URBAN_DEFAULT_MPH = 30
RAMP_DEFAULT_MPH = 45
IMPLAUSIBLE_BELOW_MPH = 10
MIN_TAGGED_WAYS = 25
MAJOR_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link",
}
DRIVE_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street",
}
ONEWAY_VALUES = {
    "yes": "FT", "true": "FT", "1": "FT",
    "-1": "TF", "reverse": "TF",
    "no": "B", "false": "B", "0": "B",
    "reversible": "N", "alternating": "N",
}
DENIED_ACCESS = {"no", "private"}
SPEED_PATTERN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?\s*$", re.IGNORECASE)


def parse_maxspeed(value: str | None, bare_unit: str = "km/h") -> float | None:
    """Return a posted speed in km/h, or None when absent or not a single number.

    ``bare_unit`` is the unit assumed for a number without one: km/h by OSM
    convention, or mph for an extract where signs are in mph.
    """
    if not value:
        return None
    match = SPEED_PATTERN.match(value)
    if not match:
        return None
    number = float(match.group(1))
    if number <= 0 or number > 200:
        return None
    unit = (match.group(2) or bare_unit).lower()
    return number * MPH if unit == "mph" else number


def posted_speed(tags: dict, bare_unit: str = "km/h") -> tuple[float | None, str]:
    """Posted speed in km/h after plausibility rules, and a note on any rule applied."""
    value = tags.get("maxspeed")
    speed = parse_maxspeed(value, bare_unit)
    if speed is None:
        return None, ("unparseable maxspeed" if value else "")
    note = ""
    if SPEED_PATTERN.match(value) and not SPEED_PATTERN.match(value).group(2) and bare_unit == "mph":
        note = "bare number read as mph"
    if tags.get("highway") in MAJOR_CLASSES and speed < IMPLAUSIBLE_BELOW_MPH * MPH:
        return None, "implausible posted value replaced"
    return speed, note


def car_access(tags: dict) -> bool:
    """Apply the OSM access hierarchy for private cars."""
    for key in ("motorcar", "motor_vehicle", "vehicle", "access"):
        if key in tags:
            return tags[key].strip().lower() not in DENIED_ACCESS
    return True


def one_way_code(tags: dict) -> tuple[str, str]:
    """Map OSM direction tags to the routing contract; also return the rule used."""
    value = tags.get("oneway")
    if value is not None:
        code = ONEWAY_VALUES.get(value.strip().lower())
        return (code, "oneway tag") if code else ("B", "unrecognized oneway value")
    if tags.get("junction") in {"roundabout", "circular"}:
        return "FT", "implied by roundabout"
    if tags.get("highway") == "motorway":
        return "FT", "implied by motorway"
    return "B", "untagged two-way"


def split_points(ways: dict[int, list[int]]) -> set[int]:
    """Nodes where segments must end: way ends, shared nodes and revisited nodes."""
    use = Counter()
    points = set()
    for nodes in ways.values():
        points.add(nodes[0])
        points.add(nodes[-1])
        seen = set()
        for node in nodes:
            if node in seen:
                points.add(node)
            seen.add(node)
        use.update(seen)
    points.update(node for node, count in use.items() if count > 1)
    return points


def split_way(nodes: list[int], points: set[int]) -> list[list[int]]:
    """Cut a way at split points; closed pieces are halved so endpoints differ."""
    pieces, current = [], [nodes[0]]
    for node in nodes[1:]:
        if node == current[-1]:
            continue  # repeated consecutive node
        current.append(node)
        if node in points:
            pieces.append(current)
            current = [node]
    if len(current) > 1:
        pieces.append(current)
    result = []
    for piece in pieces:
        if piece[0] == piece[-1]:
            if len(piece) < 3:
                continue
            middle = len(piece) // 2
            result.extend([piece[: middle + 1], piece[middle:]])
        else:
            result.append(piece)
    return [piece for piece in result if len(piece) >= 2]


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lon1, lat1, lon2, lat2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(math.sqrt(h))


def weighted_median(values: list[tuple[float, float]]) -> float:
    ordered = sorted(values)
    total = sum(weight for _, weight in ordered)
    running = 0.0
    for value, weight in ordered:
        running += weight
        if running >= total / 2:
            return value
    return ordered[-1][0]


def class_speed_defaults(samples: dict[str, list[tuple[float, float]]]) -> dict[str, dict]:
    """Length-weighted median posted speed per class, rounded to 5 mph."""
    defaults = {}
    for highway in sorted(DRIVE_CLASSES):
        tagged = samples.get(highway, [])
        if highway == "motorway_link":
            defaults[highway] = {"kph": RAMP_DEFAULT_MPH * MPH, "mph": RAMP_DEFAULT_MPH,
                                 "tagged_ways": len(tagged), "source": "ramp default"}
        elif len(tagged) >= MIN_TAGGED_WAYS:
            mph = 5 * round(weighted_median(tagged) / MPH / 5)
            defaults[highway] = {"kph": mph * MPH, "mph": mph, "tagged_ways": len(tagged),
                                 "source": "class median"}
        else:
            defaults[highway] = {"kph": TEXAS_URBAN_DEFAULT_MPH * MPH, "mph": TEXAS_URBAN_DEFAULT_MPH,
                                 "tagged_ways": len(tagged), "source": "Texas urban prima facie"}
    return defaults


def load_extract(directory: Path):
    """Merge tiled Overpass responses into node coordinates and way records."""
    manifest = json.loads((directory / "manifest.json").read_text("utf-8"))
    nodes, ways = {}, {}
    for name, item in sorted(manifest["files"].items()):
        if not name.startswith("roads_"):
            continue
        payload = json.loads((directory / item["file"]).read_bytes())
        for element in payload["elements"]:
            if element["type"] == "node":
                nodes[element["id"]] = (element["lon"], element["lat"])
            elif element["type"] == "way":
                ways[element["id"]] = element
    return manifest, nodes, ways


def build_segments(nodes: dict, ways: dict, bare_unit: str = "km/h"):
    stats = Counter()
    included = {}
    for way_id, way in ways.items():
        tags = way.get("tags", {})
        if tags.get("highway") not in DRIVE_CLASSES:
            stats["excluded: not a drive class"] += 1
            continue
        if tags.get("area") == "yes":
            stats["excluded: area=yes"] += 1
            continue
        if not car_access(tags):
            stats["excluded: no car access"] += 1
            continue
        refs = [ref for ref in way["nodes"] if ref in nodes]
        if len(refs) != len(way["nodes"]):
            stats["excluded: missing node coordinates"] += 1
            continue
        if len(set(refs)) < 2:
            stats["excluded: fewer than two distinct nodes"] += 1
            continue
        included[way_id] = (refs, tags)
    stats["included ways"] = len(included)

    samples = defaultdict(list)
    way_lengths = {}
    for way_id, (refs, tags) in included.items():
        length = sum(haversine_m(nodes[a], nodes[b]) for a, b in zip(refs, refs[1:]))
        way_lengths[way_id] = length
        posted, _ = posted_speed(tags, bare_unit)
        if posted is not None:
            samples[tags["highway"]].append((posted, length))
    defaults = class_speed_defaults(samples)

    points = split_points({way_id: refs for way_id, (refs, _) in included.items()})
    segments = []
    for way_id, (refs, tags) in sorted(included.items()):
        one_way, one_way_source = one_way_code(tags)
        stats[f"direction: {one_way_source}"] += 1
        posted, speed_note = posted_speed(tags, bare_unit)
        if speed_note:
            stats[f"speed: {speed_note}"] += 1
        if posted is not None:
            speed, speed_source = posted, "posted maxspeed"
        else:
            default = defaults[tags["highway"]]
            speed, speed_source = default["kph"], default["source"]
        pieces = split_way(refs, points)
        if len(pieces) >= 1000:
            raise ValueError(f"Way {way_id} has too many segments for the ID scheme")
        for sequence, piece in enumerate(pieces, start=1):
            coords = [nodes[ref] for ref in piece]
            deduped = [coords[0]] + [c for p, c in zip(coords, coords[1:]) if c != p]
            if len(deduped) < 2 or deduped[0] == deduped[-1]:
                stats["dropped: zero-length or closed segment"] += 1
                continue
            segments.append({
                "id": way_id * 1000 + sequence,
                "way_id": way_id,
                "sequence": sequence,
                "from_node": piece[0],
                "to_node": piece[-1],
                "highway": tags["highway"],
                "name": tags.get("name", ""),
                "ref": tags.get("ref", ""),
                "oneway_tag": tags.get("oneway", ""),
                "one_way": one_way,
                "one_way_source": one_way_source,
                "maxspeed_tag": tags.get("maxspeed", ""),
                "speed_kph": speed,
                "speed_source": speed_source,
                "speed_note": speed_note,
                "bridge": tags.get("bridge", ""),
                "tunnel": tags.get("tunnel", ""),
                "layer": tags.get("layer", ""),
                "toll": tags.get("toll", ""),
                "wkt": "SRID=4326;LINESTRING(" + ",".join(f"{x:.7f} {y:.7f}" for x, y in deduped) + ")",
            })
    # Distinct OSM nodes at identical coordinates would be merged by endpoint
    # matching; report them so a false junction is never silent.
    by_coordinate = defaultdict(set)
    for segment in segments:
        for key in ("from_node", "to_node"):
            by_coordinate[nodes[segment[key]]].add(segment[key])
    stats["endpoint coordinates shared by distinct OSM nodes"] = sum(
        1 for ids in by_coordinate.values() if len(ids) > 1)
    stats["segments"] = len(segments)
    return segments, defaults, stats, included, way_lengths


SEGMENT_COLUMNS = ["id", "way_id", "sequence", "from_node", "to_node", "highway", "name", "ref",
                   "oneway_tag", "one_way", "one_way_source", "maxspeed_tag", "speed_kph",
                   "speed_source", "speed_note", "bridge", "tunnel", "layer", "toll", "wkt"]

STAGING_SQL = """
CREATE SCHEMA IF NOT EXISTS osm;
DROP TABLE IF EXISTS osm.road_segments, osm.ways, osm.speed_defaults, osm.import_stats,
    osm.boundaries, osm.places, osm.water;
CREATE TABLE osm.road_segments (
    id bigint PRIMARY KEY, way_id bigint NOT NULL, sequence integer NOT NULL,
    from_node bigint NOT NULL, to_node bigint NOT NULL, highway text NOT NULL,
    name text, ref text, oneway_tag text, one_way text NOT NULL, one_way_source text NOT NULL,
    maxspeed_tag text, speed_kph double precision NOT NULL, speed_source text NOT NULL,
    speed_note text, bridge text, tunnel text, layer text, toll text,
    geom geometry(LineString,4326) NOT NULL
);
CREATE TABLE osm.ways (
    way_id bigint PRIMARY KEY, highway text, name text, ref text, oneway_tag text,
    maxspeed_tag text, bridge text, tunnel text, layer text, node_count integer,
    included boolean NOT NULL, geom geometry(LineString,4326)
);
CREATE TABLE osm.speed_defaults (
    highway text PRIMARY KEY, mph double precision, kph double precision,
    tagged_ways integer, source text
);
CREATE TABLE osm.import_stats (item text PRIMARY KEY, value bigint);
CREATE TABLE osm.boundaries (
    osm_id bigint PRIMARY KEY, name text, admin_level text, wikidata text,
    geom geometry(MultiPolygon,4326)
);
CREATE TABLE osm.places (
    osm_type text, osm_id bigint, kind text, name text, tags jsonb,
    geom geometry(Point,4326), PRIMARY KEY (osm_type, osm_id)
);
CREATE TABLE osm.water (
    osm_type text, osm_id bigint, kind text, name text, geom geometry(Geometry,4326),
    PRIMARY KEY (osm_type, osm_id)
);
"""


def copy_rows(cur, table: str, columns: list[str], rows) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    buffer.seek(0)
    cur.copy_expert(
        f"COPY {table} ({','.join(columns)}) FROM STDIN WITH (FORMAT csv, NULL '')", buffer)


def relation_lines(element) -> list[str]:
    lines = []
    for member in element.get("members", []):
        geometry = member.get("geometry") or []
        points = [(p["lon"], p["lat"]) for p in geometry if p]
        if member.get("type") == "way" and len(points) >= 2:
            lines.append("LINESTRING(" + ",".join(f"{x:.7f} {y:.7f}" for x, y in points) + ")")
    return lines


def load_context(cur, directory: Path, manifest: dict) -> None:
    """Boundaries, named water and points of interest for map context."""
    for name in ("boundary", "municipalities"):
        if name not in manifest["files"]:
            continue
        payload = json.loads((directory / manifest["files"][name]["file"]).read_bytes())
        for element in payload["elements"]:
            if element.get("type") != "relation":
                continue
            lines = relation_lines(element)
            if not lines:
                continue
            tags = element.get("tags", {})
            cur.execute(
                """INSERT INTO osm.boundaries(osm_id,name,admin_level,wikidata,geom)
                   SELECT %s,%s,%s,%s,ST_Multi(ST_CollectionExtract(ST_MakeValid(
                       ST_BuildArea(ST_Collect(ST_GeomFromText(l,4326)))),3))
                   FROM unnest(%s::text[]) l
                   HAVING ST_BuildArea(ST_Collect(ST_GeomFromText(l,4326))) IS NOT NULL
                   ON CONFLICT (osm_id) DO NOTHING""",
                (element["id"], tags.get("name"), tags.get("admin_level"), tags.get("wikidata"), lines))
    if "places" in manifest["files"]:
        payload = json.loads((directory / manifest["files"]["places"]["file"]).read_bytes())
        for element in payload["elements"]:
            tags = element.get("tags", {})
            point = element.get("center") or ({"lat": element["lat"], "lon": element["lon"]}
                                               if "lat" in element else None)
            if not point:
                continue
            kind = tags.get("amenity") or tags.get("aeroway") or tags.get("place")
            cur.execute(
                """INSERT INTO osm.places VALUES (%s,%s,%s,%s,%s,ST_SetSRID(ST_Point(%s,%s),4326))
                   ON CONFLICT DO NOTHING""",
                (element["type"], element["id"], kind, tags.get("name"), json.dumps(tags),
                 point["lon"], point["lat"]))
    if "water" in manifest["files"]:
        payload = json.loads((directory / manifest["files"]["water"]["file"]).read_bytes())
        for element in payload["elements"]:
            tags = element.get("tags", {})
            kind = "river" if tags.get("waterway") == "river" else "water"
            if element["type"] == "way":
                points = [(p["lon"], p["lat"]) for p in element.get("geometry", []) if p]
                if len(points) < 2:
                    continue
                line = "LINESTRING(" + ",".join(f"{x:.7f} {y:.7f}" for x, y in points) + ")"
                cur.execute(
                    """INSERT INTO osm.water VALUES (%s,%s,%s,%s,
                       CASE WHEN %s='water' AND ST_IsClosed(ST_GeomFromText(%s,4326))
                                 AND ST_NPoints(ST_GeomFromText(%s,4326)) >= 4
                            THEN ST_MakeValid(ST_MakePolygon(ST_GeomFromText(%s,4326)))
                            ELSE ST_GeomFromText(%s,4326) END)
                       ON CONFLICT DO NOTHING""",
                    (element["type"], element["id"], kind, tags.get("name"), kind, line, line, line, line))
            elif element["type"] == "relation":
                lines = relation_lines(element)
                if lines:
                    cur.execute(
                        """INSERT INTO osm.water
                           SELECT %s,%s,%s,%s,ST_MakeValid(ST_BuildArea(ST_Collect(ST_GeomFromText(l,4326))))
                           FROM unnest(%s::text[]) l
                           HAVING ST_BuildArea(ST_Collect(ST_GeomFromText(l,4326))) IS NOT NULL
                           ON CONFLICT DO NOTHING""",
                        (element["type"], element["id"], kind, tags.get("name"), lines))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("extract", type=Path, help="Directory written by tools/fetch_osm.py")
    parser.add_argument("--replace", action="store_true",
                        help="Delete existing routing.roads rows (and their observations) first")
    parser.add_argument("--bare-speed-unit", choices=["km/h", "mph"], default="km/h",
                        help="Unit for maxspeed values without one (OSM default km/h; mph for US extracts)")
    args = parser.parse_args()
    dsn = os.environ.get("ROUTING_DSN")
    if not dsn:
        raise SystemExit("Set ROUTING_DSN to an isolated demonstration database.")

    import psycopg2  # imported late so the pure functions are testable without it

    started = time.monotonic()
    manifest, nodes, ways = load_extract(args.extract)
    segments, defaults, stats, included, _ = build_segments(nodes, ways, args.bare_speed_unit)
    print(f"parsed {len(ways)} ways, {len(nodes)} nodes -> {len(segments)} segments "
          f"in {time.monotonic() - started:.1f} s", flush=True)

    conn = psycopg2.connect(dsn)
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM routing.roads")
                if cur.fetchone()[0] and not args.replace:
                    raise SystemExit("routing.roads is not empty; pass --replace to load this extract.")
                cur.execute(STAGING_SQL)
                copy_rows(cur, "osm.road_segments", SEGMENT_COLUMNS[:-1] + ["geom"],
                          ([s[c] for c in SEGMENT_COLUMNS] for s in segments))
                copy_rows(cur, "osm.ways",
                          ["way_id", "highway", "name", "ref", "oneway_tag", "maxspeed_tag",
                           "bridge", "tunnel", "layer", "node_count", "included", "geom"],
                          ([way_id, way.get("tags", {}).get("highway"), way.get("tags", {}).get("name"),
                            way.get("tags", {}).get("ref"), way.get("tags", {}).get("oneway"),
                            way.get("tags", {}).get("maxspeed"), way.get("tags", {}).get("bridge"),
                            way.get("tags", {}).get("tunnel"), way.get("tags", {}).get("layer"),
                            len(way["nodes"]), way_id in included,
                            "SRID=4326;LINESTRING(" + ",".join(
                                f"{nodes[r][0]:.7f} {nodes[r][1]:.7f}" for r in way["nodes"] if r in nodes) + ")"
                            if sum(1 for r in way["nodes"] if r in nodes) >= 2 else None]
                           for way_id, way in ways.items()))
                copy_rows(cur, "osm.speed_defaults", ["highway", "mph", "kph", "tagged_ways", "source"],
                          ([h, d["mph"], d["kph"], d["tagged_ways"], d["source"]] for h, d in defaults.items()))
                copy_rows(cur, "osm.import_stats", ["item", "value"], sorted(stats.items()))
                load_context(cur, args.extract, manifest)
                if args.replace:
                    cur.execute("DELETE FROM routing.roads")
                cur.execute("""INSERT INTO routing.roads(id,geom,speed_kph,one_way)
                               SELECT id,geom,speed_kph,one_way FROM osm.road_segments ORDER BY id""")
                loaded = time.monotonic()
                cur.execute("SELECT routing.rebuild_network()")
                edges = cur.fetchone()[0]
                print(f"rebuilt graph with {edges} edges in {time.monotonic() - loaded:.1f} s", flush=True)
                for index in ("road_segments_geom_gix ON osm.road_segments USING gist(geom)",
                              "ways_geom_gix ON osm.ways USING gist(geom)",
                              "places_geom_gix ON osm.places USING gist(geom)"):
                    cur.execute(f"CREATE INDEX IF NOT EXISTS {index}")
                cur.execute("ANALYZE osm.road_segments; ANALYZE osm.ways;")
    finally:
        conn.close()
    for item, value in sorted(stats.items()):
        print(f"  {item}: {value}")
    print(f"done in {time.monotonic() - started:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
