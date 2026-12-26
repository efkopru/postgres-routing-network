# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Cut one city's drivable roads and map context out of an OSM PBF extract.

Writes the same Overpass-style JSON files as tools/fetch_osm.py (roads,
boundary, municipalities, places, water and manifest.json), so
tools/import_osm_roads.py reads either source unchanged. Used when the public
Overpass servers are unavailable; for Dallas the input is Geofabrik's Texas
extract. OpenStreetMap data is (c) OpenStreetMap contributors, ODbL 1.0.

The extract box is the city's administrative boundary (found by Wikidata ID)
expanded by a margin, so routes near the city limit are not cut short.

    .venv\\Scripts\\python.exe -I tools/extract_osm_pbf.py data/osm/geofabrik/texas-261206.osm.pbf \\
        --wikidata Q16557 --name dallas
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import osmium

DRIVE_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "unclassified",
    "residential", "living_street",
}
POI_AMENITIES = {"fire_station", "townhall", "hospital"}
PLACE_KINDS = {"suburb", "neighbourhood", "quarter"}


def expand(bbox, margin_m: float):
    """Grow an S,W,N,E box by a distance in meters (same rule as fetch_osm.py)."""
    south, west, north, east = bbox
    dlat = margin_m / 111_320.0
    dlon = margin_m / (111_320.0 * math.cos(math.radians((south + north) / 2)))
    return round(south - dlat, 5), round(west - dlon, 5), round(north + dlat, 5), round(east + dlon, 5)


def inside(lon, lat, box):
    south, west, north, east = box
    return west <= lon <= east and south <= lat <= north


