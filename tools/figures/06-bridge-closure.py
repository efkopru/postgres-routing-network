# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Figure 06 · Closure scenario: close I-35E's Trinity River bridges, rebuild, rerun, roll back.

Uses the routing input contract's closed code on the real Dallas network:
the six OpenStreetMap segments that carry I-35E (main lanes, the reversible
Express lanes and three collector ramps) across the Trinity River get
one_way = 'N' (the Express lanes already have it, so five open segments
close), routing.rebuild_network() recomputes the graph, the fastest
City Hall -> Tenth Street Historic District trip and City Hall's 8-minute
reach (routing.reachable_edges) are rerun, and the transaction is rolled
back. This is the only figure that writes; it never commits and checks
afterwards that the stored network is unchanged.

The scenario run (baseline trip and reach, one rebuild_network(), closed trip
and reach; about 40 s) is cached under data/figure-cache/06-bridge-closure/
so the layout can be iterated without rebuilding the shared graph again; the
final render must use --refresh. Every displayed number is written, with the
SQL that produced it, to portfolio-screenshots/figure-data/06-bridge-closure.json.

Displayed lengths are US customary: trip lengths in miles with two decimals,
road length (reach totals and the loss) in miles with one decimal, and both
scale bars (kit.scale_bar) in miles or feet. PostGIS measures in meters and
seconds; lengths are converted only for display, from the unrounded meters.
The shown loss is the difference of the two shown reach totals, so a reader
who subtracts gets the same number. Each shown length is listed with its raw
meters under "display_units" in the figure data; times stay m:ss or seconds.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/06-bridge-closure.py --refresh
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
import time

import psycopg2

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402

NAME = "06-bridge-closure"
FOLIO = "06 / 06"
EYEBROW = "Dallas, Texas · Closure scenario"
CACHE = kit.ROOT / "data" / "figure-cache" / NAME / "scenario.json"
P = kit.PALETTE
UTM = kit.EPSG

# Stable edge IDs (osm_way_id * 1000 + sequence) of the I-35E Trinity River
# crossing; main() re-derives the set from the river line and stops if it differs.
CLOSED_IDS = [28030655001, 28030726001, 90961544001, 558596543001, 449914968001, 558596548001]
CORRIDOR_REF = "I 35E"          # OSM ref of the main lanes that define the crossing
CROSSING_RADIUS_M = 200         # segments crossing the river this close to the I-35E main lanes
RIVER = "Trinity River"
START_PLACE = ("way", 27129838, "Dallas City Hall")
END_PLACE = ("node", 10800513189, "Tenth Street Historic District")
SNAP_M = 150
BUDGET_S = 480
# Trip panel: both drawn routes plus room for the endpoint labels (degrees W, S, E, N); the
# south margin leaves the destination label (under its dot) clear of the scale bar below it.
TRIP_MARGIN = (0.0045, 0.0058, 0.0045, 0.0028)
END_LABEL_DY, END_LABEL_H = 12, 16.2   # destination label offset under its dot; one line of .endpoint (CSS px)
SCALEBAR_BOTTOM, SCALEBAR_H = 14, 23   # kit.scale_bar block (one US bar): bottom offset and height (CSS px)
MIN_LABEL_GAP = 18                     # warn if the destination label comes closer than this to the scale bar
# Reach panel orientation labels: OSM name, label anchor side, pixel nudge away from lines.
RIGHT_PLACES = [("Oak Cliff", "r", -18, 0), ("Fair Park", "c", 0, 0), ("White Rock Lake", "c", 0, 0)]
# River labels sit on the river line at the point nearest these spots (empty parts of each panel).
LEFT_RIVER_LABEL_AT = (-96.8105, 32.7644)
RIGHT_RIVER_LABEL_AT = (-96.875, 32.797)

LEFT_W, RIGHT_W, MAP_H = 440, 690, 688
# Reach map: road still reached is drawn darker than the unreached basemap (P["road"]) so the
# reached extent reads as an area; both have a legend row.
STILL_REACHED = P["faint"]

SUMMARY: dict = {"figure": NAME, "display_units": [], "numbers": {}, "names": {}, "checks": {}, "queries": {},
                 "scenario": {}}


def sql_text(sql: str) -> str:
    return " ".join(sql.split())


def record(key: str, value, display: str | None, source: str, params=()) -> None:
    """Keep every displayed value with the query (or derivation) that produced it."""
    SUMMARY["numbers"][key] = {"value": value, "display": display, "source": sql_text(source),
                               "params": list(params)}


def shown_length(what: str, meters: float, text: str, from_shown: list[str] | None = None) -> str:
    """Log a displayed length: raw unrounded meters and the exact text on the figure.
    A shown difference also names the two shown values it was subtracted from."""
    entry = {"what": what, "meters": float(meters), "shown": text}
    if from_shown:
        entry["from_shown"] = from_shown
    SUMMARY["display_units"].append(entry)
    return text


def shown_miles(text: str) -> Decimal:
    """The number of a shown mile value ('1,671.2' or '1,671.2 mi') as an exact decimal."""
    return Decimal(text.split()[0].replace(",", ""))


def scale_bar(frame, what: str) -> str:
    """kit.scale_bar (one US bar), with the length it chose read back from its label and logged."""
    html = kit.scale_bar(frame)
    found = re.search(r"width:([\d.]+)px.*>([\d,.]+) (mi|ft)</div>", html)
    if not found:
        raise RuntimeError(f"scale bar label is not in miles or feet: {html}")
    bar_px, label = float(found[1]), f"{found[2]} {found[3]}"
    meters = float(found[2].replace(",", "")) * (kit.METERS_PER_MILE if found[3] == "mi" else kit.METERS_PER_FOOT)
    if abs(meters * frame.s - bar_px) > 0.1:
        raise RuntimeError(f"scale bar width {bar_px} px does not match its label {label}")
    SUMMARY["checks"].setdefault("scale_bars", {})[what] = {"label": label, "length_m": meters, "bar_px": bar_px,
                                                            "px_per_m": frame.s}
    shown_length(what, meters, label)
    return html


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------
Q_PLACE = "SELECT name, ST_X(geom), ST_Y(geom) FROM osm.places WHERE osm_type=%s AND osm_id=%s"
Q_VERTEX = """WITH n AS MATERIALIZED (
                  SELECT routing.nearest_vertex(geom, %s) AS id, geom FROM osm.places
                  WHERE osm_type=%s AND osm_id=%s)
              SELECT v.id, ST_Distance(v.geom::geography, n.geom::geography)
              FROM n JOIN routing.vertices v ON v.id = n.id"""
Q_ROUTE = """SELECT r.step, r.edge_id, r.seconds, r.meters, ST_AsText(r.geom)
             FROM routing.route(%s,%s) r ORDER BY r.step"""
Q_SUMMARY = "SELECT status, total_seconds, total_meters FROM routing.route_summary(%s,%s)"
Q_REACH = """SELECT edge_id, travel_direction, start_fraction, end_fraction, meters
             FROM routing.reachable_edges(ARRAY[%s]::bigint[], %s)"""
