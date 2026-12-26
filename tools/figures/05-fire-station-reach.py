# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Figure 05 · Multi-origin reach: Dallas road length within 4 modeled minutes
of the nearest City of Dallas fire station.

One routing.reachable_edges call starts from the network vertices of all 59
numbered stations in the City of Dallas Open Data list (ref.fire_stations; the
training academy 'TR' is not a responding station) with a 480 s budget. Each
returned road piece belongs to whichever station reaches it first. Modeled time
grows linearly along a piece, so pieces are split at whole minutes by
interpolation.

Every statistic counts road inside the City of Dallas polygon. The in-city
stretches of each edge are located once, as fractions of the edge's length, and
every minute's stretch of a piece is measured against them. Pieces are never
clipped against the polygon one by one: a cut piece of a road that runs along
the city limit can land a hair outside the polygon and drop out of the clip.
The map layers are cut from the same fractions, so they add up to the
statistics to the meter (checked at render time).

Units: PostGIS measures in meters; the figure shows US customary units
(kit.miles with one decimal; feet for the snap distance). Compact labels write
"mi", sentences spell out "miles" and "feet". The figure data keeps the raw
meter values next to every displayed string, and "display_units" lists every
length on the figure with its unrounded meters and the exact text shown.

Orientation labels keep clear of the 59 station dots (chips 8 px from a station's
ring, leaders 6 px, a leader starting at a ring marker on the OSM point it names),
of the called-out areas and of the city polygon's enclaves; a label that cannot
meet these rules is dropped or shortened, and the figure data records why. The
fine print measures, at the map's final scale, how much orange the blue layer
covers (HIDDEN_SQL).

The routing call takes one to two minutes, so its rows (without geometry, which
is rebuilt from routing.edges with the same ST_LineSubstring call the function
uses) are cached under data/figure-cache/05-fire-station-reach/. The cache is
only reused while the network build time and the station vertices match.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/05-fire-station-reach.py --refresh   # final render
    .venv\\Scripts\\python.exe tools/figures/05-fire-station-reach.py             # layout iteration

The session creates TEMP tables only and runs inside one transaction that is
rolled back at the end; no permanent table is written.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import math
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402

NAME = "05-fire-station-reach"
FOLIO = "05 / 06"
CACHE = kit.ROOT / "data" / "figure-cache" / NAME
BUDGET_S = 480          # routing budget: 8 minutes
THRESHOLD_S = 240       # the 4-minute line the figure reports
SNAP_MAX_M = 300        # routing.nearest_vertex search radius
SNAP_FLAG_M = 150       # stations snapped farther than this are listed
CELL_M = kit.METERS_PER_MILE / 2           # half-mile grid cells for locating areas beyond 4 minutes
MIN_CELL_ROAD_M = kit.METERS_PER_MILE / 2  # ignore cells with under half a mile of road (a lone freeway, parkland)
CALLOUT_AREAS = 2       # areas called out on the map
CITY_WIKIDATA = "Q16557"
FREEWAY = ("motorway", "motorway_link")
MAP_H = 690             # fills the main area under the shared header and a one-line footer
MIN_DRAW_M = 1.0        # map layers skip pieces shorter than this (see map_svg)
SOUTH_STRIP_DEG = 0.03  # first try for the map strip south of the city limit, where the callouts sit,
STRIP_STEP_DEG = 0.005  # grown in these steps until every callout clears the map content
CALLOUT_CLEAR_PX = 8    # minimum gap between a callout box and roads, city limit, areas or stations
ROAD_PX = 1.5           # within and beyond share one width; within is drawn on top (see map_svg)
AREA_FILL_OPACITY = 0.10
AREA_LINE_OPACITY = 0.5  # dashed ink outline of the called-out areas, under the colored roads
AREA_LINE_DASH = "4 2.5"
RECONCILE_M = 5.0       # map layers must match the statistics to this many meters
ATTRIBUTION_BOX = (196, 24)   # width, height of the attribution corner (map px)
DOT_RING_R = 5.1        # station dot: 3.1 px ink disc plus its 2 px white ring
CHIP_DOT_GAP_PX = 8     # place chips keep this far from a station dot's ring
SIDE_DOT_GAP_PX = 14    # ... and this far from a dot in line with their text (it would read as that station's name)
CHIP_AREA_GAP_PX = 8    # place chips keep this far from the called-out areas (leaders 2 px)
LEADER_RING_GAP_PX = 6  # leaders (and a label leader's ring marker) keep this far from station rings
MARKER_R = 3.5          # ring marker at the OSM point a label leader names (as figure 04's callout tips)
NEIGHBOR_STATION_EXCLUDE_M = 300   # OSM fire stations this close to a City of Dallas station are that station
# Orientation labels (OSM names): how far (px) a label box may sit from its point without a
# leader, and with one (0: never), and whether the figure needs it. Chips and leaders keep off the
# called-out areas. White Rock Lake's point lies 18 px from Station 31 on its east shore: a chip
# that clears the station rings sits beyond that station, where it would read as the station's
# name, so the lake gets a leader from a ring marker on the water instead. "enclave" labels the largest
# hole of the city polygon with the municipalities inside it. Downtown's OSM point lies between
# Stations 04 and 18, closer to their rings than a leader or its ring marker may come, and every
# chip position near it is within CHIP_DOT_GAP_PX of a station ring; it is drawn only if a later
# network or station list leaves room, else left out (recorded as dropped in the figure data).
PLACE_LABELS = [("enclave", None, 10, 0, True), ("place", "Downtown", 20, 40, False),
                ("place", "Oak Cliff", 24, 60, True), ("water", "White Rock Lake", 14, 60, True),
                ("water", "Lake Ray Hubbard", 24, 0, True)]
P = kit.PALETTE
UTM = kit.EPSG

STATIONS_SQL = f"""
CREATE TEMP TABLE st AS
SELECT s.station_num, s.address, s.geom, s.vid,
       ST_Distance(s.geom::geography, v.geom::geography) AS snap_m
FROM (
    SELECT f.station_num, f.address, f.geom,
           -- routing.nearest_vertex raises when no vertex is within reach; record NULL instead
           CASE WHEN EXISTS (SELECT 1 FROM routing.vertices v
                             WHERE ST_DWithin(v.geom::geography, f.geom::geography, {SNAP_MAX_M}))
                THEN routing.nearest_vertex(f.geom, {SNAP_MAX_M}) END AS vid
    FROM ref.fire_stations f
    WHERE f.station_num ~ '^[0-9]+$'
) s
LEFT JOIN routing.vertices v ON v.id = s.vid"""

REACH_SQL = f"""
CREATE TEMP TABLE rp AS
SELECT * FROM routing.reachable_edges(ARRAY(SELECT vid FROM st WHERE vid IS NOT NULL ORDER BY vid), {BUDGET_S})"""

PIECE_COLUMNS = ("edge_id, travel_direction, nearest_start, start_fraction, end_fraction, "
                 "seconds_from, seconds_to, meters")

# Rebuilds piece geometry exactly as routing.reachable_edges does.
REBUILD_GEOM_SQL = """
UPDATE rp SET geom = (CASE WHEN rp.travel_direction = 'forward'
                           THEN ST_LineSubstring(e.geom::geography, rp.start_fraction, rp.end_fraction)::geometry
                           ELSE ST_Reverse(ST_LineSubstring(e.geom::geography, rp.start_fraction, rp.end_fraction)::geometry)
                      END)::geometry(LineString,4326)
FROM routing.edges e WHERE e.id = rp.edge_id"""

CITY_SQL = f"""
CREATE TEMP TABLE city AS
SELECT geom FROM osm.boundaries WHERE wikidata = '{CITY_WIKIDATA}'"""

# Every edge touching the city, with its length and geometry inside the city polygon
# (enclaves Highland Park/University Park and Cockrell Hill are holes, i.e. outside).
# Road on the city limit itself counts as inside.
EDGES_IN_CITY_SQL = """
CREATE TEMP TABLE ec AS
SELECT e.id, e.cost, e.reverse_cost, e.length_m, (e.cost < 0 AND e.reverse_cost < 0) AS closed,
       rs.highway, nullif(rs.name, '') AS name, nullif(rs.ref, '') AS ref,
       e.geom, x.inside,
       CASE WHEN x.inside THEN e.length_m ELSE ST_Length(x.geom_in::geography) END AS len_in,
       x.geom_in
FROM routing.edges e
JOIN osm.road_segments rs ON rs.id = e.id
CROSS JOIN city c
CROSS JOIN LATERAL (
    SELECT ST_Covers(c.geom, e.geom) AS inside,
           CASE WHEN ST_Covers(c.geom, e.geom) THEN e.geom
                ELSE ST_CollectionExtract(ST_Intersection(e.geom, c.geom), 2) END AS geom_in
) x
WHERE ST_Intersects(e.geom, c.geom)"""

# The in-city stretches of every edge as fractions [fa, fb] of its length, measured
# on the geography like the pieces of routing.reachable_edges: [0, 1] for an edge
# inside the city, else one interval per line component of edge ∩ city polygon.
EDGE_INTERVALS_SQL = """
CREATE TEMP TABLE eci AS
SELECT id, 0::float8 AS fa, 1::float8 AS fb FROM ec WHERE inside
UNION ALL
SELECT ec.id, least(l.a, l.b), greatest(l.a, l.b)
FROM ec
CROSS JOIN LATERAL ST_Dump(ec.geom_in) d
CROSS JOIN LATERAL (SELECT ST_LineLocatePoint(ec.geom::geography, ST_StartPoint(d.geom)::geography) AS a,
                           ST_LineLocatePoint(ec.geom::geography, ST_EndPoint(d.geom)::geography) AS b) l
WHERE NOT ec.inside AND NOT ST_IsEmpty(ec.geom_in)"""

# The intervals must rebuild each edge's in-city length and must not overlap.
INTERVAL_CHECK_SQL = """
WITH s AS (SELECT i.id, ec.length_m * sum(i.fb - i.fa) AS frac_m, ec.len_in
           FROM eci i JOIN ec ON ec.id = i.id GROUP BY i.id, ec.length_m, ec.len_in)
SELECT count(*), max(abs(frac_m - len_in)), sum(frac_m), sum(len_in),
       (SELECT count(*) FROM eci a JOIN eci b ON a.id = b.id AND (a.fa, a.fb) < (b.fa, b.fb) AND a.fb > b.fa + 1e-9)
FROM s"""

# In-city road length of every piece by whole minute. Modeled time is linear along a
# piece from seconds_from to seconds_to, so minute k covers piece fractions pa..pb;
# as edge fractions that is ga..gb (a reverse piece runs from end_fraction down to
# start_fraction), and its in-city length is edge length x overlap with the intervals.
BAND_SQL = f"""
CREATE TEMP TABLE band AS
WITH m AS (
    SELECT r.edge_id, r.nearest_start, r.travel_direction, r.start_fraction AS sf, r.end_fraction AS ef, k,
           greatest(0::float8, least(1::float8, (60.0 * k       - r.seconds_from) / (r.seconds_to - r.seconds_from))) AS pa,
           greatest(0::float8, least(1::float8, (60.0 * (k + 1) - r.seconds_from) / (r.seconds_to - r.seconds_from))) AS pb
    FROM rp r
    CROSS JOIN generate_series(0, {BUDGET_S // 60 - 1}) k
    WHERE r.seconds_to > r.seconds_from AND r.seconds_from < 60 * (k + 1) AND r.seconds_to > 60 * k
), g AS (
    SELECT edge_id, nearest_start, k,
           CASE WHEN travel_direction = 'forward' THEN sf + pa * (ef - sf) ELSE ef - pb * (ef - sf) END AS ga,
           CASE WHEN travel_direction = 'forward' THEN sf + pb * (ef - sf) ELSE ef - pa * (ef - sf) END AS gb
    FROM m WHERE pb > pa
)
SELECT g.edge_id, g.nearest_start, ec.highway, g.k,
       ec.length_m * (least(g.gb, i.fb) - greatest(g.ga, i.fa)) AS len_m
FROM g
JOIN ec ON ec.id = g.edge_id
JOIN eci i ON i.id = g.edge_id
WHERE least(g.gb, i.fb) > greatest(g.ga, i.fa)"""

