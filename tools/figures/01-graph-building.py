# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""01 / 06 Network building: how OpenStreetMap ways become a routable graph.

Two map panels of the same blocks next to Dallas City Hall, at the same scale:
the raw OpenStreetMap ways with every node (left) and the pgRouting graph after
the import cut every way at the nodes it shares with another way (right).
One Cadiz Street way is followed through the split, one of its edges is shown
as stored in routing.edges, and the street bridges over I-30 show that a
crossing without a shared node never becomes a junction; an inset magnifies
the two bridges that meet on one deck above the freeway.

Every number, street and place name on the page is queried at render time and
written, with the query that produced it, to
portfolio-screenshots/figure-data/01-graph-building.json.

Displayed measurements use US customary units: block-scale lengths (the card
edge, the trip back around the block, the scale bars) in whole feet, the whole
Cadiz Street way in miles, speeds in mph. PostGIS still measures in meters;
the figure converts the unrounded values only for display and lists every
converted value under "display_units" in the figure data.

Run from the repository root:
    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/01-graph-building.py
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402

NAME = "01-graph-building"
FOLIO = "01 / 06"
EYEBROW = "Dallas, Texas · Network building"
# Blocks beside Dallas City Hall where I-30 runs under street bridges
# (west, south, east, north in degrees). Everything drawn and counted is
# limited to this box.
BBOX = (-96.7972, 32.7722, -96.7910, 32.7781)
BOX = "ST_MakeEnvelope({},{},{},{},4326)".format(*BBOX)
FOCUS_WAY = 10011403        # one Cadiz Street way (the street continues past it as another way)
CARD_EDGE = 10011403002     # its second edge, Browder St -> South Ervay St
CITY_HALL = "Dallas City Hall"
CITY_WIKIDATA = "Q16557"    # City of Dallas in osm.boundaries
# Two street bridges over I-30 that meet on one deck; the inset magnifies them.
DECK_STREETS = ("South Ervay Street", "Griffin Street West")
PANEL_W = 480
INSET_ZOOM = 2.5
MPH = 1.609344              # speed_kph / MPH = mph
# The import's reading of maxspeed tags (tools/import_osm_roads.py): a number with
# an optional unit, bare numbers in mph for this extract, values outside 0-200
# dropped, and posted values under 10 mph on secondary or higher roads dropped.
SPEED_RE = r"^\s*(\d+(?:\.\d+)?)\s*(mph|km/h|kmh|kph)?\s*$"
MAJOR_CLASSES = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
                 "secondary", "secondary_link"}
P = kit.PALETTE
SUMMARY: dict = {"figure": NAME, "bbox_wsen_deg": list(BBOX),
                 "area_rule": "geometry intersecting the lon/lat box; panels clip exactly to the box",
                 "parameters": {"focus_osm_way_id": FOCUS_WAY, "card_edge_id": CARD_EDGE,
                                "edge_id_rule": "osm way id * 1000 + sequence (stable for this extract)",
                                "place": CITY_HALL, "city_wikidata": CITY_WIKIDATA,
                                "inset_streets": list(DECK_STREETS), "inset_zoom": INSET_ZOOM},
                 "numbers": {}, "checks": {}, "labels": {}, "display_units": []}