Q_REACH_TOTAL = "SELECT sum(meters) FROM routing.reachable_edges(ARRAY[%s]::bigint[], %s)"
Q_COSTS = "SELECT id, cost, reverse_cost FROM routing.edges WHERE id = ANY(%s) ORDER BY id"
Q_CODES = "SELECT id, one_way FROM routing.roads WHERE id = ANY(%s) ORDER BY id"
Q_STATE = "SELECT is_current, built_at::text, road_count FROM routing.network_state"
Q_UPDATE = "UPDATE routing.roads SET one_way = 'N' WHERE id = ANY(%s)"
Q_REBUILD = "SELECT routing.rebuild_network()"

# Every included road segment that crosses the Trinity River line, with the
# crossing point; the I-35E crossing is the set within CROSSING_RADIUS_M of
# where the I-35E main lanes cross.
Q_CROSSINGS = """
WITH river AS (SELECT ST_Union(geom) g FROM osm.water WHERE kind='river' AND name=%(river)s),
crossing AS (
    SELECT s.id, s.highway, s.name, s.ref, s.bridge, s.oneway_tag, s.one_way,
           ST_Length(s.geom::geography) AS length_m,
           ST_Centroid(ST_Intersection(s.geom, river.g)) AS p
    FROM osm.road_segments s, river WHERE ST_Intersects(s.geom, river.g)),
corridor AS (SELECT ST_Collect(p) g FROM crossing WHERE ref = %(ref)s AND highway = 'motorway')
SELECT c.id, c.highway, c.name, c.ref, c.bridge, c.oneway_tag, c.one_way, c.length_m,
       ST_Distance(c.p::geography, corridor.g::geography) AS from_corridor_m,
       ST_X(c.p), ST_Y(c.p)
FROM crossing c, corridor ORDER BY from_corridor_m, c.id"""


def fetch(cur, sql: str, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


# ---------------------------------------------------------------------------
# Scenario run (the only write: inside a transaction that is rolled back)
# ---------------------------------------------------------------------------
def measure(cur) -> dict:
    """Resolve the trip ends on the current graph and run trip and reach."""
    out = {}
    for key, (osm_type, osm_id, _) in {"start": START_PLACE, "end": END_PLACE}.items():
        vertex, snap = fetch(cur, Q_VERTEX, (SNAP_M, osm_type, osm_id))[0]
        out[key] = {"vertex": vertex, "snap_m": snap}
    a, b = out["start"]["vertex"], out["end"]["vertex"]
    for key, pair in {"out": (a, b), "back": (b, a)}.items():
        status, seconds, meters = fetch(cur, Q_SUMMARY, pair)[0]
        out[key] = {"status": status, "seconds": seconds, "meters": meters,
                    "steps": [list(r) for r in fetch(cur, Q_ROUTE, pair)]}
    started = time.perf_counter()
    out["reach"] = [list(r) for r in fetch(cur, Q_REACH, (a, BUDGET_S))]
    out["reach_query_s"] = time.perf_counter() - started
    out["closed_edge_costs"] = [list(r) for r in fetch(cur, Q_COSTS, (CLOSED_IDS,))]
    return out


def run_scenario() -> dict:
    dsn = os.environ.get("ROUTING_DSN")
    if not dsn:
        raise SystemExit("Set ROUTING_DSN to the isolated Dallas demonstration database.")
    conn = psycopg2.connect(dsn)
    conn.autocommit = False  # psycopg2 opens a transaction before the first statement
    cur = conn.cursor()
    data = {"computed_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        data["state_before"] = list(fetch(cur, Q_STATE)[0])
        data["codes_before"] = [list(r) for r in fetch(cur, Q_CODES, (CLOSED_IDS,))]
        if not data["state_before"][0]:
            raise RuntimeError("routing.network_state.is_current is false before the scenario")
        started = time.perf_counter()
        data["baseline"] = measure(cur)
        print(f"baseline measured in {time.perf_counter() - started:.1f} s", flush=True)
        conn.rollback()  # end the read-only baseline transaction

        # --- closed scenario: one transaction, always rolled back ----------
        try:
            cur.execute("SET LOCAL lock_timeout = '15s'")
            cur.execute("SET LOCAL statement_timeout = '600s'")
            cur.execute(Q_UPDATE, (CLOSED_IDS,))
            data["updated_rows"] = cur.rowcount
            if cur.rowcount != len(CLOSED_IDS):
                raise RuntimeError(f"UPDATE touched {cur.rowcount} rows, expected {len(CLOSED_IDS)}")
            started = time.perf_counter()
            cur.execute(Q_REBUILD)
            data["rebuild_edges"] = cur.fetchone()[0]
            data["rebuild_s"] = time.perf_counter() - started
            print(f"rebuild_network(): {data['rebuild_edges']} edges in {data['rebuild_s']:.1f} s", flush=True)
            started = time.perf_counter()
            data["closed"] = measure(cur)  # every row is fetched into Python before the rollback
            print(f"closed scenario measured in {time.perf_counter() - started:.1f} s", flush=True)
        finally:
            conn.rollback()  # never commit: the stored network stays as it was

        data["state_after"] = list(fetch(cur, Q_STATE)[0])
        data["codes_after"] = [list(r) for r in fetch(cur, Q_CODES, (CLOSED_IDS,))]
        data["costs_after"] = [list(r) for r in fetch(cur, Q_COSTS, (CLOSED_IDS,))]
        conn.rollback()
    finally:
        conn.close()
    if data["state_after"] != data["state_before"] or not data["state_after"][0]:
        raise RuntimeError(f"network_state changed: {data['state_before']} -> {data['state_after']}")
    if data["codes_after"] != data["codes_before"]:
        raise RuntimeError(f"one_way codes changed: {data['codes_before']} -> {data['codes_after']}")
    if data["costs_after"] != data["baseline"]["closed_edge_costs"]:
        raise RuntimeError("edge costs of the closed segments differ after rollback")
    print("rolled back: network_state and one_way codes unchanged", flush=True)
    return data


def load_scenario(refresh: bool) -> tuple[dict, str]:
    if refresh or not CACHE.exists():
        data = run_scenario()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(data), encoding="utf-8")
        return data, "fresh run"
    data = json.loads(CACHE.read_text(encoding="utf-8"))
    print(f"using cached scenario from {data['computed_at']} (run with --refresh for the final render)")
    return data, f"cache computed at {data['computed_at']}"


# ---------------------------------------------------------------------------
# Reach comparison: per edge, the reachable fraction intervals before and after
# ---------------------------------------------------------------------------
def intervals(rows) -> dict[int, list[list[float]]]:
    out = defaultdict(list)
    for edge_id, _direction, f0, f1, _meters in rows:
        out[edge_id].append([f0, f1])
    return {e: merge(v) for e, v in out.items()}


def merge(spans):
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1] + 1e-12:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def subtract(spans, cut):
    result = []
    for a0, a1 in spans:
        parts = [[a0, a1]]
        for b0, b1 in cut:
            parts = [q for s0, s1 in parts
                     for q in ([[s0, s1]] if b1 <= s0 or b0 >= s1 else
                               ([[s0, b0]] if b0 > s0 else []) + ([[b1, s1]] if b1 < s1 else []))]
        result.extend(parts)
    return [s for s in result if s[1] - s[0] > 1e-9]


def unnest_pieces(pieces: dict[int, list[list[float]]]):
    ids, f0, f1 = [], [], []
    for edge_id, spans in sorted(pieces.items()):
        for a, b in spans:
            ids.append(edge_id)
            f0.append(a)
            f1.append(b)
    return ids, f0, f1