# Map layer: in-city road within the threshold. Forward piece: edge fractions from
# its start to where the threshold cuts it; reverse piece: from the cut to its end.
WITHIN_SQL = f"""
CREATE TEMP TABLE within_t AS
WITH g AS (
    SELECT r.edge_id,
           CASE WHEN r.travel_direction = 'forward' THEN r.start_fraction
                ELSE r.end_fraction - (r.end_fraction - r.start_fraction) * x.p END AS ga,
           CASE WHEN r.travel_direction = 'forward' THEN r.start_fraction + (r.end_fraction - r.start_fraction) * x.p
                ELSE r.end_fraction END AS gb
    FROM rp r
    CROSS JOIN LATERAL (SELECT least(1::float8, ({THRESHOLD_S} - r.seconds_from) / (r.seconds_to - r.seconds_from)) AS p) x
    WHERE r.seconds_from < {THRESHOLD_S} AND r.seconds_to > r.seconds_from
), o AS (
    SELECT g.edge_id, greatest(g.ga, i.fa) AS lo, least(g.gb, i.fb) AS hi
    FROM g JOIN eci i ON i.id = g.edge_id
    WHERE least(g.gb, i.fb) > greatest(g.ga, i.fa)
)
SELECT o.edge_id, ec.highway, ec.length_m * (o.hi - o.lo) AS len_m,
       CASE WHEN o.lo <= 0 AND o.hi >= 1 THEN ec.geom
            ELSE ST_LineSubstring(ec.geom::geography, o.lo, o.hi)::geometry END AS geom
FROM o JOIN ec ON ec.id = o.edge_id"""

# Map layer: the rest of every in-city edge. A forward piece covers edge fractions
# [0, f1] and a reverse piece [f0, 1]; the threshold cuts them at fw and rv, so road
# beyond the threshold is the edge between fw and rv (all of it if never reached).
BEYOND_SQL = f"""
CREATE TEMP TABLE beyond_t AS
WITH f AS (
    SELECT ec.id,
           coalesce(max(CASE WHEN r.travel_direction = 'forward' AND r.seconds_from < {THRESHOLD_S}
                             THEN r.start_fraction + (r.end_fraction - r.start_fraction)
                                  * least(1::float8, ({THRESHOLD_S} - r.seconds_from) / (r.seconds_to - r.seconds_from))
                        END), 0) AS fw,
           coalesce(min(CASE WHEN r.travel_direction = 'reverse' AND r.seconds_from < {THRESHOLD_S}
                             THEN r.end_fraction - (r.end_fraction - r.start_fraction)
                                  * least(1::float8, ({THRESHOLD_S} - r.seconds_from) / (r.seconds_to - r.seconds_from))
                        END), 1) AS rv
    FROM ec LEFT JOIN rp r ON r.edge_id = ec.id AND r.seconds_to > r.seconds_from
    GROUP BY ec.id
), o AS (
    SELECT f.id, greatest(f.fw, i.fa) AS lo, least(f.rv, i.fb) AS hi
    FROM f JOIN eci i ON i.id = f.id
    WHERE least(f.rv, i.fb) > greatest(f.fw, i.fa)
)
SELECT o.id AS edge_id, ec.highway, ec.name, ec.ref, ec.closed, ec.length_m * (o.hi - o.lo) AS len_m,
       CASE WHEN o.lo <= 0 AND o.hi >= 1 THEN ec.geom
            ELSE ST_LineSubstring(ec.geom::geography, o.lo, o.hi)::geometry END AS geom
FROM o JOIN ec ON ec.id = o.id"""

# UTM copies with spatial indexes for cell, area, label and clearance queries.
# occ holds what the map draws in blue or orange.
UTM_SQL = f"""
CREATE TEMP TABLE ecu AS SELECT id, ST_Transform(geom_in, {UTM}) AS gu FROM ec WHERE len_in > 0;
CREATE TEMP TABLE bu AS SELECT edge_id, highway, name, ref, closed, ST_Transform(geom, {UTM}) AS gu
                        FROM beyond_t WHERE GeometryType(geom) = 'LINESTRING';
CREATE TEMP TABLE occ AS
    SELECT ST_Transform(geom, {UTM}) AS gu FROM within_t
    WHERE GeometryType(geom) = 'LINESTRING' AND ST_Length(geom::geography) >= {MIN_DRAW_M}
    UNION ALL
    SELECT ST_Transform(geom, {UTM}) FROM beyond_t
    WHERE NOT closed AND GeometryType(geom) = 'LINESTRING' AND ST_Length(geom::geography) >= {MIN_DRAW_M};
CREATE TEMP TABLE limit_u AS SELECT ST_Transform(ST_Boundary(geom), {UTM}) AS gu FROM city;
-- the drawn blue and orange layers on their own, for the road hidden under blue (HIDDEN_SQL)
CREATE TEMP TABLE wu AS SELECT ST_Transform(geom, {UTM}) AS gu FROM within_t
    WHERE GeometryType(geom) = 'LINESTRING' AND ST_Length(geom::geography) >= {MIN_DRAW_M};
CREATE TEMP TABLE ou AS SELECT highway, geom, ST_Transform(geom, {UTM}) AS gu FROM beyond_t
    WHERE NOT closed AND GeometryType(geom) = 'LINESTRING' AND ST_Length(geom::geography) >= {MIN_DRAW_M};
CREATE INDEX ON ecu USING gist (gu); CREATE INDEX ON bu USING gist (gu); CREATE INDEX ON occ USING gist (gu);
CREATE INDEX ON wu USING gist (gu); CREATE INDEX ON ou USING gist (gu);
ANALYZE ecu; ANALYZE bu; ANALYZE occ; ANALYZE wu; ANALYZE ou"""

# Holes of the city polygon (enclaves) and the municipalities (osm.boundaries, admin_level 8)
# lying in each; the label anchor is the center of the hole's largest inscribed circle.
ENCLAVES_SQL = f"""
CREATE TEMP TABLE enclaves AS
WITH holes AS (
    SELECT ST_MakePolygon(ST_InteriorRingN(p.geom, r)) AS h
    FROM (SELECT (ST_Dump(geom)).geom FROM city) p
    CROSS JOIN LATERAL generate_series(1, ST_NumInteriorRings(p.geom)) r
)
SELECT row_number() OVER (ORDER BY ST_Area(h::geography) DESC) AS rank, ST_Area(h::geography) AS area_m2,
       (SELECT array_agg(b.name ORDER BY b.name) FROM osm.boundaries b
        WHERE b.admin_level = '8' AND b.wikidata <> '{CITY_WIKIDATA}' AND ST_Intersects(b.geom, h)
          AND ST_Area(ST_Intersection(b.geom, h)::geography) > 0.99 * ST_Area(b.geom::geography)) AS names,
       (ST_MaximumInscribedCircle(h)).center AS anchor, h
FROM holes"""

# Road beyond the threshold that the map draws under blue: the stretches of the drawn orange
# layer whose center line lies within half a stroke of a drawn blue line, so that at least
# half of the orange stroke is covered (blue is drawn on top at the same width).
HIDDEN_SQL = """
SELECT coalesce(sum(m), 0), coalesce(sum(m) FILTER (WHERE highway = 'motorway'), 0),
       coalesce(sum(m) FILTER (WHERE highway IN ('motorway', 'motorway_link')), 0)
FROM (SELECT o.highway, ST_Length(ST_Transform(ST_Intersection(o.gu, x.u), 4326)::geography) AS m
      FROM ou o
      CROSS JOIN LATERAL (SELECT ST_Union(ST_Buffer(w.gu, %(r)s, 'quad_segs=32')) AS u FROM wu w WHERE ST_DWithin(w.gu, o.gu, %(r)s)) x
      WHERE x.u IS NOT NULL) h"""

# The nearest OSM fire station outside the city polygon (not a City of Dallas station) to a
# called-out area as shaded (clipped to the city), and the municipality it lies in.
NEIGHBOR_STATION_SQL = f"""
SELECT p.name, p.osm_type, p.osm_id, b.name AS municipality, b.wikidata,
       ST_Distance(p.geom::geography, a.g_city::geography) AS m
FROM areas a
CROSS JOIN osm.places p
LEFT JOIN LATERAL (SELECT name, wikidata FROM osm.boundaries x
                   WHERE x.admin_level = '8' AND ST_Intersects(x.geom, p.geom) LIMIT 1) b ON true
WHERE a.rank = %(rank)s AND p.kind = 'fire_station'
  AND NOT ST_Intersects(p.geom, (SELECT geom FROM city))
  AND NOT EXISTS (SELECT 1 FROM ref.fire_stations f
                  WHERE ST_DWithin(f.geom::geography, p.geom::geography, {NEIGHBOR_STATION_EXCLUDE_M}))
ORDER BY m LIMIT 1"""

# Length of each called-out area's outline that runs on the city limit (within 1 m of it).
AREAS_ON_LIMIT_SQL = f"""
SELECT a.rank, ST_Length(ST_Intersection(ST_Boundary(ST_Transform(a.g_city, {UTM})), ST_Buffer(l.gu, 1)))
FROM areas a, limit_u l WHERE a.rank <= {CALLOUT_AREAS} ORDER BY a.rank"""

# Half-mile cells (UTM 14N) over the city; in-city road length and road length beyond the
# threshold per cell (geodesic length of the clipped lines).
CELLS_SQL = f"""
CREATE TEMP TABLE grid AS
SELECT g.i, g.j, g.geom AS cell
FROM city c, ST_SquareGrid({CELL_M!r}, ST_Transform(c.geom, {UTM})) g
WHERE ST_Intersects(g.geom, ST_Transform(c.geom, {UTM}));
CREATE INDEX ON grid USING gist (cell);
ANALYZE grid;
CREATE TEMP TABLE cells AS
WITH road AS (
    SELECT g.i, g.j, sum(ST_Length(ST_Transform(ST_Intersection(e.gu, g.cell), 4326)::geography)) AS m
    FROM ecu e JOIN grid g ON ST_Intersects(e.gu, g.cell) GROUP BY g.i, g.j
), beyond AS (
    SELECT g.i, g.j, sum(ST_Length(ST_Transform(ST_Intersection(b.gu, g.cell), 4326)::geography)) AS m
    FROM bu b JOIN grid g ON ST_Intersects(b.gu, g.cell) GROUP BY g.i, g.j
)
SELECT g.i, g.j, g.cell, coalesce(road.m, 0) AS road_m, coalesce(beyond.m, 0) AS beyond_m
FROM grid g LEFT JOIN road USING (i, j) LEFT JOIN beyond USING (i, j)"""

# Majority-beyond cells grouped with the cells they share an edge with (cell centers
# one cell apart; diagonal neighbors are not joined). Each group is one polygon; cells it
# encloses are filled in. Road length is measured inside the filled polygon, which is
# also what the map shades (clipped to the city limit).
AREAS_SQL = f"""
CREATE TEMP TABLE areas AS
WITH maj AS (
    SELECT c.cell, ST_ClusterDBSCAN(ST_Centroid(c.cell), {CELL_M * 1.001!r}, 1) OVER () AS cid
    FROM cells c
    WHERE c.road_m >= {MIN_CELL_ROAD_M!r} AND c.beyond_m > 0.5 * c.road_m
), grp AS (
    SELECT cid, count(*) AS cells, ST_Union(cell) AS u FROM maj GROUP BY cid
), filled AS (
    SELECT cid, cells, ST_NumGeometries(u) AS parts,
           (SELECT ST_Union(ST_MakePolygon(ST_ExteriorRing(d.geom))) FROM ST_Dump(u) d) AS g
    FROM grp
), measured AS (
    SELECT f.*,
           coalesce((SELECT sum(ST_Length(ST_Transform(ST_Intersection(b.gu, f.g), 4326)::geography))
                     FROM bu b WHERE ST_Intersects(b.gu, f.g)), 0) AS beyond_m,
           coalesce((SELECT sum(ST_Length(ST_Transform(ST_Intersection(e.gu, f.g), 4326)::geography))
                     FROM ecu e WHERE ST_Intersects(e.gu, f.g)), 0) AS road_m
    FROM filled f
)
SELECT row_number() OVER (ORDER BY beyond_m DESC) AS rank, cells, parts, beyond_m, road_m, g,
       ST_CollectionExtract(ST_Intersection(ST_Transform(g, 4326), (SELECT geom FROM city)), 3) AS g_city
FROM measured"""

