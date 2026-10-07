"""Export public-safe portfolio evidence from the unchanged synthetic demo.

Run with the project's virtual environment and ROUTING_TEST_DSN pointing only
to a dedicated, isolated synthetic database. The exporter is read-only and
never calls a traffic API. Connection settings and private build information
are excluded from both the artifact and error messages.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re

import psycopg2
from psycopg2.extras import RealDictCursor


FIXTURE = [
    (1, "LINESTRING(-97 33,-96.999 33)", 36.0, "B"),
    (2, "LINESTRING(-96.999 33,-96.998 33)", 36.0, "FT"),
    (3, "LINESTRING(-96.998 33,-96.998 33.001)", 36.0, "B"),
    (4, "LINESTRING(-96.998 33.001,-97 33.001)", 36.0, "B"),
    (5, "LINESTRING(-97 33.001,-97 33)", 36.0, "B"),
    (6, "LINESTRING(-96.999 33,-96.999 32.999)", 36.0, "N"),
    (7, "LINESTRING(-96.999 32.999,-96.998 33)", 36.0, "TF"),
    (8, "LINESTRING(-97.01 33.01,-97.009 33.01)", 36.0, "B"),
]
POINTS = {
    "A": (-97.0, 33.0),
    "B": (-96.999, 33.0),
    "C": (-96.998, 33.0),
    "D": (-96.998, 33.001),
    "E": (-97.0, 33.001),
    "F": (-96.999, 32.999),
    "G": (-97.01, 33.01),
    "H": (-97.009, 33.01),
}
EDGE_SQL = "SELECT id,source,target,cost,reverse_cost FROM routing.edges ORDER BY id"


def rows(cur, query, parameters=None):
    cur.execute(query, parameters)
    return [dict(row) for row in cur.fetchall()]


def geojson(value):
    return json.loads(value) if isinstance(value, str) else value


def features(records):
    result = []
    for record in records:
        properties = dict(record)
        geometry = geojson(properties.pop("geometry"))
        result.append({"type": "Feature", "geometry": geometry, "properties": properties})
    return {"type": "FeatureCollection", "features": result}


def verify_fixture(cur):
    """Reject non-demo roads and changed or stale derived graph tables."""
    cur.execute("SELECT count(*) AS count FROM routing.roads")
    if cur.fetchone()["count"] != len(FIXTURE):
        raise ValueError("Export requires the unchanged eight-road synthetic fixture.")
    for road_id, wkt, speed, direction in FIXTURE:
        cur.execute(
            """SELECT ST_OrderingEquals(geom,ST_GeomFromText(%s,4326))
                   AND speed_kph=%s AND one_way=%s AS matches
               FROM routing.roads WHERE id=%s""",
            (wkt, speed, direction, road_id),
        )
        result = cur.fetchone()
        if not result or result["matches"] is not True:
            raise ValueError("Export requires the unchanged eight-road synthetic fixture.")
    cur.execute("SELECT routing.require_current_network()")
    cur.execute(
        """SELECT count(*)=8 AND bool_and(
               r.id IS NOT NULL AND e.id IS NOT NULL
               AND s.id IS NOT NULL AND t.id IS NOT NULL
               AND ST_OrderingEquals(e.geom,r.geom)
               AND ST_OrderingEquals(s.geom,ST_StartPoint(r.geom))
               AND ST_OrderingEquals(t.geom,ST_EndPoint(r.geom))
               AND abs(e.length_m-ST_Length(r.geom::geography)) < 1e-9
               AND abs(e.cost-(CASE WHEN r.one_way IN ('B','FT')
                   THEN ST_Length(r.geom::geography)*3.6/r.speed_kph ELSE -1 END)) < 1e-9
               AND abs(e.reverse_cost-(CASE WHEN r.one_way IN ('B','TF')
                   THEN ST_Length(r.geom::geography)*3.6/r.speed_kph ELSE -1 END)) < 1e-9
           ) AS matches
           FROM routing.roads r FULL JOIN routing.edges e USING(id)
           LEFT JOIN routing.vertices s ON s.id=e.source
           LEFT JOIN routing.vertices t ON t.id=e.target"""
    )
    if cur.fetchone()["matches"] is not True:
        raise ValueError("Derived graph does not match the unchanged synthetic roads.")


def read_route(cur, start, end, ids, labels):
    summary = rows(
        cur,
        """SELECT status,total_seconds,total_meters,edge_ids,
                  ST_AsGeoJSON(geom)::json AS geometry
           FROM routing.route_summary(%s,%s)""",
        (ids[start], ids[end]),
    )[0]
    summary.update({"start_label": start, "end_label": end})
    summary["steps"] = rows(
        cur,
        """SELECT step,edge_id,from_vertex,to_vertex,seconds,
                  cumulative_seconds,meters,ST_AsGeoJSON(geom)::json AS geometry
           FROM routing.route(%s,%s) ORDER BY step""",
        (ids[start], ids[end]),
    )
    for step in summary["steps"]:
        step["from_label"] = labels[step["from_vertex"]]
        step["to_label"] = labels[step["to_vertex"]]
    return summary


def export(dsn):
    conn = psycopg2.connect(dsn)
    conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
    try:
        with conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                verify_fixture(cur)
                vertices = rows(cur, """SELECT id,ST_AsGeoJSON(geom)::json AS geometry
                                        FROM routing.vertices ORDER BY id""")
                by_coordinate = {value: key for key, value in POINTS.items()}
                if len(vertices) != len(POINTS):
                    raise ValueError("Synthetic demo must have exactly eight vertices.")
                for vertex in vertices:
                    coordinate = tuple(vertex["geometry"]["coordinates"])
                    if coordinate not in by_coordinate:
                        raise ValueError("Synthetic vertex coordinates differ from the fixture.")
                    vertex["label"] = by_coordinate[coordinate]
                ids = {vertex["label"]: vertex["id"] for vertex in vertices}
                if set(ids) != set(POINTS):
                    raise ValueError("Synthetic vertex labels must be unique and complete.")
                labels = {value: key for key, value in ids.items()}

                roads = rows(cur, """SELECT id,speed_kph,one_way,
                                     ST_AsGeoJSON(geom)::json AS geometry
                                     FROM routing.roads ORDER BY id""")
                edges = rows(cur, """SELECT e.id,e.source,e.target,e.length_m,
                                     e.cost,e.reverse_cost,r.one_way,
                                     ST_AsGeoJSON(e.geom)::json AS geometry
                                     FROM routing.edges e JOIN routing.roads r USING(id)
                                     ORDER BY e.id""")
                for edge in edges:
                    edge["source_label"] = labels[edge["source"]]
                    edge["target_label"] = labels[edge["target"]]

                counts = rows(cur, """SELECT count(*) AS edges,
                    count(*) FILTER (WHERE cost<0 AND reverse_cost<0) AS closed_edges,
                    count(*) FILTER (WHERE (cost<0)<>(reverse_cost<0)) AS one_way_edges,
                    sum(length_m) AS total_input_length_m FROM routing.edges""")[0]
                counts.update({"roads": len(roads), "vertices": len(vertices)})
                component_nodes = rows(cur, """SELECT component,node
                    FROM pgr_connectedComponents(%s) ORDER BY component,node""", (EDGE_SQL,))
                grouped = {}
                for node in component_nodes:
                    grouped.setdefault(node["component"], []).append(labels[node["node"]])
                components = [{"component": key, "vertex_count": len(value),
                               "labels": sorted(value)} for key, value in grouped.items()]
                components.sort(key=lambda item: (-item["vertex_count"], item["component"]))
                counts["connected_components"] = len(components)
                dead_ends = rows(cur, """SELECT v.id,count(e.id) AS incident_edge_count
                    FROM routing.vertices v LEFT JOIN routing.edges e
                    ON e.source=v.id OR e.target=v.id
                    GROUP BY v.id HAVING count(e.id)=1 ORDER BY v.id""")
                for vertex in dead_ends:
                    vertex["label"] = labels[vertex["id"]]

                routes = {"forward": read_route(cur, "A", "C", ids, labels),
                          "return": read_route(cur, "C", "A", ids, labels)}
                reached = rows(cur, """SELECT vertex_id,travel_seconds,
                    ST_AsGeoJSON(geom)::json AS geometry
                    FROM routing.reachable_nodes(%s,20) ORDER BY travel_seconds,vertex_id""",
                    (ids["A"],))
                for node in reached:
                    node["label"] = labels[node["vertex_id"]]

                if (routes["forward"]["edge_ids"] != [1, 2]
                        or routes["return"]["edge_ids"] != [3, 4, 5]
                        or {node["label"] for node in reached} != {"A", "B", "C", "E"}
                        or counts["connected_components"] != 2):
                    raise ValueError("Synthetic routing output differs from recorded expectations.")

                cur.execute("SELECT current_setting('server_version') AS version")
                match = re.match(r"\d+(?:\.\d+)*", cur.fetchone()["version"])
                if not match:
                    raise ValueError("Could not extract a public-safe PostgreSQL version.")
                versions = {"PostgreSQL": match.group(0)}
                for extension in rows(cur, """SELECT extname,extversion FROM pg_extension
                                             WHERE extname IN ('postgis','pgrouting')"""):
                    # Allow version identifiers, but never arbitrary build strings or paths.
                    if not re.fullmatch(r"[0-9A-Za-z.+_-]+", extension["extversion"]):
                        raise ValueError("Extension version is not safe for public export.")
                    name = "PostGIS" if extension["extname"] == "postgis" else "pgRouting"
                    versions[name] = extension["extversion"]

                return {
                    "metadata": {
                        "title": "PostgreSQL routing network",
                        "dataset": "wholly synthetic eight-road fixture",
                        "source": "sql/demo_roads.sql",
                        "coordinate_reference_system": "EPSG:4326",
                        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
                        "cost_model": "baseline length and speed, 36 km/h",
                        "length_unit": "meters",
                        "cost_unit": "seconds",
                        "traffic_adjusted": False,
                        "isochrone_polygon": False,
                        "component_interpretation": "undirected connectivity of permitted edges",
                        "recorded_validation": {
                            "date": "2026-10-06", "source": "VALIDATION.md",
                            "mocked_python_tests_passed": 21,
                            "sql_assertions": "passed in recorded validation",
                            "database_integration": "passed in recorded validation",
                            "rerun_by_exporter": False,
                        },
                        "limits": [
                            "Synthetic fixture outputs are not real-world travel-time estimates.",
                            "Reachable vertices are not a polygon or partial-edge coverage.",
                            "Turn restrictions, grade separation and live traffic are not modeled.",
                            "Connected components do not prove directed reachability.",
                        ],
                    },
                    "versions": versions,
                    "counts": counts,
                    "roads": features(roads),
                    "edges": features(edges),
                    "vertices": features(vertices),
                    "routes": routes,
                    "reachable": {"origin_label": "A", "budget_seconds": 20, "nodes": reached},
                    "components": components,
                    "dead_end_vertices": dead_ends,
                }
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("portfolio-screenshots/data.json"))
    args = parser.parse_args()
    dsn = os.environ.get("ROUTING_TEST_DSN")
    if not dsn:
        raise SystemExit("Set ROUTING_TEST_DSN for the isolated synthetic demo database.")
    try:
        payload = json.dumps(export(dsn), ensure_ascii=True, allow_nan=False, indent=2) + "\n"
    except psycopg2.Error:
        raise SystemExit("Synthetic export failed: database connection or query error; private details suppressed.") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(payload, encoding="utf-8")
    print("Exported verified synthetic portfolio data; no live API used.")


if __name__ == "__main__":
    main()