PIECES_FROM = """FROM (SELECT ST_LineSubstring(e.geom::geography, u.f0, u.f1)::geometry AS geom
                       FROM unnest(%s::bigint[], %s::float8[], %s::float8[]) AS u(id, f0, f1)
                       JOIN routing.edges e ON e.id = u.id) q"""
STEPS_FROM = "FROM (SELECT ST_GeomFromText(w, 4326) AS geom FROM unnest(%s::text[]) AS w) q"


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def ref_label(ref: str) -> str:
    """Display form of an OSM ref: Interstates take a hyphen ('I 35E' -> 'I-35E', also inside a
    name such as 'I 35E Express'); US and state routes keep OSM's space ('US 67'), as in figure 04."""
    return re.sub(r"^I (?=\d)", "I-", ref)


def road_label(name: str, ref: str | None) -> str:
    """'ref · name', the way figure 04 names freeways ('US 67 · Marvin D Love Freeway')."""
    return " · ".join(x for x in (ref_label(ref) if ref else None, name) if x)


def keep(html_text: str) -> str:
    """Escaped text that must not break across lines (a proper name, a ref with a hyphen)."""
    return f'<span class="nw">{html_text}</span>'


def signed(value: float, fmt: str) -> str:
    return ("+" if value > 0 else "−" if value < 0 else "±") + format(abs(value), fmt)


def nbsp(text: str) -> str:
    """'1,511.8 mi' -> '1,511.8&nbsp;mi': a number and its unit never split across lines."""
    return text.replace(" ", "&nbsp;")


def count_word(n: int) -> str:
    """Small counts spelled out for running text (caption): 6 -> 'six'."""
    words = "zero one two three four five six seven eight nine".split()
    return words[n] if 0 <= n < len(words) else f"{n:,}"


def two_lines(name: str) -> str:
    """Escaped name broken before its last word, for a compact two-line map label."""
    head, _, last = name.rpartition(" ")
    return f"{kit.esc(head)}<br>{kit.esc(last)}" if head else kit.esc(name)


def streets(cur, steps) -> list[dict]:
    """Consecutive route steps grouped by OSM name (unnamed: by class)."""
    info = {r[0]: r[1:] for r in fetch(
        cur, "SELECT id, highway, name, ref FROM osm.road_segments WHERE id = ANY(%s)",
        ([s[1] for s in steps],))}
    out = []
    for _step, edge_id, seconds, meters, _wkt in steps:
        highway, name, ref = info[edge_id]
        label = name or f"({highway})"
        if out and out[-1]["street"] == label:
            out[-1]["meters"] += meters
            out[-1]["seconds"] += seconds
        else:
            out.append({"street": label, "ref": ref, "meters": meters, "seconds": seconds})
    return out


def river_crossing_names(cur, steps) -> list[str]:
    rows = fetch(cur, """SELECT DISTINCT coalesce(s.name, '(' || s.highway || ')')
                         FROM osm.road_segments s
                         WHERE s.id = ANY(%s) AND ST_Intersects(s.geom,
                               (SELECT ST_Union(geom) FROM osm.water WHERE kind='river' AND name=%s))""",
                 ([s[1] for s in steps], RIVER))
    return sorted(r[0] for r in rows)


# ---------------------------------------------------------------------------
# Figure
# ---------------------------------------------------------------------------
def offset_steps_sql(frame, side_px: float) -> str:
    """Route steps offset sideways (pixels; + = left of travel) so shared streets show both routes."""
    d = side_px / frame.s
    return (f"FROM (SELECT ST_Transform(ST_OffsetCurve(ST_Transform(ST_GeomFromText(w, 4326), {UTM}), "
            f"{d!r}), 4326) AS geom FROM unnest(%s::text[]) AS w) q")


def x_marker(x: float, y: float, r: float = 7.0) -> str:
    lines = f"M{x - r:.1f},{y - r:.1f} L{x + r:.1f},{y + r:.1f} M{x - r:.1f},{y + r:.1f} L{x + r:.1f},{y - r:.1f}"
    return (f'<path d="{lines}" stroke="#fff" stroke-width="7" stroke-linecap="round" fill="none"/>'
            f'<path d="{lines}" stroke="{P["critical"]}" stroke-width="3.2" stroke-linecap="round" fill="none"/>')


def dot(x: float, y: float, r: float = 6.0) -> str:
    return (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="#fff" stroke="{P["ink"]}" '
            f'stroke-width="2.2"/>')


def label(x: float, y: float, text: str, cls: str, anchor: str = "c", dx: float = 0, dy: float = 0) -> str:
    """HTML label at map pixels; anchor c/l/r/t/b/tl/tr/bl/br picks which side of the text sits on (x, y)."""
    tx = {"c": "-50%", "t": "-50%", "b": "-50%", "l": "0", "tl": "0", "bl": "0",
          "r": "-100%", "tr": "-100%", "br": "-100%"}[anchor]
    ty = {"c": "-50%", "l": "-50%", "r": "-50%", "t": "0", "tl": "0", "tr": "0",
          "b": "-100%", "bl": "-100%", "br": "-100%"}[anchor]
    return (f'<div class="{cls}" style="left:{x + dx:.1f}px;top:{y + dy:.1f}px;'
            f'transform:translate({tx},{ty})">{text}</div>')