# Road length beyond the threshold inside each top area, by street.
AREA_STREETS_SQL = """
SELECT a.rank, b.highway, b.name, b.ref, b.closed,
       sum(ST_Length(ST_Transform(ST_Intersection(b.gu, a.g), 4326)::geography)) AS m
FROM areas a JOIN bu b ON ST_Intersects(b.gu, a.g)
WHERE a.rank <= %(n)s
GROUP BY 1, 2, 3, 4, 5"""

# Leader columns for an area: for each pixel column x across the area, the area's
# southmost edge (its shaded polygon, clipped to the city) and the length of drawn
# blue or orange road (px) a vertical leader from the callout strip up to that edge
# would run over (within 1.5 px of it).
LEADER_COLUMNS_SQL = f"""
WITH a AS (SELECT ST_Transform(g_city, {UTM}) AS g FROM areas WHERE rank = %(rank)s),
cols AS (
    SELECT c.px, c.ux,
           ST_YMin(ST_Intersection(a.g, ST_SetSRID(ST_MakeLine(ST_MakePoint(c.ux, ST_YMin(a.g) - 1),
                                                                ST_MakePoint(c.ux, ST_YMax(a.g) + 1)), {UTM}))) AS south
    FROM a, LATERAL (SELECT px, (px - %(tx)s) / %(s)s AS ux
                     FROM generate_series(%(x0)s::int, %(x1)s::int, 2) px) c
), seg AS (
    SELECT px, south, ST_SetSRID(ST_MakeLine(ST_MakePoint(ux, (%(ty)s - %(top)s) / %(s)s),
                                             ST_MakePoint(ux, south + %(inset)s / %(s)s)), {UTM}) AS l
    FROM cols WHERE south IS NOT NULL
)
SELECT seg.px, %(ty)s - %(s)s * seg.south,
       coalesce((SELECT sum(ST_Length(ST_Intersection(o.gu, ST_Buffer(seg.l, 1.5 / %(s)s, 'endcap=flat'))))
                 FROM occ o WHERE ST_DWithin(o.gu, seg.l, 1.5 / %(s)s)), 0) * %(s)s
FROM seg ORDER BY seg.px"""


