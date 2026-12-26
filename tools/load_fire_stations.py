# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Load the City of Dallas fire-station points into ref.fire_stations.

Figure 05 and the fire-station query in sql/dallas_examples.sql read this
table. The source is City of Dallas Open Data, "Fire Stations" (dataset
aiuh-nfe2), exported as GeoJSON; it lists the numbered stations plus the
training academy ("TR"), which the figure leaves out.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe -I tools/load_fire_stations.py data/dallas-open-data/fire_stations.geojson --downloaded 2026-12-07 --replace

The download date is stored in the table comment, where tools/figures/provenance.py reads it.
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys

SOURCE = "City of Dallas Open Data, Fire Stations (dataset aiuh-nfe2)"

DDL = """
CREATE SCHEMA IF NOT EXISTS ref;
CREATE TABLE IF NOT EXISTS ref.fire_stations (
    objectid bigint PRIMARY KEY,
    station_num text,
    address text,
    zip5 text,
    date_modified text,
    geom geometry(Point, 4326) NOT NULL
);
"""


def parse_stations(collection: dict) -> list[dict]:
    """Rows for ref.fire_stations from a GeoJSON FeatureCollection; rejects anything unexpected."""
    if collection.get("type") != "FeatureCollection":
        raise ValueError("expected a GeoJSON FeatureCollection")
    rows, seen = [], set()
    for index, feature in enumerate(collection.get("features") or []):
        properties = feature.get("properties") or {}
        geometry = feature.get("geometry") or {}
        if geometry.get("type") != "Point":
            raise ValueError(f"feature {index}: expected a Point, got {geometry.get('type')!r}")
        lon, lat = (float(value) for value in geometry["coordinates"][:2])
        if not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ValueError(f"feature {index}: coordinates out of range ({lon}, {lat})")
        objectid = int(properties["objectid"])
        if objectid in seen:
            raise ValueError(f"feature {index}: duplicate objectid {objectid}")
        seen.add(objectid)
        station = (properties.get("station_num") or "").strip()
        if not station:
            raise ValueError(f"feature {index}: missing station_num")
        rows.append({
            "objectid": objectid,
            "station_num": station,
            "address": (properties.get("add_fullname") or "").strip() or None,
            "zip5": properties.get("zip5"),
            "date_modified": properties.get("date_modified"),
            "lon": lon,
            "lat": lat,
        })
    if not rows:
        raise ValueError("the collection has no features")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("geojson", type=Path)
    parser.add_argument("--downloaded", type=date.fromisoformat, required=True,
                        help="date the GeoJSON was downloaded (YYYY-MM-DD), recorded in the table comment")
    parser.add_argument("--replace", action="store_true", help="delete existing rows first")
    args = parser.parse_args()

    rows = parse_stations(json.loads(args.geojson.read_text(encoding="utf-8")))
    dsn = os.environ.get("ROUTING_DSN")
    if not dsn:
        raise SystemExit("Set ROUTING_DSN to the isolated Dallas demonstration database.")
    import psycopg2  # imported here so the parser and its tests need no database driver

    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(DDL)
        if args.replace:
            cur.execute("DELETE FROM ref.fire_stations")
        cur.executemany(
            """INSERT INTO ref.fire_stations (objectid, station_num, address, zip5, date_modified, geom)
               VALUES (%(objectid)s, %(station_num)s, %(address)s, %(zip5)s, %(date_modified)s,
                       ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326))""",
            rows)
        cur.execute("COMMENT ON TABLE ref.fire_stations IS %s",
                    (f"{SOURCE}, downloaded {args.downloaded.isoformat()}",))
        cur.execute("SELECT count(*), count(*) FILTER (WHERE station_num ~ '^[0-9]+$') FROM ref.fire_stations")
        total, numbered = cur.fetchone()
    print(f"ref.fire_stations: {total} points, {numbered} numbered stations")


if __name__ == "__main__":
    sys.exit(main())
