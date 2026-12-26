# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Figure 03 · Directed routing: the same two corners, opposite directions.

Routes one pair of street corners on either side of the Trinity River in both
directions on the directed graph (routing.route_summary / routing.route) and
maps both routes over the OpenStreetMap street network. Every number and name
on the figure is queried at render time and written, with the SQL that
produced it, to portfolio-screenshots/figure-data/03-one-way-return.json.

Units: the queries measure in meters and seconds; lengths are converted to US
customary units only for display, from the unrounded meters. Trip lengths
read in miles with two decimals ("1.27 mi"), the road both routes share in
feet, and the scale bar (kit.scale_bar) in miles or feet. Times stay m:ss and
seconds. The JSON keeps the raw meters under *_m keys and lists every shown
length with its raw value under "display_units".

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/03-one-way-return.py

All queries are read-only and take a few seconds, so nothing is cached.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402
from kit import esc  # noqa: E402

NAME = "03-one-way-return"
FOLIO = "03 / 06"
EYEBROW = "Dallas, Texas · Directed routing"
BBOX = (-96.8262, 32.7599, -96.8035, 32.7793)          # west, south, east, north
ORIGIN_PT = (-96.808345, 32.774445)                      # Hotel Street & Reunion Boulevard
DESTINATION_PT = (-96.816033, 32.762528)                 # East Greenbriar Lane & Trinity River Circle
SNAP_M = 15
VIADUCT = "Houston Street Viaduct"   # OSM name of the one-way river crossing used by the outbound
RIVER = "Trinity River"
PLACES = ("West End Historic District", "Methodist Dallas Medical Center")
MAP_W, MAP_H = 1040, 690
P = kit.PALETTE
UTM = kit.EPSG

SUMMARY: dict = {"figure": NAME, "folio": FOLIO, "display_units": [], "numbers": {}, "names": {}, "checks": {},
                 "labels": {}}