def base_layers(cur, frame, *, river_band: float, minor_w: float, major_w: float, major_color=P["road_major"]):
    env = frame.envelope_sql()
    water = kit.path_layer(
        cur, frame, f"FROM osm.water WHERE kind='water' AND ST_Intersects(geom,{env}) "
        "AND GeometryType(geom) IN ('POLYGON','MULTIPOLYGON')", fill=P["water"], stroke="none")
    band = kit.path_layer(
        cur, frame, f"FROM osm.water WHERE kind='river' AND name=%s AND ST_Intersects(geom,{env})", (RIVER,),
        stroke=P["water"], stroke_width=river_band) if river_band else ""
    rivers = kit.path_layer(
        cur, frame, f"FROM osm.water WHERE kind='river' AND ST_Intersects(geom,{env})",
        stroke=P["water_line"], stroke_width=1.2)
    minor = kit.path_layer(
        cur, frame, f"FROM osm.road_segments WHERE ST_Intersects(geom,{env}) "
        "AND highway NOT IN ('motorway','trunk','primary','secondary')",
        stroke=P["road"], stroke_width=minor_w)
    major = kit.path_layer(
        cur, frame, f"FROM osm.road_segments WHERE ST_Intersects(geom,{env}) "
        "AND highway IN ('motorway','trunk','primary','secondary')", stroke=major_color, stroke_width=major_w)
    return water + band + rivers + minor + major


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--refresh", action="store_true",
                        help="rerun the closure scenario (rebuild, measure, roll back) instead of the cache")
    args = parser.parse_args()

    conn = kit.connect()
    cur = conn.cursor()

    # --- 1. the scenario: re-derive the I-35E crossing from the river line ---
    crossings = fetch(cur, Q_CROSSINGS, {"river": RIVER, "ref": CORRIDOR_REF})
    found = sorted(r[0] for r in crossings if r[8] <= CROSSING_RADIUS_M)
    outside = [r for r in crossings if r[8] > CROSSING_RADIUS_M]
    nearest_other = min(outside, key=lambda r: r[8])
    not_bridges = [r[0] for r in crossings if (r[4] or "no") == "no"]
    if found != sorted(CLOSED_IDS):
        raise RuntimeError(f"I-35E crossing segments changed: {found} != {sorted(CLOSED_IDS)}")
    if not_bridges:
        raise RuntimeError(f"segments cross the {RIVER} without a bridge tag: {not_bridges}")
    segs = [dict(zip(("id", "highway", "name", "ref", "bridge", "oneway_tag", "one_way", "length_m",
                      "from_corridor_m", "lon", "lat"), r)) for r in crossings if r[0] in CLOSED_IDS]
    corridor = ref_label(CORRIDOR_REF)  # 'I 35E' -> 'I-35E' in titles and labels
    record("closed_segments", len(found), f"{len(found)} OSM segments",
           Q_CROSSINGS + f" -- rows with from_corridor_m <= {CROSSING_RADIUS_M}", (RIVER, CORRIDOR_REF))
    record("budget_minutes", BUDGET_S / 60, f"{BUDGET_S // 60}-minute",
           "budget_seconds argument of routing.reachable_edges", (BUDGET_S,))
    SUMMARY["scenario"] = {
        "closed_edge_ids": CLOSED_IDS, "segments": segs,
        "selection_sql": sql_text(Q_CROSSINGS),
        "selection_params": {"river": RIVER, "ref": CORRIDOR_REF, "radius_m": CROSSING_RADIUS_M},
        "check_selection_equals_closed_ids": True,
        "river_crossings_total": len(crossings),
        "river_crossings_without_bridge_tag": not_bridges,
        "nearest_other_crossing": {"id": nearest_other[0], "name": nearest_other[2],
                                   "distance_from_I35E_main_lanes_m": nearest_other[8]},
    }
    express = [s for s in segs if s["one_way"] == "N"]

    # --- 2. baseline and closed runs (cached between layout iterations) ------
    data, provenance = load_scenario(args.refresh)
    SUMMARY["scenario"].update({
        "provenance": provenance, "computed_at": data["computed_at"],
        "update_sql": sql_text(Q_UPDATE), "rebuild_sql": Q_REBUILD,
        "updated_rows": data["updated_rows"],
        "one_way_before": data["codes_before"], "one_way_after_rollback": data["codes_after"],
        "network_state_before": data["state_before"], "network_state_after_rollback": data["state_after"],
        "closed_edge_costs_baseline": data["baseline"]["closed_edge_costs"],
        "closed_edge_costs_in_scenario": data["closed"]["closed_edge_costs"],
        "closed_edge_costs_after_rollback": data["costs_after"],
    })
    if any(c != -1 or rc != -1 for _, c, rc in data["closed"]["closed_edge_costs"]):
        raise RuntimeError("closed segments are not closed in the rebuilt graph")
    base, closed = data["baseline"], data["closed"]
    for run in (base, closed):
        for key in ("out", "back"):
            assert run[key]["status"] == "ok", run[key]["status"]
    # Segments the baseline graph already closes (cost −1 both ways): the UPDATE changes only the
    # others. Cross-checked against the input codes (one_way 'N') and the OSM selection above.
    already_closed = sorted(e for e, cost, rcost in base["closed_edge_costs"] if cost == -1 and rcost == -1)
    if (already_closed != sorted(e for e, code in data["codes_before"] if code == "N")
            or already_closed != sorted(s["id"] for s in express)):
        raise RuntimeError(f"segments closed in the baseline disagree: costs {already_closed}, "
                           f"codes {data['codes_before']}, OSM {[s['id'] for s in express]}")
    n_open_before = len(CLOSED_IDS) - len(already_closed)
    record("segments_already_closed", len(already_closed), None,
           Q_COSTS + " -- baseline graph; rows with cost = -1 AND reverse_cost = -1", (CLOSED_IDS,))
    record("segments_open_before", n_open_before, count_word(n_open_before),
           "closed_segments - segments_already_closed (spelled out in the caption)")
    SUMMARY["scenario"]["already_closed_in_baseline"] = already_closed

    # --- 3. numbers ----------------------------------------------------------
    start_name = fetch(cur, Q_PLACE, START_PLACE[:2])[0][0]
    end_name = fetch(cur, Q_PLACE, END_PLACE[:2])[0][0]
    assert (start_name, end_name) == (START_PLACE[2], END_PLACE[2])
    hall = start_name.removeprefix("Dallas ")  # short form in running text: 'City Hall'
    mins = BUDGET_S // 60
    SUMMARY["names"]["trip"] = {"start": start_name, "end": end_name, "place_sql": Q_PLACE,
                                "start_osm": f"{START_PLACE[0]}/{START_PLACE[1]}",
                                "end_osm": f"{END_PLACE[0]}/{END_PLACE[1]}",
                                "vertex_sql": sql_text(Q_VERTEX), "snap_max_m": SNAP_M,
                                "baseline_vertices": [base["start"], base["end"]],
                                "closed_vertices": [closed["start"], closed["end"]]}

    t_open, t_closed = base["out"]["seconds"], closed["out"]["seconds"]
    m_open, m_closed = base["out"]["meters"], closed["out"]["meters"]
    r_open, r_closed = base["back"]["seconds"], closed["back"]["seconds"]
    trip_delta, trip_pct = t_closed - t_open, 100 * (t_closed - t_open) / t_open
    back_delta, back_pct = r_closed - r_open, 100 * (r_closed - r_open) / r_open
    src_trip = Q_SUMMARY + " -- start, end from Q_VERTEX; closed run inside the rolled-back transaction"
    record("trip_open_s", t_open, kit.minutes(t_open), src_trip, (base["start"]["vertex"], base["end"]["vertex"]))
    record("trip_closed_s", t_closed, kit.minutes(t_closed), src_trip,
           (closed["start"]["vertex"], closed["end"]["vertex"]))
    # Trip lengths in miles with two decimals, each from its unrounded meters.
    trip_open_mi, trip_closed_mi = kit.miles(m_open, 2), kit.miles(m_closed, 2)
    record("trip_open_m", m_open, f"{trip_open_mi} mi", src_trip, (base["start"]["vertex"], base["end"]["vertex"]))
    record("trip_closed_m", m_closed, f"{trip_closed_mi} mi", src_trip,
           (closed["start"]["vertex"], closed["end"]["vertex"]))
    unrounded = ("; from the unrounded seconds, so the side panel adds 'from unrounded times' (the shown m:ss "
                 "are each rounded; see checks.time_deltas)")
    record("trip_delta_s", trip_delta, f"{signed(trip_delta, '.1f')} s", "trip_closed_s - trip_open_s" + unrounded)
    record("trip_delta_pct", trip_pct, f"{signed(trip_pct, '.1f')}%", "100 * trip_delta_s / trip_open_s" + unrounded)
    record("return_open_s", r_open, kit.minutes(r_open), src_trip, (base["end"]["vertex"], base["start"]["vertex"]))
    record("return_closed_s", r_closed, kit.minutes(r_closed), src_trip,
           (closed["end"]["vertex"], closed["start"]["vertex"]))
    record("return_delta_s", back_delta, f"{signed(back_delta, '.1f')} s",
           "return_closed_s - return_open_s" + unrounded)
    record("return_delta_pct", back_pct, f"{signed(back_pct, '.1f')}%",
           "100 * return_delta_s / return_open_s" + unrounded)
    # The shown m:ss pairs differ by whole seconds that need not match the shown deltas.
    SUMMARY["checks"]["time_deltas"] = {
        key: {"shown": f"{kit.minutes(a)} → {kit.minutes(b)}", "shown_difference_s": round(b) - round(a),
              "unrounded_difference_s": b - a, "shown_delta": f"{signed(b - a, '.1f')} s",
              "labelled": "from unrounded times"}
        for key, a, b in (("trip", t_open, t_closed), ("return", r_open, r_closed))}
    SUMMARY["names"]["streets"] = {
        "open": streets(cur, base["out"]["steps"]), "closed": streets(cur, closed["out"]["steps"]),
        "return_open": streets(cur, base["back"]["steps"]), "return_closed": streets(cur, closed["back"]["steps"])}
    cross_open = river_crossing_names(cur, base["out"]["steps"])
    cross_closed = river_crossing_names(cur, closed["out"]["steps"])
    cross_back = river_crossing_names(cur, closed["back"]["steps"])
    SUMMARY["names"]["river_crossings"] = {"open": cross_open, "closed": cross_closed,
                                           "return_closed": cross_back}
    detour_bridge = cross_closed[0]
    return_bridge = cross_back[0]
    assert len(cross_closed) == 1 and len(cross_back) == 1, (cross_closed, cross_back)
    assert set(s[1] for s in base["out"]["steps"]) & set(CLOSED_IDS), "baseline trip avoids the bridges"

    reach_open = sum(r[4] for r in base["reach"])
    reach_closed = sum(r[4] for r in closed["reach"])
    open_iv, closed_iv = intervals(base["reach"]), intervals(closed["reach"])
    lost = {e: d for e, spans in open_iv.items() if (d := subtract(spans, closed_iv.get(e, [])))}
    gained = {e: d for e, spans in closed_iv.items() if (d := subtract(spans, open_iv.get(e, [])))}
    lengths = dict(fetch(cur, "SELECT id, length_m FROM routing.edges WHERE id = ANY(%s)",
                         (list(open_iv.keys() | closed_iv.keys()),)))
    lost_m = sum(lengths[e] * sum(b - a for a, b in spans) for e, spans in lost.items())
    gained_m = sum(lengths[e] * sum(b - a for a, b in spans) for e, spans in gained.items())
    if abs((reach_open - reach_closed) - (lost_m - gained_m)) > 1.0 or gained_m > 1.0:
        raise RuntimeError(f"reach difference {reach_open - reach_closed:.1f} m does not match "
                           f"lost {lost_m:.1f} m / gained {gained_m:.1f} m")
    reach_delta = reach_closed - reach_open
    reach_pct = 100 * reach_delta / reach_open
    # Road length in miles with one decimal. The open total is the same sum as figure 04's
    # 8-minute total and prints identically. The shown change is the difference of the two
    # shown totals (each rounded first), so it can be checked by subtraction; the percentage
    # uses the unrounded meters.
    reach_open_mi, reach_closed_mi = kit.miles(reach_open), kit.miles(reach_closed)
    lost_mi = f"{shown_miles(reach_open_mi) - shown_miles(reach_closed_mi):,.1f}"
    lost_from_shown = [f"{reach_open_mi} mi", f"{reach_closed_mi} mi"]  # lost = first - second
    change_mi = f"{signed(-shown_miles(lost_mi), ',.1f')} mi"
    src_reach = Q_REACH_TOTAL + " -- start = Dallas City Hall vertex; closed run inside the transaction"
    record("reach_open_m", reach_open, f"{reach_open_mi} mi", src_reach, (base["start"]["vertex"], BUDGET_S))
    record("reach_closed_m", reach_closed, f"{reach_closed_mi} mi", src_reach,
           (closed["start"]["vertex"], BUDGET_S))
    record("reach_delta_m", reach_delta, change_mi,
           "reach_closed_m - reach_open_m; shown as the shown closed total minus the shown open total")
    record("reach_delta_pct", reach_pct, f"{signed(reach_pct, '.1f')}%", "100 * reach_delta_m / reach_open_m")
    record("reach_lost_m", -reach_delta, f"{lost_mi} miles",
           "reach_open_m - reach_closed_m, shown (title, callout) as the shown open total minus the shown "
           "closed total; equals checks.lost_pieces.lost_m")
    SUMMARY["checks"]["lost_pieces"] = {
        "method": "per edge: union of [start_fraction, end_fraction] pieces open minus closed",
        "lost_m": lost_m, "gained_m": gained_m, "lost_edges": len(lost),
        "pieces_open": len(base["reach"]), "pieces_closed": len(closed["reach"])}
    record("rebuild_s", data["rebuild_s"], f"{data['rebuild_s']:.1f} s",
           "wall time of SELECT routing.rebuild_network() inside the scenario transaction")
    record("rebuild_edges", data["rebuild_edges"], f"{data['rebuild_edges']:,}", "return value of routing.rebuild_network()")

    lost_ids, lost_f0, lost_f1 = unnest_pieces(lost)
    keep_ids, keep_f0, keep_f1 = unnest_pieces(closed_iv)

    # Where the loss sits: split by the river (forks included) and by named road.
    Q_BANK = """
    WITH river AS (SELECT ST_Union(geom) g FROM osm.water
                   WHERE kind='river' AND name IN (%s, 'West Fork Trinity River', 'Elm Fork Trinity River')),
    pieces AS (SELECT ST_LineSubstring(e.geom::geography, u.f0, u.f1)::geometry AS geom,
                      e.length_m * (u.f1 - u.f0) AS m
               FROM unnest(%s::bigint[], %s::float8[], %s::float8[]) AS u(id, f0, f1)
               JOIN routing.edges e ON e.id = u.id),
    box AS (SELECT ST_SetSRID(ST_Expand(ST_Extent(geom)::geometry, 0.05), 4326) g FROM pieces),
    side AS (SELECT (ST_Dump(ST_Split(box.g, river.g))).geom AS g FROM box, river),
    far AS (SELECT g FROM side WHERE ST_Contains(g, (SELECT geom FROM osm.places WHERE osm_type=%s AND osm_id=%s)))
    SELECT (SELECT coalesce(sum(p.m), 0) FROM pieces p, far
            WHERE ST_Intersects(far.g, ST_LineInterpolatePoint(p.geom, 0.5))),
           (SELECT count(*) FROM side), (SELECT count(*) FROM far),
           (SELECT bool_or(ST_Contains(far.g, (SELECT geom FROM osm.places WHERE osm_type=%s AND osm_id=%s)))
            FROM far)"""
    far_bank_m, n_sides, n_far, hall_on_far = fetch(
        cur, Q_BANK, (RIVER, lost_ids, lost_f0, lost_f1, *END_PLACE[:2], *START_PLACE[:2]))[0]
    if n_sides < 2 or n_far != 1 or hall_on_far:
        raise RuntimeError(f"river split failed: {n_sides} sides, {n_far} far sides, hall on far side {hall_on_far}")
    SUMMARY["checks"]["river_split"] = {"sides": n_sides, "far_side_contains_city_hall": hall_on_far,
                                        "far_bank_m": far_bank_m}
    far_pct = 100 * far_bank_m / lost_m
    record("lost_far_bank_pct", far_pct, f"{far_pct:.0f}%",
           Q_BANK + " -- lost pieces whose midpoint lies on the Tenth Street Historic District side of the "
           "Trinity River (river and forks split the extent); divided by lost length",
           (RIVER, *END_PLACE[:2], *START_PLACE[:2]))
    Q_BY_ROAD = """
    SELECT s.name, max(s.ref) FILTER (WHERE s.highway = 'motorway') AS ref, sum(e.length_m * (u.f1 - u.f0)) AS m
    FROM unnest(%s::bigint[], %s::float8[], %s::float8[]) AS u(id, f0, f1)
    JOIN routing.edges e ON e.id = u.id JOIN osm.road_segments s ON s.id = u.id
    WHERE s.name IS NOT NULL GROUP BY s.name ORDER BY m DESC LIMIT 5"""
    by_road = fetch(cur, Q_BY_ROAD, (lost_ids, lost_f0, lost_f1))
    SUMMARY["names"]["lost_by_named_road_top5"] = [{"name": n, "ref": r, "meters": m} for n, r, m in by_road]
    SUMMARY["queries"]["lost_by_named_road"] = sql_text(Q_BY_ROAD)
    corridors = [(n, r, m) for n, r, m in by_road[:2]]
    for i, (n, r, m) in enumerate(corridors, 1):
        # Named on the map callout; the lengths (incl. frontage roads of the same name) are not displayed.
        record(f"lost_road_{i}_m", m, None, Q_BY_ROAD + f" -- row {i}: {n}")

    # --- 4. left panel: the trip -------------------------------------------
    wkt_open = [s[4] for s in base["out"]["steps"]]
    wkt_closed = [s[4] for s in closed["out"]["steps"]]
    ext = fetch(cur, f"""SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b) FROM (
        SELECT ST_Extent(geom)::geometry b {STEPS_FROM}) z""", (wkt_open + wkt_closed,))[0]
    bbox = (ext[0] - TRIP_MARGIN[0], ext[1] - TRIP_MARGIN[1], ext[2] + TRIP_MARGIN[2], ext[3] + TRIP_MARGIN[3])
    left = kit.Frame.fit(cur, bbox, LEFT_W, MAP_H, pad=14)
    SUMMARY["checks"]["trip_panel_bbox"] = bbox

    shared = {s[1] for s in base["out"]["steps"]} & {s[1] for s in closed["out"]["steps"]}
    dir_open = {s[1]: s[4].split("(")[1].split(",")[0] for s in base["out"]["steps"]}
    def split_steps(steps, offset_sign):
        plain, plus, minus = [], [], []
        for _step, edge_id, _s, _m, wkt in steps:
            if edge_id not in shared:
                plain.append(wkt)
                continue
            same_dir = wkt.split("(")[1].split(",")[0] == dir_open[edge_id]
            (plus if (offset_sign > 0) == same_dir else minus).append(wkt)
        return plain, plus, minus
    side_px = 2.3
    route_layers = []
    for steps, color, sign in ((base["out"]["steps"], P["blue"], +1), (closed["out"]["steps"], P["orange"], -1)):
        plain, plus, minus = split_steps(steps, sign)
        attrs = dict(simplify_px=0, stroke=color, stroke_width=4.5)
        route_layers.append(kit.path_layer(cur, left, STEPS_FROM, (plain,), **attrs) if plain else "")
        if plus:
            route_layers.append(kit.path_layer(cur, left, offset_steps_sql(left, side_px), (plus,), **attrs))
        if minus:
            route_layers.append(kit.path_layer(cur, left, offset_steps_sql(left, -side_px), (minus,), **attrs))
    bridges_left = kit.path_layer(cur, left, "FROM routing.edges WHERE id = ANY(%s)", (CLOSED_IDS,),
                                  simplify_px=0, stroke=P["critical"], stroke_width=4.5)

    def xy(frame, sql_point: str, params=()):
        """Pixel position of a point expression (evaluated once, so placeholders appear once)."""
        return fetch(cur, f"SELECT {frame.xy_sql('g')} FROM (SELECT {sql_point} AS g) z", params)[0]

    Q_X = f"""(SELECT ST_Centroid(ST_Collect(ST_Intersection(e.geom, r.g)))
               FROM routing.edges e, (SELECT ST_Union(geom) g FROM osm.water WHERE kind='river' AND name=%s) r
               WHERE e.id = ANY(%s))"""
    x_left = xy(left, Q_X, (RIVER, CLOSED_IDS))
    v_xy = {k: xy(left, "(SELECT geom FROM routing.vertices WHERE id=%s)", (base[k]["vertex"],))
            for k in ("start", "end")}
    # The destination label hangs under its dot, above the bottom-left scale bar: keep a clear gap.
    label_gap = (MAP_H - SCALEBAR_BOTTOM - SCALEBAR_H) - (v_xy["end"][1] + END_LABEL_DY + END_LABEL_H)
    SUMMARY["checks"]["trip_panel_destination_label_to_scalebar_px"] = round(label_gap, 1)
    if label_gap < MIN_LABEL_GAP:
        print(f"warning: destination label is {label_gap:.1f} px above the scale bar; raise TRIP_MARGIN south")
    # Where the detour crosses the river (closed outbound route x river line), for its label.
    Q_CROSS_PT = f"""(SELECT ST_Centroid(ST_Collect(ST_Intersection(ST_GeomFromText(w,4326), r.g)))
                      FROM unnest(%s::text[]) w,
                           (SELECT ST_Union(geom) g FROM osm.water WHERE kind='river' AND name=%s) r
                      WHERE ST_Intersects(ST_GeomFromText(w,4326), r.g))"""
    detour_xy = xy(left, Q_CROSS_PT, (wkt_closed, RIVER))
    # Water label: the point of the river line nearest a chosen spot in an empty part of the panel.
    Q_ON_RIVER = """(SELECT ST_LineInterpolatePoint(g, ST_LineLocatePoint(g, ST_SetSRID(ST_MakePoint(%s,%s),4326)))
                     FROM (SELECT ST_LineMerge(ST_Union(geom)) g FROM osm.water
                           WHERE kind='river' AND name=%s) r)"""
    river_label_xy = xy(left, Q_ON_RIVER, (*LEFT_RIVER_LABEL_AT, RIVER))

    left_svg = kit.svg(left, base_layers(cur, left, river_band=9, minor_w=0.8, major_w=1.2),
                       *route_layers, bridges_left,
                       extra=x_marker(*x_left) + dot(*v_xy["start"]) + dot(*v_xy["end"]))
    left_html = (
        left_svg
        + '<div class="panel-title">Fastest trip, bridges open vs. closed</div>'
        + label(*v_xy["start"], kit.esc(start_name), "endpoint", "l", dx=11, dy=-6)
        + label(*v_xy["end"], kit.esc(end_name), "endpoint", "t", dy=END_LABEL_DY)
        + label(*x_left, f"{corridor} bridges<br>closed", "direct", "tl", dx=16, dy=14)
        + label(*detour_xy, two_lines(detour_bridge), "direct right", "r", dx=-14, dy=10)
        + label(*river_label_xy, kit.esc(RIVER), "place water", "c", dy=-14)
        + scale_bar(left, "trip map scale bar") + '<div class="attribution">© OpenStreetMap contributors</div>')

    # --- 5. right panel: the reach -------------------------------------------
    rext = fetch(cur, f"SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b) FROM (SELECT ST_Extent(geom)::geometry b {PIECES_FROM}) z",
                 unnest_pieces(open_iv))[0]
    right = kit.Frame.fit(cur, rext, RIGHT_W, MAP_H, pad=14)
    SUMMARY["checks"]["reach_panel_bbox"] = rext
    still = kit.path_layer(cur, right, PIECES_FROM, (keep_ids, keep_f0, keep_f1),
                           stroke=STILL_REACHED, stroke_width=0.8)
    lost_layer = kit.path_layer(cur, right, PIECES_FROM, (lost_ids, lost_f0, lost_f1),
                                stroke=P["orange"], stroke_width=2.2)
    bridges_right = kit.path_layer(cur, right, "FROM routing.edges WHERE id = ANY(%s)", (CLOSED_IDS,),
                                   simplify_px=0, stroke=P["critical"], stroke_width=3.5)
    x_right = xy(right, Q_X, (RIVER, CLOSED_IDS))
    hall_right = xy(right, "(SELECT geom FROM routing.vertices WHERE id=%s)", (base["start"]["vertex"],))
    right_svg = kit.svg(right, base_layers(cur, right, river_band=3, minor_w=0.5, major_w=0.8,
                                           major_color=P["road"]),
                        still, lost_layer, bridges_right,
                        extra=x_marker(*x_right, r=6) + dot(*hall_right, r=5.5))
    # Orientation labels: OSM place and water names at their queried positions.
    places, label_sources = [], {}
    for name, anchor, dx, dy in RIGHT_PLACES:
        row = fetch(cur, f"""SELECT source, {right.xy_sql('geom')} FROM (
                SELECT 1 AS source, osm_id, geom FROM osm.places WHERE name=%s
                UNION ALL SELECT 2, osm_id, ST_PointOnSurface(geom) FROM osm.water WHERE kind='water' AND name=%s
                ORDER BY source, osm_id LIMIT 1) z""", (name, name))
        if row:
            source, px, py = row[0]
            # Lakes and rivers share the italic water style; places stay upright.
            label_sources[name] = "osm.water" if source == 2 else "osm.places"
            places.append(label(px, py, kit.esc(name), "place water" if source == 2 else "place", anchor,
                                dx=dx, dy=dy))
    label_sources[RIVER] = "osm.water"
    river_right = xy(right, Q_ON_RIVER, (*RIGHT_RIVER_LABEL_AT, RIVER))
    # Roads named 'ref · name', as figure 04 names them; each kept on one line.
    corridor_labels = [road_label(n, r) for n, r, _ in corridors]
    corridor_text = " and ".join(keep(kit.esc(t)) for t in corridor_labels)
    # A sentence, so the unit is spelled out; the number is the title's (shown open minus shown closed).
    callout_lost = shown_length("8-minute reach lost, shown open minus shown closed total (reach map callout)",
                                reach_open - reach_closed, f"{lost_mi} miles", lost_from_shown)
    callout = (f'<div class="callout" style="right:14px;bottom:58px;max-width:282px">'
               f'<b>{nbsp(callout_lost)} of road lost</b>, {far_pct:.0f}% of it south of the '
               f'{keep(kit.esc(RIVER))}. Largest losses by street name: {corridor_text}.</div>')
    right_html = (
        right_svg
        + f'<div class="panel-title">Road within {mins} modeled minutes of {kit.esc(hall)}</div>'
        + label(*hall_right, kit.esc(start_name), "endpoint", "br", dx=-7, dy=-7)
        + "".join(places)
        + label(*river_right, kit.esc(RIVER), "place water", "c", dy=-12)
        + callout
        + scale_bar(right, "reach map scale bar") + '<div class="attribution">© OpenStreetMap contributors</div>')

    # --- 6. side panel and page --------------------------------------------
    # Side-panel lengths, logged with their raw meters. A range such as '2.57 → 2.93 mi'
    # prints the unit once, after the second value; both values are in miles.
    shown_length("trip length City Hall to Tenth Street, bridges open (side panel)", m_open, f"{trip_open_mi} mi")
    trip_closed_txt = shown_length("trip length City Hall to Tenth Street, bridges closed (side panel)", m_closed,
                                   f"{trip_closed_mi} mi")
    reach_change = shown_length("8-minute reach change, shown closed minus shown open total (side panel)",
                                reach_delta, change_mi, [f"{reach_closed_mi} mi", f"{reach_open_mi} mi"])
    shown_length("8-minute reach, bridges open (side panel; same total as figure 04's 8-minute reach)",
                 reach_open, f"{reach_open_mi} mi")
    reach_closed_txt = shown_length("8-minute reach, bridges closed (side panel)", reach_closed,
                                    f"{reach_closed_mi} mi")
    # One key-numbers block in two groups: the modeled open -> closed changes, then the
    # measured database time of the rebuild (not a modeled result, so it gets its own label).
    # Before -> after pairs never break (non-breaking spaces); names stay on one line. The deltas
    # in seconds come from the unrounded times, so they need not equal the difference of the
    # shown m:ss; each row says "from unrounded times" (checks.time_deltas).
    trip_pair = nbsp(f"{kit.minutes(t_open)} → {kit.minutes(t_closed)}")
    trip_len_pair = nbsp(f"{trip_open_mi} → {trip_closed_txt}")
    back_pair = nbsp(f"{kit.minutes(r_open)} → {kit.minutes(r_closed)}")
    reach_pair = nbsp(f"{reach_open_mi} → {reach_closed_txt}")
    stats = f"""
    <div class="block"><p class="label">Modeled results · bridges open → closed</p>
      <div class="kv"><b>{signed(trip_delta, '.1f')} s</b>
        <span>Trip to {keep(kit.esc(end_name))}: {trip_pair}
        ({signed(trip_pct, '.1f')}%, from unrounded times), {trip_len_pair}</span></div>
      <div class="kv"><b>{signed(back_delta, '.1f')} s</b>
        <span>Return trip: {back_pair} ({signed(back_pct, '.1f')}%, from unrounded times);
        closed: via {keep(kit.esc(return_bridge))}</span></div>
      <div class="kv"><b>{reach_change}</b>
        <span>Road within {mins} minutes: {reach_pair} ({signed(reach_pct, '.1f')}%)</span></div>
      <p class="label sub">Compute time · measured in this run</p>
      <div class="kv"><b>{data['rebuild_s']:.1f} s</b>
        <span>for {keep('routing.rebuild_network()')} to recompute all {data['rebuild_edges']:,} edges</span></div>
    </div>"""
    closed_key = (f'<svg class="key-svg" width="30" height="16" viewBox="0 0 30 16">'
                  f'<path d="M2,8 L28,8" stroke="{P["critical"]}" stroke-width="4" stroke-linecap="round"/>'
                  f'{x_marker(15, 8, r=4.5)}</svg>')
    # The closed-bridges row says which segments the baseline already closes, named from OSM:
    # 'I 35E Express' -> 'I-35E Express' -> 'express' once the corridor ref is dropped.
    express_names = sorted({ref_label(s["name"] or "") for s in segs if s["id"] in already_closed})
    already_desc = (express_names[0].removeprefix(corridor).strip().lower()
                    if len(express_names) == 1 else "")
    already_note = ("" if not already_closed else
                    f"; the {kit.esc(already_desc)} lanes were closed already" if already_desc else
                    f"; {len(already_closed)} {'was' if len(already_closed) == 1 else 'were'} closed already")
    corridor_s = keep(kit.esc(f"{corridor}'s"))  # 'I-35E's' must not break at its hyphen
    legend = f"""
    <div class="block"><p class="label">Legend</p><div class="legend">
      <div class="row"><span class="key-line" style="border-color:{P['blue']}"></span>Trip, bridges open</div>
      <div class="row"><span class="key-line" style="border-color:{P['orange']}"></span>Trip, bridges closed</div>
      <div class="row"><span class="key-line" style="border-top-width:1.5px;border-color:{STILL_REACHED}"></span>Reach: still within {mins} minutes</div>
      <div class="row"><span class="key-line" style="border-top-width:2.5px;border-color:{P['orange']}"></span>Reach: lost with the bridges closed</div>
      <div class="row"><span class="key-line" style="border-top-width:1.5px;border-color:{P['road']}"></span>Reach: other roads, beyond {mins} minutes</div>
      <div class="row">{closed_key}<span>{corridor_s} {keep(kit.esc(RIVER))} bridges, closed
        ({len(CLOSED_IDS)} OSM segments{already_note})</span></div>
    </div></div>"""
    express_note = (f" The reversible {keep(kit.esc(ref_label(express[0]['name'])))} lanes are closed in both runs."
                    if express else "")
    how = f"""
    <div class="block"><p class="label">How it's computed</p>
      <p class="note">An UPDATE sets one_way = 'N', the input contract's code for closed, on the {len(CLOSED_IDS)} segments;
      <strong>routing.rebuild_network()</strong> gives them cost −1 both ways. <strong>routing.route()</strong>
      and <strong>routing.reachable_edges()</strong> are rerun, then the transaction is rolled back.{express_note}</p>
    </div>"""
    # Sentences spell out "miles"; the number is the callout's (shown open minus shown closed total).
    title_lost = shown_length("8-minute reach lost, shown open minus shown closed total (title)",
                              reach_open - reach_closed, f"{lost_mi} miles", lost_from_shown)
    title = f"Closed {corridor} {RIVER.split()[0]} bridges cut {hall}'s {mins}-minute reach by {title_lost}"
    subtitle = ("Left, the fastest trip south with the bridges open and closed; right, road within "
                f"{mins} modeled minutes of {hall} and what the closure removes.")
    # Gallery and web page text (not drawn on the figure); same shown numbers as the figure.
    end_short = end_name.removesuffix(" Historic District")  # 'Tenth Street'
    assert far_pct >= 90, f"only {far_pct:.0f}% of the loss is south of the river; revise 'almost all' in the alt text"
    # The scenario changes only the segments open in the baseline (the express lanes are closed in both runs).
    closing = (f"closing the {count_word(n_open_before)} open segments of {corridor}'s {RIVER} bridges"
               if already_closed else
               f"closing {corridor}'s {count_word(len(CLOSED_IDS))} {RIVER} bridge segments")
    caption = (f"A rolled-back what-if on the real Dallas network: {closing} adds {trip_delta:.1f} seconds to the "
               f"modeled {hall}–{end_short} trip and cuts {hall}'s {mins}-minute reach by {lost_mi} miles.")
    alt = (f"Two Dallas maps: closed {corridor} {RIVER.split()[0]} bridges (red) turn the blue {hall}–{end_short} "
           f"route into an orange detour via the {detour_bridge}; orange streets, almost all south of the river, "
           f"mark the {lost_mi} miles lost from the dark gray {mins}-minute reach.")
    assert len(title) <= 75, (len(title), title)
    assert len(subtitle) <= 150, (len(subtitle), subtitle)
    assert len(caption) <= 230, (len(caption), caption)
    assert 70 < len(alt) <= 260, (len(alt), alt)
    SUMMARY.update(title=title, subtitle=subtitle, caption=caption, alt=alt)
    SUMMARY["names"]["displayed"] = {
        "trip_start (osm.places)": start_name, "trip_end (osm.places)": end_name,
        "detour_river_crossing (closed outbound route x river)": detour_bridge,
        "return_river_crossing (closed return route x river)": return_bridge,
        "corridor (osm ref of the main lanes)": f"{CORRIDOR_REF} -> {corridor}",
        "river (osm.water)": RIVER,
        "reversible_lanes (osm name of the oneway=reversible segment)": [e["name"] for e in express],
        "already_closed (legend; segment closed in the baseline, named from OSM with the corridor ref dropped)": {
            "edge_ids": already_closed, "osm_names": express_names, "shown": already_note.lstrip("; ")},
        "largest_lost_roads (Q_BY_ROAD rows 1-2; ref of their motorway segments; shown 'ref · name')": [
            {"name": n, "ref": r, "shown": t} for (n, r, _), t in zip(corridors, corridor_labels)],
        "orientation_labels (source table; osm.water names use the italic water style)": label_sources,
    }

    extra_css = f"""
    main {{ gap: 22px; }}
    .attribution {{ font-size: 12px; }}
    .scalebar {{ text-shadow: 0 0 3px #f2f5f8, 0 0 3px #f2f5f8, 0 0 3px #f2f5f8, 0 0 3px #f2f5f8; }}
    .panel-title {{ position: absolute; left: 12px; top: 10px; font-size: 14px; font-weight: 600; color: var(--ink);
      background: rgba(255,255,255,.92); border-radius: 3px; padding: 4px 8px; box-shadow: 0 0 0 1px rgba(16,17,38,.08); }}
    .endpoint, .direct {{ position: absolute; white-space: nowrap; font-size: 13.5px; line-height: 1.2; color: var(--ink);
      text-shadow: 0 0 3px #f2f5f8, 0 0 3px #f2f5f8, 0 0 3px #f2f5f8, 0 0 3px #f2f5f8; }}
    .endpoint {{ font-weight: 600; }}
    .direct {{ font-size: 13px; color: var(--muted); font-weight: 600; }}
    .direct.right {{ text-align: right; }}
    .place {{ text-shadow: 0 0 3px #f2f5f8, 0 0 3px #f2f5f8, 0 0 3px #f2f5f8, 0 0 4px #f2f5f8, 0 0 5px #f2f5f8; }}
    .place.water {{ font-style: italic; font-weight: 600; }}
    .side {{ gap: 16px; }}
    .kv {{ display: grid; grid-template-columns: 112px 1fr; column-gap: 12px; align-items: baseline; margin: 0 0 11px; }}
    .kv:last-child {{ margin-bottom: 0; }}
    .kv b {{ font-size: 22px; font-weight: 600; line-height: 1.1; white-space: nowrap; font-variant-numeric: tabular-nums; }}
    .kv span {{ font-size: 14px; color: var(--muted); line-height: 1.35; }}
    .label.sub {{ margin: 5px 0 8px; }}
    .legend {{ font-size: 14px; gap: 4px; }}
    .legend .group {{ font-size: 12.5px; font-weight: 600; color: var(--muted); margin-top: 4px; }}
    .legend .group:first-child {{ margin-top: 0; }}
    .key-svg {{ flex: none; display: block; }}
    .note {{ font-size: 14px; }}
    .nw {{ white-space: nowrap; }}
    """
    main_html = (f'<div class="map" style="width:{LEFT_W}px;height:{MAP_H}px">{left_html}</div>'
                 f'<div class="map" style="width:{RIGHT_W}px;height:{MAP_H}px">{right_html}</div>'
                 f'<div class="side">{stats}{legend}{how}</div>')
    html = kit.page_custom(eyebrow=EYEBROW, title=title, subtitle=subtitle, main_html=main_html,
                           folio=FOLIO, extra_css=extra_css)
    kit.render(NAME, html, SUMMARY)


if __name__ == "__main__":
    main()