# --------------------------------------------------------------------------
# Frame: the panel is exactly the lon/lat box
# --------------------------------------------------------------------------
@dataclass
class BoxFrame(kit.Frame):
    """North-up panel that is exactly the lon/lat box.

    kit.Frame maps UTM 14N grid coordinates straight to pixels. Here meridians
    run about 1.2 degrees off grid north, so a lon/lat box is a slightly tilted
    quadrilateral and its grid-aligned envelope would show slivers outside the
    box. This frame rotates by that convergence so true north is up and the
    box fills the panel exactly. The scale is uniform, so kit.scale_bar holds.
    """
    a: float = 0.0
    b: float = 0.0
    d: float = 0.0
    e: float = 0.0
    xoff: float = 0.0
    yoff: float = 0.0
    rotation_deg: float = 0.0

    @classmethod
    def for_box(cls, cur, bbox, width):
        west, south, east, north = bbox
        corners = []
        for lon, lat in ((west, north), (east, north), (west, south)):
            cur.execute("SELECT ST_X(g), ST_Y(g) FROM ST_Transform(ST_SetSRID(ST_Point(%s,%s),4326),%s) g",
                        (lon, lat, kit.EPSG))
            corners.append(cur.fetchone())
        (x0, y0), (x1, y1), (xs, ys) = corners
        width_m = math.hypot(x1 - x0, y1 - y0)
        ex, ey = (x1 - x0) / width_m, (y1 - y0) / width_m          # unit vector along the north edge
        height_m = (xs - x0) * ey - (ys - y0) * ex                  # NW -> SW, perpendicular to it
        height = math.floor(width * height_m / width_m)
        s = max(width / width_m, height / height_m)                 # panel never extends past the box
        return cls(width=width, height=height, s=s, tx=0.0, ty=0.0,
                   a=s * ex, b=s * ey, d=-s * ey, e=s * ex,
                   xoff=-s * (x0 * ex + y0 * ey), yoff=s * (ey * x0 - ex * y0),
                   rotation_deg=math.degrees(math.atan2(ey, ex)))

    def zoom(self, factor, x0, y0, width, height):
        """Frame of a magnified window whose top-left corner is panel pixel (x0, y0)."""
        return BoxFrame(width=width, height=height, s=self.s * factor, tx=0.0, ty=0.0,
                        a=self.a * factor, b=self.b * factor, d=self.d * factor, e=self.e * factor,
                        xoff=factor * (self.xoff - x0), yoff=factor * (self.yoff + y0),
                        rotation_deg=self.rotation_deg)

    def window_sql(self, x0, y0, x1, y1) -> str:
        """EPSG:4326 polygon of the panel-pixel rectangle (x0, y0)-(x1, y1)."""
        det = self.a * self.e - self.b * self.d
        corners = []
        for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
            u, v = px - self.xoff, -py - self.yoff
            corners.append(f"{(self.e * u - self.b * v) / det!r} {(self.a * v - self.d * u) / det!r}")
        return f"ST_Transform(ST_GeomFromText('POLYGON(({','.join(corners)}))',{kit.EPSG}),4326)"

    def svg_sql(self, geom: str = "geom", decimals: int = 1) -> str:
        return (f"ST_AsSVG(ST_Affine(ST_Transform({geom},{kit.EPSG}),{self.a!r},{self.b!r},"
                f"{self.d!r},{self.e!r},{self.xoff!r},{self.yoff!r}),0,{decimals})")

    def xy_sql(self, geom: str) -> str:
        g = f"ST_Transform({geom},{kit.EPSG})"
        return (f"{self.a!r}*ST_X({g})+{self.b!r}*ST_Y({g})+{self.xoff!r}, "
                f"-({self.d!r}*ST_X({g})+{self.e!r}*ST_Y({g})+{self.yoff!r})")

    def envelope_sql(self) -> str:
        return BOX


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def rows(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchall()


def one(cur, sql, params=None):
    cur.execute(sql, params)
    return cur.fetchone()


def flat(sql: str) -> str:
    return " ".join(sql.split())


def record(key, value, sql, note=None, shown=True):
    """Keep every displayed number with the query that produced it; values
    used only to verify the wording go to "checks"."""
    entry = {"value": value, "sql": flat(sql)}
    if note:
        entry["note"] = note
    SUMMARY["numbers" if shown else "checks"][key] = entry
    return value


def shown_length(what: str, meters: float, text: str) -> str:
    """Log a displayed length: raw unrounded meters and the exact text on the figure."""
    SUMMARY["display_units"].append({"what": what, "meters": meters, "shown": text})
    return text


def shown_speed(what: str, kph: float, text: str) -> str:
    """Log a displayed speed: raw speed_kph and the exact text on the figure."""
    SUMMARY["display_units"].append({"what": what, "kph": kph, "shown": text})
    return text


def scale_bar(frame, what: str, max_px: float) -> str:
    """kit.scale_bar, with the length it chose (read back from its label) logged."""
    html = kit.scale_bar(frame, max_px=max_px)
    found = re.search(r"width:([\d.]+)px.*>([\d,.]+) (mi|ft)</div>", html)
    if not found:
        raise RuntimeError("scale bar label is not in miles or feet")
    bar_px, number, unit = float(found[1]), float(found[2].replace(",", "")), found[3]
    meters = number * (kit.METERS_PER_MILE if unit == "mi" else kit.METERS_PER_FOOT)
    if abs(meters * frame.s - bar_px) > 0.1:
        raise RuntimeError("scale bar width does not match its label")
    SUMMARY["scale_bar"] = {"label": f"{found[2]} {unit}", "length_m": meters, "bar_px": bar_px,
                            "px_per_m": frame.s}
    shown_length(what, meters, f"{found[2]} {unit}")
    return html


WORDS = {"Street": "St", "Avenue": "Ave", "Freeway": "Fwy", "Boulevard": "Blvd"}
DIRECTIONS = {"South": "S", "North": "N", "East": "E", "West": "W"}


def short_name(name: str) -> str:
    """'South Ervay Street' -> 'S Ervay St', 'Griffin Street West' -> 'Griffin St W'."""
    parts = name.split()
    out = []
    for i, word in enumerate(parts):
        if word in DIRECTIONS and (i == 0 or i == len(parts) - 1) and len(parts) > 2:
            out.append(DIRECTIONS[word])
        else:
            out.append(WORDS.get(word, word))
    return " ".join(out)


def ref_label(ref: str) -> str:
    """'I 30;US 67' -> 'I-30' (first route of the ref tag)."""
    return ref.split(";")[0].strip().replace(" ", "-")


def join_names(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def minus(value: float) -> str:
    """Integer with a typographic minus sign."""
    return f"{value:.0f}".replace("-", "−")


def circles_path(points, r):
    """One SVG path of circles (lighter than hundreds of <circle> elements)."""
    return "".join(f"M{x - r:.1f},{y:.1f}a{r},{r} 0 1,0 {2 * r},0a{r},{r} 0 1,0 {-2 * r},0" for x, y in points)


def arrow_path(x, y, angle, length=7.0, half=3.2):
    """Filled arrowhead centered on (x, y) pointing along angle (radians, screen axes)."""
    c, s = math.cos(angle), math.sin(angle)
    tip = (x + c * length / 2, y + s * length / 2)
    back = (x - c * length / 2, y - s * length / 2)
    left = (back[0] - s * half, back[1] + c * half)
    right = (back[0] + s * half, back[1] - c * half)
    return f"M{tip[0]:.1f},{tip[1]:.1f}L{left[0]:.1f},{left[1]:.1f}L{right[0]:.1f},{right[1]:.1f}Z"


def upright(angle_deg: float) -> float:
    """Text angle that reads left to right."""
    while angle_deg > 90:
        angle_deg -= 180
    while angle_deg <= -90:
        angle_deg += 180
    return angle_deg


def clipped_mid_sql(geom: str) -> str:
    """Fraction along `geom` of the middle of its longest piece inside the box."""
    return (f"ST_LineLocatePoint({geom}, ST_LineInterpolatePoint((SELECT d.geom FROM ST_Dump("
            f"ST_Intersection({geom},{BOX})) d WHERE GeometryType(d.geom)='LINESTRING' "
            f"ORDER BY ST_Length(d.geom) DESC LIMIT 1),0.5))")


def vertex_degree_sql(v: str = "v") -> str:
    return (f"(SELECT count(*) FROM routing.edges e WHERE e.source = {v}.id)"
            f" + (SELECT count(*) FROM routing.edges e WHERE e.target = {v}.id)")


def on_deck_sql(v: str = "v") -> str:
    """True when every edge at the vertex is bridge=yes: the vertex lies on a bridge deck."""
    return (f"NOT EXISTS (SELECT 1 FROM routing.edges e JOIN osm.road_segments s USING (id)"
            f" WHERE {v}.id IN (e.source, e.target) AND coalesce(s.bridge, '') <> 'yes')")


# --------------------------------------------------------------------------
# Queries
# --------------------------------------------------------------------------
def query_numbers(cur):
    n = {}
    sql = f"SELECT count(*), count(*) FILTER (WHERE included) FROM osm.ways WHERE ST_Intersects(geom,{BOX})"
    total, included = one(cur, sql)
    if total != included:
        raise RuntimeError("the box holds ways excluded from the graph; the left panel would need a symbol for them")
    n["ways"] = record("ways_in_box", included, sql, f"raw OSM ways intersecting the box ({total} in osm.ways, all included)")
    sql = f"""SELECT count(*) FROM (SELECT DISTINCT (ST_DumpPoints(geom)).geom AS geom FROM osm.ways
              WHERE ST_Intersects(geom,{BOX})) p WHERE ST_Intersects(p.geom,{BOX})"""
    n["nodes"] = record("osm_nodes_in_box", one(cur, sql)[0], sql,
                        "distinct OSM node positions inside the box (dots in the left panel)")
    sql = f"SELECT count(*) FROM routing.edges WHERE ST_Intersects(geom,{BOX})"
    n["edges"] = record("edges_in_box", one(cur, sql)[0], sql)
    sql = f"SELECT count(*) FROM routing.vertices WHERE ST_Intersects(geom,{BOX})"
    n["vertices"] = record("vertices_in_box", one(cur, sql)[0], sql)
    # Every vertex must sit on one of the counted OSM nodes ("69 of their 289 nodes").
    sql = f"""SELECT count(*) FROM routing.vertices v WHERE ST_Intersects(v.geom,{BOX})
              AND NOT EXISTS (SELECT 1 FROM osm.ways w, ST_DumpPoints(w.geom) p
                              WHERE ST_Intersects(w.geom,{BOX}) AND ST_Equals(p.geom, v.geom))"""
    if one(cur, sql)[0]:
        raise RuntimeError("a vertex in the box is not an OSM node position")
    sql = f"SELECT count(*) FROM routing.edges WHERE ST_Intersects(geom,{BOX}) AND (cost < 0) <> (reverse_cost < 0)"
    n["one_way"] = record("one_way_edges_in_box", one(cur, sql)[0], sql,
                          "edges open in exactly one direction (cost or reverse_cost = -1)")
    sql = f"""WITH v AS (SELECT v.id, {vertex_degree_sql()} AS degree, {on_deck_sql()} AS on_deck
                         FROM routing.vertices v WHERE ST_Intersects(v.geom,{BOX}))
              SELECT count(*) FILTER (WHERE degree >= 3), count(*) FILTER (WHERE degree >= 3 AND NOT on_deck),
                     count(*) FILTER (WHERE degree < 3) FROM v"""
    j, j_off_deck, other = one(cur, sql)
    n["junctions"] = record("junction_vertices_in_box", j, sql,
                            "vertices with 3 or more incident edges (whole graph); the legend shows its two parts, "
                            "junctions off bridge decks (dots) and on bridge decks (diamonds)", shown=False)
    n["junctions_off_decks"] = record("junction_vertices_not_on_bridge_decks_in_box", j_off_deck, sql,
                                      "junctions with at least one edge that is not bridge=yes (filled dots)")
    n["minor_vertices"] = record("vertices_with_1_or_2_edges_in_box", other, sql,
                                 "way boundaries (2 edges) and dead ends (1 edge)")

    stats = dict(rows(cur, "SELECT item, value FROM osm.import_stats"))
    sql = "SELECT value FROM osm.import_stats WHERE item = '{}'"
    n["city_ways"] = record("extract_included_ways", stats["included ways"], sql.format("included ways"),
                            "whole extract: ways crossing the City of Dallas bounding box widened by about 1.2 miles "
                            "(margin_m = 2000), kept whole, so it includes neighboring cities")
    n["city_shared_xy"] = record(
        "extract_endpoint_coordinates_shared_by_distinct_nodes",
        stats["endpoint coordinates shared by distinct OSM nodes"],
        sql.format("endpoint coordinates shared by distinct OSM nodes"),
        "0 means joining segment endpoints by coordinate (pgr_extractVertices) gives exactly the shared-node junctions")
    sql = "SELECT count(*) FROM routing.edges"
    n["city_edges"] = record("extract_edges", one(cur, sql)[0], sql, "whole extract")
    sql = "SELECT count(*) FROM routing.vertices"
    n["city_vertices"] = record("extract_vertices", one(cur, sql)[0], sql, "whole extract")
    if n["city_edges"] != stats["segments"]:
        raise RuntimeError("routing.edges does not match the imported segment count")
    return n


PAIRS_CTE = f"""
WITH e AS (
    SELECT e.id, e.source, e.target, e.geom, s.way_id, s.name, s.ref, s.highway, s.bridge
    FROM routing.edges e JOIN osm.road_segments s USING (id)
    WHERE ST_Intersects(e.geom,{BOX})),
pairs AS (
    SELECT a.id AS a_id, b.id AS b_id, a.geom AS a_geom, b.geom AS b_geom,
           a.highway AS a_hw, b.highway AS b_hw, a.ref AS a_ref, b.ref AS b_ref,
           a.name AS a_name, b.name AS b_name, a.bridge AS a_bridge, b.bridge AS b_bridge
    FROM e a JOIN e b ON a.id < b.id AND a.way_id <> b.way_id AND ST_Intersects(a.geom, b.geom)
    WHERE NOT (a.source IN (b.source, b.target) OR a.target IN (b.source, b.target)))"""
# Overlapping (collinear) pieces would not be crossings; the figure assumes there are none.
OVERLAPS_SQL = PAIRS_CTE + """
SELECT count(*) FROM pairs p, ST_Dump(ST_Intersection(p.a_geom, p.b_geom)) d
WHERE GeometryType(d.geom) <> 'POINT'"""
CROSSINGS_SQL = PAIRS_CTE + f""",
pts AS (
    SELECT p.*, (ST_Dump(ST_Intersection(p.a_geom, p.b_geom))).geom AS pt FROM pairs p)
SELECT a_id, b_id, a_hw, b_hw, a_ref, b_ref, a_name, b_name, a_bridge, b_bridge,
       ST_X(pt), ST_Y(pt),
       EXISTS (SELECT 1 FROM routing.vertices v
               WHERE ST_DWithin(v.geom::geography, pt::geography, 0.01)) AS vertex_at_point,
       __XY__
FROM pts
WHERE GeometryType(pt) = 'POINT' AND ST_Intersects(pt,{BOX})
ORDER BY ST_X(pt)"""


def query_crossings(cur, frame):
    if one(cur, OVERLAPS_SQL)[0]:
        raise RuntimeError("edges of different ways overlap without a shared vertex; inspect before drawing")
    sql = CROSSINGS_SQL.replace("__XY__", frame.xy_sql("pt"))
    crossings = []
    for (a_id, b_id, a_hw, b_hw, a_ref, b_ref, a_name, b_name, a_br, b_br,
         lon, lat, at_vertex, x, y) in rows(cur, sql):
        main = any(h == "motorway" and r for h, r in ((a_hw, a_ref), (b_hw, b_ref)))
        bridge = [nm for nm, br in ((a_name, a_br), (b_name, b_br)) if br == "yes" and nm]
        freeway_below = any(h in ("motorway", "motorway_link") and br != "yes"
                            for h, br in ((a_hw, a_br), (b_hw, b_br)))
        crossings.append({"edges": [a_id, b_id], "lon": lon, "lat": lat, "x": x, "y": y,
                          "with_i30_main_lanes": main, "bridge_streets": bridge,
                          "freeway_or_ramp_below_bridge": freeway_below and bool(bridge),
                          "vertex_at_point": at_vertex})
    plain = CROSSINGS_SQL.replace("__XY__", "pt")
    total = record("crossings_without_shared_vertex", len(crossings), plain,
                   "intersections between edges of different OSM ways in the box that share no vertex")
    main = record("crossings_with_i30_main_lanes", sum(c["with_i30_main_lanes"] for c in crossings),
                  "same query; one of the two edges is highway=motorway with ref I 30")
    record("crossings_with_ramps", total - main, "same query; the lower road is a motorway_link", shown=False)
    over = record("crossings_bridge_over_freeway_or_ramp", sum(c["freeway_or_ramp_below_bridge"] for c in crossings),
                  "same query; one edge bridge=yes, the other a motorway or motorway_link not on a bridge",
                  "every crossing is a street bridge over I-30 or one of its ramps; the title and key numbers rely on it",
                  shown=False)
    if over != total:
        raise RuntimeError("not every crossing is a street bridge over I-30 or a ramp; reword the title")
    streets = sorted({nm for c in crossings if c["with_i30_main_lanes"] for nm in c["bridge_streets"]})
    record("streets_bridging_i30_main_lanes", len(streets), "same query; distinct names of bridge=yes edges "
           "crossing the I-30 main lanes", ", ".join(streets), shown=False)
    record("vertices_at_crossing_points", sum(c["vertex_at_point"] for c in crossings),
           "same query; routing.vertices within 1 cm (0.4 in) of a crossing point",
           "junctions created by the crossings")
    SUMMARY["crossings"] = crossings
    return crossings


def streets_at(cur, vertex, exclude_way):
    sql = """SELECT array_agg(DISTINCT s.name ORDER BY s.name) FROM routing.edges e
             JOIN osm.road_segments s USING (id)
             WHERE %s IN (e.source, e.target) AND s.way_id <> %s AND s.name IS NOT NULL"""
    return one(cur, sql, (vertex, exclude_way))[0] or []


def query_focus(cur, frame):
    f = {}
    sql = f"""SELECT name, highway, oneway_tag, maxspeed_tag, node_count, ST_Length(geom::geography),
                     ST_CoveredBy(geom,{BOX})
              FROM osm.ways WHERE way_id = {FOCUS_WAY} AND included"""
    f["name"], f["highway"], f["oneway"], f["maxspeed"], f["nodes"], f["length"], inside = one(cur, sql)
    record("focus_way_nodes", f["nodes"], sql)
    record("focus_way_length_m", f["length"], sql, "geodesic length of the way, meters (shown in miles)")
    record("focus_way_entirely_inside_box", inside, sql, shown=False)
    if not inside:
        raise RuntimeError("the focus way leaves the box; the labels and card describe all of it")
    # A street is not a way: the box holds more than one way with this name.
    sql = f"""SELECT count(*), array_agg(way_id ORDER BY way_id) FROM osm.ways
              WHERE name = %s AND ST_Intersects(geom,{BOX})"""
    count, way_ids = one(cur, sql, (f["name"],))
    record("ways_named_like_focus_street_in_box", count, sql.replace("%s", f"'{f['name']}'"),
           f"way ids {', '.join(map(str, way_ids))}; only way {FOCUS_WAY} is drawn blue, so the labels, "
           f"legend and cards speak of that way, not of the whole street", shown=False)
    sql = f"""SELECT e.id, e.source, e.target, s.sequence,
                     {frame.xy_sql('ST_LineInterpolatePoint(e.geom,0.5)')},
                     {frame.xy_sql('ST_LineInterpolatePoint(e.geom,0.78)')},
                     {frame.xy_sql('ST_LineInterpolatePoint(e.geom,0.82)')}
              FROM routing.edges e JOIN osm.road_segments s USING (id)
              WHERE s.way_id = {FOCUS_WAY} ORDER BY s.sequence"""
    f["edges"] = rows(cur, sql)
    record("focus_way_edges", len(f["edges"]),
           f"SELECT count(*) FROM osm.road_segments s JOIN routing.edges e USING (id) WHERE s.way_id = {FOCUS_WAY}")
    cuts = [streets_at(cur, e[2], FOCUS_WAY) for e in f["edges"][:-1]]
    f["cut_streets"] = [short_name(join_names(names)) for names in cuts]
    record("focus_way_cut_nodes", len(cuts),
           "target vertex of every edge of the way except the last; street names of the other edges there",
           "; ".join(join_names(names) for names in cuts))
    # The way's two ends: the street it starts from, the cross street where it
    # ends, and the way that carries the same street name on from there.
    first, last = f["edges"][0][1], f["edges"][-1][2]
    start = [nm for nm in streets_at(cur, first, FOCUS_WAY) if nm != f["name"]]
    end = [nm for nm in streets_at(cur, last, FOCUS_WAY) if nm != f["name"]]
    sql = """SELECT array_agg(DISTINCT s.way_id ORDER BY s.way_id) FROM routing.edges e
             JOIN osm.road_segments s USING (id)
             WHERE %s IN (e.source, e.target) AND s.way_id <> %s AND s.name = %s"""
    continues = one(cur, sql, (last, FOCUS_WAY, f["name"]))[0] or []
    if len(start) != 1 or len(end) != 1 or len(continues) != 1:
        raise RuntimeError(f"unexpected ends of the focus way: {start} / {end} / {continues}")
    f["start"], f["end"], f["continues"] = short_name(start[0]), short_name(end[0]), continues[0]
    f["start_osm"], f["end_osm"] = start[0], end[0]
    SUMMARY["labels"][f["start"]] = {"osm_name": start[0], "where": "way card and legend"}
    SUMMARY["labels"][f["end"]] = {"osm_name": end[0], "where": "way card and legend"}
    record("focus_way_continues_as_way", f["continues"],
           sql.replace("%s", "<last vertex of the way>", 1).replace("%s", str(FOCUS_WAY), 1)
              .replace("%s", f"'{f['name']}'", 1),
           f"the way runs from {start[0]} to {end[0]}; past {end[0]} the street continues as this way "
           "(last vertex taken from the way's last edge at render time)")
    # Label along the way, a little past its middle.
    sql = f"""SELECT {frame.xy_sql('ST_LineInterpolatePoint(geom,0.67)')},
                     {frame.xy_sql('ST_LineInterpolatePoint(geom,0.63)')},
                     {frame.xy_sql('ST_LineInterpolatePoint(geom,0.71)')}
              FROM osm.ways WHERE way_id = {FOCUS_WAY}"""
    f["label_at"] = one(cur, sql)

    sql = f"""SELECT e.id, e.source, e.target, e.length_m, e.cost, e.reverse_cost, s.speed_kph, s.speed_source,
                     s.highway, s.maxspeed_tag, s.one_way, d.mph, d.tagged_ways, d.source
              FROM routing.edges e JOIN osm.road_segments s USING (id)
              LEFT JOIN osm.speed_defaults d ON d.highway = s.highway WHERE e.id = {CARD_EDGE}"""
    (eid, src, tgt, length_m, cost, rcost, kph, source, hw, mtag, one_way, class_mph, tagged,
     default_source) = one(cur, sql)
    card = dict(id=eid, source=src, target=tgt, length=length_m, cost=cost, reverse_cost=rcost,
                kph=kph, mph=kph / MPH, speed_source=source, highway=hw, maxspeed=mtag, one_way=one_way,
                class_mph=class_mph, tagged_ways=tagged,
                sequence=[e[0] for e in f["edges"]].index(CARD_EDGE) + 1,
                from_street=streets_at(cur, src, FOCUS_WAY), to_street=streets_at(cur, tgt, FOCUS_WAY))
    if source != default_source or abs(kph / MPH - class_mph) > 1e-6:
        raise RuntimeError("card edge speed is not its class default; reword the card")
    record("card_edge_sequence", card["sequence"],
           f"SELECT sequence FROM osm.road_segments WHERE id = {CARD_EDGE}", "number in the blue chip")
    record("card_edge_length_m", length_m, sql, "routing.edges.length_m, meters (shown in feet)")
    record("card_edge_speed_mph", round(kph / MPH, 1), sql,
           f"speed_source = {source}; maxspeed tag = {mtag!r}; speed_kph = {kph!r}")
    record("card_edge_cost_s", round(cost, 1), sql, "cost = length_m * 3.6 / speed_kph (modeled free-flow seconds)")
    record("card_edge_reverse_cost", rcost, sql, f"one_way = {one_way}")
    record("secondary_class_median_mph", class_mph, sql,
           f"osm.speed_defaults: {default_source} of {tagged} tagged {hw} ways across the whole extract "
           "(ways crossing the City of Dallas bounding box widened by about 1.2 miles, so it includes "
           "neighboring cities); the card says "
           "'across the Dallas-area extract'. Recomputed below for the extract and for the city limits only.")
    query_speed_scope(cur, hw, class_mph, tagged)
    sql = f"""SELECT status, total_seconds, total_meters, edge_ids FROM routing.route_summary(
                  (SELECT target FROM routing.edges WHERE id = {CARD_EDGE}),
                  (SELECT source FROM routing.edges WHERE id = {CARD_EDGE}))"""
    status, back_s, back_m, back_edges = one(cur, sql)
    if status != "ok":
        raise RuntimeError(f"no route back along the block: {status}")
    names = rows(cur, """SELECT s.name FROM unnest(%s::bigint[]) WITH ORDINALITY AS u(id, i)
                         JOIN osm.road_segments s ON s.id = u.id ORDER BY u.i""", (back_edges,))
    via = []
    for (nm,) in names:
        if nm and (not via or via[-1] != nm):
            via.append(nm)
    card.update(back_s=back_s, back_m=back_m, back_edges=back_edges, back_via=via)
    record("card_edge_trip_back_m", back_m, sql,
           "meters (shown in feet); edge ids " + ", ".join(map(str, back_edges)))
    record("card_edge_trip_back_s", round(back_s, 1), sql, "modeled free-flow seconds; via " + ", ".join(via))
    f["card"] = card
    return f


def median_posted_sql(highway: str, scope: str = "") -> str:
    """Length-weighted median posted speed of one class, rounded to 5 mph, read
    the way tools/import_osm_roads.py reads maxspeed tags."""
    floor = " AND mph >= 10" if highway in MAJOR_CLASSES else ""
    return f"""
WITH t AS (SELECT ST_Length(w.geom::geography) AS len, m[1]::numeric AS num, lower(coalesce(m[2], 'mph')) AS unit
           FROM osm.ways w CROSS JOIN LATERAL regexp_match(w.maxspeed_tag, '{SPEED_RE}', 'i') m
           WHERE w.included AND w.highway = '{highway}'{scope}),
     q AS (SELECT len, mph FROM (SELECT len, CASE WHEN unit = 'mph' THEN num ELSE num / {MPH} END AS mph
                                 FROM t WHERE num > 0 AND num <= 200) p WHERE true{floor}),
     r AS (SELECT mph, sum(len) OVER (ORDER BY mph ROWS UNBOUNDED PRECEDING) AS run, sum(len) OVER () AS total
           FROM q)
SELECT 5 * round(min(mph) FILTER (WHERE run >= total / 2) / 5), (SELECT count(*) FROM q) FROM r"""


def query_speed_scope(cur, highway, class_mph, tagged):
    """The class default is a median over the whole extract, which reaches past
    the city limits; recompute it there and inside the City of Dallas only."""
    sql = median_posted_sql(highway)
    mph, ways = one(cur, sql)
    record(f"{highway}_median_posted_mph_whole_extract", float(mph), sql,
           f"{ways} tagged ways; must equal osm.speed_defaults", shown=False)
    if float(mph) != class_mph or ways != tagged:
        raise RuntimeError("recomputed class median does not match osm.speed_defaults")
    city = (f" AND ST_Intersects(w.geom, (SELECT ST_Union(geom) FROM osm.boundaries "
            f"WHERE wikidata = '{CITY_WIKIDATA}'))")
    sql = median_posted_sql(highway, city)
    mph, ways = one(cur, sql)
    compare = ("differs from the extract-wide default, so the card must not call the default the median "
               "of Dallas roads" if float(mph) != class_mph else "equals the extract-wide default")
    record(f"{highway}_median_posted_mph_city_of_dallas_only", float(mph), sql,
           f"{ways} tagged ways intersecting the City of Dallas polygon; {compare}", shown=False)


def query_i30_label(cur, frame):
    """A point on one I-30 carriageway and the nearest point on the other: the
    label goes midway between them, left of the interchange."""
    sql = f"""WITH c AS (SELECT e.id, s.ref, (SELECT d.geom FROM ST_Dump(ST_Intersection(e.geom,{BOX})) d
                                               ORDER BY ST_Length(d.geom) DESC LIMIT 1) AS piece
                         FROM routing.edges e JOIN osm.road_segments s USING (id)
                         WHERE ST_Intersects(e.geom,{BOX}) AND s.highway = 'motorway' AND s.ref LIKE 'I 30%'),
                   two AS (SELECT * FROM c ORDER BY ST_Length(piece) DESC LIMIT 2),
                   a AS (SELECT ref, ST_LineInterpolatePoint(piece, 0.7) AS p FROM two ORDER BY id LIMIT 1),
                   b AS (SELECT piece FROM two ORDER BY id DESC LIMIT 1)
              SELECT {frame.xy_sql('a.p')}, {frame.xy_sql('ST_ClosestPoint(b.piece, a.p)')}, a.ref
              FROM a, b"""
    return one(cur, sql)


def query_decks(cur, frame):
    """Junctions whose every edge is on a bridge: roads meeting on a bridge deck."""
    sql = f"""SELECT v.id, {frame.xy_sql('v.geom')}, {vertex_degree_sql()} AS degree,
                     (SELECT array_agg(DISTINCT coalesce(s.name, s.highway) ORDER BY coalesce(s.name, s.highway))
                      FROM routing.edges e JOIN osm.road_segments s USING (id)
                      WHERE v.id IN (e.source, e.target)) AS roads
              FROM routing.vertices v
              WHERE ST_Intersects(v.geom,{BOX}) AND {vertex_degree_sql()} >= 3 AND {on_deck_sql()}
              ORDER BY 2"""
    decks = [{"vertex_id": vid, "x": x, "y": y, "degree": d, "roads": roads}
             for vid, x, y, d, roads in rows(cur, sql)]
    plain = sql.replace(frame.xy_sql('v.geom'), "v.id")
    record("junctions_on_bridge_decks", len(decks), plain,
           "junctions whose every edge is bridge=yes, drawn as diamonds above the crossing rings: "
           + "; ".join(", ".join(d["roads"]) for d in decks))
    named = [d for d in decks if set(DECK_STREETS) <= set(d["roads"])]
    if len(named) != 1:
        raise RuntimeError("expected one junction where the inset's two bridges meet")
    record("inset_deck_junction_degree", named[0]["degree"], plain,
           f"{' and '.join(DECK_STREETS)} meet here, every edge bridge=yes (vertex id resolved at render time)",
           shown=False)
    SUMMARY["deck_junctions"] = decks
    return decks, named[0]


# --------------------------------------------------------------------------
# Map layers
# --------------------------------------------------------------------------
WAYS = ("FROM osm.ways w", "w.geom", "w")
EDGES = ("FROM routing.edges e JOIN osm.road_segments s USING (id)", "e.geom", "s")


def base_layers(cur, frame, source, k=1.0, exclude_focus=True):
    """Neutral network: streets and ramps, I-30 main lanes, and bridges over a
    white casing so the freeway visibly passes under; k scales the widths."""
    from_clause, geom, t = source
    where = f"{from_clause} WHERE ST_Intersects({geom},{BOX})"
    if exclude_focus:
        where += f" AND {t}.way_id <> {FOCUS_WAY}"
    bridge = f"coalesce({t}.bridge,'') = 'yes'"
    i30 = f"{t}.highway = 'motorway'"
    return [
        kit.path_layer(cur, frame, f"{where} AND NOT {bridge} AND NOT {i30}", geom=geom,
                       stroke=P["road_major"], stroke_width=1.2 * k, simplify_px=0),
        kit.path_layer(cur, frame, f"{where} AND NOT {bridge} AND {i30}", geom=geom,
                       stroke=P["road_major"], stroke_width=2.4 * k, simplify_px=0),
        kit.path_layer(cur, frame, f"{where} AND {bridge}", geom=geom,
                       stroke="#ffffff", stroke_width=5 * k, stroke_linecap="butt", simplify_px=0),
        kit.path_layer(cur, frame, f"{where} AND {bridge}", geom=geom,
                       stroke=P["road_major"], stroke_width=1.4 * k, simplify_px=0),
    ]


def focus_layer(cur, frame, source):
    from_clause, geom, t = source
    return kit.path_layer(cur, frame, f"{from_clause} WHERE {t}.way_id = {FOCUS_WAY}", geom=geom,
                          stroke=P["blue"], stroke_width=4.5, simplify_px=0)


def ring_layer(points, r=5.5):
    """Crossing rings with a white halo, so a ring next to a dot reads as two marks."""
    d = circles_path(points, r)
    return (f'<path d="{d}" fill="none" stroke="#ffffff" stroke-width="3.6"/>'
            f'<path d="{d}" fill="none" stroke="{P["ink"]}" stroke-width="1.3"/>')


def diamonds_path(points, h):
    """One SVG path of diamonds (squares turned 45 degrees) with half-diagonal h."""
    return "".join(f"M{x:.1f},{y - h:.1f}l{h:g},{h:g}l{-h:g},{h:g}l{-h:g},{-h:g}Z" for x, y in points)


def deck_layer(points, h):
    return (f'<path d="{diamonds_path(points, h)}" fill="{P["ink"]}" stroke="#ffffff" stroke-width=".8" '
            f'stroke-linejoin="miter"/>')


def vertex_layers(cur, frame, deck_ids, r_junction=3.4, r_other=2.8, h_deck=4.0):
    """Vertices by degree (counted over the whole graph): hollow way boundaries /
    dead ends, filled junctions, and junctions on bridge decks as diamonds. The
    diamonds come last, above the crossing rings: a ramp can pass under a deck
    junction, and its rings must not make that junction read as a crossing."""
    sql = f"""SELECT v.id, {frame.xy_sql('v.geom')}, {vertex_degree_sql()}
              FROM routing.vertices v WHERE ST_Intersects(v.geom,{BOX})"""
    verts = rows(cur, sql)
    others = [(x, y) for _vid, x, y, d in verts if d < 3]
    junctions = [(x, y) for vid, x, y, d in verts if d >= 3 and vid not in deck_ids]
    decks = [(x, y) for vid, x, y, _d in verts if vid in deck_ids]
    if len(decks) != len(deck_ids):
        raise RuntimeError("a bridge-deck junction is missing from the vertex layer")
    return [f'<path d="{circles_path(others, r_other)}" fill="#ffffff" stroke="{P["ink"]}" stroke-width="1.2"/>',
            f'<path d="{circles_path(junctions, r_junction)}" fill="{P["ink"]}" stroke="#ffffff" stroke-width="1"/>',
            deck_layer(decks, h_deck)]


def street_labels(cur, frame, specs, cls="street"):
    """Street names beside their line (offset into the block), on the edge
    nearest a preferred spot; positions come from the edge geometry. `shift`
    slides the label along the edge (px, in the edge's direction)."""
    html = []
    for name, fx, fy, offset, shift in specs:
        mid = clipped_mid_sql("s.geom")
        at = f"least(1,greatest(0,{mid}+{shift / frame.s!r}/ST_Length(s.geom::geography)))"
        sql = f"""SELECT s.name, s.ref, {frame.xy_sql(f'ST_LineInterpolatePoint(s.geom,{at})')},
                         {frame.xy_sql(f'ST_LineInterpolatePoint(s.geom,greatest(0,{at}-4/ST_Length(s.geom::geography)))')},
                         {frame.xy_sql(f'ST_LineInterpolatePoint(s.geom,least(1,{at}+4/ST_Length(s.geom::geography)))')}
                  FROM osm.road_segments s WHERE ST_Intersects(s.geom,{BOX}) AND s.name = %s"""
        best = min(rows(cur, sql, (name,)),
                   key=lambda r: math.hypot(r[2] - fx * frame.width, r[3] - fy * frame.height))
        nm, ref, x, y, x0, y0, x1, y1 = best
        angle = upright(math.degrees(math.atan2(y1 - y0, x1 - x0)))
        rad = math.radians(angle)
        x, y = x - math.sin(rad) * offset, y + math.cos(rad) * offset
        text = short_name(nm)
        SUMMARY["labels"][text] = {"osm_name": nm}
        html.append(f'<div class="{cls}" style="left:{x:.1f}px;top:{y:.1f}px;'
                    f'transform:translate(-50%,-50%) rotate({angle:.1f}deg)">{kit.esc(text)}</div>')
    return "".join(html)


def along_label(points, text, offset, cls="street focus"):
    """Label along a line: points = (x, y) of the anchor and two points around it."""
    x, y, x0, y0, x1, y1 = points
    angle = upright(math.degrees(math.atan2(y1 - y0, x1 - x0)))
    rad = math.radians(angle)
    x, y = x - math.sin(rad) * offset, y + math.cos(rad) * offset
    return (f'<div class="{cls}" style="left:{x:.1f}px;top:{y:.1f}px;'
            f'transform:translate(-50%,-50%) rotate({angle:.1f}deg)">{text}</div>')


def panel_ways(cur, frame):
    layers = base_layers(cur, frame, WAYS)
    layers.append(focus_layer(cur, frame, WAYS))
    pts = rows(cur, f"""SELECT {frame.xy_sql('geom')} FROM (SELECT DISTINCT (ST_DumpPoints(geom)).geom AS geom
                         FROM osm.ways WHERE ST_Intersects(geom,{BOX})) p""")
    layers.append(f'<path d="{circles_path(pts, 1.5)}" fill="{P["muted"]}"/>')
    return layers


ARROW_MIN_M = 15            # one-way pieces shorter than this inside the box carry no arrowhead


def panel_graph(cur, frame, focus, crossings, deck_ids):
    layers = base_layers(cur, frame, EDGES)
    layers.append(focus_layer(cur, frame, EDGES))
    # One arrowhead per one-way edge, at the middle of its part inside the box.
    mid = clipped_mid_sql("e.geom")
    sql = f"""SELECT e.cost > 0, {frame.xy_sql(f'ST_LineInterpolatePoint(e.geom,{mid})')},
                     {frame.xy_sql(f'ST_LineInterpolatePoint(e.geom,greatest(0,{mid}-3/e.length_m))')},
                     {frame.xy_sql(f'ST_LineInterpolatePoint(e.geom,least(1,{mid}+3/e.length_m))')}
              FROM routing.edges e JOIN osm.road_segments s USING (id)
              WHERE ST_Intersects(e.geom,{BOX}) AND (e.cost < 0) <> (e.reverse_cost < 0)
                AND s.way_id <> {FOCUS_WAY}
                AND ST_Length(ST_Intersection(e.geom,{BOX})::geography) >= {ARROW_MIN_M}"""
    arrows = []
    for forward, x, y, x0, y0, x1, y1 in rows(cur, sql):
        arrows.append(arrow_path(x, y, math.atan2(y1 - y0, x1 - x0) + (0 if forward else math.pi)))
    min_ft = kit.feet(ARROW_MIN_M)
    drawn = record("arrowheads_drawn", len(arrows) + len(focus["edges"]),
                   f"one per one-way edge with at least {ARROW_MIN_M} m ({min_ft} ft) inside the box, "
                   f"and one on every edge of way {FOCUS_WAY}", shown=False)
    # The one-way edges left without an arrowhead, and proof that they are the
    # shortest one-way pieces on the map (the legend calls them too short for one).
    sql = f"""WITH t AS (SELECT ST_Length(ST_Intersection(e.geom,{BOX})::geography) AS len,
                                (s.way_id = {FOCUS_WAY}
                                 OR ST_Length(ST_Intersection(e.geom,{BOX})::geography) >= {ARROW_MIN_M}) AS arrow
                         FROM routing.edges e JOIN osm.road_segments s USING (id)
                         WHERE ST_Intersects(e.geom,{BOX}) AND (e.cost < 0) <> (e.reverse_cost < 0))
              SELECT count(*) FILTER (WHERE NOT arrow), count(*) FILTER (WHERE arrow),
                     max(len) FILTER (WHERE NOT arrow), min(len) FILTER (WHERE arrow) FROM t"""
    bare, with_arrow, longest_bare, shortest_with = one(cur, sql)
    if with_arrow != drawn or (bare and longest_bare >= shortest_with):
        raise RuntimeError("the one-way edges without an arrowhead are not the shortest pieces on the map")
    note = f"one-way edges whose piece inside the box is shorter than {ARROW_MIN_M} m ({min_ft} ft)"
    if bare:
        note += (f": the shortest one-way pieces on the map (longest {longest_bare:.1f} m; shortest piece "
                 f"with an arrowhead {shortest_with:.1f} m); the legend says '{bare} too short for one'")
    record("one_way_edges_without_arrowhead", bare, sql, note)
    focus_arrows = [arrow_path((ax + bx) / 2, (ay + by) / 2, math.atan2(by - ay, bx - ax), 8, 3.8)
                    for _, _, _, _, _, _, ax, ay, bx, by in focus["edges"]]
    layers.append(f'<path d="{"".join(arrows)}" fill="{P["muted"]}"/>')
    layers.append(f'<path d="{"".join(focus_arrows)}" fill="{P["ink"]}"/>')
    # Rings first, vertices on top: a junction beside a crossing stays a whole dot,
    # and a junction on a bridge deck (a diamond) stays visible above the rings of
    # the roads passing under it.
    layers.append(ring_layer([(c["x"], c["y"]) for c in crossings]))
    layers.extend(vertex_layers(cur, frame, deck_ids))
    chips = []
    for i, (_, _, _, _, cx, cy, *_rest) in enumerate(focus["edges"], start=1):
        chips.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="9" fill="{P["blue"]}" stroke="#ffffff" stroke-width="1.5"/>'
                     f'<text x="{cx:.1f}" y="{cy + 4.3:.1f}" text-anchor="middle" font-size="12.5" '
                     f'font-weight="700" fill="#ffffff">{i}</text>')
    layers.append("".join(chips))
    return layers


# --------------------------------------------------------------------------
# Inset: the two bridges that meet on one deck above I-30
# --------------------------------------------------------------------------
INSET_BOX = {"left": 236, "top": 413, "width": 238, "head": 19, "map_h": 84}
INSET_RING_R = 6


def carriageway_ys(cur, z, window, x):
    """Inset-pixel y of every I-30 main-lane line where it crosses inset column x,
    with the local angle of each line (degrees, screen axes)."""
    sql = f"""SELECT e.id, (d).path[1], {z.xy_sql('(d).geom')}
              FROM (SELECT e.id, ST_DumpPoints(e.geom) AS d FROM routing.edges e JOIN osm.road_segments s USING (id)
                    WHERE s.highway = 'motorway' AND ST_Intersects(e.geom,{window})) e ORDER BY 1, 2"""
    lines = {}
    for eid, _i, px, py in rows(cur, sql):
        lines.setdefault(eid, []).append((px, py))
    hits = []
    for pts in lines.values():
        for (ax, ay), (bx, by) in zip(pts, pts[1:]):
            if min(ax, bx) <= x <= max(ax, bx) and ax != bx:
                t = (x - ax) / (bx - ax)
                hits.append((ay + t * (by - ay), math.degrees(math.atan2(by - ay, bx - ax))))
    return sorted(hits)


def inset_window(crossings, deck):
    """Panel-pixel window the inset magnifies: centered on the deck junction and
    the crossings of its two bridges close to it (within 60% of the window's
    half-width), so none of their rings is cut."""
    width, height = INSET_BOX["width"] - 2, INSET_BOX["map_h"]
    half_w = width / INSET_ZOOM / 2
    near = [c for c in crossings if set(c["bridge_streets"]) & set(DECK_STREETS)
            and math.hypot(c["x"] - deck["x"], c["y"] - deck["y"]) <= 0.6 * half_w]
    pts = [(deck["x"], deck["y"])] + [(c["x"], c["y"]) for c in near]
    cx = (min(p[0] for p in pts) + max(p[0] for p in pts)) / 2
    cy = (min(p[1] for p in pts) + max(p[1] for p in pts)) / 2
    if (max(p[1] for p in pts) - min(p[1] for p in pts)) * INSET_ZOOM + 2 * (INSET_RING_R + 2) > height:
        raise RuntimeError("the inset is too short for the crossings it centers on")
    x0, y0 = cx - half_w, cy - height / INSET_ZOOM / 2
    return x0, y0, x0 + width / INSET_ZOOM, y0 + height / INSET_ZOOM


def inset_html(cur, frame, crossings, deck_ids, deck, window, n_crossings):
    """Magnified window on the deck junction and the I-30 lanes under it,
    placed in the bottom right of the graph panel."""
    b = INSET_BOX
    width, height = b["width"] - 2, b["map_h"]
    x0, y0, x1, y1 = window
    z = frame.zoom(INSET_ZOOM, x0, y0, width, height)
    area = frame.window_sql(x0, y0, x1, y1)
    SUMMARY["inset_window_panel_px"] = [x0, y0, x1, y1]
    layers = base_layers(cur, z, EDGES, k=1.35, exclude_focus=False)
    # Rings whose center lies within 3 panel px of the window still show in the
    # inset; the header counts exactly the rings drawn.
    m = 3
    inside = [c for c in crossings if x0 - m <= c["x"] <= x1 + m and y0 - m <= c["y"] <= y1 + m]
    layers.append(ring_layer([((c["x"] - x0) * INSET_ZOOM, (c["y"] - y0) * INSET_ZOOM) for c in inside],
                             r=INSET_RING_R))
    layers.extend(vertex_layers(cur, z, deck_ids, r_junction=4, r_other=3.2, h_deck=4.6))
    sql = (f"SELECT count(*) FROM ({CROSSINGS_SQL.replace('__XY__', 'pt')}) c "
           f"WHERE ST_Intersects(ST_SetSRID(ST_Point(c.st_x, c.st_y), 4326), "
           f"{frame.window_sql(x0 - m, y0 - m, x1 + m, y1 + m)})")
    if one(cur, sql)[0] != len(inside):
        raise RuntimeError("the inset's crossing count differs between its pixel window and its map window")
    n_inside = record("inset_crossings_shown", len(inside), sql,
                      f"rings in the inset, shown as '{len(inside)} of the {n_crossings} crossings'; edge pairs "
                      + "; ".join(f"{a}/{b_}" for a, b_ in (c["edges"] for c in inside)))
    # I-30 label between the two carriageways, near the left edge of the inset.
    lx = 0.13 * width
    ys = carriageway_ys(cur, z, area, lx)
    if len(ys) < 1:
        raise RuntimeError("no I-30 main lane at the inset label column")
    top_y, angle = ys[0]
    low_y = ys[1][0] if len(ys) > 1 else height + 12
    i30_ref = one(cur, f"""SELECT s.ref FROM routing.edges e JOIN osm.road_segments s USING (id)
                           WHERE s.highway = 'motorway' AND ST_Intersects(e.geom,{area}) LIMIT 1""")[0]
    SUMMARY["labels"]["I-30 (inset)"] = {"osm_ref": i30_ref}
    dx, dy = (deck["x"] - x0) * INSET_ZOOM, (deck["y"] - y0) * INSET_ZOOM
    labels = (f'<div class="inset-note major" style="left:{lx:.1f}px;top:{(top_y + min(low_y, height)) / 2:.1f}px;'
              f'transform:translate(-50%,-50%) rotate({upright(angle):.1f}deg)">{kit.esc(ref_label(i30_ref))}</div>'
              f'<div class="inset-note" style="left:{dx - 8:.1f}px;top:{dy - 3:.1f}px;'
              f'transform:translate(-100%,-50%)">shared node</div>')
    svg = kit.svg(z, *layers)
    # A pointer on the top edge, under the middle of the magnified window, ties the
    # inset to the crossings right above it (a frame drawn around the window would
    # cut through their rings).
    tail_x = (x0 + x1) / 2 - b["left"]
    tail = (f'<svg class="inset-tail" width="16" height="10" viewBox="0 0 16 10" style="left:{tail_x - 8:.1f}px">'
            f'<path d="M0,10L8,1L16,10" fill="#ffffff" stroke="{P["ink"]}" stroke-opacity=".3" '
            f'stroke-width="1"/></svg>')
    return (f'<div class="inset" style="left:{b["left"]}px;top:{b["top"]}px;width:{b["width"]}px">{tail}'
            f'<div class="inset-head"><b>{n_inside} of the {n_crossings} crossings</b>'
            f'<span>{INSET_ZOOM:g}× zoom</span></div>'
            f'<div class="inset-map" style="width:{width}px;height:{height}px">{svg}{labels}</div>'
            f'</div>')


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------
def swatch(kind):
    ink, muted = P["ink"], P["muted"]
    shapes = {
        "focus": f'<line x1="2" y1="8" x2="32" y2="8" stroke="{P["blue"]}" stroke-width="4" stroke-linecap="round"/>',
        "node": f'<line x1="2" y1="8" x2="32" y2="8" stroke="{P["road_major"]}" stroke-width="1.2"/>'
                f'<circle cx="9" cy="8" r="1.5" fill="{muted}"/><circle cx="17" cy="8" r="1.5" fill="{muted}"/>'
                f'<circle cx="25" cy="8" r="1.5" fill="{muted}"/>',
        "junction": f'<circle cx="17" cy="8" r="3.4" fill="{ink}"/>',
        "deck": f'<path d="{diamonds_path([(17, 8)], 4.0)}" fill="{ink}"/>',
        "minor": f'<circle cx="17" cy="8" r="2.8" fill="#fff" stroke="{ink}" stroke-width="1.2"/>',
        "arrow": f'<line x1="2" y1="8" x2="32" y2="8" stroke="{P["road_major"]}" stroke-width="1.2"/>'
                 f'<path d="{arrow_path(17, 8, 0)}" fill="{muted}"/>',
        "ring": f'<circle cx="17" cy="8" r="5.5" fill="none" stroke="{ink}" stroke-width="1.3"/>',
        "bridge": f'<line x1="4" y1="14" x2="30" y2="2" stroke="{P["road_major"]}" stroke-width="2.4"/>'
                  f'<line x1="17" y1="0" x2="17" y2="16" stroke="#fff" stroke-width="5"/>'
                  f'<line x1="17" y1="0" x2="17" y2="16" stroke="{P["road_major"]}" stroke-width="1.4"/>',
    }
    return f'<svg width="34" height="16" viewBox="0 0 34 16">{shapes[kind]}</svg>'


def main() -> None:
    conn = kit.connect()
    cur = conn.cursor()
    frame = BoxFrame.for_box(cur, BBOX, PANEL_W)
    SUMMARY["frame"] = {"width_px": frame.width, "height_px": frame.height, "px_per_m": frame.s,
                        "rotation_from_utm_grid_deg": frame.rotation_deg}
    n = query_numbers(cur)
    crossings = query_crossings(cur, frame)
    decks, deck = query_decks(cur, frame)
    deck_ids = {d["vertex_id"] for d in decks}
    if n["junctions_off_decks"] + len(decks) != n["junctions"]:
        raise RuntimeError("junctions on and off bridge decks do not add up to all junctions")
    focus = query_focus(cur, frame)
    hall_name, hall_x, hall_y = one(cur, f"SELECT name, {frame.xy_sql('geom')} FROM osm.places WHERE name = %s",
                                    (CITY_HALL,))
    card = focus["card"]
    num = SUMMARY["numbers"]
    n_cross = num["crossings_without_shared_vertex"]["value"]
    n_cross_junctions = num["vertices_at_crossing_points"]["value"]

    # ---- labels shared by both panels (same positions) ----
    # (OSM name, preferred spot as a fraction of the panel, offset from the line in px
    # (the sign picks the side of the street), shift along the edge in px). Each label
    # sits outside the block that the card's trip back drives around; S Saint Paul St
    # goes on its long stretch south of Corsicana St, clear of Cadiz St and the ramps.
    # The street where the blue way starts (queried) is labeled on its last block
    # before the way, inside the empty block between it and Browder St. The street
    # at the other end only crosses the panel's top right corner, between two
    # junctions, with Cadiz St's continuation and another street running through
    # that corner; there is no room for its label, so the way card and legend name it.
    specs = [("Canton Street", 0.44, 0.27, -11, 0), ("South Ervay Street", 0.40, 0.40, -11, 0),
             ("Browder Street", 0.17, 0.62, 11, 0), ("South Saint Paul Street", 0.83, 0.485, -13, 0),
             (focus["start_osm"], 0.117, 0.668, -13, 0)]
    streets = street_labels(cur, frame, specs)
    SUMMARY["labels"][focus["start"]] = {"osm_name": focus["start_osm"],
                                         "where": "map label (both panels), way card and legend"}
    SUMMARY["labels"][focus["end"]] = {"osm_name": focus["end_osm"],
                                       "where": "way card and legend (no map label: the street crosses only "
                                                "the panel corner)"}
    (ix0, iy0, ix1, iy1, i30_ref) = query_i30_label(cur, frame)
    i30_angle = upright(math.degrees(math.atan2(iy1 - iy0, ix1 - ix0)) + 90)
    i30 = (f'<div class="street major" style="left:{(ix0 + ix1) / 2:.1f}px;top:{(iy0 + iy1) / 2:.1f}px;'
           f'transform:translate(-50%,-50%) rotate({i30_angle:.1f}deg)">{kit.esc(ref_label(i30_ref))}</div>')
    SUMMARY["labels"][ref_label(i30_ref)] = {"osm_ref": i30_ref}
    # The building's point lies about 20 m inside the west edge, in the open plaza;
    # the label starts just left of it so it clears the street to the east.
    hall = (f'<div class="place" style="left:{max(hall_x - 8, 6):.1f}px;top:{hall_y:.1f}px;transform:translate(0,-50%)">'
            f'{kit.esc(hall_name)}</div>')
    SUMMARY["labels"][hall_name] = {"osm_places_name": hall_name}
    cadiz = short_name(focus["name"])
    left_focus = along_label(focus["label_at"],
                             f'<b>{kit.esc(cadiz)}</b> · OSM way {FOCUS_WAY}, {focus["nodes"]} nodes', -18)
    right_focus = along_label(focus["label_at"],
                              f'<b>{kit.esc(cadiz)}</b> · OSM way {FOCUS_WAY}, {len(focus["edges"])} edges', -18)
    scale = scale_bar(frame, "scale bar, both map panels (same scale)", max_px=140)
    attribution = '<div class="attribution">© OpenStreetMap contributors</div>'
    window = inset_window(crossings, deck)
    inset = inset_html(cur, frame, crossings, deck_ids, deck, window, n_cross)

    left = kit.svg(frame, *panel_ways(cur, frame)) + streets + i30 + hall + left_focus + scale + attribution
    right = (kit.svg(frame, *panel_graph(cur, frame, focus, crossings, deck_ids))
             + streets + i30 + hall + right_focus + inset + scale + attribution)
    bare = num["one_way_edges_without_arrowhead"]["value"]
    if bare + SUMMARY["checks"]["arrowheads_drawn"]["value"] != n["one_way"]:
        raise RuntimeError("one-way edges with and without an arrowhead do not add up")
    arrow_note = f"; {bare} too short for one" if bare else ""

    # ---- cards ----
    # US units for display only, from the unrounded meters: the whole way (over a
    # quarter mile) in miles, block-scale lengths in feet, so the edge and the trip
    # back around the block compare in one unit; prose spells the unit out.
    way_length = shown_length(f"length of OSM way {FOCUS_WAY} ({cadiz}), way card note", focus["length"],
                              f"{kit.miles(focus['length'], 2)} miles")
    edge_length = shown_length(f"length of edge {CARD_EDGE}, edge card field", card["length"],
                               f"{kit.feet(card['length'])} ft")
    edge_speed = shown_speed(f"speed of edge {CARD_EDGE}, edge card field", card["kph"],
                             f"{kit.mph(card['kph'])} mph")
    default_speed = shown_speed(f"default speed of {card['highway']} roads (class median), edge card note",
                                card["class_mph"] * MPH, f"{kit.mph(card['class_mph'] * MPH)} mph")
    trip_back = shown_length(f"modeled trip back around the block, end of edge {CARD_EDGE} to its start, "
                             "edge card note", card["back_m"], f"{kit.feet(card['back_m'])} feet")
    way_card = f"""
<div class="card">
  <div class="card-head">{swatch('focus')}<b>OSM way {FOCUS_WAY}</b><span>{kit.esc(cadiz)}</span></div>
  <div class="fields">
    <div><span class="k">highway</span><span class="v">{kit.esc(focus['highway'])}</span></div>
    <div><span class="k">oneway</span><span class="v">{kit.esc(focus['oneway'] or 'none')}</span></div>
    <div><span class="k">maxspeed</span><span class="v">{kit.esc(focus['maxspeed'] or 'none')}</span></div>
    <div><span class="k">nodes</span><span class="v">{focus['nodes']}</span></div>
  </div>
  <p class="card-note">One line of {way_length} from {kit.esc(focus['start'])} to {kit.esc(focus['end'])};
  past {kit.esc(focus['end'])}, {kit.esc(cadiz)} continues as way {focus['continues']}.
  The import cuts it at the {len(focus['cut_streets'])} inner nodes it shares with
  {kit.esc(join_names(focus['cut_streets']))}.</p>
</div>"""
    seq = str(card["id"])[-3:]
    edge_card = f"""
<div class="card">
  <div class="card-head"><span class="num-chip">{card['sequence']}</span><b>Edge {str(card['id'])[:-3]}<span class="seq">{seq}</span></b>
  <span>{kit.esc(cadiz)}, {kit.esc(short_name(join_names(card['from_street'])))} → {kit.esc(short_name(join_names(card['to_street'])))}</span></div>
  <div class="fields">
    <div><span class="k">length</span><span class="v">{edge_length}</span></div>
    <div><span class="k">speed</span><span class="v">{edge_speed}</span></div>
    <div><span class="k">cost</span><span class="v">{card['cost']:.1f} s</span></div>
    <div><span class="k">reverse_cost</span><span class="v">{minus(card['reverse_cost'])}</span></div>
  </div>
  <p class="card-note">No maxspeed tag: {default_speed} is the default for {kit.esc(card['highway'])} roads, their median
  posted speed across the Dallas-area extract. {minus(card['reverse_cost'])} closes the wrong way; the modeled trip back is
  {trip_back}, {card['back_s']:.1f} s around the block via {kit.esc(join_names(short_name(v) for v in card['back_via']))}.</p>
</div>"""

    side = f"""
<div class="block">
  <p class="label">Key numbers</p>
  <div class="stat"><b>{n['ways']} → {n['edges']}</b><span>OSM ways → edges in these blocks; {n['vertices']} of their {n['nodes']} nodes become vertices</span></div>
  <div class="stat"><b>{n_cross} → {n_cross_junctions}</b>
    <span>crossings without a shared node → junctions; {num['crossings_with_i30_main_lanes']['value']} are I-30 main lanes under a street bridge</span></div>
  <div class="stat"><b>{n['city_ways']:,} → {n['city_edges']:,}</b><span>ways → edges across the Dallas-area extract, joined at {n['city_vertices']:,} vertices</span></div>
  <div class="stat"><b>{n['city_shared_xy']}</b><span>segment ends where two different OSM nodes share a coordinate, so matching ends by coordinate adds no false junction</span></div>
</div>
<div class="block">
  <p class="label">Legend</p>
  <div class="legend">
    <div class="row">{swatch('focus')}<span>{kit.esc(cadiz)}, {kit.esc(focus['start'])} to {kit.esc(focus['end'])}: one OSM way, cut into {len(focus['edges'])} edges</span></div>
    <div class="row">{swatch('node')}<span>OSM node (left panel)</span></div>
    <div class="row">{swatch('junction')}<span>Junction: 3 or more edges meet ({n['junctions_off_decks']})</span></div>
    <div class="row">{swatch('deck')}<span>Junction on a bridge deck ({len(decks)})</span></div>
    <div class="row">{swatch('minor')}<span>Vertex with 1 or 2 edges: way boundary or dead end ({n['minor_vertices']})</span></div>
    <div class="row">{swatch('arrow')}<span>One-way edge, open in arrow direction ({n['one_way']} of {n['edges']}{arrow_note})</span></div>
    <div class="row">{swatch('ring')}<span>Crossing with no shared node: not connected ({n_cross})</span></div>
    <div class="row">{swatch('bridge')}<span>Bridge (OSM bridge=yes), drawn over the road below</span></div>
  </div>
</div>
<div class="block">
  <p class="label">How it's computed</p>
  <p class="note">The import cuts each way at every node it shares with another drivable way; edge id = way id × 1000 + sequence.
  <strong>routing.rebuild_network()</strong> derives vertices with pgr_extractVertices and sets cost = length ÷ speed in seconds, −1 against a one-way.
  Crossings are edge pairs whose lines intersect (ST_Intersects) without a common vertex.</p>
</div>"""

    main_html = f"""
<div class="panels">
  <section class="panel">
    <h2 class="panel-title"><span class="step">Before</span>OpenStreetMap ways, as mapped</h2>
    <div class="map" style="width:{frame.width}px;height:{frame.height}px">{left}</div>
    {way_card}
  </section>
  <section class="panel">
    <h2 class="panel-title"><span class="step">After</span>Routable graph: ways cut at shared nodes</h2>
    <div class="map" style="width:{frame.width}px;height:{frame.height}px">{right}</div>
    {edge_card}
  </section>
</div>
<div class="side">{side}</div>"""
    extra_css = f"""
main {{ gap: 26px; }}
.panels {{ display: flex; gap: 20px; flex: none; }}
.panel {{ display: flex; flex-direction: column; width: {frame.width}px; }}
.panel-title {{ font-size: 15px; font-weight: 600; margin: 0 0 6px; display: flex; gap: 9px; align-items: baseline; }}
.panel-title .step {{ color: var(--muted); font-size: 12.5px; letter-spacing: .08em; text-transform: uppercase; }}
.street {{ position: absolute; font-size: 12.5px; color: var(--muted); white-space: nowrap; letter-spacing: .01em;
  text-shadow: 0 0 2px #f2f5f8, 0 0 3px #f2f5f8, 0 0 4px #f2f5f8; }}
.street.major {{ font-weight: 600; color: var(--ink); }}
.street.focus {{ color: var(--ink); font-size: 13px; }}
.street.focus b {{ font-weight: 600; }}
.scalebar {{ background: rgba(242,245,248,.88); padding: 3px 6px 2px; left: 6px; bottom: 6px; }}
.inset {{ position: absolute; background: #fff; border-radius: 3px; box-shadow: 0 0 0 1px rgba(16,17,38,.16); }}
.inset-head {{ display: flex; justify-content: space-between; align-items: baseline; padding: 2px 7px 0;
  height: {INSET_BOX['head']}px; font-size: 13px; line-height: 17px; }}
.inset-head b {{ font-weight: 600; }}
.inset-head span {{ font-size: 12px; color: var(--muted); }}
.inset-map {{ position: relative; overflow: hidden; background: var(--map); margin: 0 1px 1px;
  border-radius: 0 0 2px 2px; }}
.inset-note {{ position: absolute; font-size: 12px; color: var(--ink); white-space: nowrap;
  text-shadow: 0 0 2px #f2f5f8, 0 0 3px #f2f5f8, 0 0 4px #f2f5f8; }}
.inset-note.major {{ font-weight: 600; }}
.inset-tail {{ position: absolute; top: -9px; display: block; }}
.attribution {{ font-size: 12px; }}
.card {{ margin-top: 7px; border-top: 1px solid var(--hair); padding-top: 6px; }}
.card-head {{ display: flex; align-items: center; gap: 7px; font-size: 14px; margin: 0 0 4px; white-space: nowrap; }}
.card-head b {{ font-weight: 600; }}
.card-head span {{ color: var(--muted); }}
.card-head .seq {{ color: var(--muted); }}
.num-chip {{ display: inline-block; width: 18px; height: 18px; border-radius: 50%; background: var(--blue);
  color: #fff !important; font-size: 12px; font-weight: 700; text-align: center; line-height: 18px; }}
.fields {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 0 12px; margin: 0 0 4px; }}
.fields div {{ display: flex; flex-direction: column; }}
.fields .k {{ font-size: 12px; color: var(--muted); }}
.fields .v {{ font-size: 17px; font-weight: 600; font-variant-numeric: tabular-nums; line-height: 1.2; }}
.card-note {{ font-size: 13px; line-height: 1.38; color: var(--muted); margin: 0; }}
.side {{ gap: 22px; }}
.side .block {{ padding-top: 16px; }}
.side .block:first-child {{ padding-top: 0; }}
.side .stat {{ margin: 0 0 9px; }}
.side .stat b {{ font-size: 24px; white-space: nowrap; }}
.side .stat span {{ font-size: 14px; }}
.side .legend {{ gap: 9px; }}
.legend .row svg {{ flex: none; }}
"""
    title = "Junctions come only from shared OSM nodes, so I-30 never meets its bridges"
    subtitle = (f"Same blocks beside {hall_name}, same scale: OpenStreetMap ways as mapped (left), "
                "and the graph after splitting ways at shared nodes (right).")
    if len(title) > 75 or len(subtitle) > 150:
        raise RuntimeError("title or subtitle too long")
    # Gallery caption and alt text, from the same queried values as the page.
    i30_name = ref_label(i30_ref)
    caption = (f"Blocks beside {hall_name}: OpenStreetMap way {FOCUS_WAY} ({cadiz}) is cut into "
               f"{len(focus['edges'])} routable edges where it shares nodes with cross streets. Street bridges "
               f"cross {i30_name} and freeway ramps {n_cross} times with no shared node: "
               f"{n_cross_junctions} junctions.")
    alt = (f"Two same-scale maps beside {hall_name}: OpenStreetMap ways with their nodes, and the routable "
           f"graph, where one blue {cadiz} way becomes {len(focus['edges'])} edges and {n_cross} ringed crossings "
           f"of street bridges over {i30_name} and freeway ramps stay unconnected.")
    if len(caption) > 230 or not 70 < len(alt) <= 260:
        raise RuntimeError(f"caption ({len(caption)}) or alt text ({len(alt)}) out of bounds")
    html = kit.page_custom(eyebrow=EYEBROW, title=title, subtitle=subtitle, main_html=main_html,
                           folio=FOLIO, extra_css=extra_css)
    SUMMARY.update(title=title, subtitle=subtitle, caption=caption, alt=alt)
    kit.render(NAME, html, SUMMARY)


if __name__ == "__main__":
    main()