def fetch(cur, sql: str, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


def record(key: str, value, display: str | None, sql: str | None = None, params=(), **extra) -> None:
    """Keep every displayed (or checked) value with the query that produced it."""
    entry = {"value": value, "display": display}
    if sql:
        entry.update(sql=" ".join(sql.split()), params=list(params))
    entry.update(extra)
    SUMMARY["numbers"][key] = entry


def show_length(what: str, meters, text: str) -> str:
    """Record a length exactly as the figure shows it, beside its raw unrounded
    meters (display_units), and return the text for the page."""
    SUMMARY["display_units"].append({"what": what, "meters": float(meters), "shown": text})
    return text


ABBREVIATIONS = {"Boulevard": "Blvd", "Street": "St", "Lane": "Ln", "Avenue": "Ave", "Circle": "Cir",
                 "Drive": "Dr", "Road": "Rd", "East": "E", "West": "W", "North": "N", "South": "S"}


def short(name: str) -> str:
    """Postal-style abbreviation of an OSM street name, for compact map labels."""
    return " ".join(ABBREVIATIONS.get(word, word) for word in name.split())


# ---------------------------------------------------------------------------
# Queries (all read-only)
# ---------------------------------------------------------------------------
Q_VERTEX = "SELECT routing.nearest_vertex(ST_SetSRID(ST_MakePoint(%s,%s),4326),%s)"
Q_SUMMARY = "SELECT status,total_seconds,total_meters,edge_ids FROM routing.route_summary(%s,%s)"
Q_STEPS = """SELECT r.step,r.edge_id,r.seconds,r.meters,rs.name,rs.highway,
                    (e.cost < 0) <> (e.reverse_cost < 0) AS one_way,rs.bridge
             FROM routing.route(%s,%s) r
             JOIN routing.edges e ON e.id = r.edge_id
             JOIN osm.road_segments rs ON rs.id = r.edge_id
             ORDER BY r.step"""
# One-way = exactly one direction of the edge is prohibited (cost -1).
Q_ONE_WAY = """SELECT sum(r.meters) FILTER (WHERE (e.cost < 0) <> (e.reverse_cost < 0)),sum(r.meters)
               FROM routing.route(%s,%s) r JOIN routing.edges e ON e.id = r.edge_id"""
Q_SHARED = """SELECT count(*),coalesce(sum(e.length_m),0) FROM routing.edges e
              WHERE e.id IN (SELECT edge_id FROM routing.route(%s,%s))
                AND e.id IN (SELECT edge_id FROM routing.route(%s,%s))"""
# The same Dijkstra over the same edges with every usable direction allowed
# both ways: what each trip would take if one-way rules did not exist.
Q_NO_ONE_WAY = """SELECT max(agg_cost) FROM pgr_dijkstra(
    'SELECT id,source,target,
            CASE WHEN cost > 0 THEN cost ELSE reverse_cost END AS cost,
            CASE WHEN reverse_cost > 0 THEN reverse_cost ELSE cost END AS reverse_cost
     FROM routing.edges',%s,%s,directed := true)"""
# Two-way edges have the same cost both ways, so one-way rules are the only
# source of a direction difference in this model.
Q_SYMMETRIC = """SELECT count(*) FROM routing.edges
                 WHERE cost > 0 AND reverse_cost > 0 AND cost <> reverse_cost"""
Q_CORNER = """SELECT DISTINCT rs.name FROM routing.edges e JOIN osm.road_segments rs ON rs.id = e.id
              WHERE %s IN (e.source,e.target) AND rs.name IS NOT NULL"""
# Caveat checks (not displayed): the return if only the named viaduct were
# two-way, and the best return forced over the end of the northbound
# Jefferson Boulevard Viaduct (an alternative river crossing).
Q_VIADUCT_TWO_WAY = """SELECT max(agg_cost) FROM pgr_dijkstra(
    format('SELECT e.id,e.source,e.target,e.cost,
                   CASE WHEN rs.name = %%L THEN e.cost ELSE e.reverse_cost END AS reverse_cost
            FROM routing.edges e JOIN osm.road_segments rs ON rs.id = e.id',%s::text),%s,%s,directed := true)"""
Q_VIA_LAST_VERTEX = """WITH j AS (
    SELECT e.target v FROM routing.edges e JOIN osm.road_segments rs ON rs.id = e.id
    WHERE rs.name = %s AND NOT EXISTS (
        SELECT 1 FROM routing.edges e2 JOIN osm.road_segments r2 ON r2.id = e2.id
        WHERE r2.name = %s AND e2.source = e.target))
    SELECT j.v,(SELECT total_seconds FROM routing.route_summary(%s,j.v))
               + (SELECT total_seconds FROM routing.route_summary(j.v,%s)) FROM j"""
ALTERNATIVE = "Jefferson Boulevard Viaduct"
# The viaduct as driven by the outbound: its pieces merged in travel order,
# whether every piece is one-way, and its compass bearing start -> end.
Q_VIADUCT = """WITH v AS (
                 SELECT ST_LineMerge(ST_Collect(r.geom ORDER BY r.step)) g,
                        bool_and((e.cost < 0) <> (e.reverse_cost < 0)) one_way,sum(r.meters) m
                 FROM routing.route(%s,%s) r
                 JOIN routing.edges e ON e.id = r.edge_id
                 JOIN osm.road_segments rs ON rs.id = r.edge_id
                 WHERE rs.name = %s)
               SELECT one_way,m,degrees(ST_Azimuth(ST_StartPoint(g),ST_EndPoint(g))) FROM v"""
# Where a route crosses the river, and the edge it crosses on.
Q_CROSSING = """SELECT ST_Intersection(r.geom,w.geom),rs.name,rs.bridge,
                       e.cost > 0 AND e.reverse_cost > 0 AS two_way
                FROM routing.route(%s,%s) r
                JOIN routing.edges e ON e.id = r.edge_id
                JOIN osm.road_segments rs ON rs.id = r.edge_id
                JOIN osm.water w ON w.kind = 'river' AND w.name = %s AND ST_Intersects(r.geom,w.geom)"""


def compass(bearing: float) -> str:
    return ("north", "east", "south", "west")[int(((bearing + 45) % 360) // 90)]


def scale_bar_length(bar_html: str, frame) -> tuple[str, float]:
    """The label kit.scale_bar printed ("0.25 mi", "500 ft") and the ground
    length in meters it stands for, checked against the drawn width."""
    texts = re.findall(r">([^<>]+)<", bar_html)
    width = re.search(r"width:([\d.]+)px", bar_html)
    match = re.fullmatch(r"([\d.,]+) (mi|ft)", texts[-1].strip()) if texts else None
    if not (match and width):
        raise SystemExit(f"cannot read the scale bar: {bar_html}")
    length_m = float(match[1].replace(",", "")) * {"mi": kit.METERS_PER_MILE, "ft": kit.METERS_PER_FOOT}[match[2]]
    if abs(float(width[1]) - length_m * frame.s) > 0.06:
        raise SystemExit(f"scale bar '{match[0]}' is {width[1]} px wide, not {length_m * frame.s:.1f} px")
    return match[0], length_m


def main() -> None:
    conn = kit.connect()
    cur = conn.cursor()

    # --- the pair and both routes --------------------------------------------
    origin = fetch(cur, Q_VERTEX, (*ORIGIN_PT, SNAP_M))[0][0]
    destination = fetch(cur, Q_VERTEX, (*DESTINATION_PT, SNAP_M))[0][0]
    SUMMARY["inputs"] = {"origin_point_lonlat": ORIGIN_PT, "destination_point_lonlat": DESTINATION_PT,
                         "snap_m": SNAP_M, "origin_vertex": origin, "destination_vertex": destination,
                         "vertex_sql": Q_VERTEX, "map_bbox_lonlat": BBOX,
                         "note": "Vertex ids are derived; they are resolved from the points at render time."}
    out_status, out_s, out_m, out_ids = fetch(cur, Q_SUMMARY, (origin, destination))[0]
    ret_status, ret_s, ret_m, ret_ids = fetch(cur, Q_SUMMARY, (destination, origin))[0]
    if (out_status, ret_status) != ("ok", "ok"):
        raise SystemExit(f"route status {out_status}/{ret_status}")
    SUMMARY["routes"] = {"outbound_edge_ids": out_ids, "return_edge_ids": ret_ids,
                         "note": "edge id = osm_way_id * 1000 + sequence; stable for this extract"}
    gap_s = ret_s - out_s
    gap_pct = 100 * gap_s / out_s
    # Trip lengths: miles with two decimals, from the unrounded meters.
    out_len = show_length("outbound trip length", out_m, f"{kit.miles(out_m, 2)} mi")
    ret_len = show_length("return trip length", ret_m, f"{kit.miles(ret_m, 2)} mi")
    record("outbound_seconds", out_s, f"{kit.minutes(out_s)} min", Q_SUMMARY, (origin, destination),
           shown_in="side panel, caption, alt text")
    record("outbound_trip_m", out_m, out_len, Q_SUMMARY, (origin, destination),
           shown_in="side panel (alt text spells out 'miles')")
    record("return_seconds", ret_s, f"{kit.minutes(ret_s)} min", Q_SUMMARY, (destination, origin),
           shown_in="side panel, caption, alt text")
    record("return_trip_m", ret_m, ret_len, Q_SUMMARY, (destination, origin),
           shown_in="side panel (alt text spells out 'miles')")
    record("gap_seconds", gap_s, f"{gap_s:.0f} s", derived="return_seconds - outbound_seconds, unrounded",
           shown_in="title, side panel")
    record("gap_percent", gap_pct, f"+{gap_pct:.0f}%", derived="100 * gap_seconds / outbound_seconds, unrounded",
           shown_in="side panel")

    out_steps = fetch(cur, Q_STEPS, (origin, destination))
    ret_steps = fetch(cur, Q_STEPS, (destination, origin))

    def streets(steps):
        seq = []
        for step in steps:
            name = step[4]
            if name and (not seq or seq[-1] != name):
                seq.append(name)
        return seq
    SUMMARY["names"]["outbound_streets"] = streets(out_steps)
    SUMMARY["names"]["return_streets"] = streets(ret_steps)
    SUMMARY["names"]["steps_sql"] = " ".join(Q_STEPS.split())

    one_way_m, total_m = fetch(cur, Q_ONE_WAY, (origin, destination))[0]
    one_way_pct = 100 * one_way_m / total_m
    # "1.24 mi of 1.27 mi outbound": part and whole are route lengths, both in miles with two decimals
    one_way_len = show_length("outbound length on one-way streets", one_way_m, f"{kit.miles(one_way_m, 2)} mi")
    total_len = show_length("outbound trip length, total of the one-way share", total_m,
                            f"{kit.miles(total_m, 2)} mi")
    if total_len != out_len:
        raise SystemExit(f"the outbound length would show as both {out_len} and {total_len}; revise the side panel")
    record("outbound_one_way_m", one_way_m, one_way_len, Q_ONE_WAY, (origin, destination),
           shown_in="side panel")
    record("outbound_m", total_m, total_len, Q_ONE_WAY, (origin, destination), shown_in="side panel")
    record("outbound_one_way_percent", one_way_pct, f"{one_way_pct:.0f}%",
           derived="100 * outbound_one_way_m / outbound_m, unrounded",
           shown_in="side panel ('almost all' in the viaduct callout)")
    shared_n, shared_m = fetch(cur, Q_SHARED, (origin, destination, destination, origin))[0]
    # block-scale length in a side-panel sentence: whole feet, unit spelled out
    shared_len = show_length("road shared by the two routes", shared_m, f"{kit.feet(float(shared_m))} feet")
    record("shared_road_m", float(shared_m), shared_len, Q_SHARED,
           (origin, destination, destination, origin), shared_edges=shared_n,
           shown_in="side panel")

    free_out = fetch(cur, Q_NO_ONE_WAY, (origin, destination))[0][0]
    free_ret = fetch(cur, Q_NO_ONE_WAY, (destination, origin))[0][0]
    record("outbound_seconds_ignoring_one_way", free_out, f"{kit.minutes(free_out)} min", Q_NO_ONE_WAY,
           (origin, destination), shown_in="How it's computed")
    record("return_seconds_ignoring_one_way", free_ret, f"{kit.minutes(free_ret)} min", Q_NO_ONE_WAY,
           (destination, origin), shown_in="How it's computed")
    asym = fetch(cur, Q_SYMMETRIC)[0][0]
    SUMMARY["checks"]["two_way_edges_with_direction_dependent_cost"] = {
        "value": asym, "sql": " ".join(Q_SYMMETRIC.split()),
        "meaning": "0 means one-way prohibitions are the only direction difference in the cost model"}
    if kit.minutes(free_out) != kit.minutes(free_ret) or asym:
        raise SystemExit("the 'ignoring one-way rules' sentence no longer holds; revise the copy")
    via_two_way = fetch(cur, Q_VIADUCT_TWO_WAY, (VIADUCT, destination, origin))[0][0]
    SUMMARY["checks"]["return_seconds_if_only_viaduct_two_way"] = {
        "value": via_two_way, "sql": " ".join(Q_VIADUCT_TWO_WAY.split()), "params": [VIADUCT, destination, origin],
        "meaning": "equal to return_seconds: the viaduct alone does not cause the gap, so the copy does not say it does"}
    alt_vertex, alt_s = fetch(cur, Q_VIA_LAST_VERTEX, (ALTERNATIVE, ALTERNATIVE, destination, origin))[0]
    SUMMARY["checks"]["return_seconds_forced_over_" + ALTERNATIVE.lower().replace(" ", "_")] = {
        "value": alt_s, "via_vertex": alt_vertex, "sql": " ".join(Q_VIA_LAST_VERTEX.split()),
        "params": [ALTERNATIVE, ALTERNATIVE, destination, origin],
        "meaning": "a near-equal alternative return: the exact return path is one of several close options"}

    # Corner names: the street the trips use at that corner first, then the cross street.
    def corner(vertex, route_street):
        names = sorted(n for (n,) in fetch(cur, Q_CORNER, (vertex,)))
        names.sort(key=lambda n: n != route_street)
        return names
    origin_names = corner(origin, streets(out_steps)[0])
    dest_names = corner(destination, streets(out_steps)[-1])
    origin_label = " & ".join(short(n) for n in origin_names[:2])
    dest_label = " & ".join(short(n) for n in dest_names[:2])
    SUMMARY["names"].update(origin_corner=origin_names, destination_corner=dest_names,
                            origin_label=origin_label, destination_label=dest_label,
                            corner_sql=" ".join(Q_CORNER.split()))

    # --- map frame and layers ------------------------------------------------
    frame = kit.Frame.fit(cur, BBOX, MAP_W, MAP_H, pad=14)
    env = frame.envelope_sql()

    water = kit.path_layer(
        cur, frame, f"FROM osm.water WHERE kind='water' AND ST_Intersects(geom,{env}) "
        "AND GeometryType(geom) IN ('POLYGON','MULTIPOLYGON')", fill=P["water"], stroke="none")
    river_sql = f"FROM osm.water WHERE kind='river' AND ST_Intersects(geom,{env})"
    river_band = kit.path_layer(cur, frame, river_sql, stroke=P["water"], stroke_width=11)
    river_line = kit.path_layer(cur, frame, river_sql, stroke=P["water_line"], stroke_width=1)
    minor = kit.path_layer(
        cur, frame, f"FROM osm.road_segments WHERE ST_Intersects(geom,{env}) "
        "AND highway NOT IN ('motorway','trunk','primary','secondary')", stroke=P["road"], stroke_width=0.7)
    major = kit.path_layer(
        cur, frame, f"FROM osm.road_segments WHERE ST_Intersects(geom,{env}) "
        "AND highway IN ('motorway','trunk','primary','secondary')", stroke=P["road_major"], stroke_width=1.1)

    route_sql = "FROM routing.route(%s,%s)"
    casing = "".join(kit.path_layer(cur, frame, route_sql, pair, simplify_px=0, stroke="#ffffff",
                                    stroke_width=7.5) for pair in ((origin, destination), (destination, origin)))
    out_line = kit.path_layer(cur, frame, route_sql, (origin, destination), simplify_px=0,
                              stroke=P["blue"], stroke_width=4.5)
    ret_line = kit.path_layer(cur, frame, route_sql, (destination, origin), simplify_px=0,
                              stroke=P["orange"], stroke_width=4.5)

    def vertex_xy(vertex):
        return fetch(cur, f"SELECT {frame.xy_sql('geom')} FROM routing.vertices WHERE id=%s", (vertex,))[0]
    o_xy, d_xy = vertex_xy(origin), vertex_xy(destination)
    markers = "".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="6.5" fill="#fff" stroke="{P["ink"]}" stroke-width="2.4"/>'
        for x, y in (o_xy, d_xy))

    # --- callout anchors -----------------------------------------------------
    via_one_way, via_m, via_bearing = fetch(cur, Q_VIADUCT, (origin, destination, VIADUCT))[0]
    if not via_one_way:
        raise SystemExit(f"{VIADUCT} is no longer one-way on the outbound; revise the copy")
    via_dir = compass(via_bearing)
    record("viaduct_bearing_deg", via_bearing, f"{via_dir}bound", Q_VIADUCT, (origin, destination, VIADUCT),
           viaduct_m=via_m, one_way=via_one_way, shown_in="viaduct callout")
    # anchor: the viaduct point where the outbound crosses the river
    out_cross = fetch(cur, Q_CROSSING, (origin, destination, RIVER))
    ret_cross = fetch(cur, Q_CROSSING, (destination, origin, RIVER))
    if len(out_cross) != 1 or len(ret_cross) != 1:
        raise SystemExit(f"expected one river crossing per route, got {len(out_cross)}/{len(ret_cross)}")
    oc_geom, oc_name, _, _ = out_cross[0]
    rc_geom, rc_name, rc_bridge, rc_two_way = ret_cross[0]
    if oc_name != VIADUCT:
        raise SystemExit(f"outbound crosses the river on {oc_name}, not {VIADUCT}")
    SUMMARY["names"].update(outbound_river_crossing=oc_name, return_river_crossing=rc_name,
                            return_crossing_bridge_tag=rc_bridge, return_crossing_two_way=rc_two_way,
                            crossing_sql=" ".join(Q_CROSSING.split()))

    def point_xy(sql_from, params):
        return fetch(cur, f"SELECT {frame.xy_sql('g')} FROM ({sql_from}) s", params)[0]
    # Both callouts point at the spot where their route crosses the river.
    via_xy = point_xy("SELECT %s::geometry g", (oc_geom,))
    com_xy = point_xy("SELECT %s::geometry g", (rc_geom,))
    # direction arrows, kept clear of the callout anchors
    arrows = arrow_marks(cur, frame, origin, destination, P["blue"], avoid=(via_xy, com_xy)) + \
        arrow_marks(cur, frame, destination, origin, P["orange"], avoid=(via_xy, com_xy))

    # --- orientation labels -------------------------------------------------
    places = []
    for name in PLACES:
        rows = fetch(cur, f"SELECT name,kind,{frame.xy_sql('geom')} FROM osm.places WHERE name=%s "
                     f"AND ST_Intersects(geom,{env})", (name,))
        if rows:
            places.append(rows[0])
    SUMMARY["labels"]["places"] = [{"name": n, "kind": k, "x": round(x, 1), "y": round(y, 1)}
                                   for n, k, x, y in places]
    # river label: along the river where it runs nearly straight, between two fractions of its in-frame part
    river_name, rx0, ry0, rx1, ry1 = fetch(cur, f"""
        WITH r AS (SELECT name,ST_Transform(ST_Intersection(geom,{env}),{UTM}) g FROM osm.water
                   WHERE kind='river' AND name=%s AND ST_Intersects(geom,{env}))
        SELECT name,{frame.xy_sql(f'ST_Transform(ST_LineInterpolatePoint(g,%s),4326)')},
               {frame.xy_sql(f'ST_Transform(ST_LineInterpolatePoint(g,%s),4326)')} FROM r""",
                     (RIVER, RIVER_AT[0], RIVER_AT[0], RIVER_AT[1], RIVER_AT[1]))[0]
    river_short = river_name.removesuffix(" River")          # "Trinity"
    SUMMARY["labels"]["river"] = {"name": river_name, "from_xy": [round(rx0, 1), round(ry0, 1)],
                                  "to_xy": [round(rx1, 1), round(ry1, 1)]}

    # --- copy ----------------------------------------------------------------
    title = f"One-way streets make the modeled trip back across the {river_short} {gap_s:.0f} s longer"
    subtitle = (f"Blue is the fastest modeled route from {short(origin_names[0])} to {short(dest_names[0])}, "
                "orange the fastest route back; arrows show the direction of travel.")
    via_streets = streets(ret_steps)[1:-1]
    # "account for the whole gap": with one-way rules ignored, the return is as fast as the outbound
    if abs(free_ret - out_s) > 0.05:
        raise SystemExit("one-way rules no longer explain the whole gap; revise the caption")
    caption = (f"Fastest modeled routes both ways between two Dallas street corners on the directed OSM graph: "
               f"{kit.minutes(out_s)} min out over the one-way {oc_name}, {kit.minutes(ret_s)} min back via "
               f"{rc_name}. One-way rules account for the whole gap.")
    # "Modeled" qualifies both drives: alt text is all a screen-reader user gets.
    # Trip lengths as in the side panel, with "miles" spelled out in a sentence.
    alt = (f"Dallas map across the {river_name}. Modeled drives: blue outbound over the one-way {oc_name}, "
           f"{kit.miles(out_m, 2)} miles in {kit.minutes(out_s)} min; longer orange return via "
           f"{' and '.join(via_streets)}, {kit.miles(ret_m, 2)} miles in {kit.minutes(ret_s)} min.")
    SUMMARY.update(title=title, subtitle=subtitle, caption=caption, alt=alt,
                   copy_lengths={"title_chars": len(title), "subtitle_chars": len(subtitle),
                                 "caption_chars": len(caption), "alt_chars": len(alt)})
    # gallery and website limits: caption at most 230 characters, alt text 71 to 260
    if len(title) > 75 or len(subtitle) > 150 or len(caption) > 230 or not 70 < len(alt) <= 260:
        raise SystemExit(f"copy length out of range: {SUMMARY['copy_lengths']}")
    if shared_m:
        raise SystemExit("the routes now share road; revise the caption")

    labels_html = []
    for name, kind, x, y in places:
        # areas are centered on their point; facilities get a dot with the name beside it
        cls = "place" if kind in ("neighbourhood", "quarter", "suburb") else "place poi"
        labels_html.append(f'<div class="{cls}" style="left:{x:.0f}px;top:{y:.0f}px">{esc(name)}</div>')
    angle = math.degrees(math.atan2(ry1 - ry0, rx1 - rx0))
    labels_html.append(f'<div class="place water" style="left:{(rx0 + rx1) / 2:.0f}px;top:{(ry0 + ry1) / 2:.0f}px;'
                       f'transform:translate(-50%,-50%) rotate({angle:.1f}deg) translateY(-11px)">'
                       f'{esc(river_name)}</div>')

    labels_html.append(endpoint_label(origin_label, o_xy, ORIGIN_LABEL_AT))
    labels_html.append(endpoint_label(dest_label, d_xy, DEST_LABEL_AT))

    callouts_svg, callouts_html = [], []
    for text, anchor, box in (
        (f"<b>{esc(oc_name)}</b><br>One-way {via_dir}bound, like almost all of the outbound: "
         "the return cannot retrace it.", via_xy, CALLOUT_VIADUCT),
        (f"<b>{esc(rc_name)}</b><br>The return crosses the {esc(river_short)} here, on a two-way "
         f"{'bridge' if rc_bridge else 'street'}.", com_xy, CALLOUT_COMMERCE),
    ):
        svg_part, html_part = callout(text, anchor, box)
        callouts_svg.append(svg_part)
        callouts_html.append(html_part)
    if not rc_two_way:
        raise SystemExit(f"{rc_name} crossing is not two-way any more; revise the callout")

    scale_bar = kit.scale_bar(frame)           # one US bar: miles, or feet when a quarter mile does not fit
    bar_label, bar_m = scale_bar_length(scale_bar, frame)
    show_length("scale bar", bar_m, bar_label)
    map_html = (kit.svg(frame, water, river_band, river_line, minor, major, casing, out_line, ret_line,
                        extra=arrows + "".join(callouts_svg) + markers)
                + "".join(labels_html) + "".join(callouts_html)
                + scale_bar + '<div class="attribution">© OpenStreetMap contributors</div>')

    side_html = side_panel(out_s, out_len, ret_s, ret_len, gap_s, gap_pct, one_way_len, total_len, one_way_pct,
                           shared_len, free_out, origin_names, dest_names)
    html = kit.page(eyebrow=EYEBROW, title=title, subtitle=subtitle, map_html=map_html,
                    map_size=(MAP_W, MAP_H), side_html=side_html, folio=FOLIO, extra_css=EXTRA_CSS)
    SUMMARY["labels"].update(origin_xy=[round(v, 1) for v in o_xy], destination_xy=[round(v, 1) for v in d_xy],
                             viaduct_anchor_xy=[round(v, 1) for v in via_xy],
                             commerce_anchor_xy=[round(v, 1) for v in com_xy])
    SUMMARY["map"] = {"px_per_m": frame.s, "size_px": [MAP_W, MAP_H], "projection": f"EPSG:{UTM}",
                      "scale_bar": {"shown": bar_label, "length_m": bar_m, "width_px": round(bar_m * frame.s, 1),
                                    "rule": "kit.scale_bar(frame): the longest of 0.25/0.5/1/2/5/10/20/50 mi "
                                            "within 170 px, or of 10 to 1,000 ft when a quarter mile does not fit"}}
    kit.render(NAME, html, SUMMARY)


# ---------------------------------------------------------------------------
# Layout (map pixels). Anchors come from queries; these are only offsets.
# ---------------------------------------------------------------------------
RIVER_AT = (0.73, 0.81)                    # fractions of the in-frame river used for its label
ORIGIN_LABEL_AT = (-14, 16, "right")       # dx, dy from the marker; box edge aligned to that side
DEST_LABEL_AT = (9, 18, "left")
CALLOUT_VIADUCT = (72, -70, 215)           # left, top of the box relative to the anchor; box width
CALLOUT_COMMERCE = (-15, -140, 215)
CALLOUT_H = 70                             # three 14 px lines plus padding


def endpoint_label(text, xy, at):
    dx, dy, side = at
    x, y = xy
    if side == "right":   # box ends at x+dx
        style = f"right:{MAP_W - (x + dx):.0f}px;top:{y + dy:.0f}px"
    else:
        style = f"left:{x + dx:.0f}px;top:{y + dy:.0f}px"
    return f'<div class="endpoint" style="{style}">{esc(text)}</div>'


def callout(text, anchor, box):
    """HTML box plus an SVG leader from the anchor toward the box center; the
    (opaque) box hides the rest of the leader, so it ends at the box edge."""
    dx, dy, width = box
    ax, ay = anchor
    left, top = ax + dx, ay + dy
    cx, cy = left + width / 2, top + CALLOUT_H / 2
    svg_part = (f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{cx:.1f}" y2="{cy:.1f}" stroke="{P["ink"]}" '
                f'stroke-width="1" stroke-opacity=".7"/>'
                f'<circle cx="{ax:.1f}" cy="{ay:.1f}" r="3" fill="{P["ink"]}"/>')
    html_part = f'<div class="callout" style="left:{left:.0f}px;top:{top:.0f}px;width:{width}px">{text}</div>'
    return svg_part, html_part


def arrow_marks(cur, frame, start, end, color, every_px=105, end_gap_px=40, avoid=(), clear_px=26,
                step_px=2.0, look_px=10, max_turn_deg=20, search_px=30):
    """Arrowheads along a route about every ``every_px``, pointing in travel
    direction. Each arrow moves (up to ``search_px``) to the nearest straight
    stretch, so none sits on a sharp turn where its direction would be
    ambiguous, and none lands within ``clear_px`` of a point in ``avoid``."""
    cur.execute(f"""
        WITH n AS (SELECT ST_Transform(geom,{UTM}) g FROM routing.route_summary(%s,%s)),
        k AS (SELECT g,ceil(ST_Length(g) * %s / %s)::int steps FROM n)
        SELECT {frame.xy_sql(f"ST_Transform(ST_LineInterpolatePoint(g,i::float8 / steps),4326)")}
        FROM k,generate_series(0,steps) i ORDER BY i""", (start, end, frame.s, step_px))
    pts = cur.fetchall()
    look = max(1, round(look_px / step_px))

    def heading(a, b):
        return math.atan2(b[1] - a[1], b[0] - a[0])

    def straight(i):
        if i - look < 0 or i + look >= len(pts):
            return False
        turn = heading(pts[i], pts[i + look]) - heading(pts[i - look], pts[i])
        return abs(math.degrees(math.atan2(math.sin(turn), math.cos(turn)))) <= max_turn_deg

    def clear(i):
        return all(math.hypot(pts[i][0] - ax, pts[i][1] - ay) >= clear_px for ax, ay in avoid)

    marks = []
    first, last = round(end_gap_px / step_px), len(pts) - 1 - round(end_gap_px / step_px)
    nominal = first
    while nominal <= last:
        reach = round(search_px / step_px)
        for offset in sorted(range(-reach, reach + 1), key=abs):
            i = nominal + offset
            if first <= i <= last and straight(i) and clear(i):
                angle = math.degrees(heading(pts[i - 2], pts[i + 2]))
                marks.append(f'<path d="M6.5,0 L-5,-6 L-5,6 Z" transform="translate({pts[i][0]:.1f},'
                             f'{pts[i][1]:.1f}) rotate({angle:.1f})" fill="{color}" stroke="#fff" '
                             f'stroke-width="1.3" stroke-linejoin="round"/>')
                break
        nominal += round(every_px / step_px)
    return "".join(marks)


ONE_WAY_HTML = '<span class="nowrap">one-way</span>'   # never split "one-" / "way" across lines


def swatch_route(color):
    return (f'<svg width="34" height="14" viewBox="0 0 34 14" aria-hidden="true">'
            f'<line x1="2" y1="7" x2="26" y2="7" stroke="{color}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<path d="M32,7 L21,1.5 L21,12.5 Z" fill="{color}" stroke="#fff" stroke-width="1.2" '
            f'stroke-linejoin="round"/></svg>')


def side_panel(out_s, out_len, ret_s, ret_len, gap_s, gap_pct, one_way_len, total_len, one_way_pct, shared_len,
               free_s, origin_names, dest_names):
    """Lengths arrive as the exact US-unit strings recorded in display_units
    ("1.27 mi", "0 feet"); times and percentages are formatted here."""
    o, d = short(origin_names[0]), short(dest_names[0])
    blue, orange = P["blue"], P["orange"]
    return f"""
<div class="block">
  <p class="label">Modeled drive, free flow</p>
  <div class="kv-grid">
    <div class="kv"><div class="k"><span class="key-line" style="border-color:{blue}"></span>Outbound</div>
      <div class="v">{kit.minutes(out_s)}<span class="u">min</span></div><div class="s">{out_len}</div></div>
    <div class="kv"><div class="k"><span class="key-line" style="border-color:{orange}"></span>Return</div>
      <div class="v">{kit.minutes(ret_s)}<span class="u">min</span></div><div class="s">{ret_len}</div></div>
    <div class="kv"><div class="k">Return is longer by</div>
      <div class="v">{gap_s:.0f}<span class="u">s</span></div>
      <div class="s">+{gap_pct:.0f}%, from unrounded times</div></div>
    <div class="kv"><div class="k">On one-way streets</div>
      <div class="v">{one_way_pct:.0f}%</div>
      <div class="s">{one_way_len} of {total_len} outbound</div></div>
  </div>
  <p class="note">The two routes share <strong>{shared_len}</strong> of road.</p>
</div>
<div class="block">
  <p class="label">Legend</p>
  <div class="legend">
    <div class="row">{swatch_route(blue)}Outbound, {esc(o)} to {esc(d)}</div>
    <div class="row">{swatch_route(orange)}Return, {esc(d)} to {esc(o)}</div>
    <div class="row"><svg width="34" height="14" aria-hidden="true"><circle cx="17" cy="7" r="5.5" fill="#fff"
      stroke="{P['ink']}" stroke-width="2.2"/></svg>Trip ends: the two street corners</div>
    <div class="row"><svg width="34" height="14" aria-hidden="true"><line x1="2" y1="7" x2="32" y2="7"
      stroke="{P['road_major']}" stroke-width="1.2"/></svg>Other streets in the graph</div>
  </div>
</div>
<div class="block">
  <p class="label">How it's computed</p>
  <p class="note"><strong>routing.route_summary</strong> runs <strong>pgr_dijkstra</strong> with
  directed := true, once in each direction. Every edge has a cost and a reverse_cost in seconds;
  the prohibited direction of a {ONE_WAY_HTML} street has cost −1.
  With {ONE_WAY_HTML} rules ignored, both trips take {kit.minutes(free_s)} min.</p>
</div>"""


EXTRA_CSS = """
.kv-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 20px 22px; margin-bottom: 14px; }
.kv .k { display: flex; align-items: center; gap: 8px; font-size: 12.5px; font-weight: 600; letter-spacing: .06em;
  text-transform: uppercase; color: var(--muted); margin: 0 0 6px; white-space: nowrap; }
.kv .k .key-line { width: 22px; }
.kv .v { font-size: 36px; font-weight: 600; line-height: 1.05; color: var(--ink); font-variant-numeric: tabular-nums; }
.kv .u { font-size: 16px; font-weight: 400; color: var(--muted); margin-left: 5px; }
.kv .s { font-size: 14.5px; color: var(--muted); margin-top: 4px; }
.legend { gap: 9px; }
.side { justify-content: space-between; }
.legend .row svg { flex: none; }
.nowrap { white-space: nowrap; }
.place.water { font-style: italic; font-weight: 500; letter-spacing: .06em; }
.place.poi { transform: translate(0, -50%); padding-left: 10px; }
.place.poi::before { content: ""; position: absolute; left: -3px; top: 50%; width: 6px; height: 6px; margin-top: -3px;
  border-radius: 50%; background: var(--muted); box-shadow: 0 0 0 1.5px #f2f5f8; }
.callout { background: #fff; }
.attribution { font-size: 12px; }
.endpoint { position: absolute; font-size: 13px; font-weight: 600; color: var(--ink); background: rgba(255,255,255,.94);
  border-radius: 3px; padding: 2px 6px; box-shadow: 0 0 0 1px rgba(16,17,38,.10); white-space: nowrap; }
"""

if __name__ == "__main__":
    main()
