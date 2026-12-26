# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Figure 04 · Drive-time reach: how far 2, 4, 6 and 8 modeled minutes reach from Dallas City Hall.

One call to routing.reachable_edges(ARRAY[v], 480) returns every directed piece
of road reachable within 8 modeled minutes from the network vertex nearest
Dallas City Hall, including the partial pieces where the budget runs out
mid-block. Each piece is split into 2-minute bands by linear interpolation of
time along it (ST_LineSubstring on geography) and mapped over the real
OpenStreetMap street network. An inset shows one street block that the
4-minute budget cuts partway, and the side panel compares the partial-edge
total with counting only whole edges whose two ends are reached. The reach
crosses the City of Dallas limits (osm.boundaries) while figures 02 and 05
count in-city road only, so a note under the bars gives the 8-minute road
outside the limits, clipped and measured the way those figures measure.

PostGIS measures in meters; the figure shows US customary units, converted
from the unrounded meters only when a display string is built: road totals in
miles with one decimal, straight-line distances in miles with one decimal, and
block-scale lengths (the start node's snap distance, the inset block) in whole
feet. Compact labels (callouts, chart labels, legend, key, scale bars) write
"mi", "ft" and "min"; sentences (title, chart note, side-panel prose, caption,
alt text) spell out "miles", "feet" and "minutes", and keep proper names and
number-unit pairs on one line (non-breaking spaces). The map uses
kit.scale_bar (miles at this scale); the inset has its own bar in feet and its
own "© OpenStreetMap contributors" credit in the kit's attribution style.

Every number and name on the figure is queried at render time and written,
with the SQL that produced it, to portfolio-screenshots/figure-data/04-drive-time.json;
its display_units list pairs each length shown with its raw meters.
Labels and callouts are placed where the map is emptiest: candidate boxes are
scored by the length of colored road they would cover (queried from the band
pieces). The start label is the exception: no empty spot exists in the dense
core, so it is a compact chip 14-40 px from the marker, on the side where it
hides the least colored road. In the inset, the time labels, the street name,
the scale bar and the credit are moved until no other street line crosses them. A full run
takes about a minute; no single query takes more than about ten seconds even
with other builders on the database (see checks.step_seconds in the JSON), so
nothing is cached.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/04-drive-time.py
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402

NAME = "04-drive-time"
FOLIO = "04 / 06"
EYEBROW = "Dallas, Texas · Drive-time reach"
ORIGIN_PLACE = "Dallas City Hall"          # osm.places name (amenity=townhall)
SNAP_M = 150                               # routing.nearest_vertex search radius
BUDGET_S = 480
BANDS = [(1, 0, 120), (2, 120, 240), (3, 240, 360), (4, 360, 480)]   # band, from s, to s
MARGIN_M = 600                             # map frame = 8-minute extent + this margin
CUT_S = 240                                # inset: the 4-minute cut
FREEWAY = ("motorway", "trunk")            # drawn wider so the freeway arms read
CITY_WIKIDATA = "Q16557"                   # City of Dallas in osm.boundaries
RIVER = "Trinity River"
LAKE = "White Rock Lake"
# osm.places names tried, in this order, as orientation labels; a label is dropped if it would cover more
# than PLACE_MAX_COST px of colored road (Uptown, Fair Park and Deep Ellum sit inside the dense core).
PLACES = ["Oak Cliff", "Lakewood", "Las Colinas", "Dallas Executive Airport", "Dallas VA Medical Center",
          "Uptown", "Fair Park", "Deep Ellum"]
PLACE_MAX_COST = 3
MAX_PLACES = 4
ORIGIN_GAPS = (14, 18, 22, 26, 30, 35, 40)  # px from the start marker's center to the nearest point of its label
MAP_W, MAP_H = 930, 696
INSET_W, INSET_H = 562, 164
INSET_BAR_FT = (1000, 500, 250, 200, 100, 50)   # inset scale bar: the longest of these that fits
INSET_BAR_MAX_PX = 130
ATTRIBUTION = "© OpenStreetMap contributors"   # on the map and in the inset (kit .attribution style)
P = kit.PALETTE
UTM = kit.EPSG

SUMMARY: dict = {"figure": NAME, "title": None, "subtitle": None, "caption": None, "alt": None,
                 "display_units": [], "numbers": {}, "names": {}, "checks": {}, "queries": {}}


def record(key: str, value, display: str | None, sql: str, params=()) -> None:
    """Keep every displayed (or checked) value with the query that produced it."""
    SUMMARY["numbers"][key] = {"value": value, "display": display, "sql": " ".join(sql.split()),
                               "params": [p if isinstance(p, (int, float, str)) else str(p) for p in params]}


def fetch(cur, sql: str, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


def mi(meters: float, unit: str = "mi") -> str:
    """Miles with one decimal and thousands separators, from unrounded meters:
    2,689,541.8 -> '1,671.2 mi' (pass unit='miles' in sentences)."""
    return f"{kit.miles(meters)} {unit}"


def ft(meters: float, unit: str = "ft") -> str:
    """Whole feet for block-scale lengths, from unrounded meters: 316.2 -> '1,037 ft'
    (pass unit='feet' in sentences)."""
    return f"{kit.feet(meters)} {unit}"


def shown(what: str, meters: float, text: str) -> str:
    """Record a length exactly as it appears on the figure, with its raw meters, and return the text."""
    SUMMARY["display_units"].append({"what": what, "meters": meters, "shown": text})
    return text


def keep(text: str) -> str:
    """HTML-escaped text that never breaks across a line end (non-breaking spaces), for proper names and
    number-unit pairs in side-panel prose: 'US 67 · Marvin D Love Freeway', '1,633.9 miles'. The strings
    recorded in display_units keep ordinary spaces."""
    return kit.esc(text).replace(" ", "&nbsp;")


def bar_label_meters(label: str) -> float:
    """Length in meters of a US scale-bar label such as '2 mi', '0.25 mi' or '1,000 ft'."""
    value, unit = label.rsplit(" ", 1)
    per = {"mi": kit.METERS_PER_MILE, "ft": kit.METERS_PER_FOOT}[unit]
    return float(value.replace(",", "")) * per


def fit_utm(x0: float, y0: float, x1: float, y1: float, width: int, height: int, pad: float = 0) -> kit.Frame:
    """Frame.fit for a box already in UTM meters (avoids a lon/lat round trip that
    would enlarge the box by the grid convergence angle)."""
    s = min((width - 2 * pad) / (x1 - x0), (height - 2 * pad) / (y1 - y0))
    tx = (width - s * (x1 - x0)) / 2 - s * x0
    ty = (height + s * (y1 - y0)) / 2 + s * y0
    return kit.Frame(width, height, s, tx, ty)


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------
Q_ORIGIN = """SELECT routing.nearest_vertex(p.geom,%s) FROM osm.places p
              WHERE p.name = %s AND p.kind = 'townhall' ORDER BY p.osm_id LIMIT 1"""
Q_SNAP = """SELECT ST_Distance(v.geom::geography,p.geom::geography),
                   (SELECT array_agg(DISTINCT rs.name ORDER BY rs.name)
                    FROM routing.edges e JOIN osm.road_segments rs ON rs.id = e.id
                    WHERE (e.source = v.id OR e.target = v.id) AND rs.name IS NOT NULL)
            FROM routing.vertices v, osm.places p
            WHERE v.id = %s AND p.name = %s AND p.kind = 'townhall'"""
Q_REACH = """CREATE TEMP TABLE reach AS
             SELECT r.edge_id,r.travel_direction,r.start_fraction,r.end_fraction,
                    r.seconds_from,r.seconds_to,r.meters,r.geom,rs.highway,rs.name,rs.ref
             FROM routing.reachable_edges(ARRAY[%s]::bigint[],%s) r
             JOIN osm.road_segments rs ON rs.id = r.edge_id"""
# Time grows linearly along a piece (one speed per edge), so the fraction of a
# piece reached at time t is (t - seconds_from) / (seconds_to - seconds_from).
Q_BANDS = """CREATE TEMP TABLE band_pieces AS
    WITH b(band,lo,hi) AS (VALUES {values}),
    f AS (
        SELECT r.edge_id,r.travel_direction,r.highway,r.name,b.band,r.meters,r.geom,
               greatest(0::float8,least(1::float8,(b.lo - r.seconds_from) / (r.seconds_to - r.seconds_from))) AS a,
               greatest(0::float8,least(1::float8,(b.hi - r.seconds_from) / (r.seconds_to - r.seconds_from))) AS z
        FROM reach r CROSS JOIN b
        WHERE r.seconds_to > r.seconds_from)
    SELECT edge_id,travel_direction,highway,name,band,a,z,meters * (z - a) AS meters,
           ST_LineSubstring(geom::geography,a,z)::geometry AS geom
    FROM f WHERE z > a"""
Q_BAND_LENGTH = "SELECT band,sum(meters),count(*) FROM band_pieces GROUP BY band ORDER BY band"
Q_TOTAL = "SELECT sum(meters),count(*),count(*) FILTER (WHERE start_fraction > 0 OR end_fraction < 1) FROM reach"
Q_BUDGET_TOTAL = "SELECT coalesce(sum(meters),0) FROM routing.reachable_edges(ARRAY[%s]::bigint[],%s)"
# Reached road inside and outside the City of Dallas limits (osm.boundaries, CITY_WIKIDATA), measured the way
# figures 02 and 05 measure in-city road: a piece covered by the city polygon (its limit line included) keeps
# its stored meters, a piece crossing the limit is clipped and its in-city part measured on the geography;
# outside = total - inside, so holes in the polygon (enclaves) count as outside. The last column guards the
# CROSS JOIN against a second boundary row.
Q_CITY_SPLIT = """WITH c AS (SELECT geom FROM osm.boundaries WHERE wikidata = %s),
    p AS (SELECT r.meters,r.geom,c.geom AS cg,ST_CoveredBy(r.geom,c.geom) AS covered,
                 ST_Intersects(r.geom,c.geom) AS touches
          FROM reach r CROSS JOIN c)
    SELECT sum(meters),
           sum(CASE WHEN covered THEN meters
                    WHEN touches THEN ST_Length(ST_CollectionExtract(ST_Intersection(geom,cg),2)::geography)
                    ELSE 0 END),
           count(*) FILTER (WHERE touches AND NOT covered),count(*) FILTER (WHERE NOT touches),
           (SELECT count(*) FROM c)
    FROM p"""
# The usual shortcut: keep an edge only if both of its end vertices are reached
# within the budget, and count it at full length.
Q_WHOLE_EDGES = """WITH n AS (SELECT vertex_id FROM routing.reachable_nodes(%s,%s))
                   SELECT coalesce(sum(e.length_m),0),count(*) FROM routing.edges e
                   WHERE e.source IN (SELECT vertex_id FROM n) AND e.target IN (SELECT vertex_id FROM n)"""
# Where the two methods differ at the full budget: pieces on edges with only one
# end reached (missed by the shortcut) and edge middles the budget does not
# reach although both ends are reached (counted by the shortcut).
Q_WHOLE_SPLIT = """WITH n AS (SELECT vertex_id FROM routing.reachable_nodes(%s,%s)),
    r AS (SELECT edge_id,sum(meters) AS m FROM reach GROUP BY edge_id),
    e AS (SELECT e.id,e.length_m,(e.source IN (SELECT vertex_id FROM n) AND e.target IN (SELECT vertex_id FROM n)) AS both_ends
          FROM routing.edges e)
    SELECT e.both_ends,count(*),coalesce(sum(r.m),0),
           coalesce(sum(e.length_m - coalesce(r.m,0)) FILTER (WHERE e.both_ends),0)
    FROM e LEFT JOIN r ON r.edge_id = e.id WHERE r.edge_id IS NOT NULL OR e.both_ends GROUP BY e.both_ends"""
# Farthest point of every piece from the origin (planar in UTM to pick the
# vertex, geodesic for the reported distance).
Q_FAR_BASE = """WITH o AS (SELECT geom AS g,ST_Transform(geom,{utm}) AS gu FROM routing.vertices WHERE id = %s),
           f AS (SELECT r.edge_id,r.highway,r.name,r.ref,r.seconds_to,
                        ST_Transform(ST_EndPoint(ST_LongestLine(o.gu,ST_Transform(r.geom,{utm}))),4326) AS pt
                 FROM reach r, o {where}),
           d AS (SELECT f.edge_id,f.highway,f.name,f.ref,f.seconds_to,
                        ST_Distance(f.pt::geography,o.g::geography) AS d,
                        degrees(ST_Azimuth(o.g::geography,f.pt::geography)) AS az,
                        ST_X(f.pt) AS lon,ST_Y(f.pt) AS lat
                 FROM f, o)"""
Q_FAR = Q_FAR_BASE.format(utm=UTM, where="") + " SELECT * FROM d ORDER BY d DESC,edge_id LIMIT 1"
# Farthest point per freeway (ref, or name where a ref is missing).
Q_TIPS = (Q_FAR_BASE.format(utm=UTM, where=f"WHERE r.highway IN {FREEWAY!r}")
          + " SELECT DISTINCT ON (coalesce(ref,name)) * FROM d ORDER BY coalesce(ref,name),d DESC,edge_id")
Q_EXTENT = f"""SELECT ST_XMin(b)-%s,ST_YMin(b)-%s,ST_XMax(b)+%s,ST_YMax(b)+%s
               FROM (SELECT ST_Extent(ST_Transform(geom,{UTM})) AS b FROM reach) s"""
# Inset candidates: a named two-way residential/tertiary edge, 250-800 m long,
# that the 4-minute run reaches as one piece from one end and cuts between 25 %
# and 75 % of its length, and whose whole length falls in the 2-4 and 4-6 min
# bands. Preference: reached from one end only within 8 min, nearly straight,
# cut nearest the middle, fewest other reached edges within 150 m.
Q_CUT = """CREATE TEMP TABLE cut AS
           SELECT r.* FROM routing.reachable_edges(ARRAY[%s]::bigint[],%s) r"""
Q_INSET = """WITH single AS (SELECT edge_id FROM cut GROUP BY edge_id HAVING count(*) = 1),
    c AS (
        SELECT k.edge_id,k.travel_direction,k.seconds_from,k.seconds_to,k.meters,e.length_m,
               k.meters / e.length_m AS frac,rs.name,rs.highway,rs.speed_kph,rs.speed_source,e.geom
        FROM cut k JOIN single s ON s.edge_id = k.edge_id
        JOIN routing.edges e ON e.id = k.edge_id JOIN osm.road_segments rs ON rs.id = k.edge_id
        WHERE rs.highway IN ('residential','tertiary') AND rs.name IS NOT NULL AND rs.one_way = 'B'
          AND e.length_m BETWEEN 250 AND 800 AND k.meters / e.length_m BETWEEN 0.25 AND 0.75),
    t AS (SELECT r.edge_id,min(r.seconds_from) AS tmin,max(r.seconds_to) AS tmax,count(*) AS pieces
          FROM reach r JOIN c ON c.edge_id = r.edge_id GROUP BY r.edge_id)
    SELECT c.edge_id,c.name,c.highway,c.length_m,c.meters,c.frac,c.travel_direction,c.seconds_from,
           t.tmin,t.tmax,t.pieces,c.speed_kph,c.speed_source,
           (SELECT count(DISTINCT r2.edge_id) FROM reach r2
            WHERE r2.edge_id <> c.edge_id AND r2.geom && ST_Expand(c.geom,0.004)
              AND ST_DWithin(r2.geom::geography,c.geom::geography,150)) AS near_reached,
           ST_Length(c.geom::geography) / ST_Distance(ST_StartPoint(c.geom)::geography,ST_EndPoint(c.geom)::geography)
               AS sinuosity
    FROM c JOIN t ON t.edge_id = c.edge_id
    WHERE t.tmin >= %s AND t.tmax <= %s
    ORDER BY (t.pieces <> 1),(ST_Length(c.geom::geography) / ST_Distance(ST_StartPoint(c.geom)::geography,
              ST_EndPoint(c.geom)::geography) > 1.05),abs(c.frac - 0.5),near_reached,c.edge_id"""
Q_INSET_ENDS = """SELECT b.band,{xy_start},{xy_end},b.meters FROM band_pieces b
                  WHERE b.edge_id = %s AND b.band IN (2,3) ORDER BY b.band"""
# Streets meeting the inset block at its first and last vertex (orientation only).
Q_END_STREETS = """SELECT e.source,e.target,
    (SELECT string_agg(DISTINCT rs.name,' / ') FROM routing.edges x JOIN osm.road_segments rs ON rs.id = x.id
     WHERE x.id <> e.id AND (x.source = e.source OR x.target = e.source) AND rs.name IS DISTINCT FROM %s),
    (SELECT string_agg(DISTINCT rs.name,' / ') FROM routing.edges x JOIN osm.road_segments rs ON rs.id = x.id
     WHERE x.id <> e.id AND (x.source = e.target OR x.target = e.target) AND rs.name IS DISTINCT FROM %s)
    FROM routing.edges e WHERE e.id = %s"""


# ---------------------------------------------------------------------------
# Label placement: score candidate boxes by the colored road they would cover
# ---------------------------------------------------------------------------
class Placer:
    def __init__(self, cur, frame: kit.Frame, reserved: list[tuple[float, float, float, float]]):
        self.cur, self.frame = cur, frame
        self.taken = list(reserved)

    def cost(self, boxes, pad: float = 2) -> list[float]:
        """Length (px) of reached road inside each pixel box (x0, y0, x1, y1), grown by pad px."""
        if not boxes:
            return []
        f = self.frame
        values = ",".join(f"({i},{x0 - pad!r},{y0 - pad!r},{x1 + pad!r},{y1 + pad!r})"
                          for i, (x0, y0, x1, y1) in enumerate(boxes))
        self.cur.execute(f"""
            WITH c(id,x0,y0,x1,y1) AS (VALUES {values}),
            b AS (SELECT id,ST_MakeEnvelope((x0 - {f.tx!r}) / {f.s!r},({f.ty!r} - y1) / {f.s!r},
                                            (x1 - {f.tx!r}) / {f.s!r},({f.ty!r} - y0) / {f.s!r},{UTM}) AS g FROM c)
            SELECT b.id,coalesce(sum(ST_Length(ST_Intersection(o.gu,b.g))),0) * {f.s!r}
            FROM b LEFT JOIN occ o ON o.gu && b.g GROUP BY b.id ORDER BY b.id""")
        return [r[1] for r in self.cur.fetchall()]

    def free(self, box, gap: float = 4) -> bool:
        x0, y0, x1, y1 = box
        if x0 < 6 or y0 < 6 or x1 > self.frame.width - 6 or y1 > self.frame.height - 6:
            return False
        return all(x1 + gap <= a0 or a1 + gap <= x0 or y1 + gap <= b0 or b1 + gap <= y0
                   for a0, b0, a1, b1 in self.taken)

    def place(self, anchors, w: float, h: float, radii, n_angles: int = 24, dist_weight: float = 0.5,
              clear: float = 3.0, gap: float = 4):
        """Box of size w x h near an anchor: the closest one covering at most `clear` px of colored road;
        failing that, the lowest cost + dist_weight * distance. Returns (box, cost, anchor) or None."""
        candidates = []
        for ax, ay in anchors:
            for r in radii:
                for k in range(n_angles if r else 1):
                    ang = 2 * math.pi * k / n_angles
                    cx, cy = ax + r * math.cos(ang), ay + r * math.sin(ang)
                    box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                    if self.free(box, gap):
                        candidates.append((box, r, (ax, ay)))
        if not candidates:
            return None
        costs = self.cost([c[0] for c in candidates])
        empty = [i for i in range(len(candidates)) if costs[i] <= clear]
        if empty:
            best = min(empty, key=lambda i: (candidates[i][1], costs[i]))
        else:
            best = min(range(len(candidates)), key=lambda i: costs[i] + dist_weight * candidates[i][1])
        box, _, anchor = candidates[best]
        return box, costs[best], anchor

    def take(self, box) -> None:
        self.taken.append(box)


def leader(ax: float, ay: float, box, color: str, gap: float = 5) -> str:
    """Thin line from an anchor to the nearest point of a box (omitted when they touch)."""
    x0, y0, x1, y1 = box
    nx, ny = min(max(ax, x0), x1), min(max(ay, y0), y1)
    d = math.hypot(nx - ax, ny - ay)
    if d < gap + 2:
        return ""
    sx, sy = ax + (nx - ax) * gap / d, ay + (ny - ay) * gap / d
    line = f'x1="{sx:.1f}" y1="{sy:.1f}" x2="{nx:.1f}" y2="{ny:.1f}" stroke-linecap="round"'
    return (f'<line {line} stroke="#fff" stroke-width="3" stroke-opacity="0.85"/>'
            f'<line {line} stroke="{color}" stroke-width="1.1"/>')


def text_w(text: str, size: float, bold: bool = False, tracking: float = 0.0) -> float:
    """Rough Segoe UI advance width; generous so boxes never undershoot. Digits are tabular (all as wide
    as a 0), so a '1' is not narrow."""
    narrow = sum(text.count(c) for c in " .,:;'iljtfrI·")
    wide = sum(text.count(c) for c in "MWmw")
    digits = sum(c.isdigit() for c in text)
    per = 0.56 if bold else 0.53
    return (size * (per * (len(text) - narrow - wide - digits) + 0.3 * narrow + 0.85 * wide + 0.58 * digits)
            + tracking * size * len(text))


def box_at(ax: float, ay: float, ang: float, dist: float, w: float, h: float):
    """The w x h box, centered on the ray from (ax, ay) at angle ang (screen radians), whose nearest point
    lies dist px from (ax, ay). The distance grows monotonically along the ray, so bisect."""
    ux, uy = math.cos(ang), math.sin(ang)
    lo, hi = 0.0, dist + w + h
    for _ in range(40):
        t = (lo + hi) / 2
        gx = max(abs(ux * t) - w / 2, 0.0)
        gy = max(abs(uy * t) - h / 2, 0.0)
        if math.hypot(gx, gy) < dist:
            lo = t
        else:
            hi = t
    cx, cy = ax + ux * hi, ay + uy * hi
    return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def box_gap(ax: float, ay: float, box) -> float:
    """Distance (px) from a point to the nearest point of a box."""
    x0, y0, x1, y1 = box
    return math.hypot(min(max(ax, x0), x1) - ax, min(max(ay, y0), y1) - ay)


def two_lines(name: str) -> list[str]:
    """Split a name at the word break that makes its longer line shortest."""
    words = name.split()
    splits = [[" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))]
    return min(splits, key=lambda s: max(text_w(x, 14, bold=True) for x in s)) if splits else [name]


def overlaps(a, b, gap: float = 0.0) -> bool:
    return not (a[2] + gap <= b[0] or b[2] + gap <= a[0] or a[3] + gap <= b[1] or b[3] + gap <= a[1])


def road_px(cur, frame: kit.Frame, boxes, exclude_edge: int, pad: float = 3.0) -> list[float]:
    """Length (px) of drawn street lines (osm.road_segments except one edge) inside each pixel box of a
    frame, grown by pad px: the inset's collision test for its labels and scale bar."""
    if not boxes:
        return []
    f = frame
    values = ",".join(f"({i},{x0 - pad!r},{y0 - pad!r},{x1 + pad!r},{y1 + pad!r})"
                      for i, (x0, y0, x1, y1) in enumerate(boxes))
    cur.execute(f"""
        WITH c(id,x0,y0,x1,y1) AS (VALUES {values}),
        b AS (SELECT id,ST_MakeEnvelope((x0 - {f.tx!r}) / {f.s!r},({f.ty!r} - y1) / {f.s!r},
                                        (x1 - {f.tx!r}) / {f.s!r},({f.ty!r} - y0) / {f.s!r},{UTM}) AS g FROM c),
        b4 AS (SELECT id,g,ST_Transform(g,4326) AS g4 FROM b)
        SELECT b4.id,coalesce(sum(ST_Length(ST_Intersection(ST_Transform(rs.geom,{UTM}),b4.g))),0) * {f.s!r}
        FROM b4 LEFT JOIN osm.road_segments rs ON rs.geom && b4.g4 AND rs.id <> %s
        GROUP BY b4.id ORDER BY b4.id""", (exclude_edge,))
    return [r[1] for r in cur.fetchall()]


STEPS: dict = {}


def lap(name: str, since: list) -> None:
    """Record seconds spent in a step (for the JSON) and restart the clock."""
    now = time.time()
    STEPS[name] = round(now - since[0], 1)
    since[0] = now


def main() -> None:
    started = time.time()
    clock = [started]
    conn = kit.connect(readonly=False)      # session temp tables only; nothing permanent is written
    cur = conn.cursor()

    # ---------------------------------------------------------------- origin
    v = fetch(cur, Q_ORIGIN, (SNAP_M, ORIGIN_PLACE))[0][0]
    snap_m, origin_streets = fetch(cur, Q_SNAP, (v, ORIGIN_PLACE))[0]
    record("origin_snap_m", snap_m, ft(snap_m), Q_SNAP, (v, ORIGIN_PLACE))
    SUMMARY["names"]["origin"] = {"place": ORIGIN_PLACE, "vertex_id_this_build": v,
                                  "streets_at_vertex": origin_streets, "sql": " ".join(Q_ORIGIN.split()),
                                  "params": [SNAP_M, ORIGIN_PLACE]}

    lap("origin", clock)

    # ---------------------------------------------------------------- reach and bands
    cur.execute(Q_REACH, (v, BUDGET_S))
    lap("reachable_edges_480s", clock)
    total_m, n_pieces, n_partial = fetch(cur, Q_TOTAL)[0]
    band_values = ",".join(f"({b},{lo},{hi})" for b, lo, hi in BANDS)
    q_bands = Q_BANDS.format(values=band_values)
    cur.execute(q_bands)
    band_m = {b: m for b, m, _ in fetch(cur, Q_BAND_LENGTH)}
    cumulative, running = {}, 0.0
    for b, lo, hi in BANDS:
        running += band_m.get(b, 0.0)
        cumulative[hi] = running
    record("total_8min_m", total_m, mi(total_m), Q_TOTAL)
    SUMMARY["checks"]["pieces"] = {"pieces": n_pieces, "partial_pieces": n_partial}
    for b, lo, hi in BANDS:
        record(f"band_{lo // 60}_{hi // 60}_min_m", band_m.get(b, 0.0), mi(band_m.get(b, 0.0)),
               q_bands + "; " + Q_BAND_LENGTH)
        record(f"cumulative_{hi // 60}_min_m", cumulative[hi], mi(cumulative[hi]),
               "running sum of band meters (band_*), cross-checked against " + Q_BUDGET_TOTAL, (v, hi))

    lap("band_split", clock)

    # Cross-check: the band split equals separate reachable_edges runs per budget;
    # and what counting only whole edges with both ends reached would give.
    whole = {}
    for b, lo, hi in BANDS:
        separate = fetch(cur, Q_BUDGET_TOTAL, (v, hi))[0][0]
        whole_m, whole_n = fetch(cur, Q_WHOLE_EDGES, (v, hi))[0]
        whole[hi] = whole_m
        shortfall = 100 * (cumulative[hi] - whole_m) / cumulative[hi]
        SUMMARY["checks"][f"budget_{hi}s"] = {
            "band_split_cumulative_m": cumulative[hi], "separate_reachable_edges_m": separate,
            "difference_m": cumulative[hi] - separate, "whole_edges_both_ends_m": whole_m,
            "whole_edges_count": whole_n, "whole_edges_shortfall_pct": shortfall}
        # only the 8-minute whole-edge total is shown, in side-panel prose
        record(f"whole_edges_{hi // 60}_min_m", whole_m, mi(whole_m, "miles" if hi == BUDGET_S else "mi"),
               Q_WHOLE_EDGES, (v, hi))
        record(f"whole_edges_shortfall_{hi // 60}_min_pct", shortfall, f"{shortfall:.1f}%",
               "100 * (partial-edge total - whole-edge total) / partial-edge total; totals as above", (v, hi))
        if abs(cumulative[hi] - separate) > 1.0:
            raise SystemExit(f"band split {cumulative[hi]:.1f} m differs from a separate {hi} s run {separate:.1f} m")
    split = {row[0]: row[1:] for row in fetch(cur, Q_WHOLE_SPLIT, (v, BUDGET_S))}
    SUMMARY["checks"]["whole_vs_partial_8min"] = {
        "edges_one_end_reached": split[False][0], "their_partial_pieces_m": split[False][1],
        "edges_both_ends_reached": split[True][0], "partial_m_on_those": split[True][1],
        "unreached_middles_counted_by_whole_edges_m": split[True][2],
        "sql": " ".join(Q_WHOLE_SPLIT.split()), "params": [v, BUDGET_S]}

    lap("cross_checks_and_whole_edges", clock)

    # The 8-minute total includes road beyond the city limits, while figures 02 and 05 count in-city road
    # only; the chart notes the outside part so the two totals are not divided into each other.
    split_total_m, inside_m, n_crossing, n_beyond, n_city = fetch(cur, Q_CITY_SPLIT, (CITY_WIKIDATA,))[0]
    if n_city != 1 or abs(split_total_m - cumulative[480]) > 1.0:
        raise SystemExit(f"city split: {n_city} boundary rows, total {split_total_m:.1f} m vs {cumulative[480]:.1f} m")
    outside_m = split_total_m - inside_m
    record("outside_city_8min_m", outside_m, mi(outside_m, "miles"), Q_CITY_SPLIT, (CITY_WIKIDATA,))
    record("inside_city_8min_m", inside_m, None, Q_CITY_SPLIT, (CITY_WIKIDATA,))
    SUMMARY["checks"]["city_limits_8min"] = {
        "total_m": split_total_m, "inside_m": inside_m, "outside_m": outside_m,
        "pieces_crossing_limit": n_crossing, "pieces_entirely_outside": n_beyond,
        "rule": "inside = stored meters of pieces covered by the city polygon + geodesic length of the in-city "
                "part of pieces crossing the limit (figures 02 and 05 measure in-city road the same way); "
                "outside = total - inside"}

    lap("city_limits", clock)

    # ---------------------------------------------------------------- farthest points
    far = fetch(cur, Q_FAR, (v,))[0]
    tips = sorted(fetch(cur, Q_TIPS, (v,)), key=lambda r: -r[5])
    tip1 = tips[0]
    tip2 = next(t for t in tips[1:] if abs((t[6] - tip1[6] + 180) % 360 - 180) >= 90)
    record("farthest_m", far[5], mi(far[5]), Q_FAR, (v,))
    SUMMARY["names"]["farthest"] = {"edge_id": far[0], "highway": far[1], "name": far[2], "ref": far[3],
                                    "bearing_deg": far[6], "lon": far[7], "lat": far[8],
                                    "seconds_at_piece_end": far[4]}
    SUMMARY["checks"]["freeway_tips"] = [
        {"edge_id": t[0], "name": t[2], "ref": t[3], "distance_m": t[5], "bearing_deg": t[6]} for t in tips]
    for i, t in enumerate((tip1, tip2), 1):
        record(f"callout_tip{i}_m", t[5], mi(t[5]),
               Q_TIPS + " -- callout 1 = farthest freeway tip; callout 2 = farthest tip at least 90 deg away", (v,))
        SUMMARY["names"][f"callout_tip{i}"] = {"edge_id": t[0], "name": t[2], "ref": t[3], "bearing_deg": t[6]}

    lap("farthest_points", clock)

    # ---------------------------------------------------------------- inset edge
    cur.execute(Q_CUT, (v, CUT_S))
    cands = fetch(cur, Q_INSET, (CUT_S - 120, CUT_S + 120))
    if not cands:
        raise SystemExit("no clean partial-edge example found")
    SUMMARY["checks"]["inset_candidates"] = [
        {"edge_id": c[0], "name": c[1], "length_m": c[3], "reached_by_4min_m": c[4], "fraction": c[5],
         "pieces_8min": c[10], "reached_edges_within_150m": c[13], "sinuosity": c[14]} for c in cands]
    (e_id, e_name, e_hw, e_len, e_reached, e_frac, e_dir, _e_t0, e_tmin, e_tmax, e_pieces, e_kph, e_speed_src,
     e_near, _e_sin) = cands[0]
    q_inset = Q_CUT + "; " + Q_INSET
    # both shown in side-panel prose, in whole feet
    record("inset_block_m", e_len, ft(e_len, "feet"), q_inset, (v, CUT_S, CUT_S - 120, CUT_S + 120))
    record("inset_reached_m", e_reached, ft(e_reached, "feet"), q_inset, (v, CUT_S, CUT_S - 120, CUT_S + 120))
    record("inset_enter_s", e_tmin, kit.minutes(e_tmin), "SELECT min(seconds_from) FROM reach WHERE edge_id = %s",
           (e_id,))
    record("inset_cut_s", CUT_S, kit.minutes(CUT_S), "budget of the 4-minute run (" + " ".join(Q_CUT.split()) + ")",
           (v, CUT_S))
    record("inset_exit_s", e_tmax, kit.minutes(e_tmax), "SELECT max(seconds_to) FROM reach WHERE edge_id = %s",
           (e_id,))
    _src_v, _tgt_v, src_streets, tgt_streets = fetch(cur, Q_END_STREETS, (e_name, e_name, e_id))[0]
    SUMMARY["names"]["inset_edge"] = {"edge_id": e_id, "name": e_name, "highway": e_hw, "travel_direction": e_dir,
                                      "speed_kph": e_kph, "speed_source": e_speed_src, "cut_fraction": e_frac,
                                      "pieces_in_8min_run": e_pieces, "reached_edges_within_150m": e_near,
                                      "streets_at_source_end": src_streets, "streets_at_target_end": tgt_streets}

    lap("inset_search", clock)

    # ---------------------------------------------------------------- map frame and layers
    x0, y0, x1, y1 = fetch(cur, Q_EXTENT, (MARGIN_M,) * 4)[0]
    frame = fit_utm(x0, y0, x1, y1, MAP_W, MAP_H)
    env = frame.envelope_sql()
    water = kit.path_layer(cur, frame, f"FROM osm.water WHERE kind = 'water' AND ST_Intersects(geom,{env}) "
                           "AND GeometryType(geom) IN ('POLYGON','MULTIPOLYGON')", fill=P["water"], stroke="none")
    creeks = kit.path_layer(cur, frame, f"FROM osm.water WHERE kind = 'river' AND name IS DISTINCT FROM %s "
                            f"AND ST_Intersects(geom,{env})", (RIVER,), stroke=P["water_line"], stroke_width=0.8)
    river = kit.path_layer(cur, frame, f"FROM osm.water WHERE kind = 'river' AND name = %s "
                           f"AND ST_Intersects(geom,{env})", (RIVER,), stroke=P["water_line"], stroke_width=2.2)
    city = kit.path_layer(cur, frame, "FROM (SELECT ST_Boundary(geom) AS geom FROM osm.boundaries "
                          "WHERE wikidata = %s) b", (CITY_WIKIDATA,), stroke=P["boundary"], stroke_width=0.9,
                          stroke_opacity=0.3)
    major = ("motorway", "trunk", "primary", "motorway_link", "trunk_link")
    base_minor = kit.path_layer(cur, frame, f"FROM osm.road_segments WHERE highway NOT IN {major!r} "
                                f"AND ST_Intersects(geom,{env})", stroke=P["road"], stroke_width=0.55)
    base_major = kit.path_layer(cur, frame, f"FROM osm.road_segments WHERE highway IN {major!r} "
                                f"AND ST_Intersects(geom,{env})", stroke=P["road_major"], stroke_width=0.8)
    reach_layers = []
    for freeway in (False, True):
        cond = f"highway {'' if freeway else 'NOT '}IN {FREEWAY!r}"
        for b, lo, hi in reversed(BANDS):
            reach_layers.append(kit.path_layer(
                cur, frame, f"FROM band_pieces WHERE band = %s AND {cond} AND GeometryType(geom) = 'LINESTRING'",
                (b,), stroke=P["bands"][b - 1], stroke_width=2.8 if freeway else 1.5))

    lap("map_layers", clock)

    # ---------------------------------------------------------------- anchors in map pixels
    def xy(sql: str, params=()) -> tuple[float, float]:
        return fetch(cur, sql, params)[0]

    ox, oy = xy(f"SELECT {frame.xy_sql('geom')} FROM routing.vertices WHERE id = %s", (v,))
    t1 = xy(f"SELECT {frame.xy_sql('g')} FROM (SELECT ST_SetSRID(ST_MakePoint(%s,%s),4326) AS g) s",
            (tip1[7], tip1[8]))
    t2 = xy(f"SELECT {frame.xy_sql('g')} FROM (SELECT ST_SetSRID(ST_MakePoint(%s,%s),4326) AS g) s",
            (tip2[7], tip2[8]))
    lx, ly = xy(f"SELECT {frame.xy_sql('ST_LineInterpolatePoint(geom,0.5)')} FROM routing.edges WHERE id = %s",
                (e_id,))

    # occupancy table for label placement (reached pieces in UTM, indexed)
    cur.execute(f"""CREATE TEMP TABLE occ AS SELECT ST_Transform(geom,{UTM}) AS gu FROM band_pieces
                    WHERE GeometryType(geom) = 'LINESTRING';
                    CREATE INDEX ON occ USING gist (gu); ANALYZE occ;""")
    reserved = [(0, MAP_H - 76, 160, MAP_H), (MAP_W - 200, MAP_H - 24, MAP_W, MAP_H),   # scale bar, attribution
                (ox - 8, oy - 8, ox + 8, oy + 8), (lx - 9, ly - 9, lx + 9, ly + 9),
                (t1[0] - 6, t1[1] - 6, t1[0] + 6, t1[1] + 6), (t2[0] - 6, t2[1] - 6, t2[0] + 6, t2[1] + 6)]
    placer = Placer(cur, frame, reserved)
    ring = [0, 10, 20, 30, 42, 56, 72, 90, 110, 135, 160]

    callouts, svg_marks, place_html = [], [], []
    placements = {}

    # 1. origin label first. No spot near the start is free of colored road (the dense 0-4 min grid), so
    #    instead of an empty spot far away it gets a compact white chip ORIGIN_GAPS px from the marker, on one
    #    or two lines, at the position that hides the least colored road (ties: closest), with a short leader.
    shapes = {"one line": [ORIGIN_PLACE], "two lines": two_lines(ORIGIN_PLACE)}
    origin_cands = []
    for shape, lines in shapes.items():
        w_o = max(text_w(line, 14, bold=True) for line in lines) + 18
        h_o = 19 * len(lines) + 8
        for k in range(72):
            for d in ORIGIN_GAPS:
                box = box_at(ox, oy, 2 * math.pi * k / 72, d, w_o, h_o)
                if placer.free(box):
                    origin_cands.append((box, d, shape, lines, w_o))
    origin_costs = placer.cost([c[0] for c in origin_cands])
    best = min(range(len(origin_cands)), key=lambda i: (round(origin_costs[i]), origin_cands[i][1]))
    box, _gap, shape, lines, w_o = origin_cands[best]
    placer.take(box)
    placements["origin"] = {
        "box": [round(c, 1) for c in box], "shape": shape, "gap_px": round(box_gap(ox, oy, box), 1),
        "colored_px_covered": round(origin_costs[best], 1), "candidates": len(origin_cands),
        "least_covered_by_shape": {s: round(min(c for c, o in zip(origin_costs, origin_cands) if o[2] == s), 1)
                                   for s in shapes},
        "rule": f"white chip {ORIGIN_GAPS[0]}-{ORIGIN_GAPS[-1]} px from the marker, least colored road covered"}
    callouts.append(f'<div class="callout origin" style="left:{box[0]:.0f}px;top:{box[1]:.0f}px;width:{w_o:.0f}px">'
                    f'<b>{"<br>".join(kit.esc(line) for line in lines)}</b></div>')
    svg_marks.append(leader(ox, oy, box, P["ink"], gap=8))

    # 2. orientation labels: lake, river, places
    def put_label(name: str, anchors, radii, max_cost=None) -> bool:
        w, h = text_w(name.upper(), 12.5, bold=True, tracking=0.04) + 8, 18
        found = placer.place(anchors, w, h, radii, dist_weight=0.6)
        if not found or (max_cost is not None and found[1] > max_cost):
            placements[name] = {"dropped": True, "colored_px_covered": round(found[1], 1) if found else None}
            return False
        box, cost, _ = found
        placer.take(box)
        placements[name] = {"box": [round(c, 1) for c in box], "colored_px_covered": round(cost, 1)}
        place_html.append(f'<div class="place" style="left:{(box[0] + box[2]) / 2:.0f}px;'
                          f'top:{(box[1] + box[3]) / 2:.0f}px">{kit.esc(name)}</div>')
        return True

    lake = fetch(cur, f"""SELECT {frame.xy_sql('ST_PointOnSurface(geom)')} FROM osm.water
                          WHERE name = %s AND kind = 'water' ORDER BY ST_Area(geom) DESC LIMIT 1""", (LAKE,))
    put_label(LAKE, lake, [0, 8, 16])
    # river (the empty stretch nearest the start) and places
    river_pts = fetch(cur, f"""SELECT {frame.xy_sql('ST_LineInterpolatePoint(g,f)')} FROM
        (SELECT (ST_Dump(ST_LineMerge(ST_Collect(ST_Intersection(geom,{env}))))).geom AS g FROM osm.water
         WHERE kind = 'river' AND name = %s AND ST_Intersects(geom,{env})) s,
        generate_series(0.02,0.98,0.02) f WHERE GeometryType(g) = 'LINESTRING'""", (RIVER,))
    river_pts.sort(key=lambda q: math.hypot(q[0] - ox, q[1] - oy))      # ties go to the stretch nearest the start
    put_label(RIVER, river_pts, [0, 6])
    placed = 0
    for name in PLACES:
        if placed == MAX_PLACES:
            break
        pts = fetch(cur, f"SELECT {frame.xy_sql('ST_PointOnSurface(geom)')} FROM osm.places WHERE name = %s "
                    "ORDER BY osm_id LIMIT 1", (name,))
        if pts and put_label(name, pts, [0, 8, 16, 24, 32, 40], max_cost=PLACE_MAX_COST):
            placed += 1

    # 3. callouts at the two freeway tips (14 px text, two lines, padding 6/9)
    for key, t, (tx_, ty_), first in (("tip1", tip1, t1, True), ("tip2", tip2, t2, False)):
        head = " · ".join(x for x in (t[3], t[2]) if x)
        dist = shown(f"map callout, {head}: straight-line distance from the start", t[5], mi(t[5]))
        tail = f"{dist} straight line" + (", farthest point" if first else "")
        w = max(text_w(head, 14, bold=True), text_w(tail, 14)) + 22
        h = 2 * 19 + 12
        found = placer.place([(tx_, ty_)], w, h, [r for r in ring if r >= 40] + [180, 200], dist_weight=0.35)
        box, cost, _ = found
        placer.take(box)
        placements[key] = {"box": [round(c, 1) for c in box], "colored_px_covered": round(cost, 1)}
        callouts.append(f'<div class="callout" style="left:{box[0]:.0f}px;top:{box[1]:.0f}px;width:{w:.0f}px">'
                        f'<b>{kit.esc(head)}</b><br>{kit.esc(tail)}</div>')
        svg_marks.append(leader(tx_, ty_, box, P["ink"], gap=4))
    lap("label_placement", clock)
    SUMMARY["checks"]["label_placement"] = placements
    SUMMARY["names"]["place_labels"] = [k for k, p in placements.items()
                                        if k not in ("tip1", "tip2", "origin") and not p.get("dropped")]

    marks = (f'<rect x="{lx - 7:.1f}" y="{ly - 7:.1f}" width="14" height="14" fill="none" stroke="{P["ink"]}" '
             f'stroke-width="1.3"/>' + "".join(svg_marks)
             + f'<circle cx="{ox:.1f}" cy="{oy:.1f}" r="5.5" fill="{P["ink"]}" stroke="#fff" stroke-width="2"/>'
             + "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#fff" stroke="{P["ink"]}" '
                       f'stroke-width="1.5"/>' for x, y in (t1, t2)))
    # one US bar from kit.scale_bar; read its label and drawn width back to record it and check its size
    map_bar_html = kit.scale_bar(frame)
    bar = re.search(r'width:([\d.]+)px;.*margin-top:2px">([^<]+)</div>', map_bar_html)
    map_bar_px, map_bar_label = float(bar.group(1)), bar.group(2)
    map_bar_m = bar_label_meters(map_bar_label)
    if abs(map_bar_m * frame.s - map_bar_px) > 0.06:
        raise SystemExit(f"map scale bar '{map_bar_label}' drawn {map_bar_px} px, expected {map_bar_m * frame.s:.2f}")
    shown("map scale bar", map_bar_m, map_bar_label)
    map_html = (kit.svg(frame, water, creeks, river, base_minor, base_major, city, *reach_layers, extra=marks)
                + "".join(place_html) + "".join(callouts) + map_bar_html
                + f'<div class="attribution">{kit.esc(ATTRIBUTION)}</div>')

    # ---------------------------------------------------------------- inset
    bx0, by0, bx1, by1 = fetch(cur, f"""SELECT ST_XMin(b),ST_YMin(b),ST_XMax(b),ST_YMax(b) FROM
        (SELECT ST_Transform(geom,{UTM})::box2d AS b FROM routing.edges WHERE id = %s) s""", (e_id,))[0]
    cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
    half_w = max((bx1 - bx0) / 0.52, (by1 - by0) / 0.62 * INSET_W / INSET_H) / 2
    half_h = half_w * INSET_H / INSET_W
    iframe = fit_utm(cx - half_w, cy - half_h, cx + half_w, cy + half_h, INSET_W, INSET_H)
    ienv = iframe.envelope_sql()
    i_base = kit.path_layer(cur, iframe, f"FROM osm.road_segments WHERE id <> %s AND ST_Intersects(geom,{ienv})",
                            (e_id,), simplify_px=0, stroke=P["road_major"], stroke_width=1.3)
    i_reached = kit.path_layer(cur, iframe, "FROM band_pieces WHERE edge_id = %s AND band = 2", (e_id,),
                               simplify_px=0, stroke=P["bands"][1], stroke_width=7)
    i_rest = kit.path_layer(cur, iframe, "FROM band_pieces WHERE edge_id = %s AND band = 3", (e_id,),
                            simplify_px=0, stroke=P["bands"][2], stroke_width=7)
    ends = fetch(cur, Q_INSET_ENDS.format(xy_start=iframe.xy_sql("ST_StartPoint(b.geom)"),
                                          xy_end=iframe.xy_sql("ST_EndPoint(b.geom)")), (e_id,))
    (_, sx, sy, kx, ky, m_reached), (_, _kx2, _ky2, ex, ey, m_rest) = ends
    record("inset_rest_m", m_rest, None, Q_INSET_ENDS, (e_id,))
    inset_marks, inset_layout = _inset_marks(cur, iframe, e_id, sx, sy, kx, ky, ex, ey, e_name, e_tmin, e_tmax)
    inset_html = kit.svg(iframe, i_base, i_rest, i_reached, extra=inset_marks)
    inset_bar_m, inset_bar_label, inset_scale_html, scale_layout = _inset_scale(cur, iframe, e_id,
                                                                                inset_layout["avoid"])
    shown("inset scale bar", inset_bar_m, inset_bar_label)
    inset_credit_html, credit_layout = _inset_attribution(cur, iframe, e_id, inset_layout["avoid"],
                                                          scale_layout["box"])
    SUMMARY["checks"]["inset_layout"] = {**inset_layout["labels"], "scale_bar": scale_layout,
                                         "attribution": credit_layout}

    # ---------------------------------------------------------------- copy
    # The 8-minute total is the same kit.miles value figure 06 reports as its open-bridge baseline.
    total_text = shown("title: road reached within 8 min", cumulative[480], mi(cumulative[480], "miles"))
    title = f"From {ORIGIN_PLACE}, 8 modeled minutes reach {total_text} of road"
    subtitle = ("Roads reachable from the network node nearest City Hall, colored by modeled free-flow drive "
                "time in 2-minute bands, partial blocks included.")
    SUMMARY["title"], SUMMARY["subtitle"] = title, subtitle
    if len(title) > 75 or len(subtitle) > 150:
        raise SystemExit(f"copy too long: title {len(title)}, subtitle {len(subtitle)}")

    snap_text = shown("key: start node's distance from Dallas City Hall", snap_m, ft(snap_m))
    chart_w, label_w, bar_w, row_h = 540, 98, 320, 28
    rows_svg = []
    for i, (b, lo, hi) in enumerate(BANDS):
        y = i * row_h
        x = label_w
        rows_svg.append(f'<text x="0" y="{y + 16}">Within {hi // 60} min</text>')
        for bb, _lo, _hi in BANDS[: i + 1]:
            w = bar_w * band_m[bb] / cumulative[480]
            rows_svg.append(f'<rect x="{x:.2f}" y="{y + 4}" width="{w:.2f}" height="15" fill="{P["bands"][bb - 1]}"/>')
            x += w
        row_text = shown(f"chart: road reached within {hi // 60} min", cumulative[hi], mi(cumulative[hi]))
        rows_svg.append(f'<text x="{x + 8:.1f}" y="{y + 16}" class="v">{row_text}</text>')
    # under the 8-minute bar and aligned with it: the part of its total beyond the city limits (a sentence,
    # so the unit is spelled out)
    outside_text = shown("chart note under the 8-minute bar: road reached within 8 min outside the City of "
                         "Dallas limits", outside_m, mi(outside_m, "miles"))
    note_y = (len(BANDS) - 1) * row_h + 4 + 15 + 15        # baseline 15 px below the last bar
    rows_svg.append(f'<text x="{label_w}" y="{note_y}" class="n">Includes {outside_text} outside the Dallas '
                    'city limits.</text>')
    chart_h = note_y + 5
    chart = (f'<svg width="{chart_w}" height="{chart_h}" viewBox="0 0 {chart_w} {chart_h}" '
             f'xmlns="http://www.w3.org/2000/svg" class="cum">{"".join(rows_svg)}</svg>')
    legend = "".join(f'<span><i style="border-color:{P["bands"][b - 1]}"></i>{lo // 60}–{hi // 60} min</span>'
                     for b, lo, hi in BANDS)
    shortfall8 = 100 * (cumulative[480] - whole[480]) / cumulative[480]
    shortfall2 = 100 * (cumulative[120] - whole[120]) / cumulative[120]
    far_road = " · ".join(x for x in (far[3], far[2]) if x)
    far_text = shown(f"side panel: farthest point reached, straight line, on {far_road}", far[5], mi(far[5]))
    # side-panel prose: units spelled out; both block lengths in whole feet
    reached_text = shown("inset note: length of the block reached at 4:00", e_reached, ft(e_reached, "feet"))
    block_text = shown("inset note: block length", e_len, ft(e_len, "feet"))
    whole_text = shown("inset note: whole edges with both ends reached, 8 min", whole[480],
                       mi(whole[480], "miles"))
    cuts = [str(hi // 60) for _b, _lo, hi in BANDS[:-1]]
    cuts_text = ", ".join(cuts[:-1]) + " and " + keep(f"{cuts[-1]} minutes")
    # sentences spell out "minutes"; names and number-unit pairs never break across a line end (keep)
    at_cut, at_budget = keep(f"{CUT_S // 60} minutes"), keep(f"{BUDGET_S // 60} minutes")
    at_first = keep(f"{BANDS[0][2] // 60} minutes")
    call = keep(f"routing.reachable_edges(ARRAY[v], {BUDGET_S})")
    side_html = f"""
<div class="block">
  <p class="label">Road reached from the start (modeled drive time)</p>
  <div class="bandkey">{legend}</div>
  <div class="startkey"><svg width="16" height="16" viewBox="0 0 16 16"><circle cx="8" cy="8" r="5.5"
  fill="{P["ink"]}" stroke="#fff" stroke-width="2"/></svg>Start: network node {keep(snap_text)} from
  {keep(ORIGIN_PLACE)}</div>
  {chart}
  <div class="stat far"><b>{far_text}</b><span>farthest point reached (straight line from the start),
  on {keep(far_road)}</span></div>
</div>
<div class="block">
  <p class="label">Partial edges: the budget runs out mid-block</p>
  <div class="inset" style="width:{INSET_W}px;height:{INSET_H}px">{inset_html}{inset_scale_html}{inset_credit_html}</div>
  <p class="note">At {at_cut}, time runs out <strong>{keep(reached_text)}</strong> into this block of
  {keep(e_name)} (□&nbsp;on the map), which is <strong>{keep(block_text)}</strong> long. Counting only whole edges
  with both ends reached gives {keep(whole_text)} at {at_budget}, {shortfall8:.1f}% less ({shortfall2:.1f}% less
  at {at_first}).</p>
</div>
<div class="block">
  <p class="label">How it's computed</p>
  <p class="note"><strong>{call}</strong> returns directed edge pieces, partial edges included, with modeled
  arrival times at both ends; v is the start node from routing.nearest_vertex. Pieces are split at {cuts_text}
  by linear interpolation. <span class="nw">Free-flow</span> speeds with no signals or traffic, so real drives
  would usually cover less.</p>
</div>"""
    # gallery caption and alt text: same strings as on the figure, units spelled out
    # (the out-of-city part too: the gallery shows figures 02 and 05's in-city total beside this one)
    caption = (f"From {ORIGIN_PLACE}, routing.reachable_edges finds {total_text} of OpenStreetMap road within "
               f"{BUDGET_S // 60} modeled free-flow minutes ({outside_text} outside the Dallas city limits), partial "
               "blocks included, colored in 2-minute bands.")
    alt = (f"Map of Dallas streets colored by modeled drive time from City Hall in four 2-minute bands, freeway "
           f"arms reaching up to {mi(tip1[5], 'miles')}; bars show {total_text} of road within {BUDGET_S // 60} "
           f"minutes, {kit.miles(outside_m)} of them outside the city limits; an inset shows a block cut at "
           f"{CUT_S // 60} minutes.")
    SUMMARY["caption"], SUMMARY["alt"] = caption, alt
    if len(caption) > 230 or not 70 < len(alt) <= 260:
        raise SystemExit(f"gallery text out of range: caption {len(caption)}, alt {len(alt)}")

    extra_css = """
.attribution { font-size: 12px; }
.side { gap: 16px; }
.callout { white-space: nowrap; }
.callout.origin { padding: 4px 9px; text-align: center; }
.scalebar { left: 10px; bottom: 10px; padding: 4px 6px 3px; background: rgba(242,245,248,.85); border-radius: 2px; }
.bandkey { display: flex; gap: 18px; font-size: 14px; color: var(--ink); margin: 0 0 8px; }
.bandkey span { display: flex; align-items: center; gap: 7px; }
.bandkey i { width: 26px; border-top: 4px solid; border-radius: 2px; }
.startkey { display: flex; align-items: center; gap: 7px; font-size: 14px; color: var(--ink); margin: 0 0 12px; }
.startkey svg { display: block; flex: none; }
.nw { white-space: nowrap; }
.cum { display: block; margin: 0 0 12px; }
.cum text { font-family: "Segoe UI", system-ui, sans-serif; font-size: 14.5px; fill: #101126; }
.cum text.v { font-variant-numeric: tabular-nums; font-weight: 600; }
.cum text.n { font-size: 13px; fill: #43505d; }
.stat.far { margin-bottom: 0; }
.stat.far b { font-size: 26px; white-space: nowrap; }
.stat.far span { font-size: 14.5px; }
.inset { position: relative; background: var(--map); border-radius: 4px; overflow: hidden; margin: 0 0 10px; }
.inset svg text { font-family: "Segoe UI", system-ui, sans-serif; font-size: 13px; fill: #101126;
  paint-order: stroke; stroke: #f2f5f8; stroke-width: 3px; stroke-linejoin: round; }
.inset svg text.name { fill: #43505d; font-weight: 600; letter-spacing: .04em; font-size: 12.5px; }
.inset .iscale { position: absolute; font-size: 12px; line-height: 1.2; color: var(--muted); text-align: right;
  padding: 3px 4px 2px; background: rgba(242,245,248,.85); border-radius: 2px; }
.inset .attribution { right: auto; bottom: auto; line-height: 16px; text-align: right; white-space: nowrap; }
"""
    document = kit.page(eyebrow=EYEBROW, title=title, subtitle=subtitle, map_html=map_html, map_size=(MAP_W, MAP_H),
                        side_html=side_html, folio=FOLIO, extra_css=extra_css)
    SUMMARY["queries"] = {"origin": " ".join(Q_ORIGIN.split()), "reach": " ".join(Q_REACH.split()),
                          "bands": " ".join(q_bands.split()), "whole_edges": " ".join(Q_WHOLE_EDGES.split()),
                          "farthest": " ".join(Q_FAR.split()), "freeway_tips": " ".join(Q_TIPS.split()),
                          "inset": " ".join(q_inset.split())}
    SUMMARY["parameters"] = {
        "origin_place": ORIGIN_PLACE, "snap_radius_m": SNAP_M, "budget_s": BUDGET_S,
        "bands_s": [[lo, hi] for _b, lo, hi in BANDS], "inset_cut_s": CUT_S, "frame_margin_m": MARGIN_M,
        "freeway_classes_drawn_wider": list(FREEWAY), "city_boundary_wikidata": CITY_WIKIDATA,
        "map_px": [MAP_W, MAP_H], "map_scale_px_per_m": frame.s,
        "map_frame_utm": [x0, y0, x1, y1],
        "map_scale_bar": {"label": map_bar_label, "length_m": map_bar_m, "px": map_bar_px,
                          "rule": "kit.scale_bar(frame): one US bar, miles, or feet when a quarter mile "
                                  "does not fit"},
        "inset_px": [INSET_W, INSET_H], "inset_scale_px_per_m": iframe.s, "inset_scale_bar_m": inset_bar_m,
        "inset_scale_bar": {"label": inset_bar_label, "px": inset_bar_m * iframe.s,
                            "rule": f"longest of {', '.join(f'{f:,}' for f in INSET_BAR_FT)} ft under "
                                    f"{INSET_BAR_MAX_PX} px"}}
    lap("inset_and_copy", clock)
    elapsed = time.time() - started
    SUMMARY["checks"]["runtime_s"] = round(elapsed, 1)
    SUMMARY["checks"]["step_seconds"] = STEPS
    kit.render(NAME, document, SUMMARY)
    print(f"title ({len(title)}): {title}\nsubtitle ({len(subtitle)}): {subtitle}\n{elapsed:.1f} s")
    for k, p in placements.items():
        print(f"  {k}: {p}")


def _inset_marks(cur, iframe, e_id, sx, sy, kx, ky, ex, ey, name, t_enter, t_exit) -> tuple[str, dict]:
    """Tick at the 4:00 cut; modeled times below the block: 'in at' the entry, the cut, 'out at' the far end;
    the street name above the part reached after 4:00. The cross streets meet the block at its two ends, so
    each end time starts end_inset px inside the block's span and moves further inward (never past the cut
    label), and the name moves along the block, until no other street line passes within 3 px of the text
    (road_px)."""
    end_inset, step = 6, 4
    dx, dy = ex - sx, ey - sy
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n                    # along the block, in travel direction
    nx, ny = -uy, ux                           # a normal; flip it to point up the page
    if ny > 0:
        nx, ny = -nx, -ny
    half = 9                                   # the block is drawn 7 px wide
    out = (f'<line x1="{kx - nx * half:.1f}" y1="{ky - ny * half:.1f}" x2="{kx + nx * half:.1f}" '
           f'y2="{ky + ny * half:.1f}" stroke="{P["ink"]}" stroke-width="2.2" stroke-linecap="round"/>')

    def at(px_, py_, along, d):
        """The point `along` px from (px_, py_) in travel direction and d px above (d > 0) or below it."""
        return px_ + ux * along + nx * d, py_ + uy * along + ny * d

    def tbox(c, w, hh=7.0):
        return (c[0] - w / 2, c[1] - hh, c[0] + w / 2, c[1] + hh)

    def inside(b, margin=4):
        return b[0] >= margin and b[1] >= margin and b[2] <= INSET_W - margin and b[3] <= INSET_H - margin

    def text(c, label, cls="", bold=False):
        attrs = (f' class="{cls}"' if cls else "") + (' font-weight="600"' if bold else "")
        return f'<text x="{c[0]:.1f}" y="{c[1] + 4.5:.1f}" text-anchor="middle"{attrs}>{kit.esc(label)}</text>'

    cut, enter, leave = kit.minutes(CUT_S), f"in at {kit.minutes(t_enter)}", f"out at {kit.minutes(t_exit)}"
    w_cut, w_enter, w_leave = text_w(cut, 13, bold=True), text_w(enter, 13), text_w(leave, 13)
    label_name = name.upper()
    w_name = text_w(label_name, 12.5, bold=True, tracking=0.04)
    reach_len = math.hypot(kx - sx, ky - sy)   # entry to cut
    rest_len = math.hypot(ex - kx, ey - ky)    # cut to far end

    # candidates: the cut time below (else above) the tick; each end time inward from its end; the name
    # above the 4-6 min part, from its middle outward
    def inward(w, span):
        """Distances from a block end to the center of a w px label, from end_inset px inside the end
        until the label would come within 6 px of the cut label."""
        return [w / 2 + end_inset + step * i for i in range(200)
                if w + end_inset + step * i + 6 + w_cut / 2 <= span]

    cands = {"cut": [tbox(at(kx, ky, 0, d), w_cut) for d in (-21, 21)],
             "enter": [tbox(at(sx, sy, a, -21), w_enter) for a in inward(w_enter, reach_len)],
             "leave": [tbox(at(ex, ey, -a, -21), w_leave) for a in inward(w_leave, rest_len)],
             "name": [tbox(at((kx + ex) / 2, (ky + ey) / 2, -o * s_, 17), w_name)
                      for o in range(0, int(rest_len // 2), 6) for s_ in ((1,) if o == 0 else (1, -1))]}
    flat = [(k, i, b) for k, boxes in cands.items() for i, b in enumerate(boxes)]
    costs = dict(zip(((k, i) for k, i, _ in flat), road_px(cur, iframe, [b for _k, _i, b in flat], e_id)))

    chosen: dict = {}
    tick_box = (min(kx - nx * half, kx + nx * half) - 2, min(ky - ny * half, ky + ny * half) - 2,
                max(kx - nx * half, kx + nx * half) + 2, max(ky - ny * half, ky + ny * half) + 2)

    def pick(key):
        """First candidate (in preference order) clear of street lines and of labels already chosen;
        failing that, the one crossing the least street line."""
        ok = [i for i, b in enumerate(cands[key]) if inside(b) and not overlaps(b, tick_box)
              and not any(overlaps(b, c, 6) for c in chosen.values())]
        if not ok:
            raise SystemExit(f"no room for the inset label '{key}'")
        clear = [i for i in ok if costs[(key, i)] == 0]
        i = clear[0] if clear else min(ok, key=lambda j: costs[(key, j)])
        chosen[key] = cands[key][i]
        return i

    picks = {key: pick(key) for key in ("cut", "enter", "leave", "name")}
    labels = {"cut": (cut, "", True), "enter": (enter, "", False), "leave": (leave, "", False),
              "name": (label_name, "name", False)}
    for key, (label, cls, bold) in labels.items():
        b = chosen[key]
        out += text(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), label, cls, bold)
    layout = {key: {"box": [round(c, 1) for c in chosen[key]], "candidate": picks[key],
                    "street_px_within_3px": round(costs[(key, picks[key])], 2)} for key in picks}
    layout["enter"]["px_inside_block_end"] = round(end_inset + step * picks["enter"], 1)
    layout["leave"]["px_inside_block_end"] = round(end_inset + step * picks["leave"], 1)
    block_box = (min(sx, ex) - half, min(sy, ey) - half, max(sx, ex) + half, max(sy, ey) + half)
    return out, {"labels": layout, "avoid": [*chosen.values(), block_box]}


def _inset_attribution(cur, iframe, e_id, avoid, scale_box) -> tuple[str, dict]:
    """The OpenStreetMap credit inside the inset, in the kit's .attribution style (12 px, muted, translucent
    map-colored plate) at a fixed plate width. The kit's corner (bottom right) can be crossed by a street, so
    the plate tries the bottom row of the inset, then the top row, each from the right edge leftward in 2 px
    steps, and takes the first spot where no street line comes within 4 px (road_px), at least 6 px from the
    labels and the block and 24 px from the scale bar (so the credit and the bar label never read as one
    line); failing that, the spot crossing the least street line. Returns (html, layout)."""
    w = math.ceil(text_w(ATTRIBUTION, 12) * 1.12 + 8)   # text_w runs short on the © glyph; text sits right
    h = 18                                              # 16 px line + 1 px padding top and bottom
    rows = (INSET_H - 6 - h, 6)
    cands = [(x, y, x + w, y + h) for y in rows for x in range(INSET_W - 8 - w, 7, -2)]
    cands = [b for b in cands if not any(overlaps(b, a, 6) for a in avoid) and not overlaps(b, scale_box, 24)]
    if not cands:
        raise SystemExit("no room for the inset attribution")
    costs = road_px(cur, iframe, cands, e_id, pad=4)
    clear = [i for i, c in enumerate(costs) if c == 0]
    best = clear[0] if clear else min(range(len(cands)), key=lambda i: (round(costs[i], 1), i))
    x0, y0 = cands[best][:2]
    html = f'<div class="attribution" style="left:{x0}px;top:{y0}px;width:{w}px">{kit.esc(ATTRIBUTION)}</div>'
    return html, {"box": [round(c, 1) for c in cands[best]], "street_px_within_4px": round(costs[best], 2),
                  "row": "bottom" if y0 == rows[0] else "top", "candidates": len(cands)}


def _inset_scale(cur, iframe, e_id, avoid) -> tuple[float, str, str, dict]:
    """A US scale bar in feet for the zoomed inset: the longest of INSET_BAR_FT that fits in
    INSET_BAR_MAX_PX, drawn at its length in meters times the inset scale. kit.scale_bar always sits
    in the panel's bottom-left corner; this one goes in the corner or bottom stretch of the inset that
    no street line crosses (bottom right preferred), on a translucent map-colored plate.
    Returns (bar length in meters, label, html, layout)."""
    for feet in INSET_BAR_FT:
        length_m = feet * kit.METERS_PER_FOOT
        px = length_m * iframe.s
        if px <= INSET_BAR_MAX_PX:
            break
    label = f"{feet:,} ft"
    w, h = max(px, text_w(label, 12)) + 8, 27
    right, bottom = INSET_W - 8 - w, INSET_H - 6 - h
    xs = [right, *range(int(right) - 30, 8, -30), 8]
    cands = [(x, y, x + w, y + h) for y in (bottom, 6) for x in xs]
    cands = [b for b in cands if not any(overlaps(b, a, 4) for a in avoid)]
    if not cands:
        raise SystemExit("no room for the inset scale bar")
    costs = road_px(cur, iframe, cands, e_id, pad=2)
    best = min(range(len(cands)), key=lambda i: (round(costs[i], 1), i))
    x0, y0 = cands[best][:2]
    bar = 'height:5px;border:1.5px solid #43505d;border-top:0;margin-left:auto;'
    html = (f'<div class="iscale" style="left:{x0:.0f}px;top:{y0:.0f}px;width:{w:.1f}px">'
            f'<div style="width:{px:.1f}px;{bar}"></div><div style="margin-top:2px">{label}</div></div>')
    return length_m, label, html, {"box": [round(c, 1) for c in cands[best]],
                                   "street_px_within_2px": round(costs[best], 2), "candidates": len(cands)}


if __name__ == "__main__":
    main()