def q(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchall()


def q1(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchone()


def network_built_at(cur) -> str:
    return q1(cur, "SELECT built_at::text FROM routing.network_state WHERE singleton")[0]


def load_pieces(cur, refresh: bool) -> dict:
    """Create TEMP table rp with the reachable_edges rows (fresh or cached)."""
    built = network_built_at(cur)
    vertices = q(cur, "SELECT station_num, vid FROM st ORDER BY station_num")
    meta_now = {"budget_s": BUDGET_S, "network_built_at": built,
                "station_vertices": {num: vid for num, vid in vertices}}
    meta_path, rows_path = CACHE / "meta.json", CACHE / "pieces.csv"
    if not refresh and meta_path.exists() and rows_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if {k: meta.get(k) for k in meta_now} == meta_now:
            t = time.time()
            cur.execute(f"""CREATE TEMP TABLE rp (edge_id bigint, travel_direction text, nearest_start bigint,
                            start_fraction float8, end_fraction float8, seconds_from float8, seconds_to float8,
                            meters float8)""")
            with rows_path.open("r", encoding="utf-8") as fh:
                cur.copy_expert(f"COPY rp ({PIECE_COLUMNS}) FROM STDIN WITH CSV HEADER", fh)
            cur.execute("ALTER TABLE rp ADD COLUMN geom geometry(LineString,4326)")
            cur.execute(REBUILD_GEOM_SQL)
            print(f"pieces: cache from {meta['created_utc']} ({time.time() - t:.1f} s)")
            return {"source": "cache", "created_utc": meta["created_utc"], "seconds": meta["seconds"]}
        print("pieces: cache does not match the current network or stations; recomputing")
    t = time.time()
    cur.execute(REACH_SQL)
    seconds = round(time.time() - t, 1)
    CACHE.mkdir(parents=True, exist_ok=True)
    buffer = io.StringIO()
    cur.copy_expert(f"COPY (SELECT {PIECE_COLUMNS} FROM rp ORDER BY edge_id, travel_direction) "
                    f"TO STDOUT WITH CSV HEADER", buffer)
    rows_path.write_text(buffer.getvalue(), encoding="utf-8")
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta_path.write_text(json.dumps({**meta_now, "created_utc": created, "seconds": seconds}, indent=2),
                         encoding="utf-8")
    print(f"pieces: fresh routing.reachable_edges call ({seconds} s), cached to {rows_path.relative_to(kit.ROOT)}")
    return {"source": "fresh", "created_utc": created, "seconds": seconds}


def build_tables(cur, refresh: bool) -> tuple[dict, dict]:
    steps: dict = {}
    clock = [time.time()]

    def lap(name):
        now = time.time()
        steps[name] = round(now - clock[0], 1)
        clock[0] = now

    cur.execute(STATIONS_SQL)
    pieces_info = load_pieces(cur, refresh)
    lap("stations_and_pieces")
    for sql in (CITY_SQL, EDGES_IN_CITY_SQL, ENCLAVES_SQL):
        cur.execute(sql)
    cur.execute("CREATE INDEX ON ec (id)")
    cur.execute("CREATE INDEX ON rp (edge_id)")
    cur.execute(EDGE_INTERVALS_SQL)
    cur.execute("CREATE INDEX ON eci (id)")
    for table in ("ec", "rp", "eci"):
        cur.execute(f"ANALYZE {table}")
    lap("edges_in_city")
    cur.execute(BAND_SQL)
    cur.execute(WITHIN_SQL)
    cur.execute(BEYOND_SQL)
    lap("minute_bands_and_map_layers")
    cur.execute(UTM_SQL)
    cur.execute(CELLS_SQL)
    cur.execute(AREAS_SQL)
    lap("cells_and_areas")
    print(f"tables ready: {steps}")
    return pieces_info, steps


# Aggregate queries over the TEMP tables; every displayed number comes from one of these.
SQL = {
    "total_in_city_m": "SELECT sum(len_in) FROM ec",
    "length_by_minute_m": "SELECT k, sum(len_m) FROM band GROUP BY k ORDER BY k",
    "map_within_m": "SELECT sum(ST_Length(geom::geography)) FROM within_t",
    "map_beyond_m": "SELECT sum(ST_Length(geom::geography)) FROM beyond_t",
    "by_class_m": """SELECT ec.highway, sum(ec.len_in) AS city_m,
                            coalesce((SELECT sum(b.len_m) FROM band b WHERE b.highway = ec.highway
                                      AND b.k < %(kmax)s), 0) AS within_m
                     FROM ec GROUP BY ec.highway ORDER BY city_m DESC""",
    "closed_both_ways": "SELECT count(*), coalesce(sum(len_in), 0) FROM ec WHERE closed AND len_in > 0",
    "closed_reached": "SELECT count(*) FROM rp r JOIN ec ON ec.id = r.edge_id WHERE ec.closed",
    "closed_motorway": "SELECT coalesce(sum(len_in), 0) FROM ec WHERE closed AND len_in > 0 AND highway = 'motorway'",
    "enclaves": "SELECT rank, area_m2, names FROM enclaves ORDER BY rank",
    "stations": "SELECT station_num, address, vid, snap_m FROM st ORDER BY station_num",
    "snap_median_m": "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY snap_m) FROM st WHERE vid IS NOT NULL",
    "starts_reaching": "SELECT count(DISTINCT nearest_start) FROM rp",
    "areas_top": f"""SELECT rank, cells, parts, beyond_m, road_m,
                            ST_X(ST_Transform(ST_Centroid(g), 4326)), ST_Y(ST_Transform(ST_Centroid(g), 4326))
                     FROM areas ORDER BY rank LIMIT {CALLOUT_AREAS}""",
    "area_places": f"""SELECT p.kind, p.name FROM areas a JOIN osm.places p
                         ON ST_Within(ST_Transform(p.geom, {UTM}), a.g)
                       WHERE a.rank = %s AND p.kind IN ('neighbourhood', 'quarter', 'suburb') ORDER BY p.name""",
    "area_counts": f"""SELECT (SELECT count(*) FROM areas),
                              (SELECT count(*) FROM cells WHERE road_m >= {MIN_CELL_ROAD_M!r} AND beyond_m > 0.5 * road_m)""",
}


def compute_stats(cur) -> dict:
    s: dict = {}
    s["total_m"] = q1(cur, SQL["total_in_city_m"])[0]
    n_edges, worst, frac_total, geo_total, overlaps = q1(cur, INTERVAL_CHECK_SQL)
    s["interval_check"] = {"edges": n_edges, "max_edge_diff_m": worst, "total_from_fractions_m": frac_total,
                           "total_geodesic_m": geo_total, "overlapping_intervals": overlaps}
    if worst > 0.05 or overlaps or abs(frac_total - s["total_m"]) > 1:
        raise RuntimeError(f"in-city fraction intervals do not rebuild the in-city lengths: {s['interval_check']}")

    bands = {k: v for k, v in q(cur, SQL["length_by_minute_m"])}
    s["bands_m"] = [bands.get(k, 0.0) for k in range(BUDGET_S // 60)]
    s["within_m"] = sum(s["bands_m"][: THRESHOLD_S // 60])
    s["covered_m"] = sum(s["bands_m"])
    s["beyond_budget_m"] = s["total_m"] - s["covered_m"]
    s["beyond_m"] = s["total_m"] - s["within_m"]
    s["share"] = s["within_m"] / s["total_m"]
    # The two map layers are built separately (time cut per piece vs. the rest of each
    # edge) and measured from their geometry; they must match the minute statistics.
    s["map_within_m"] = q1(cur, SQL["map_within_m"])[0]
    s["map_beyond_m"] = q1(cur, SQL["map_beyond_m"])[0]
    s["reconcile"] = {"map_within_minus_within_m": s["map_within_m"] - s["within_m"],
                      "map_beyond_minus_beyond_m": s["map_beyond_m"] - s["beyond_m"],
                      "map_total_minus_total_m": s["map_within_m"] + s["map_beyond_m"] - s["total_m"],
                      "tolerance_m": RECONCILE_M}
    if any(abs(v) > RECONCILE_M for k, v in s["reconcile"].items() if k != "tolerance_m"):
        raise RuntimeError(f"map layers do not reconcile with the statistics: {s['reconcile']}")

    by_class = q(cur, SQL["by_class_m"], {"kmax": THRESHOLD_S // 60})
    s["by_class"] = {h: {"city_m": round(c, 1), "within_m": round(w, 1), "beyond_m": round(c - w, 1),
                         "city_mi": fmt_mi(c), "within_mi": fmt_mi(w), "beyond_mi": fmt_mi(c - w)}
                     for h, c, w in by_class}
    s["freeway_beyond_m"] = sum(c - w for h, c, w in by_class if h == "motorway")

    def share_excluding(excluded):
        c = sum(v for h, v, _ in by_class if h not in excluded)
        w = sum(v for h, _, v in by_class if h not in excluded)
        return {"city_mi": fmt_mi(c), "within_mi": fmt_mi(w), "share_pct": round(100 * w / c, 1)}
    s["share_without_motorway"] = share_excluding(("motorway",))
    s["share_without_motorway_and_links"] = share_excluding(FREEWAY)
    s["closed_edges"], s["closed_m"] = q1(cur, SQL["closed_both_ways"])
    if q1(cur, SQL["closed_reached"])[0]:
        raise RuntimeError("a closed reversible lane was reached; the map legend assumes they never are")
    # KPI 3 says the freeway figure (highway = motorway) includes the closed express lanes.
    s["closed_motorway_m"] = q1(cur, SQL["closed_motorway"])[0]
    if abs(s["closed_motorway_m"] - s["closed_m"]) > 0.01:
        raise RuntimeError("closed reversible lanes are not all highway = motorway; revise KPI 3")

    stations = q(cur, SQL["stations"])
    s["stations"] = [{"station_num": n, "vertex": v, "snap_m": None if m is None else round(m, 1)}
                     for n, _address, v, m in stations]
    snapped = [r for r in stations if r[2] is not None]
    s["n_stations"], s["n_snapped"] = len(stations), len(snapped)
    s["snap_median_m"] = q1(cur, SQL["snap_median_m"])[0]
    worst = max(snapped, key=lambda r: r[3])
    s["snap_max"] = {"station_num": worst[0], "snap_m": round(worst[3], 1)}
    s["unsnapped"] = [r[0] for r in stations if r[2] is None]
    s["snap_over_flag"] = [{"station_num": r[0], "snap_m": round(r[3], 1)}
                           for r in snapped if r[3] > SNAP_FLAG_M]
    s["starts_reaching"] = q1(cur, SQL["starts_reaching"])[0]

    streets = q(cur, AREA_STREETS_SQL, {"n": CALLOUT_AREAS})
    s["areas"] = []
    for rank, cells, parts, beyond_m, road_m, lon, lat in q(cur, SQL["areas_top"]):
        # Areas are described by the OSM names of the two non-freeway streets
        # carrying the most road length beyond the threshold inside them.
        per_name: dict[str, float] = {}
        for r, highway, name, _ref, _closed, m in streets:
            if r == rank and name and highway not in FREEWAY:
                per_name[name] = per_name.get(name, 0.0) + m
        top = sorted(per_name.items(), key=lambda kv: -kv[1])[:2]
        freeway_m = sum(m for r, h, _, _, _, m in streets if r == rank and h in FREEWAY)
        closed_m = sum(m for r, _, _, _, closed, m in streets if r == rank and closed)
        s["areas"].append({"rank": rank, "cells": cells, "cell_groups_unioned": parts, "beyond_m": beyond_m,
                           "road_m": road_m, "centroid_lonlat": [round(lon, 5), round(lat, 5)],
                           "top_streets_beyond_m": [[n, round(m, 1)] for n, m in top],
                           "freeway_beyond_m": round(freeway_m, 1), "express_lane_beyond_m": round(closed_m, 1),
                           "places_inside": [n for _, n in q(cur, SQL["area_places"], (rank,))]})
    s["n_areas"], s["n_majority_cells"] = q1(cur, SQL["area_counts"])
    # The legend says both called-out areas lie on the city limits.
    on_limit = dict(q(cur, AREAS_ON_LIMIT_SQL))
    for a in s["areas"]:
        a["limit_shared_m"] = round(on_limit.get(a["rank"], 0.0), 1)
        if a["limit_shared_m"] < CELL_M:
            raise RuntimeError(f"area {a['rank']} shares only {a['limit_shared_m']} m of outline with the city "
                               "limits; revise the legend row 'both on the city limits'")
    # Stations of neighboring cities are not origins: the nearest one to the largest area.
    row = q1(cur, NEIGHBOR_STATION_SQL, {"rank": 1})
    if row is None or row[3] is None:
        raise RuntimeError("no named neighboring-city fire station found for area 1; revise the fine print")
    s["neighbor_station"] = {"area_rank": 1, "osm_name": row[0], "osm_type": row[1], "osm_id": row[2],
                             "municipality": row[3], "municipality_wikidata": row[4], "distance_m": row[5]}
    s["enclaves"] = [{"rank": r, "area_m2": round(a, 1), "area_sq_mi": round(a / kit.METERS_PER_MILE ** 2, 2),
                      "municipalities": list(n or [])} for r, a, n in q(cur, SQL["enclaves"])]
    if not s["enclaves"] or len(s["enclaves"][0]["municipalities"]) not in (1, 2):
        raise RuntimeError(f"largest enclave is not one or two municipalities: {s['enclaves']}")
    return s


# ---------------------------------------------------------------- rendering


COUNT_WORDS = {1: "The", 2: "Two", 3: "Three"}


def fmt_mi(meters: float) -> str:
    """Meters shown as miles with one decimal (kit.miles), e.g. 7,786,365.1 -> '4,838.2'."""
    return kit.miles(meters)


def fmt_pct(share: float) -> str:
    return f"{100 * share:.1f}%"


def text_w(text: str, size: float, bold: bool = False, tracking: float = 0.0) -> float:
    """Rough Segoe UI advance width (as in figure 04); generous so boxes never undershoot."""
    narrow = sum(text.count(c) for c in " .,:;'iljtfrI1·")
    wide = sum(text.count(c) for c in "MWmw")
    per = 0.56 if bold else 0.53
    return size * (per * (len(text) - narrow - wide) + 0.3 * narrow + 0.85 * wide) + tracking * size * len(text)


def box_gap(x: float, y: float, box) -> float:
    """Distance (px) from a point to the nearest point of a box (0 inside)."""
    x0, y0, x1, y1 = box
    return math.hypot(min(max(x, x0), x1) - x, min(max(y, y0), y1) - y)


def overlaps(a, b, gap: float = 0.0) -> bool:
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def segment_hits_box(x1, y1, x2, y2, box, pad: float = 3.0) -> bool:
    """Whether a line segment passes through a box grown by pad (sampled every 2 px)."""
    n = max(2, int(math.hypot(x2 - x1, y2 - y1) / 2))
    b = (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)
    return any(b[0] <= x1 + (x2 - x1) * i / n <= b[2] and b[1] <= y1 + (y2 - y1) * i / n <= b[3]
               for i in range(n + 1))


def utm_box_sql(frame: kit.Frame, box, pad: float = 0.0) -> str:
    """A pixel box (x0, y0, x1, y1), grown by pad px, as a UTM polygon."""
    x0, y0, x1, y1 = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    return (f"ST_MakeEnvelope({(x0 - frame.tx) / frame.s!r}, {(frame.ty - y1) / frame.s!r}, "
            f"{(x1 - frame.tx) / frame.s!r}, {(frame.ty - y0) / frame.s!r}, {UTM})")


def colored_px(cur, frame: kit.Frame, boxes) -> list[float]:
    """Length (px) of blue or orange road the map draws inside each pixel box."""
    if not boxes:
        return []
    values = ",".join(f"({i},{utm_box_sql(frame, b)})" for i, b in enumerate(boxes))
    cur.execute(f"""WITH b(id, g) AS (VALUES {values})
                    SELECT b.id, coalesce(sum(ST_Length(ST_Intersection(o.gu, b.g))), 0) * {frame.s!r}
                    FROM b LEFT JOIN occ o ON o.gu && b.g GROUP BY b.id ORDER BY b.id""")
    return [r[1] for r in cur.fetchall()]


def area_conflicts(cur, frame: kit.Frame, cands, box_pad: float = 4.0, line_pad: float = 2.0) -> list[bool]:
    """For each candidate (box, gap, leader), whether the box comes within box_pad px, or the leader
    within line_pad px, of a called-out area as shaded: place labels keep off the areas."""
    if not cands:
        return []

    def u(x: float, y: float) -> str:
        return f"ST_MakePoint({(x - frame.tx) / frame.s!r}, {(frame.ty - y) / frame.s!r})"
    values = ",".join(
        f"({i},{utm_box_sql(frame, box)},"
        + (f"ST_SetSRID(ST_MakeLine({u(line[0], line[1])}, {u(line[2], line[3])}), {UTM})" if line
           else "NULL::geometry") + ")"
        for i, (box, _, line) in enumerate(cands))
    cur.execute(f"""WITH a AS (SELECT ST_Union(ST_Transform(g_city, {UTM})) AS g FROM areas
                               WHERE rank <= {CALLOUT_AREAS}),
                         c(id, b, l) AS (VALUES {values})
                    SELECT c.id, ST_DWithin(c.b, a.g, {box_pad / frame.s!r})
                                 OR coalesce(ST_DWithin(c.l, a.g, {line_pad / frame.s!r}), false)
                    FROM c, a ORDER BY c.id""")
    return [r[1] for r in cur.fetchall()]


def clearance_px(cur, frame: kit.Frame, box, dots, reach: float = 40.0) -> dict:
    """Gap (px) between a callout box and each kind of map content (capped at `reach`)."""
    env = utm_box_sql(frame, box)
    d = reach / frame.s
    row = q1(cur, f"""WITH b AS (SELECT {env} AS g)
        SELECT (SELECT min(ST_Distance(o.gu, b.g)) FROM occ o WHERE ST_DWithin(o.gu, b.g, {d!r})),
               (SELECT min(ST_Distance(l.gu, b.g)) FROM limit_u l WHERE ST_DWithin(l.gu, b.g, {d!r})),
               (SELECT min(ST_Distance(a.gu, b.g)) FROM (SELECT ST_Transform(g_city, {UTM}) AS gu FROM areas
                                                         WHERE rank <= {CALLOUT_AREAS}) a
                WHERE ST_DWithin(a.gu, b.g, {d!r}))
        FROM b""")
    gaps = {k: (reach if v is None else round(v * frame.s, 1)) for k, v in zip(("roads", "city_limit", "areas"), row)}
    # station dots: 3.1 px radius plus their 2 px white ring
    gaps["stations"] = round(min([reach] + [max(0.0, box_gap(x, y, box) - 5.1) for x, y in dots]), 1)
    return gaps


def fit_frame(cur, strip_deg: float) -> tuple[kit.Frame, tuple]:
    """North-up frame of the city limit plus the callout strip, as tall as the panel allows."""
    w, s_, e, n = q1(cur, "SELECT ST_XMin(geom), ST_YMin(geom), ST_XMax(geom), ST_YMax(geom) FROM city")
    bbox = (w, s_ - strip_deg, e, n)
    probe = kit.Frame.fit(cur, bbox, 4000, MAP_H, pad=14)
    x0, x1 = q1(cur, f"""SELECT ST_XMin(g), ST_XMax(g) FROM (SELECT ST_Transform(
                           ST_MakeEnvelope(%s, %s, %s, %s, 4326), {UTM}) AS g) b""", bbox)
    width = math.ceil((x1 - x0) * probe.s + 28)
    return kit.Frame.fit(cur, bbox, width, MAP_H, pad=14), bbox


def layout_callouts(cur, frame: kit.Frame, areas: list, dots) -> list[dict]:
    """Callout boxes in the strip south of the city, packed left to right under their areas.

    Boxes sit as low as the map allows (above the attribution corner if a box reaches
    into its columns); each reports its clearance from the map content. Each leader is
    vertical: it rises from the box to just inside the area's shaded edge, in the column
    that runs over the least drawn road and keeps LEADER_RING_GAP_PX clear of station
    rings (ties: nearest the area's center line). A box names its area by the two streets
    with the most road beyond the threshold in it (title on two lines), then the number.
    """
    box_h, pad, inset = 64, 8, 6      # three 13.5 px lines at line-height 1.3 plus 5 px padding
    attr_w, attr_h = ATTRIBUTION_BOX
    top = frame.height - box_h - (attr_h + 6)          # provisional, for scoring the leader columns
    placed = []
    for a in areas:
        x0, x1, cx = q1(cur, f"""SELECT {frame.s!r} * ST_XMin(g) + {frame.tx!r}, {frame.s!r} * ST_XMax(g) + {frame.tx!r},
                                        {frame.s!r} * ST_X(ST_Centroid(g)) + {frame.tx!r}
                                 FROM (SELECT ST_Transform(g_city, {UTM}) AS g FROM areas WHERE rank = %s) a""",
                        (a["rank"],))
        cols = q(cur, LEADER_COLUMNS_SQL, {"rank": a["rank"], "tx": frame.tx, "ty": frame.ty, "s": frame.s,
                                           "x0": math.ceil(x0 + 3), "x1": math.floor(x1 - 3), "top": top,
                                           "inset": inset})
        scored = []
        clear = DOT_RING_R + LEADER_RING_GAP_PX
        for x, south_px, road_px in cols:
            ay = south_px - inset
            near_dot = any(abs(dx - x) < clear and ay - clear < dy < top + clear for dx, dy in dots)
            if not near_dot:
                scored.append((road_px + 0.2 * abs(x - cx), x, ay, road_px))
        if not scored:
            raise RuntimeError(f"no leader column clear of station dots for area {a['rank']}")
        _, ax, ay, road_px = min(scored)
        streets = [n for n, _ in a["top_streets_beyond_m"]]
        if len(streets) != 2:
            raise RuntimeError(f"area {a['rank']} has {len(streets)} named non-freeway streets; revise the callout")
        title = [f"Shaded area along {streets[0]}", f"and {streets[1]}"]
        detail = f"{fmt_mi(a['beyond_m'])} mi of road beyond {THRESHOLD_S // 60} modeled min"
        width = max([text_w(t, 13.5, bold=True) for t in title] + [text_w(detail, 13.5)]) + 22
        placed.append({"area": a, "ax": ax, "ay": ay, "leader_road_px": round(road_px, 1),
                       "left": max(pad, ax - width / 2), "width": width, "label": " ".join(title),
                       "title": title, "detail": detail})
    placed.sort(key=lambda r: r["ax"])
    for prev, cur_ in zip(placed, placed[1:]):
        cur_["left"] = max(cur_["left"], prev["left"] + prev["width"] + 12)
    overflow = placed[-1]["left"] + placed[-1]["width"] - (frame.width - pad) if placed else 0
    for r in placed:
        r["left"] = max(pad, r["left"] - max(0, overflow))
        if not r["left"] + 14 <= r["ax"] <= r["left"] + r["width"] - 14:
            raise RuntimeError(f"leader of area {r['area']['rank']} misses its callout box")
    attribution_cols = any(r["left"] + r["width"] > frame.width - attr_w for r in placed)
    top = frame.height - box_h - (attr_h + 6 if attribution_cols else pad)
    for r in placed:
        r["box"] = (r["left"], top, r["left"] + r["width"], top + box_h)
        r["clearance_px"] = clearance_px(cur, frame, r["box"], dots)
    return placed


def callout_html(placed: list) -> tuple[str, str]:
    boxes, leaders = [], []
    for r in placed:
        x0, y0, x1, _ = r["box"]
        title = "<br>".join(kit.esc(t) for t in r["title"])
        boxes.append(f'<div class="callout area" style="left:{x0:.0f}px;top:{y0:.0f}px;width:{x1 - x0:.0f}px">'
                     f'<b>{title}</b><br>{kit.esc(r["detail"])}</div>')
        ax, ay = r["ax"], r["ay"]   # the leader rises straight up from the box
        line = f'x1="{ax:.1f}" y1="{y0:.1f}" x2="{ax:.1f}" y2="{ay:.1f}" stroke-linecap="round"'
        leaders.append(f'<line {line} stroke="#fff" stroke-width="3" stroke-opacity="0.85"/>'
                       f'<line {line} stroke="{P["ink"]}" stroke-width="1.1"/>')
        r["leader"] = (ax, y0, ax, ay)
    return "".join(boxes), "".join(leaders)


def bar_chart(values_m: list[float], shown: list[str], width: int, height: int = 198) -> str:
    """Road length per modeled minute (0-1 ... 7-8) plus the open 'more than 8' bin. Bars are
    drawn from the meters; their labels are the shown strings (the last one is derived from
    other shown values, see build)."""
    n = len(values_m)
    labels = [f"{k}–{k + 1}" for k in range(n - 1)] + [f"&gt; {BUDGET_S // 60}"]
    colors = [P["blue"] if k < THRESHOLD_S // 60 else P["orange"] for k in range(n)]
    top, bottom, extra_gap = 24, 44, 18
    slot = (width - extra_gap) / n
    bar_w = slot * 0.72
    plot_h = height - top - bottom
    vmax = max(values_m)
    parts = []
    for i, (v, value_text, lab, col) in enumerate(zip(values_m, shown, labels, colors)):
        x = i * slot + (extra_gap if i == n - 1 else 0) + (slot - bar_w) / 2
        h = max(1.5, plot_h * v / vmax)
        y = top + plot_h - h
        cx = x + bar_w / 2
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{h:.1f}" fill="{col}"/>')
        parts.append(f'<text x="{cx:.1f}" y="{y - 6:.1f}" text-anchor="middle" class="v">{value_text}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{top + plot_h + 18:.1f}" text-anchor="middle" class="t">{lab}</text>')
    base = top + plot_h
    parts.append(f'<line x1="0" x2="{width}" y1="{base + 0.5:.1f}" y2="{base + 0.5:.1f}" '
                 f'stroke="{P["muted"]}" stroke-width="1"/>')
    # routing.reachable_edges runs outward from the station vertices on the directed graph
    parts.append(f'<text x="{width / 2:.1f}" y="{height - 3}" text-anchor="middle" class="a">'
                 f'modeled minutes from the nearest station</text>')
    return (f'<svg class="bars" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg>')


def map_svg(cur, frame: kit.Frame, extra: str, dots) -> str:
    env = frame.envelope_sql()
    # The called-out areas: a faint fill under everything else, clipped to the city limit.
    area_fill = kit.path_layer(cur, frame, f"FROM (SELECT g_city AS geom FROM areas WHERE rank <= {CALLOUT_AREAS}) a",
                               simplify_px=0, fill=P["ink"], fill_opacity=AREA_FILL_OPACITY, stroke="none")
    water = kit.path_layer(cur, frame, f"""FROM osm.water WHERE kind = 'water' AND ST_Intersects(geom, {env})
                                            AND GeometryType(geom) IN ('POLYGON', 'MULTIPOLYGON')""",
                           fill=P["water"], stroke="none")
    rivers = kit.path_layer(cur, frame, f"FROM osm.water WHERE kind = 'river' AND ST_Intersects(geom, {env})",
                            stroke=P["water_line"], stroke_width=0.8)
    outside = kit.path_layer(cur, frame, f"""FROM routing.edges e WHERE ST_Intersects(e.geom, {env})
                                              AND NOT EXISTS (SELECT 1 FROM ec WHERE ec.id = e.id AND ec.inside)""",
                             stroke=P["road"], stroke_width=0.55)
    # Their outline, dashed, so the faint fill reads as an area the callout leaders point at;
    # under the colored roads, which stay readable on top.
    area_line = kit.path_layer(cur, frame, f"FROM (SELECT ST_Boundary(g_city) AS geom FROM areas "
                                           f"WHERE rank <= {CALLOUT_AREAS}) a",
                               simplify_px=0, stroke=P["ink"], stroke_width=1, stroke_opacity=AREA_LINE_OPACITY,
                               stroke_dasharray=AREA_LINE_DASH, stroke_linecap="butt")
    # Pieces under 1 m are numerical leftovers (e.g. where reachable_edges omits a
    # sub-millimeter piece next to a meeting point); drawn with round caps they
    # would show as dots. They add up to a few hundred meters and stay in the statistics.
    keep = (f"WHERE GeometryType(geom) = 'LINESTRING' AND ST_Length(geom::geography) >= {MIN_DRAW_M}")
    # Closed reversible express lanes are never reached (counted beyond 8 minutes). They
    # run in freeway medians, within half a stroke of the drawn carriageways, so they are
    # left out of the map rather than coloring a corridor orange.
    beyond = kit.path_layer(cur, frame, f"FROM beyond_t {keep} AND NOT closed", stroke=P["orange"],
                            stroke_width=ROAD_PX)
    # Within is drawn over beyond at the same width: where carriageways, ramps and
    # frontage roads run side by side, a corridor shows blue if any of them is within.
    within = kit.path_layer(cur, frame, f"FROM within_t {keep}", stroke=P["blue"], stroke_width=ROAD_PX)
    limit = kit.path_layer(cur, frame, "FROM (SELECT ST_Boundary(geom) AS geom FROM city) c",
                           stroke=P["boundary"], stroke_width=0.9, stroke_opacity=0.5, simplify_px=0.3)
    circles = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.1"/>' for x, y in dots)
    circles = f'<g fill="{P["ink"]}" stroke="#fff" stroke-width="4" paint-order="stroke">{circles}</g>'
    return kit.svg(frame, area_fill, water, rivers, outside, area_line, beyond, within, limit, extra, circles)


def seg_point_gap(x1, y1, x2, y2, px, py) -> float:
    """Distance (px) from a point to a line segment."""
    dx, dy = x2 - x1, y2 - y1
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length2))
    return math.hypot(x1 + t * dx - px, y1 + t * dy - py)


def ring_marker(x: float, y: float) -> str:
    """Hollow ring at the OSM point a label leader names; it cannot be taken for a filled station dot."""
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{MARKER_R}" fill="#fff" stroke="{P["ink"]}" stroke-width="1.5"/>'


def place_labels(cur, frame: kit.Frame, dots, obstacles, segments) -> tuple[str, str, list]:
    """Orientation labels on a light chip. A label goes next to its OSM point (box no farther
    than `plain` px): among the boxes clear of station dots (CHIP_DOT_GAP_PX from their rings),
    the city polygon's enclaves, callouts, leaders, the scale bar and each other, the one
    covering the least blue or orange road. Only where no such box exists does the closest
    clear box up to `leader` px away get a leader, which starts at a ring marker on the OSM
    point and keeps LEADER_RING_GAP_PX from every station ring.

    The "enclave" label names the municipalities (osm.boundaries) in the city polygon's
    largest hole, at the center of the hole's largest inscribed circle, so the gray streets
    there read as outside the city rather than as road no station reaches."""
    chip_clear = DOT_RING_R + CHIP_DOT_GAP_PX                 # station dot center to a chip box
    side_clear = DOT_RING_R + SIDE_DOT_GAP_PX                 # ... for a dot in line with the chip's text
    line_clear = DOT_RING_R + LEADER_RING_GAP_PX              # station dot center to a leader
    marker_clear = line_clear + MARKER_R + 0.75               # station dot center to a ring marker's center
    holes = {r: (x0, y0, x1, y1) for r, x0, y0, x1, y1 in q(cur, f"""
        SELECT rank, {frame.s!r} * ST_XMin(g) + {frame.tx!r}, {frame.ty!r} - {frame.s!r} * ST_YMax(g),
               {frame.s!r} * ST_XMax(g) + {frame.tx!r}, {frame.ty!r} - {frame.s!r} * ST_YMin(g)
        FROM (SELECT rank, ST_Transform(h, {UTM}) AS g FROM enclaves) e ORDER BY rank""")}
    parts, marks, found, taken, taken_lines = [], [], [], [], list(segments)
    for kind, name, plain, leader_max, required in PLACE_LABELS:
        own_hole, rejected = None, []
        if kind == "enclave":
            # The municipalities' names on the chip if it fits by the rules above; else a short
            # "Enclave" chip, and the legend row for road outside the city names them (see build).
            names, x, y = q1(cur, f"SELECT names, {frame.xy_sql('anchor')} FROM enclaves WHERE rank = 1")
            variants = [[(f"{names[0]} &", True), (names[1], True), ("(separate cities)", False)] if len(names) == 2
                        else [(names[0], True), ("(separate city)", False)], [("Enclave", True)]]
            name, row, own_hole, table = " & ".join(names), (x, y), 1, "osm.boundaries"
        elif kind == "water":
            row = q1(cur, f"""SELECT {frame.xy_sql('p')} FROM (SELECT ST_PointOnSurface(geom) AS p FROM osm.water
                              WHERE kind = 'water' AND name = %s ORDER BY ST_Area(geom) DESC LIMIT 1) w""", (name,))
            variants, table = [[(name, True)]], "osm.water"
        else:
            row = q1(cur, f"""SELECT {frame.xy_sql('geom')} FROM osm.places
                              WHERE name = %s AND kind IN ('quarter', 'neighbourhood', 'suburb') LIMIT 1""", (name,))
            variants, table = [[(name, True)]], "osm.places"
        if row is None:
            raise RuntimeError(f"place label not found in OSM tables: {name}")
        x0, y0 = row
        reach = max(plain, leader_max)
        hole_boxes = [b for r, b in holes.items() if r != own_hole]
        marker_ok = all(math.hypot(dx - x0, dy - y0) >= marker_clear for dx, dy in dots)
        for lines in variants:
            # chip: 4 px side padding, one 16 px line per text line
            w = max(text_w(t, 12.5, bold=b, tracking=0.04) for t, b in lines) + 8
            h = 16 * len(lines)
            near_dots = [(dx, dy) for dx, dy in dots if math.hypot(dx - x0, dy - y0) < w + h + reach + chip_clear]
            cands = []
            for dx in range(-int(w) - reach, int(w) + reach + 1):
                for dy in range(-int(h) - reach, int(h) + reach + 1):
                    box = (x0 + dx - w / 2, y0 + dy - h / 2, x0 + dx + w / 2, y0 + dy + h / 2)
                    gap = box_gap(x0, y0, box)
                    if (gap > reach or box[0] < 6 or box[1] < 6 or box[2] > frame.width - 6
                            or box[3] > frame.height - 6):
                        continue
                    if (any(box_gap(px, py, box) < (side_clear if box[1] <= py <= box[3] else chip_clear)
                            for px, py in near_dots)
                            or any(overlaps(box, o, 3) for o in obstacles)
                            or any(overlaps(box, o, 2) for o in hole_boxes)
                            or any(overlaps(box, o, 4) for o in taken)
                            or any(segment_hits_box(*seg, box) for seg in taken_lines)):
                        continue
                    line = None
                    if gap > plain:
                        # leader from the ring marker on the point to the nearest point of the box
                        nx, ny = min(max(x0, box[0]), box[2]), min(max(y0, box[1]), box[3])
                        line = (x0, y0, nx, ny)
                        if (not marker_ok or any(seg_point_gap(*line, px, py) < line_clear for px, py in dots)
                                or any(segment_hits_box(*line, o) for o in taken + obstacles)):
                            continue
                    cands.append((box, gap, line))
            if cands:
                cands = [c for c, hit in zip(cands, area_conflicts(cur, frame, cands, CHIP_AREA_GAP_PX)) if not hit]
            if cands:
                break
            rejected.append({"lines": [t for t, _ in lines], "chip_px": [round(w, 1), h],
                             "reason": f"no box within {reach} px of the point clears the rules"})
        if not cands:
            if required:
                raise RuntimeError(f"no free position for label {name}")
            found.append({"name": name, "kind": kind, "table": table, "point_px": [round(x0, 1), round(y0, 1)],
                          "dropped": True, "variants_rejected": rejected,
                          "reason": f"no chip within {plain} px of the point keeps {CHIP_DOT_GAP_PX} px from every "
                                    f"station ring, and a leader's ring marker at the point would come within "
                                    f"{LEADER_RING_GAP_PX} px of a station ring (nearest ring "
                                    f"{min(math.hypot(dx - x0, dy - y0) for dx, dy in dots) - DOT_RING_R:.1f} px)"})
            continue
        costs = colored_px(cur, frame, [c[0] for c in cands])
        if any(c[2] is None for c in cands):
            # next to the point: least colored road covered, then closest
            best = min(range(len(cands)), key=lambda i: (cands[i][2] is not None,
                                                         round(costs[i] + 0.5 * cands[i][1], 1), cands[i][1]))
        else:
            # only leader positions: closest to the point (2 px steps), then least colored road covered
            best = min(range(len(cands)), key=lambda i: (round(cands[i][1] / 2), costs[i]))
        box, gap, line = cands[best]
        taken.append(box)
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if line:
            taken_lines.append(line)
            d = math.hypot(line[2] - line[0], line[3] - line[1])
            sx = line[0] + (line[2] - line[0]) * (MARKER_R + 0.75) / d
            sy = line[1] + (line[3] - line[1]) * (MARKER_R + 0.75) / d
            attrs = f'x1="{sx:.1f}" y1="{sy:.1f}" x2="{line[2]:.1f}" y2="{line[3]:.1f}" stroke-linecap="round"'
            marks.append(f'<line {attrs} stroke="#fff" stroke-width="3" stroke-opacity="0.85"/>'
                         f'<line {attrs} stroke="{P["muted"]}" stroke-width="1"/>' + ring_marker(x0, y0))
        dot_gaps = [box_gap(px, py, box) - DOT_RING_R for px, py in dots]
        found.append({"name": name, "kind": kind, "table": table, "lines": [t for t, _ in lines],
                      "variants_rejected": rejected,
                      "point_px": [round(x0, 1), round(y0, 1)], "box_px": [round(v, 1) for v in box],
                      "gap_to_point_px": round(gap, 1), "leader": bool(line),
                      "min_gap_to_station_ring_px": round(min(dot_gaps), 1),
                      "leader_min_gap_to_station_ring_px": (round(min(seg_point_gap(*line, px, py) for px, py in dots)
                                                                  - DOT_RING_R, 1) if line else None),
                      "colored_road_covered_px": round(costs[best], 1), "candidates": len(cands)})
        text = "<br>".join(kit.esc(t) if b else f'<span class="sub">{kit.esc(t)}</span>' for t, b in lines)
        parts.append(f'<div class="place" style="left:{cx:.1f}px;top:{cy:.1f}px">{text}</div>')
    return "".join(parts), "".join(marks), found


EXTRA_CSS = f"""
.kpis {{ display: grid; grid-template-columns: 1.15fr 1fr 1.1fr; gap: 20px; }}
.kpis b {{ display: block; font-size: 30px; font-weight: 600; line-height: 1.1; font-variant-numeric: tabular-nums; }}
.kpis span {{ display: block; font-size: 14.5px; color: var(--muted); line-height: 1.35; margin-top: 4px; }}
.bars text {{ font-family: "Segoe UI", system-ui, sans-serif; fill: var(--ink); }}
.bars .v {{ font-size: 13px; font-variant-numeric: tabular-nums; }}
.bars .t {{ font-size: 13px; fill: var(--muted); }}
.bars .a {{ font-size: 12.5px; fill: var(--muted); }}
.legend.two {{ display: grid; grid-template-columns: 1fr 1fr; gap: 9px 24px; }}
.legend.two .row.wide {{ grid-column: 1 / -1; }}
.legend .pair {{ display: flex; align-items: center; gap: 10px; margin-left: 26px; }}
.key-fill {{ width: 22px; height: 14px; flex: none; margin: 0 4px; border-radius: 1px;
  border: 1px dashed rgba(16,17,38,{AREA_LINE_OPACITY});
  background: linear-gradient(rgba(16,17,38,{AREA_FILL_OPACITY}), rgba(16,17,38,{AREA_FILL_OPACITY})), var(--map); }}
.key-svg {{ flex: none; display: block; }}
.label .unit {{ text-transform: none; letter-spacing: 0; }}
.fine {{ font-size: 13px; line-height: 1.42; color: var(--muted); margin: 9px 0 0; }}
.callout.area {{ font-size: 13.5px; line-height: 1.3; padding: 5px 9px; max-width: none; white-space: nowrap; }}
.place {{ background: rgba(242,245,248,.9); padding: 0 4px; border-radius: 2px; text-shadow: none; line-height: 16px;
  text-align: center; }}
.place .sub {{ font-weight: 400; letter-spacing: .02em; }}
.scalebar {{ top: 14px; bottom: auto; }}
.side {{ gap: 15px; }}
"""


def build(cur, refresh: bool) -> None:
    pieces_info, steps = build_tables(cur, refresh)
    s = compute_stats(cur)

    # Frame: grow the strip south of the city until every callout box clears the map content.
    strip, attempts = SOUTH_STRIP_DEG, []
    while True:
        frame, bbox = fit_frame(cur, strip)
        dots = q(cur, f"SELECT {frame.xy_sql('geom')} FROM st ORDER BY station_num")
        placed = layout_callouts(cur, frame, s["areas"], dots)
        worst = min(min(r["clearance_px"].values()) for r in placed)
        attempts.append({"south_strip_deg": round(strip, 3), "min_clearance_px": worst})
        if worst >= CALLOUT_CLEAR_PX:
            break
        if len(attempts) >= 8:
            raise RuntimeError(f"callouts do not clear the map content: {attempts}")
        strip += STRIP_STEP_DEG
    boxes_html, leaders_html = callout_html(placed)
    for r in placed:
        a = r["area"]
        a["label"], a["anchor_px"] = r["label"], [round(r["ax"], 1), round(r["ay"], 1)]
        a["box_px"] = [round(v, 1) for v in r["box"]]
        a["clearance_px"] = r["clearance_px"]
        a["leader_road_px"] = r["leader_road_px"]

    scale_html = kit.scale_bar(frame)        # one US bar, at most 170 px wide, top left (EXTRA_CSS)
    scale_label = re.search(r'margin-top:2px">([^<]+)<', scale_html).group(1)
    obstacles = [r["box"] for r in placed] + [(0, 0, 16 + 170 + 10, 14 + 34),              # scale bar
                                              (frame.width - ATTRIBUTION_BOX[0], frame.height - ATTRIBUTION_BOX[1],
                                               frame.width, frame.height)]                 # attribution
    labels_html, label_leaders, labels = place_labels(cur, frame, dots, obstacles, [r["leader"] for r in placed])
    svg_map = map_svg(cur, frame, leaders_html + label_leaders, dots)
    map_html = (svg_map + labels_html + boxes_html + scale_html
                + '<div class="attribution">© OpenStreetMap contributors</div>')

    # Road beyond the threshold that the map draws under blue (depends on the final scale).
    half_stroke_m = (ROAD_PX / 2) / frame.s
    hidden_m, hidden_motorway_m, hidden_freeway_m = q1(cur, HIDDEN_SQL, {"r": half_stroke_m})
    s["hidden"] = {"m": hidden_m, "motorway_m": hidden_motorway_m, "freeway_and_ramps_m": hidden_freeway_m,
                   "half_stroke_px": ROAD_PX / 2, "half_stroke_m": half_stroke_m}
    if hidden_freeway_m <= 0.5 * hidden_m:
        raise RuntimeError("road drawn under blue is no longer mostly freeway lanes and ramps; revise the fine print")

    side_w = 1600 - 80 - frame.width - 28
    k_thr, k_max = THRESHOLD_S // 60, BUDGET_S // 60
    nb = s["neighbor_station"]
    text = {
        "share": fmt_pct(s["share"]),
        "within_mi": fmt_mi(s["within_m"]),
        "total_mi": fmt_mi(s["total_m"]),
        "beyond_mi": fmt_mi(s["beyond_m"]),
        "freeway_beyond_mi": fmt_mi(s["freeway_beyond_m"]),
        "closed_mi": fmt_mi(s["closed_m"]),
        "hidden_mi": fmt_mi(hidden_m),
        "neighbor_mi": kit.miles(nb["distance_m"]),
        "snap_median_ft": kit.feet(s["snap_median_m"]),
    }
    # Bar labels: the four blue bars must add up to the shown road within the threshold. The open
    # '> 8' bar (city total minus road reached) is labeled shown total minus shown within minus the
    # other orange bars, so the orange bars add up to the shown road beyond and all nine to the total.
    dec = lambda t: Decimal(t.replace(",", ""))  # noqa: E731
    bars = [fmt_mi(v) for v in s["bands_m"]]
    if sum(dec(b) for b in bars[:k_thr]) != dec(text["within_mi"]):
        raise RuntimeError(f"shown blue bars {bars[:k_thr]} do not add up to the shown {text['within_mi']} mi")
    over = dec(text["total_mi"]) - dec(text["within_mi"]) - sum(dec(b) for b in bars[k_thr:])
    if abs(over - dec(fmt_mi(s["beyond_budget_m"]))) > Decimal("0.05") * (len(bars) - k_thr + 2):
        raise RuntimeError(f"'> {k_max}' bar from shown values ({over}) is off its own rounding")
    text["bars"] = bars + [f"{over:,.1f}"]
    text["over_from_shown"] = [f"{text['total_mi']} mi", f"{text['within_mi']} mi"] + bars[k_thr:]
    if sum(dec(b) for b in text["bars"][k_thr:]) != dec(text["beyond_mi"]):
        raise RuntimeError("shown orange bars do not add up to the shown road beyond")
    areas_word = COUNT_WORDS[len(s["areas"])]
    # When the enclave chip could not carry the municipalities' names, the legend names them.
    enclave_label = next(lab for lab in labels if lab["kind"] == "enclave")
    enclave_names = s["enclaves"][0]["municipalities"]
    outside_note = (f", incl. the {' and '.join(kit.esc(n) for n in enclave_names)} enclave"
                    if enclave_label["variants_rejected"] else "")
    water_key = (f'<svg class="key-svg" width="30" height="14" viewBox="0 0 30 14" aria-hidden="true">'
                 f'<rect x="4" y="0.5" width="22" height="13" rx="1.5" fill="{P["water"]}"/>'
                 f'<path d="M1 10 C 9 5, 19 13, 29 5.5" stroke="{P["water_line"]}" stroke-width="1.5" fill="none"/></svg>')
    side = f"""
<div class="block">
  <div class="kpis">
    <div><b>{text['share']}</b><span>of road length inside the city limits is within {k_thr} modeled minutes</span></div>
    <div><b>{text['within_mi']} mi</b><span>of the city's {text['total_mi']} mi of road are within {k_thr} min</span></div>
    <div><b>{text['beyond_mi']} mi</b><span>beyond {k_thr} min; {text['freeway_beyond_mi']} mi of it freeway lanes, incl. {text['closed_mi']} mi of closed express lanes</span></div>
  </div>
  <p class="label" style="margin-top:14px">Road length <span class="unit">(mi)</span> by modeled minutes from the nearest station</p>
  {bar_chart(s['bands_m'] + [s['beyond_budget_m']], text['bars'], width=side_w)}
</div>
<div class="block">
  <p class="label">Legend</p>
  <div class="legend two">
    <div class="row"><span class="key-line" style="border-color:{P['blue']}"></span>Road within {k_thr} modeled minutes</div>
    <div class="row"><span class="key-line" style="border-color:{P['orange']}"></span>Road beyond {k_thr} modeled minutes</div>
    <div class="row"><span class="key-dot" style="background:{P['ink']};margin:0 9px"></span>Fire station, City of Dallas list ({s['n_stations']})</div>
    <div class="row"><span class="key-line thin" style="border-color:rgba(16,17,38,.5)"></span>City limit<span class="pair">{water_key}Lakes and rivers</span></div>
    <div class="row wide"><span class="key-line thin" style="border-color:{P['road']}"></span>Road outside the city limits (not counted){outside_note}</div>
    <div class="row wide"><span class="key-fill"></span>{areas_word} largest areas where most road is beyond {k_thr} min, {'both' if len(s['areas']) == 2 else 'all'} on the city limits</div>
  </div>
</div>
<div class="block">
  <p class="label">How it's computed</p>
  <p class="note"><strong>routing.reachable_edges</strong> runs once with the network vertices of all {s['n_snapped']} stations (routing.nearest_vertex, median snap {text['snap_median_ft']}&nbsp;feet) and a {BUDGET_S}&nbsp;s budget; each road piece belongs to whichever station reaches it first. Pieces are split at whole minutes and measured inside the city limits. Shaded areas join edge-adjacent half-mile cells where most road length is beyond {k_thr}&nbsp;minutes; callouts name the two non-freeway streets with the most road beyond {k_thr}&nbsp;minutes in each area.</p>
  <p class="fine">Modeled free-flow driving, not response time or service coverage: no turnout time or emergency-vehicle behavior. Stations of neighboring cities are not origins, so times near the city limits can be overstated: a {kit.esc(nb['municipality'])} fire station lies {text['neighbor_mi']}&nbsp;miles from the southwest shaded area. Freeway lanes are entered only by ramps in their direction. On the map, blue lines cover {text['hidden_mi']} of the {text['beyond_mi']}&nbsp;miles beyond {k_thr}&nbsp;minutes, mostly freeway lanes and ramps; {text['closed_mi']}&nbsp;miles of reversible express lanes, closed in the model, are never reached (counted in the &gt;&nbsp;{k_max} bar; not drawn).</p>
</div>"""

    title = f"{text['share']} of Dallas road length lies within {k_thr} modeled minutes of a fire station"
    subtitle = (f"One routing call from all {s['n_snapped']} City of Dallas fire stations gives each road inside "
                "the city limits its modeled drive time from the nearest station.")
    eyebrow = "Dallas, Texas · Multi-origin reach"
    footer = kit.SOURCE_NOTE + " · Fire stations: City of Dallas Open Data"
    if len(title) > 75 or len(subtitle) > 150:
        raise RuntimeError(f"copy too long: title {len(title)}, subtitle {len(subtitle)}")
    # Gallery caption and alt text, from the same values as the page; sentences spell out "miles".
    # The fine print calls area 1 the southwest area, and the caption places the two areas southwest
    # and southeast of the city: check that they still are.
    city_x, city_y = q1(cur, "SELECT ST_X(ST_Centroid(geom)), ST_Y(ST_Centroid(geom)) FROM city")
    centers = [a["centroid_lonlat"] for a in s["areas"]]
    if len(centers) != 2 or not (centers[0][0] < city_x < centers[1][0] and max(y for _, y in centers) < city_y):
        raise RuntimeError(f"called-out areas no longer southwest and southeast ({centers}); revise the caption")
    area_mi = [fmt_mi(a["beyond_m"]) for a in s["areas"]]
    first_street = [a["top_streets_beyond_m"][0][0] for a in s["areas"]]
    caption = (f"One routing call from {s['n_snapped']} City of Dallas fire stations: {text['share']} of the "
               f"city's {text['total_mi']} miles of road lies within {k_thr} modeled minutes of the nearest station; "
               f"the largest areas beyond lie along {first_street[0]} and {first_street[1]}.")
    alt = (f"Map of Dallas streets, blue within {k_thr} modeled minutes of the nearest of {s['n_snapped']} fire "
           f"stations, orange beyond; dashed areas on the city limits along {first_street[0]} and along "
           f"{first_street[1]} hold {area_mi[0]} and {area_mi[1]} miles beyond; bars give road length per minute.")
    if len(caption) > 230 or not 70 < len(alt) <= 260:   # gallery and website limits
        raise RuntimeError(f"gallery text out of range: caption {len(caption)} ({caption}), alt {len(alt)} ({alt})")
    html = kit.page(eyebrow=eyebrow, title=title, subtitle=subtitle, map_html=map_html,
                    map_size=(frame.width, frame.height), side_html=side, folio=FOLIO,
                    footer_note=footer, extra_css=EXTRA_CSS)
    shown_units = display_units(s, text, scale_label)
    missing = [u["shown"] for u in shown_units if u["shown"] not in html.replace("&nbsp;", " ")]
    if missing:
        raise RuntimeError(f"display_units text not found on the page: {missing}")
    layout = {"south_strip_attempts": attempts, "callout_clear_px_required": CALLOUT_CLEAR_PX,
              "scale_bar": {"shown": scale_label, "source": "kit.scale_bar(frame)"}}
    summary = make_summary(s, text, pieces_info, steps, frame, bbox, labels, layout, title, subtitle, eyebrow, footer,
                           caption, alt, shown_units)
    kit.render(NAME, html, summary=summary)
    print(f"title ({len(title)}): {title}\nsubtitle ({len(subtitle)}): {subtitle}")
    print(f"caption ({len(caption)}): {caption}\nalt ({len(alt)}): {alt}")
    print(f"reconcile: {s['reconcile']}")
    print(f"strip attempts: {attempts}")
    for a in s["areas"]:
        print(f"area {a['rank']}: {a['label']}: {fmt_mi(a['beyond_m'])} mi beyond, anchor {a['anchor_px']}, "
              f"box {a['box_px']}, clearance {a['clearance_px']}")
    for lab in labels:
        print(f"label {lab}")


def display_units(s: dict, text: dict, scale_label: str) -> list[dict]:
    """Every length printed on the figure, in reading order (map, then side panel), with its
    unrounded meters and the exact text shown (a non-breaking space is written as a space)."""
    k_thr, k_max = THRESHOLD_S // 60, BUDGET_S // 60
    entries: list[dict] = []

    def add(what: str, meters: float, shown: str, from_shown: list[str] | None = None) -> None:
        entry = {"what": what, "meters": float(meters), "shown": shown}
        if from_shown:
            entry["from_shown"] = from_shown   # shown = first minus the sum of the others
        entries.append(entry)

    number, unit = scale_label.split(" ")
    add("map scale bar", float(number.replace(",", "")) * {"mi": kit.METERS_PER_MILE, "ft": kit.METERS_PER_FOOT}[unit],
        scale_label)
    for a in s["areas"]:
        add(f"map callout, {a['label']}: road beyond {k_thr} modeled min inside the shaded area",
            a["beyond_m"], f"{fmt_mi(a['beyond_m'])} mi")
    add(f"side panel KPI 2: road within {k_thr} min", s["within_m"], f"{text['within_mi']} mi")
    add("side panel KPI 2: road inside the city limits", s["total_m"], f"{text['total_mi']} mi")
    # Road beyond is shown next to both totals, so it must be their difference as shown.
    total, within, beyond = (Decimal(text[k].replace(",", "")) for k in ("total_mi", "within_mi", "beyond_mi"))
    if total - within != beyond:
        raise RuntimeError(f"shown road beyond ({beyond}) is not shown total minus shown within ({total - within})")
    add(f"side panel KPI 3: road beyond {k_thr} min, shown city total minus shown within", s["beyond_m"],
        f"{text['beyond_mi']} mi", [f"{text['total_mi']} mi", f"{text['within_mi']} mi"])
    add(f"side panel KPI 3: freeway lanes (highway = motorway) beyond {k_thr} min, incl. the closed express lanes",
        s["freeway_beyond_m"], f"{text['freeway_beyond_mi']} mi")
    add("side panel KPI 3: closed reversible express lanes (all highway = motorway), never reached",
        s["closed_m"], f"{text['closed_mi']} mi")
    for k, (meters, shown) in enumerate(zip(s["bands_m"], text["bars"])):
        add(f"bar chart label, {k}–{k + 1} modeled min (unit mi in the chart heading)", meters, shown)
    add(f"bar chart label, > {k_max} modeled min: city total minus road reached; shown as shown city total minus "
        f"shown within minus the four other orange bars (unit mi in the chart heading)",
        s["beyond_budget_m"], text["bars"][-1], text["over_from_shown"])
    add("method note: median snap distance, station to its network vertex", s["snap_median_m"],
        f"{text['snap_median_ft']} feet")
    if CELL_M != kit.METERS_PER_MILE / 2:
        raise RuntimeError("the method note says half-mile cells; CELL_M has changed")
    add("method note: side of the grid cells joined into shaded areas", CELL_M, "half-mile")
    nb = s["neighbor_station"]
    add(f"fine print: straight-line distance from {nb['osm_name']} (osm.places, in {nb['municipality']}) to the "
        "southwest shaded area (clipped to the city limits)", nb["distance_m"], f"{text['neighbor_mi']} miles")
    add(f"fine print: road beyond {k_thr} min drawn under blue (center line within half a stroke of a blue line); "
        "the unit 'miles' follows the second number", s["hidden"]["m"],
        f"{text['hidden_mi']} of the {text['beyond_mi']} miles")
    add(f"fine print: road beyond {k_thr} min (as KPI 3)", s["beyond_m"], f"{text['beyond_mi']} miles")
    add("fine print: closed reversible express lanes, never reached", s["closed_m"], f"{text['closed_mi']} miles")
    return entries


def make_summary(s, text, pieces_info, steps, frame, bbox, labels, layout, title, subtitle, eyebrow,
                 footer, caption, alt, shown_units) -> dict:
    k_thr = THRESHOLD_S // 60
    minute_rows = [{"minutes": f"{k}-{k + 1}", "shown_mi": text["bars"][k], "value_m": v,
                    "class": "within" if k < k_thr else "beyond"} for k, v in enumerate(s["bands_m"])]
    minute_rows.append({"minutes": f"more than {BUDGET_S // 60} (city total minus reached length)",
                        "shown_mi": text["bars"][-1], "value_m": s["beyond_budget_m"], "class": "beyond",
                        "shown_from": "shown city total minus shown within minus the four other orange bars "
                                      f"({' - '.join(text['over_from_shown'])}), so the bars add up as shown"})
    return {
        "figure": NAME, "folio": FOLIO, "eyebrow": eyebrow, "title": title, "subtitle": subtitle,
        "caption": caption, "alt": alt,
        "footer_note": footer,
        "attribution": kit.ATTRIBUTION + "; fire stations: City of Dallas Open Data, Fire Stations (dataset aiuh-nfe2)",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "units": "lengths measured in meters (value_m); shown in miles with one decimal (kit.miles, "
                 "1 mi = 1,609.344 m) and the snap distance in whole feet (kit.feet)",
        "display_units": shown_units,
        "routing_rows": pieces_info,
        "step_seconds": steps,
        "parameters": {
            "origins": "ref.fire_stations WHERE station_num ~ '^[0-9]+$' (59 numbered stations; 'TR' training academy excluded)",
            "budget_s": BUDGET_S, "threshold_s": THRESHOLD_S, "snap_max_m": SNAP_MAX_M,
            "snap_flag_m": SNAP_FLAG_M, "city_polygon": f"osm.boundaries WHERE wikidata = '{CITY_WIKIDATA}'",
            "in_city_measure": "each edge's in-city stretches as fractions of its length (eci); every minute's "
                               "stretch of a piece is measured against them, pieces are never clipped one by one",
            "area_cell_m": CELL_M, "area_min_cell_road_m": MIN_CELL_ROAD_M,
            "area_rule": "half-mile (804.672 m) UTM 14N cells (ST_SquareGrid) with at least half a mile of in-city "
                         "road and more than half of it beyond the threshold, joined with the cells they share an "
                         "edge with (ST_ClusterDBSCAN on cell centers, eps 1.001 cells); enclosed cells filled in; "
                         "road measured inside that polygon",
            "map_frame_bbox_lonlat": [round(v, 6) for v in bbox], "map_px": [frame.width, frame.height],
            "map_scale_px_per_m": frame.s,
            "map_min_piece_drawn_m": MIN_DRAW_M, "road_stroke_px": ROAD_PX,
            "area_style": {"fill": P["ink"], "fill_opacity": AREA_FILL_OPACITY, "outline": P["ink"],
                           "outline_opacity": AREA_LINE_OPACITY, "outline_px": 1, "outline_dash": AREA_LINE_DASH},
            "map_layer_order": "area fill, water, rivers, roads outside the city, area outline (dashed), beyond "
                               "(orange), within (blue), city limit, leaders, stations; closed express lanes are "
                               "not drawn",
            "label_rules": {"chip_gap_to_station_ring_px": CHIP_DOT_GAP_PX,
                            "chip_gap_to_station_ring_in_line_with_text_px": SIDE_DOT_GAP_PX,
                            "chip_gap_to_called_out_areas_px": CHIP_AREA_GAP_PX,
                            "leader_gap_to_station_ring_px": LEADER_RING_GAP_PX,
                            "leader_ring_marker_r_px": MARKER_R, "station_ring_r_px": DOT_RING_R,
                            "chips_avoid": "station dots, callouts and their leaders, scale bar, attribution, "
                                           "each other, and the city polygon's enclaves (except the one labeled)"},
            "layout": layout,
        },
        "displayed": {
            "share_within_4_min": {"shown": text["share"], "value": s["share"],
                                   "formula": "sum(band.len_m where k < 4) / sum(ec.len_in)"},
            "within_4_min": {"shown_mi": text["within_mi"], "value_m": s["within_m"],
                             "formula": "sum(band.len_m where k < 4), i.e. the four blue bars"},
            "total_in_city": {"shown_mi": text["total_mi"], "value_m": s["total_m"], "sql": SQL["total_in_city_m"]},
            "beyond_4_min": {"shown_mi": text["beyond_mi"], "value_m": s["beyond_m"],
                             "formula": "total_in_city - within_4_min"},
            "beyond_4_min_motorway": {"shown_mi": text["freeway_beyond_mi"], "value_m": s["freeway_beyond_m"],
                                      "note": "highway = 'motorway' (main carriageways incl. toll and express lanes); "
                                              "includes the closed reversible express lanes, all highway = motorway "
                                              "(closed_motorway_m); open main lanes: "
                                              f"{fmt_mi(s['freeway_beyond_m'] - s['closed_motorway_m'])} mi (not shown)",
                                      "closed_motorway_m": s["closed_motorway_m"],
                                      "sql": [SQL["by_class_m"], SQL["closed_motorway"]]},
            "hidden_under_blue": {"shown_mi": text["hidden_mi"], "value_m": s["hidden"]["m"],
                                  "motorway_m": s["hidden"]["motorway_m"],
                                  "motorway_and_links_m": s["hidden"]["freeway_and_ramps_m"],
                                  "rule": "drawn orange (beyond, not closed, pieces >= 1 m) whose center line lies "
                                          "within half a stroke of a drawn blue line (within, pieces >= 1 m), so at "
                                          "least half of the orange stroke is covered; it includes the short stretches "
                                          "under blue cross streets as well as orange running beside blue",
                                  "half_stroke_px": s["hidden"]["half_stroke_px"],
                                  "half_stroke_m": s["hidden"]["half_stroke_m"],
                                  "fine_print_claim": "'mostly freeway lanes and ramps': motorway + motorway_link "
                                                      "> 50% of it (checked at render time)",
                                  "sql": HIDDEN_SQL.strip()},
            "neighbor_station": {**s["neighbor_station"], "shown_mi": text["neighbor_mi"],
                                 "rule": "nearest osm.places fire station outside the city polygon and more than "
                                         f"{NEIGHBOR_STATION_EXCLUDE_M} m from every listed City of Dallas station, "
                                         "measured to area 1 as shaded (clipped to the city limits); municipality "
                                         "from osm.boundaries (admin_level 8)",
                                 "sql": NEIGHBOR_STATION_SQL.strip()},
            "enclaves": {"holes": s["enclaves"], "labeled": "rank 1 (largest hole)",
                         "sql": ENCLAVES_SQL.strip()},
            "length_by_minute": {"rows": minute_rows, "sql": SQL["length_by_minute_m"]},
            "stations": {"listed": s["n_stations"], "snapped": s["n_snapped"], "unsnapped": s["unsnapped"],
                         "reaching_pieces": s["starts_reaching"],
                         "snap_median": {"shown_ft": text["snap_median_ft"], "value_m": s["snap_median_m"],
                                         "sql": SQL["snap_median_m"]},
                         "snap_max": s["snap_max"], "snapped_over_150_m": s["snap_over_flag"]},
            "closed_reversible_lanes": {"shown_mi": text["closed_mi"], "edges": s["closed_edges"],
                                        "value_m": s["closed_m"], "sql": SQL["closed_both_ways"],
                                        "map": "not drawn; they lie within half a stroke of drawn carriageways"},
            "callouts": [{"rank": a["rank"], "label": a["label"], "shown_mi": fmt_mi(a["beyond_m"]),
                          "beyond_m": a["beyond_m"], "road_m_in_area": a["road_m"], "cells": a["cells"],
                          "top_streets_beyond_m": a["top_streets_beyond_m"],
                          "freeway_beyond_m": a["freeway_beyond_m"],
                          "express_lane_beyond_m": a["express_lane_beyond_m"],
                          "places_inside": a["places_inside"], "centroid_lonlat": a["centroid_lonlat"],
                          "anchor_px": a["anchor_px"], "box_px": a["box_px"], "clearance_px": a["clearance_px"],
                          "leader_drawn_road_px": a["leader_road_px"],
                          "outline_on_city_limits_m": a["limit_shared_m"],
                          "naming_rule": "the two non-freeway streets (OSM name) with the most road beyond the "
                                         "threshold inside the area; the label names the area, not a junction",
                          "sql": [AREAS_SQL.strip(), AREA_STREETS_SQL.strip(), AREAS_ON_LIMIT_SQL.strip()]}
                         for a in s["areas"]],
            "place_labels": labels,
        },
        "context": {
            "share_without_motorway": s["share_without_motorway"],
            "share_without_motorway_and_links": s["share_without_motorway_and_links"],
            "by_highway_class": s["by_class"],
            "areas_found": s["n_areas"], "majority_beyond_cells": s["n_majority_cells"],
        },
        "checks": {
            "in_city_intervals": s["interval_check"],
            "map_layers_vs_statistics_m": {"map_within_m": s["map_within_m"], "map_beyond_m": s["map_beyond_m"],
                                           **s["reconcile"]},
        },
        "stations_snapped": s["stations"],
        "sql": {"stations": STATIONS_SQL.strip(), "reachable_edges": REACH_SQL.strip(),
                "city": CITY_SQL.strip(), "edges_in_city": EDGES_IN_CITY_SQL.strip(),
                "in_city_intervals": EDGE_INTERVALS_SQL.strip(), "interval_check": INTERVAL_CHECK_SQL.strip(),
                "length_by_minute_pieces": BAND_SQL.strip(), "map_within": WITHIN_SQL.strip(),
                "map_beyond": BEYOND_SQL.strip(), "utm_copies": UTM_SQL.strip(), "cells": CELLS_SQL.strip(),
                "areas": AREAS_SQL.strip(), "area_streets": AREA_STREETS_SQL.strip(),
                "areas_on_limit": AREAS_ON_LIMIT_SQL.strip(), "enclaves": ENCLAVES_SQL.strip(),
                "hidden_under_blue": HIDDEN_SQL.strip(), "neighbor_station": NEIGHBOR_STATION_SQL.strip(),
                "leader_columns": LEADER_COLUMNS_SQL.strip(), **{k: " ".join(v.split()) for k, v in SQL.items()}},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true", help="rerun routing.reachable_edges and rewrite the cache")
    args = parser.parse_args()

    conn = kit.connect(readonly=False)   # TEMP tables only
    conn.autocommit = False              # one transaction, rolled back at the end
    cur = conn.cursor()
    try:
        build(cur, args.refresh)
    finally:
        conn.rollback()
        conn.close()


if __name__ == "__main__":
    main()