def line_hits_box(coords, box):
    """True when any vertex lies in the box or the line's extent spans it."""
    if any(inside(lon, lat, box) for lon, lat in coords):
        return True
    south, west, north, east = box
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return min(lons) <= east and max(lons) >= west and min(lats) <= north and max(lats) >= south \
        and (max(lons) - min(lons) > 0 or max(lats) - min(lats) > 0)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pbf", type=Path)
    parser.add_argument("--wikidata", default="Q16557")
    parser.add_argument("--name", default="dallas")
    parser.add_argument("--margin-m", type=float, default=2000.0)
    parser.add_argument("--search-box", default="32.45,-97.20,33.20,-96.30",
                        help="Generous S,W,N,E box that must contain the city plus margin")
    parser.add_argument("--out", type=Path, default=Path("data/osm"))
    args = parser.parse_args()
    search = tuple(float(v) for v in args.search_box.split(","))
    out = args.out / args.name
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    header = osmium.io.Reader(str(args.pbf), osmium.osm.osm_entity_bits.NOTHING).header()
    snapshot = header.get("osmosis_replication_timestamp") or ""

    # Pass 1: relations of interest and the ways they reference.
    relations, member_ways = {}, set()
    for rel in osmium.FileProcessor(str(args.pbf), osmium.osm.RELATION):
        tags = dict(rel.tags)
        admin = tags.get("boundary") == "administrative" and tags.get("admin_level") == "8"
        water = tags.get("natural") == "water" and "name" in tags and tags.get("type") == "multipolygon"
        if admin or water:
            members = [{"type": "way", "ref": m.ref, "role": m.role} for m in rel.members if m.type == "w"]
            relations[rel.id] = {"tags": tags, "members": members, "kind": "admin" if admin else "water"}
            member_ways.update(m["ref"] for m in members)
    print(f"pass 1: {len(relations)} relations, {len(member_ways)} member ways "
          f"({time.monotonic() - started:.0f} s)", flush=True)

    # Pass 2: tagged nodes and all ways, with node locations cached.
    road_ways, road_nodes, member_geometry = {}, {}, {}
    places, water_ways = [], []
    processor = (osmium.FileProcessor(str(args.pbf), osmium.osm.NODE | osmium.osm.WAY)
                 .with_locations()
                 .with_filter(osmium.filter.EmptyTagFilter().enable_for(osmium.osm.NODE)))
    missing_locations = 0
    for obj in processor:
        if obj.is_node():
            tags = obj.tags
            kind = None
            if tags.get("amenity") in POI_AMENITIES:
                kind = tags.get("amenity")
            elif tags.get("aeroway") == "aerodrome":
                kind = "aerodrome"
            elif tags.get("place") in PLACE_KINDS:
                kind = tags.get("place")
            if kind and obj.location.valid() and inside(obj.location.lon, obj.location.lat, search):
                places.append({"type": "node", "id": obj.id, "lat": obj.location.lat,
                               "lon": obj.location.lon, "tags": dict(tags)})
            continue
        tags = obj.tags
        highway = tags.get("highway")
        is_member = obj.id in member_ways
        is_water = (tags.get("natural") == "water" and "name" in tags) or tags.get("waterway") == "river"
        is_poi = tags.get("amenity") in POI_AMENITIES or tags.get("aeroway") == "aerodrome"
        if not (highway in DRIVE_CLASSES or is_member or is_water or is_poi):
            continue
        try:
            coords = [(n.lon, n.lat) for n in obj.nodes]
        except osmium.InvalidLocationError:
            missing_locations += 1
            continue
        refs = [n.ref for n in obj.nodes]
        if is_member:
            member_geometry[obj.id] = coords
        if highway in DRIVE_CLASSES and len(coords) >= 2 and line_hits_box(coords, search):
            road_ways[obj.id] = {"refs": refs, "coords": coords, "tags": dict(tags)}
        if is_water and len(coords) >= 2 and line_hits_box(coords, search):
            water_ways.append({"type": "way", "id": obj.id, "tags": dict(tags),
                               "geometry": [{"lat": lat, "lon": lon} for lon, lat in coords]})
        if is_poi and coords:
            lon = sum(c[0] for c in coords) / len(coords)
            lat = sum(c[1] for c in coords) / len(coords)
            if inside(lon, lat, search):
                places.append({"type": "way", "id": obj.id, "center": {"lat": lat, "lon": lon},
                               "tags": dict(tags)})
    print(f"pass 2: {len(road_ways)} candidate road ways, {len(places)} places, "
          f"{len(water_ways)} water ways, {missing_locations} ways without locations "
          f"({time.monotonic() - started:.0f} s)", flush=True)

    def relation_element(rel_id):
        rel = relations[rel_id]
        members = []
        for member in rel["members"]:
            geometry = member_geometry.get(member["ref"])
            if geometry:
                members.append({"type": "way", "ref": member["ref"], "role": member["role"],
                                "geometry": [{"lat": lat, "lon": lon} for lon, lat in geometry]})
        return {"type": "relation", "id": rel_id, "tags": rel["tags"], "members": members}

    city = [rid for rid, rel in relations.items()
            if rel["kind"] == "admin" and rel["tags"].get("wikidata") == args.wikidata]
    if len(city) != 1:
        raise SystemExit(f"Expected one administrative boundary with Wikidata {args.wikidata}, found {len(city)}")
    city_element = relation_element(city[0])
    points = [(p["lon"], p["lat"]) for m in city_element["members"] for p in m["geometry"]]
    city_bbox = (min(p[1] for p in points), min(p[0] for p in points),
                 max(p[1] for p in points), max(p[0] for p in points))
    box = expand(city_bbox, args.margin_m)
    if not (search[0] <= box[0] and search[1] <= box[1] and search[2] >= box[2] and search[3] >= box[3]):
        raise SystemExit(f"Extract box {box} exceeds the search box; widen --search-box")
    print(f"{city_element['tags'].get('name')}: city box {city_bbox}, extract box {box}", flush=True)

    # Final cut to the extract box.
    elements, needed = [], set()
    for way_id, way in road_ways.items():
        if line_hits_box(way["coords"], box):
            elements.append({"type": "way", "id": way_id, "nodes": way["refs"], "tags": way["tags"]})
            for ref, (lon, lat) in zip(way["refs"], way["coords"]):
                road_nodes[ref] = (lon, lat)
    elements.extend({"type": "node", "id": ref, "lat": lat, "lon": lon}
                    for ref, (lon, lat) in road_nodes.items())
    municipalities = []
    for rel_id, rel in relations.items():
        if rel["kind"] != "admin":
            continue
        element = relation_element(rel_id)
        coords = [(p["lon"], p["lat"]) for m in element["members"] for p in m["geometry"]]
        if coords and line_hits_box(coords, box):
            municipalities.append(element)
    water = [w for w in water_ways if line_hits_box([(p["lon"], p["lat"]) for p in w["geometry"]], box)]
    for rel_id, rel in relations.items():
        if rel["kind"] == "water":
            element = relation_element(rel_id)
            coords = [(p["lon"], p["lat"]) for m in element["members"] for p in m["geometry"]]
            if coords and line_hits_box(coords, box):
                water.append(element)
    places = [p for p in places
              if inside((p.get("center") or p)["lon"], (p.get("center") or p)["lat"], box)]

    base = {"version": 0.6, "generator": "tools/extract_osm_pbf.py", "osm3s": {"timestamp_osm_base": snapshot}}
    outputs = {
        "boundary": [city_element],
        "municipalities": municipalities,
        "roads_r0c0": elements,
        "places": places,
        "water": water,
    }
    manifest = {
        "source": f"OpenStreetMap via Geofabrik extract {args.pbf.name}",
        "license": "ODbL 1.0; (c) OpenStreetMap contributors",
        "pbf_sha256": sha256(args.pbf),
        "pbf_bytes": args.pbf.stat().st_size,
        "osm_base": snapshot,
        "city_wikidata": args.wikidata,
        "city_bbox": city_bbox,
        "extract_bbox": box,
        "margin_m": args.margin_m,
        "files": {},
    }
    for name, payload in outputs.items():
        path = out / f"{name}.json"
        body = json.dumps({**base, "elements": payload}, separators=(",", ":")).encode("utf-8")
        path.write_bytes(body)
        manifest["files"][name] = {"file": path.name, "bytes": len(body), "elements": len(payload),
                                   "sha256": hashlib.sha256(body).hexdigest(), "osm_base": snapshot}
    manifest["completed_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
    road_way_count = sum(1 for e in elements if e["type"] == "way")
    print(f"wrote {out}: {road_way_count} road ways, {len(road_nodes)} nodes, "
          f"{len(municipalities)} municipalities, {len(places)} places, {len(water)} water features "
          f"in {time.monotonic() - started:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
