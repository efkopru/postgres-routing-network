# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""02 / 06 · Travel-time costs: the City of Dallas street network as a costed, directed graph.

The map colors every road inside the City of Dallas limits by its modeled
free-flow speed, the speed that sets the edge's travel-time cost; roads of the
surrounding extract are gray. The side panel gives the size of the graph,
where each edge's speed comes from and three connectivity checks. Every
displayed number is queried at render time and written, with its SQL, to
portfolio-screenshots/figure-data/02-dallas-network.json.

Units: PostGIS measures lengths in meters and costs are in seconds; the
figure shows road lengths in miles with one decimal (kit.miles) and speeds in
mph. The figure data keeps the raw meter values (keys ending in _m) and lists
every displayed length and speed with its raw value under "display_units".

The script opens a writable session only to build TEMP tables (the in-city
part of every edge and the strongly connected components); it never writes
to a permanent table.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/02-dallas-network.py
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit  # noqa: E402
from kit import esc  # noqa: E402

NAME = "02-dallas-network"
FOLIO = "02 / 06"
EYEBROW = "Dallas, Texas · Travel-time costs"
CITY_WIKIDATA = "Q16557"          # City of Dallas in osm.boundaries
KPH_PER_MPH = 1.609344            # speed_kph = mph * 1.609344 in tools/import_osm_roads.py
MAP_W, MAP_H = 768, 692
P = kit.PALETTE

# Modeled speed bands: mph = speed_kph / 1.609344 rounded to the nearest 5,
# then banded. Darkest = fastest; faster bands are drawn wider and on top.
BANDS = [
    {"key": "le30", "label": "≤30 mph", "where": "mph <= 30", "color": P["bands"][3], "width": 0.5, "key_px": 2},
    {"key": "35_40", "label": "35–40 mph", "where": "mph BETWEEN 35 AND 40", "color": P["bands"][2], "width": 0.95, "key_px": 2.5},
    {"key": "45_50", "label": "45–50 mph", "where": "mph BETWEEN 45 AND 50", "color": P["bands"][1], "width": 1.5, "key_px": 3},
    {"key": "ge55", "label": "≥55 mph", "where": "mph >= 55", "color": P["bands"][0], "width": 2.5, "key_px": 4},
]

# osm.road_segments.speed_source values written by tools/import_osm_roads.py,
# from the most specific evidence to the most generic default.
SOURCES = [
    {"key": "posted maxspeed", "label": "Posted limit (OSM maxspeed tag)", "fill": P["muted"]},
    {"key": "class median", "label": "Median posted limit of its road class", "fill": P["road_major"]},
    {"key": "ramp default", "label": "Untagged freeway ramp: {ramp} mph", "fill": P["road"]},
    {"key": "Texas urban prima facie", "label": "Texas urban prima facie: {prima} mph", "fill": P["faint"]},
]

SQL = {
    "network_state": "SELECT is_current, built_at, road_count FROM routing.network_state WHERE singleton",
    "edges_total": "SELECT count(*) FROM routing.edges",
    "vertices_total": "SELECT count(*) FROM routing.vertices",
    "temp_city": f"""CREATE TEMP TABLE fig02_city AS
        SELECT geom FROM osm.boundaries WHERE wikidata = '{CITY_WIKIDATA}'""",
    # In-city part of every edge. Edges covered by the boundary keep their full
    # geometry and stored geodesic length (routing.edges.length_m); edges that
    # cross the limit are clipped with ST_Intersection and measured on the
    # geography. Same total as clipping every edge, about ten times faster.
    "temp_city_edges": """CREATE TEMP TABLE fig02_city_edges AS
        SELECT e.id, e.source, e.target, s.highway, s.speed_source, s.one_way,
               5 * round(s.speed_kph / 1.609344 / 5) AS mph, x.geom,
               CASE WHEN x.covered THEN e.length_m ELSE ST_Length(x.geom::geography) END AS m
        FROM routing.edges e
        JOIN osm.road_segments s ON s.id = e.id
        JOIN fig02_city c ON ST_Intersects(e.geom, c.geom)
        CROSS JOIN LATERAL (
            SELECT ST_CoveredBy(e.geom, c.geom) AS covered,
                   CASE WHEN ST_CoveredBy(e.geom, c.geom) THEN e.geom
                        ELSE ST_CollectionExtract(ST_Intersection(e.geom, c.geom), 2) END AS geom
        ) x""",
    # Lengths stay in meters (m); the figure converts them to miles for display.
    "city_totals": """SELECT count(*) FILTER (WHERE m > 0), sum(m),
               count(*) FILTER (WHERE m = 0)
        FROM fig02_city_edges""",
    "band_m": """SELECT CASE WHEN mph <= 30 THEN 'le30' WHEN mph <= 40 THEN '35_40'
                    WHEN mph <= 50 THEN '45_50' ELSE 'ge55' END AS band,
               sum(m) AS m, count(*) FILTER (WHERE m > 0) AS edges
        FROM fig02_city_edges GROUP BY 1""",
    "le30_residential_share": """SELECT sum(m) FILTER (WHERE highway = 'residential') / sum(m)
        FROM fig02_city_edges WHERE mph <= 30""",
    "source_m": "SELECT speed_source, sum(m) AS m FROM fig02_city_edges GROUP BY 1",
    "one_way_share": """SELECT sum(m) FILTER (WHERE one_way IN ('FT', 'TF')) / sum(m),
               sum(m) FILTER (WHERE one_way = 'N')
        FROM fig02_city_edges""",
    "bare_mph_ways": "SELECT value FROM osm.import_stats WHERE item = 'speed: bare number read as mph'",
    "implausible": """SELECT string_agg(DISTINCT s.name, ', '), string_agg(DISTINCT s.maxspeed_tag, ', '),
               count(DISTINCT s.way_id), sum(ST_Length(s.geom::geography)),
               string_agg(DISTINCT s.highway, ', '), max(d.mph)
        FROM osm.road_segments s JOIN osm.speed_defaults d ON d.highway = s.highway
        WHERE s.speed_note = 'implausible posted value replaced'""",
    "speed_defaults": "SELECT highway, mph, source, tagged_ways FROM osm.speed_defaults",
    "temp_scc": """CREATE TEMP TABLE fig02_scc AS
        SELECT component, node FROM pgr_strongComponents(
            'SELECT id, source, target, cost, reverse_cost FROM routing.edges ORDER BY id')""",
    # An edge belongs to the largest strongly connected component when both of
    # its vertices do; the share is of in-city road length.
    "scc_summary": """WITH sizes AS (SELECT component, count(*) AS n FROM fig02_scc GROUP BY 1),
             largest AS (SELECT component FROM sizes ORDER BY n DESC, component LIMIT 1),
             members AS (SELECT node FROM fig02_scc WHERE component = (SELECT component FROM largest))
        SELECT (SELECT count(*) FROM sizes), (SELECT max(n) FROM sizes),
               sum(ce.m) FILTER (WHERE s.node IS NOT NULL AND t.node IS NOT NULL) / sum(ce.m)
        FROM fig02_city_edges ce
        LEFT JOIN members s ON s.node = ce.source
        LEFT JOIN members t ON t.node = ce.target""",
    # Points where two edges cross (ST_Crosses) away from any vertex they
    # share, located inside the city limits. A crossing counts as tagged when
    # either edge carries an OSM bridge or tunnel tag (any value but 'no').
    "crossings": """WITH pairs AS MATERIALIZED (
            SELECT a.id AS a_id, b.id AS b_id, ST_Intersection(a.geom, b.geom) AS x,
                   ARRAY(SELECT unnest(ARRAY[a.source, a.target])
                         INTERSECT SELECT unnest(ARRAY[b.source, b.target])) AS shared
            FROM routing.edges a
            JOIN routing.edges b ON a.id < b.id AND a.geom && b.geom AND ST_Crosses(a.geom, b.geom)
        ),
        points AS (
            SELECT p.a_id, p.b_id, d.geom AS pt
            FROM pairs p CROSS JOIN LATERAL ST_DumpPoints(p.x) d
            WHERE NOT EXISTS (SELECT 1 FROM routing.vertices v
                              WHERE v.id = ANY (p.shared) AND v.geom ~= d.geom)
        )
        SELECT count(DISTINCT ST_AsBinary(p.pt)),
               count(DISTINCT ST_AsBinary(p.pt)) FILTER (WHERE
                   coalesce(sa.bridge, 'no') <> 'no' OR coalesce(sa.tunnel, 'no') <> 'no'
                   OR coalesce(sb.bridge, 'no') <> 'no' OR coalesce(sb.tunnel, 'no') <> 'no')
        FROM points p
        JOIN osm.road_segments sa ON sa.id = p.a_id
        JOIN osm.road_segments sb ON sb.id = p.b_id
        JOIN fig02_city c ON ST_Intersects(p.pt, c.geom)""",
    "shared_coordinates": """SELECT value FROM osm.import_stats
        WHERE item = 'endpoint coordinates shared by distinct OSM nodes'""",
    # Cross-check of the import statistic: every distinct OSM end node became
    # its own vertex, so no two distinct nodes were merged by coordinates.
    "end_nodes_vs_vertices": """SELECT (SELECT count(*) FROM (SELECT from_node FROM osm.road_segments
                                        UNION SELECT to_node FROM osm.road_segments) n),
               (SELECT count(*) FROM routing.vertices)""",
    "city_bounds": f"""SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b), ST_Area(geom::geography)
        FROM (SELECT geom, ST_Envelope(geom) AS b FROM osm.boundaries WHERE wikidata = '{CITY_WIKIDATA}') s""",
}

# Orientation labels: OSM place points and named water. Offsets (map px),
# anchors and leaders are layout choices that keep text off the freeways.
# Downtown sits inside the freeway loop, so its label moves to the quieter
# grid to the northeast with a short leader to the place point.
PLACE_LABELS = [
    {"name": "Downtown", "kind": "quarter", "dx": 46, "dy": -36, "leader": True},
    {"name": "Oak Cliff", "kind": "neighbourhood", "dx": 0, "dy": 0, "leader": False},
]
WATER_LABELS = [
    # East of the lake: the lake itself is narrower than its name.
    {"name": "White Rock Lake", "anchor": "ST_PointOnSurface(w.geom)", "dx": 58, "dy": 0, "lines": 1},
    # Center of the widest in-city part of the lake, set on two lines.
    {"name": "Lake Ray Hubbard",
     "anchor": "(ST_MaximumInscribedCircle(ST_Intersection(w.geom, c.geom))).center",
     "dx": 0, "dy": 0, "lines": 2},
]
# The Trinity River and the two forks that join it west of downtown are drawn
# wider than the creeks so the river reads through the street mesh where the
# levee floodway and the Great Trinity Forest leave room. They stay under the
# road layers, so bridges cross them; all other streams keep a hairline.
TRINITY_NAMES = ("Trinity River", "Elm Fork Trinity River", "West Fork Trinity River")
RIVER_PX, STREAM_PX = 2.2, 1.0
# Beside the straight east-west stretch of the floodway just below the
# confluence, on the longest in-city way of the river: the anchor is on the
# line and the label sits about 8 px below it, so the river stays visible.
# North of the line the label would cross the Stemmons Freeway and Irving
# Boulevard; south of it lies the West Dallas street grid.
RIVER_LABEL = {"name": "Trinity River", "fraction": 0.14, "dx": 0, "dy": 13}

EXTRA_CSS = """
.stats4 { display: grid; grid-template-columns: repeat(4, auto); gap: 0 26px; justify-content: start; }
.stats4 .stat { display: block; margin: 0; }
.stats4 .stat b { display: block; font-size: 28px; font-weight: 600; line-height: 1.1; font-variant-numeric: tabular-nums; }
.stats4 .stat span { display: block; font-size: 14px; color: var(--muted); line-height: 1.3; margin-top: 2px; }
.costs { display: grid; grid-template-columns: 340px 1fr; gap: 24px; align-items: start; }
.costs svg text { font-family: "Segoe UI", system-ui, sans-serif; }
.costs .note + .note { margin-top: 8px; }
.checks { display: grid; grid-template-columns: auto 1fr; gap: 9px 14px; align-items: baseline; }
.checks b { font-size: 22px; font-weight: 600; text-align: right; font-variant-numeric: tabular-nums; line-height: 1.1; }
.checks span { font-size: 14.5px; line-height: 1.4; color: var(--muted); }
.checks span strong { color: var(--ink); font-weight: 600; }
.map-legend { position: absolute; background: rgba(255,255,255,.94); border-radius: 3px; padding: 7px 11px 7px;
  box-shadow: 0 0 0 1px rgba(16,17,38,.10); font-size: 13.5px; color: var(--ink); }
.map-legend .label { margin: 0 0 3px; font-size: 12px; }
.map-legend .lg { display: grid; grid-template-columns: 28px auto auto; align-items: center; gap: 0 10px; }
.map-legend .lg > * { height: 19px; display: flex; align-items: center; }
.map-legend .lg .len { justify-content: flex-end; font-variant-numeric: tabular-nums; color: var(--muted); }
.map-legend .sub { font-size: 12px; color: var(--muted); margin: 0 0 2px 38px; line-height: 1.2; }
.map-legend .ctx { display: flex; gap: 14px; margin-top: 4px; padding-top: 5px; border-top: 1px solid var(--hair);
  color: var(--muted); font-size: 12.5px; }
.map-legend .ctx span { display: flex; align-items: center; gap: 7px; }
.map .scalebar { left: auto; right: 12px; bottom: 26px; background: rgba(242,245,248,.9); padding: 4px 6px 3px; border-radius: 3px; }
.place.water { font-style: italic; font-weight: 500; }
.place.two { white-space: normal; text-align: center; line-height: 1.15; }
"""


def fetch(cur, key, params=None):
    started = time.monotonic()
    cur.execute(SQL[key], params)
    rows = cur.fetchall() if cur.description else None
    print(f"  {key}: {time.monotonic() - started:.1f} s", flush=True)
    return rows


def fmt_mi(meters: float) -> str:
    """Road length for compact labels: miles, one decimal, e.g. '1,517.8 mi'."""
    return f"{kit.miles(meters)} mi"


def fmt_pct(share: float) -> str:
    return f"{100 * share:.1f}%"


def fmt_mph(value: float) -> str:
    return f"{value:g}"


def scale_bar_length(bar_html: str, frame: kit.Frame) -> tuple[float, str]:
    """Length in meters and label of the bar kit.scale_bar drew, checked against its width."""
    match = re.search(r"width:([\d.]+)px.*>([\d.,]+) (mi|ft)<", bar_html)
    if not match:
        raise SystemExit(f"cannot read the scale bar: {bar_html}")
    width_px, value, unit = match.groups()
    length_m = float(value.replace(",", "")) * (kit.METERS_PER_MILE if unit == "mi" else kit.METERS_PER_FOOT)
    if abs(length_m * frame.s - float(width_px)) > 0.06:
        raise SystemExit(f"scale bar {value} {unit} is {width_px} px wide, expected {length_m * frame.s:.1f}")
    return length_m, f"{value} {unit}"


def source_bar(rows: list[dict], height: float = 228) -> str:
    """Tall segmented bar of in-city road length by speed source, labels right.

    Each label is a name, a share line and optional detail lines; labels sit
    at their segment's middle unless that would overlap the label above, and
    a leader joins label and segment."""
    bar_w, label_x = 26, 52
    total = sum(r["m"] for r in rows)
    y, mids = 0.0, []
    rects = []
    for r in rows:
        h = height * r["m"] / total
        rects.append(f'<rect x="0" y="{y:.2f}" width="{bar_w}" height="{max(h, 0.8):.2f}" fill="{r["fill"]}"/>')
        mids.append(y + h / 2)
        y += h
    label_ys: list[float] = []
    for i, mid in enumerate(mids):
        lowest = 15.0 if i == 0 else label_ys[-1] + 40 + 16 * len(rows[i - 1]["detail"])
        label_ys.append(max(mid, lowest))
    parts = []
    for r, mid, ly in zip(rows, mids, label_ys):
        detail = "".join(f'<text x="{label_x}" y="{ly + 31 + 16 * k:.1f}" font-size="12.5" fill="{P["muted"]}">'
                         f'{esc(line)}</text>' for k, line in enumerate(r["detail"]))
        parts.append(
            f'<path d="M{bar_w + 3} {mid:.1f} H{bar_w + 12} L{label_x - 8} {ly:.1f} H{label_x - 4}" '
            f'fill="none" stroke="{P["faint"]}" stroke-width="0.9"/>'
            f'<text x="{label_x}" y="{ly - 3:.1f}" font-size="14" font-weight="600" fill="{P["ink"]}">{esc(r["label"])}</text>'
            f'<text x="{label_x}" y="{ly + 14:.1f}" font-size="13.5" fill="{P["muted"]}">'
            f'{esc(r["pct"])} · {esc(r["length_text"])}</text>{detail}')
    svg_h = max(height, label_ys[-1] + 22 + 16 * len(rows[-1]["detail"]))
    return (f'<svg width="340" height="{svg_h:.0f}" viewBox="0 0 340 {svg_h:.0f}" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(rects)}{"".join(parts)}</svg>')


def label_html(text: str, x: float, y: float, cls: str = "place", lines: int = 1) -> str:
    """A place label centered on (x, y) in map px; ``lines=2`` breaks at the middle space."""
    words = text.split()
    if lines == 2 and len(words) > 1:
        cut = min(range(1, len(words)),
                  key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
        body = f'{esc(" ".join(words[:cut]))}<br>{esc(" ".join(words[cut:]))}'
        cls += " two"
    else:
        body = esc(text)
    return f'<div class="{cls}" style="left:{x:.1f}px;top:{y:.1f}px">{body}</div>'


def main() -> None:
    started = time.monotonic()
    numbers: dict[str, dict] = {}
    display_units: list[dict] = []

    def record(key: str, value, display: str, query: str | list[str], note: str = "") -> str:
        entry = {"display": display, "value": value, "query": query}
        if note:
            entry["note"] = note
        numbers[key] = entry
        return display

    # One entry per length or speed printed on the figure: the raw value and its exact text.
    def shown_length(what: str, meters: float, shown: str) -> str:
        display_units.append({"what": what, "meters": meters, "shown": shown})
        return shown

    def shown_speed(what: str, mph: float, shown: str) -> str:
        display_units.append({"what": what, "kph": mph * KPH_PER_MPH, "shown": shown})
        return shown

    conn = kit.connect(readonly=False)   # TEMP tables only; nothing permanent is written
    cur = conn.cursor()
    is_current, built_at, road_count = fetch(cur, "network_state")[0]
    if not is_current:
        raise SystemExit("routing network is stale; rebuild it before rendering")
    edges_total = fetch(cur, "edges_total")[0][0]
    vertices_total = fetch(cur, "vertices_total")[0][0]
    fetch(cur, "temp_city")
    fetch(cur, "temp_city_edges")
    cur.execute("CREATE INDEX ON fig02_city_edges USING gist(geom); ANALYZE fig02_city_edges")
    city_edges, city_m, touching_only = fetch(cur, "city_totals")[0]
    band_rows = {band: (m, n) for band, m, n in fetch(cur, "band_m")}
    le30_residential = fetch(cur, "le30_residential_share")[0][0]
    source_m = dict(fetch(cur, "source_m"))
    one_way_share, closed_m = fetch(cur, "one_way_share")[0]
    bare_mph_ways = fetch(cur, "bare_mph_ways")[0][0]
    bad_name, bad_tag, bad_ways, bad_m, bad_class, bad_replaced_mph = fetch(cur, "implausible")[0]
    defaults = {h: {"mph": mph, "source": src, "tagged_ways": n}
                for h, mph, src, n in fetch(cur, "speed_defaults")}
    fetch(cur, "temp_scc")
    cur.execute("CREATE INDEX ON fig02_scc(node); ANALYZE fig02_scc")
    n_components, largest_vertices, scc_share = fetch(cur, "scc_summary")[0]
    crossings, crossings_tagged = fetch(cur, "crossings")[0]
    shared_coordinates = fetch(cur, "shared_coordinates")[0][0]
    end_nodes, vertex_rows = fetch(cur, "end_nodes_vs_vertices")[0]
    # The "no false junctions" sentence needs both views to agree on zero merges.
    if shared_coordinates != 0 or end_nodes != vertex_rows:
        raise SystemExit(f"endpoint check: {end_nodes} OSM end nodes vs {vertex_rows} vertices, import "
                         f"statistic {shared_coordinates}; the figure's wording assumes no merged nodes")
    west, south, east, north, city_area_m2 = fetch(cur, "city_bounds")[0]

    # Cost examples come from the class medians the import derived: the cost of
    # one mile, length_m * 3.6 / speed_kph as in routing.rebuild_network().
    res_mph, mot_mph = defaults["residential"]["mph"], defaults["motorway"]["mph"]
    res_s_per_mile = kit.METERS_PER_MILE * 3.6 / (res_mph * KPH_PER_MPH)
    mot_s_per_mile = kit.METERS_PER_MILE * 3.6 / (mot_mph * KPH_PER_MPH)
    ramp_mph = defaults["motorway_link"]["mph"]
    prima_mph = next(d["mph"] for d in defaults.values() if d["source"] == "Texas urban prima facie")

    # ---------------------------------------------------------- numbers
    # Lengths: raw meters in "value", miles (compact "mi" labels) in "display".
    record("edges_total", edges_total, f"{edges_total:,}", SQL["edges_total"])
    record("vertices_total", vertices_total, f"{vertices_total:,}", SQL["vertices_total"])
    record("city_edges", city_edges, f"{city_edges:,}", [SQL["temp_city"], SQL["temp_city_edges"], SQL["city_totals"]],
           note=f"edges with in-city length > 0; {touching_only} more only touch the limit at a point")
    record("city_m", city_m, fmt_mi(city_m), [SQL["temp_city"], SQL["temp_city_edges"], SQL["city_totals"]])
    for b in BANDS:
        m, n = band_rows.get(b["key"], (0.0, 0))
        b["m"] = m
        record(f"band_{b['key']}_m", m, fmt_mi(m), SQL["band_m"], note=f"{b['label']}; {n:,} edges")
    record("le30_residential_share", le30_residential, f"{100 * le30_residential:.0f}%", SQL["le30_residential_share"])
    # Class medians named under the "class median" bar segment.
    median_classes = [("residential", "residential"), ("secondary", "secondary"),
                      ("primary", "primary"), ("motorway", "freeway")]
    medians = [f"{word} {fmt_mph(defaults[h]['mph'])}" for h, word in median_classes
               if defaults[h]["source"] == "class median"]
    median_text = ", ".join(medians) + " mph"
    half = (len(medians) + 1) // 2
    median_lines = [", ".join(medians[:half]) + ",", ", ".join(medians[half:]) + " mph",
                    "(medians across the Dallas-area extract)"]
    record("class_medians", {h: defaults[h]["mph"] for h, _ in median_classes}, median_text,
           SQL["speed_defaults"], note="freeway = OSM highway=motorway")
    bar_rows = []
    for s in SOURCES:
        m = source_m.get(s["key"], 0.0)
        share = m / city_m
        label = s["label"].format(ramp=fmt_mph(ramp_mph), prima=fmt_mph(prima_mph))
        detail = median_lines if s["key"] == "class median" else []
        bar_rows.append({**s, "label": label, "detail": detail, "m": m, "length_text": fmt_mi(m),
                         "pct": fmt_pct(share)})
        record(f"source_{s['key'].replace(' ', '_')}", {"length_m": m, "share": share},
               f"{fmt_pct(share)} · {fmt_mi(m)}", [SQL["temp_city_edges"], SQL["source_m"]])
    record("ramp_default_mph", ramp_mph, fmt_mph(ramp_mph), SQL["speed_defaults"])
    record("prima_facie_mph", prima_mph, fmt_mph(prima_mph), SQL["speed_defaults"])
    record("residential_median_mph", res_mph, fmt_mph(res_mph), SQL["speed_defaults"])
    record("motorway_median_mph", mot_mph, fmt_mph(mot_mph), SQL["speed_defaults"])
    cost_note = ("cost of one mile in seconds: length_m * 3.6 / speed_kph, the cost formula of "
                 "routing.rebuild_network(), with length_m = 1609.344 and speed_kph = mph * 1.609344, "
                 "which is 3600 / mph")
    record("residential_s_per_mile", res_s_per_mile, f"{res_s_per_mile:.1f}", SQL["speed_defaults"], note=cost_note)
    record("motorway_s_per_mile", mot_s_per_mile, f"{mot_s_per_mile:.1f}", SQL["speed_defaults"], note=cost_note)
    record("one_way_share", one_way_share, fmt_pct(one_way_share), SQL["one_way_share"],
           note=f"FT/TF edges; a further {kit.miles(closed_m)} miles are reversible lanes closed in both "
                "directions (N)")
    numbers["one_way_share"]["closed_both_directions_m"] = closed_m
    record("bare_mph_ways", bare_mph_ways, f"{bare_mph_ways:,}", SQL["bare_mph_ways"], note="whole extract")
    bad_length = f"{kit.miles(bad_m)} miles"   # a sum of road length: miles, one decimal
    record("implausible", {"name": bad_name, "tag": bad_tag, "ways": bad_ways, "length_m": bad_m,
                           "class": bad_class, "replaced_by_mph": bad_replaced_mph},
           f"{bad_tag} on {bad_length} of {bad_name} → {fmt_mph(bad_replaced_mph)} mph", SQL["implausible"])
    record("scc_share", scc_share, fmt_pct(scc_share), [SQL["temp_scc"], SQL["scc_summary"]],
           note=f"{n_components:,} components; the largest holds {largest_vertices:,} of {vertices_total:,} vertices")
    record("crossings", crossings, f"{crossings:,}", SQL["crossings"])
    record("crossings_tagged", crossings_tagged, f"{crossings_tagged:,}", SQL["crossings"])
    record("shared_coordinates", shared_coordinates, f"{shared_coordinates:,}", SQL["shared_coordinates"],
           note=f"cross-check: {end_nodes:,} distinct OSM end nodes = {vertex_rows:,} vertices")

    # ---------------------------------------------------------------- map
    frame = kit.Frame.fit(cur, (west, south, east, north), MAP_W, MAP_H, pad=12)
    env = frame.envelope_sql()
    water = kit.path_layer(
        cur, frame,
        f"FROM osm.water WHERE kind = 'water' AND ST_Intersects(geom, {env}) "
        "AND GeometryType(geom) IN ('POLYGON', 'MULTIPOLYGON')",
        fill=P["water"], stroke="none")
    streams = kit.path_layer(
        cur, frame,
        f"FROM osm.water WHERE kind = 'river' AND ST_Intersects(geom, {env}) AND coalesce(name, '') <> ALL (%s)",
        (list(TRINITY_NAMES),), stroke=P["water_line"], stroke_width=STREAM_PX)
    trinity = kit.path_layer(
        cur, frame, f"FROM osm.water WHERE kind = 'river' AND name = ANY (%s) AND ST_Intersects(geom, {env})",
        (list(TRINITY_NAMES),), stroke=P["water_line"], stroke_width=RIVER_PX)
    outside = kit.path_layer(
        cur, frame,
        f"""FROM (SELECT CASE WHEN ST_Intersects(e.geom, c.geom)
                              THEN ST_CollectionExtract(ST_Difference(e.geom, c.geom), 2)
                              ELSE e.geom END AS geom
                  FROM routing.edges e, fig02_city c
                  WHERE ST_Intersects(e.geom, {env}) AND NOT ST_CoveredBy(e.geom, c.geom)) o
            WHERE NOT ST_IsEmpty(geom)""",
        stroke=P["road"], stroke_width=0.5)
    band_layers = [
        kit.path_layer(cur, frame, f"FROM fig02_city_edges WHERE m > 0 AND {b['where']}",
                       stroke=b["color"], stroke_width=b["width"])
        for b in BANDS
    ]
    boundary = kit.path_layer(
        cur, frame, f"FROM osm.boundaries WHERE wikidata = '{CITY_WIKIDATA}'",
        stroke=P["boundary"], stroke_width=0.9, stroke_opacity=0.55, simplify_px=0.3)

    labels, label_records, leaders = [], [], []
    for spec in PLACE_LABELS:
        cur.execute(f"SELECT name, {frame.xy_sql('geom')} FROM osm.places WHERE name = %s AND kind = %s",
                    (spec["name"], spec["kind"]))
        name, x, y = cur.fetchone()
        lx, ly = x + spec["dx"], y + spec["dy"]
        labels.append(label_html(name, lx, ly))
        if spec["leader"]:
            # From the place point to just below the label's left end.
            ex, ey = lx - 28, ly + 9
            leaders.append(f'<path d="M{x:.1f} {y:.1f} L{ex:.1f} {ey:.1f}" stroke="{P["ink"]}" '
                           f'stroke-width="0.9" stroke-opacity="0.8" fill="none"/>'
                           f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.6" fill="{P["ink"]}" stroke="#fff" '
                           f'stroke-width="1.1"/>')
        label_records.append({"text": name, "table": "osm.places", "kind": spec["kind"], "x": x, "y": y,
                              "offset_px": [spec["dx"], spec["dy"]], "leader": spec["leader"]})
    for spec in WATER_LABELS:
        cur.execute(f"""SELECT w.name, {frame.xy_sql(spec['anchor'])}
                        FROM osm.water w, fig02_city c WHERE w.name = %s AND w.kind = 'water'
                        ORDER BY ST_Area(w.geom) DESC LIMIT 1""", (spec["name"],))
        name, x, y = cur.fetchone()
        labels.append(label_html(name, x + spec["dx"], y + spec["dy"], "place water", spec["lines"]))
        label_records.append({"text": name, "table": "osm.water", "anchor": spec["anchor"], "x": x, "y": y,
                              "offset_px": [spec["dx"], spec["dy"]]})
    cur.execute(f"""SELECT name, {frame.xy_sql('p')}
                    FROM (SELECT w.name, ST_LineInterpolatePoint(w.geom, %s) AS p
                          FROM osm.water w, fig02_city c
                          WHERE w.name = %s AND w.kind = 'river' AND ST_CoveredBy(w.geom, c.geom)
                          ORDER BY ST_Length(w.geom::geography) DESC LIMIT 1) r""",
                (RIVER_LABEL["fraction"], RIVER_LABEL["name"]))
    name, x, y = cur.fetchone()
    labels.append(label_html(name, x + RIVER_LABEL["dx"], y + RIVER_LABEL["dy"], "place water"))
    label_records.append({"text": name, "table": "osm.water",
                          "anchor": f"ST_LineInterpolatePoint at {RIVER_LABEL['fraction']} of the longest in-city way; "
                                    "label centered below the line",
                          "x": x, "y": y, "offset_px": [RIVER_LABEL["dx"], RIVER_LABEL["dy"]]})

    # display_units in reading order: title, map legend, scale bar, side panel.
    title_length = shown_length("title: road length inside the city limits", city_m, f"{kit.miles(city_m)} miles")
    legend_rows = []
    for b in reversed(BANDS):
        length = shown_length(f"map legend: in-city road length at {b['label']}", b["m"],
                              numbers[f"band_{b['key']}_m"]["display"])
        legend_rows.append(
            f'<span><i class="key-line" style="border-top:{b["key_px"]}px solid {b["color"]}"></i></span>'
            f'<span>{esc(b["label"])}</span><span class="len">{esc(length)}</span>')
    # Each value carries "mi", so the header names the quantity, not the unit.
    legend = f"""<div class="map-legend" style="left:372px;top:8px">
  <p class="label">Modeled speed · length in city</p>
  <div class="lg">{"".join(legend_rows)}</div>
  <p class="sub">≤30 mph: {numbers['le30_residential_share']['display']} residential streets</p>
  <div class="ctx"><span><i class="key-line" style="width:22px;border-top:2px solid {P['road']}"></i>outside the city</span>
  <span><i class="key-line" style="width:22px;border-top:1.2px solid rgba(16,17,38,.6)"></i>city limit</span></div>
</div>"""

    scale_html = kit.scale_bar(frame, max_px=120)   # one US bar: miles, or feet if a quarter mile does not fit
    scale_m, scale_text = scale_bar_length(scale_html, frame)
    shown_length("map scale bar", scale_m, scale_text)
    map_html = (kit.svg(frame, water, streams, trinity, outside, *band_layers, boundary, extra="".join(leaders))
                + "".join(labels) + legend + scale_html
                + '<div class="attribution">© OpenStreetMap contributors</div>')

    # ---------------------------------------------------------- side panel
    n = {k: v["display"] for k, v in numbers.items()}
    shown_length("side panel: road length inside the city limits", city_m, n["city_m"])
    for r in bar_rows:
        if r["key"] == "ramp default":
            shown_speed("speed-source bar: untagged freeway ramp speed", ramp_mph, f"{fmt_mph(ramp_mph)} mph")
        elif r["key"] == "Texas urban prima facie":
            shown_speed("speed-source bar: Texas urban prima facie speed", prima_mph, f"{fmt_mph(prima_mph)} mph")
        shown_length(f"speed-source bar: in-city road length, {r['key']}", r["m"], r["length_text"])
        if r["key"] == "class median":
            for h, word in median_classes:
                if defaults[h]["source"] == "class median":
                    mph = defaults[h]["mph"]
                    shown_speed(f"speed-source bar: {word} class median, in the list '{median_text}'",
                                mph, f"{fmt_mph(mph)} mph")
    cost_length = shown_length("cost note: example length", kit.METERS_PER_MILE, "1 mile")
    shown_speed("cost note: residential class median", res_mph, f"{n['residential_median_mph']} mph")
    shown_speed("cost note: freeway class median", mot_mph, f"{n['motorway_median_mph']} mph")
    tag_mph = re.fullmatch(r"(\d+(?:\.\d+)?) mph", bad_tag or "")
    if tag_mph:
        shown_speed(f"import note: implausible maxspeed tag on {bad_name}", float(tag_mph.group(1)), bad_tag)
    shown_length(f"import note: length of {bad_name} with that tag", bad_m, bad_length)
    shown_speed(f"import note: {bad_class} class median that replaced it", bad_replaced_mph,
                f"{fmt_mph(bad_replaced_mph)} mph")
    crossing_scope = (f"all {n['crossings_tagged']}" if crossings_tagged == crossings
                      else f"{n['crossings_tagged']} of them")
    side_html = f"""
<div class="block"><p class="label">The graph · <span style="text-transform:none;letter-spacing:0">routing.edges and routing.vertices</span></p>
  <div class="stats4">
    <div class="stat"><b>{n['edges_total']}</b><span>edges</span></div>
    <div class="stat"><b>{n['vertices_total']}</b><span>vertices</span></div>
    <div class="stat"><b>{n['city_edges']}</b><span>edges inside city limits</span></div>
    <div class="stat"><b>{n['city_m']}</b><span>of drivable road inside city limits</span></div>
  </div>
  <p class="note" style="margin-top:8px">Each side of a divided road counts separately. Gray roads outside the city limits stay in the graph, so routes can leave and re-enter the city.</p>
</div>
<div class="block"><p class="label">Where each edge's speed comes from · share of in-city length</p>
  <div class="costs">
    {source_bar(bar_rows)}
    <div>
      <p class="note"><strong>cost = length ÷ speed</strong>, in seconds, stored by routing.rebuild_network() for each
      direction: {cost_length} takes {n['residential_s_per_mile']} s at {n['residential_median_mph']} mph and
      {n['motorway_s_per_mile']} s at {n['motorway_median_mph']} mph.</p>
      <p class="note">One-way edges ({n['one_way_share']} of in-city length) get −1, closed, in the other direction.</p>
      <p class="note">Import rules across the extract: {n['bare_mph_ways']} OSM ways with unit-less limits read as
      mph; a {esc(bad_tag)} tag on {bad_length} of {esc(bad_name)} replaced by the
      {fmt_mph(bad_replaced_mph)} mph class median.</p>
    </div>
  </div>
</div>
<div class="block"><p class="label">Checks</p>
  <div class="checks">
    <b>{n['scc_share']}</b><span>of in-city road length lies in the largest <strong>strongly connected component</strong>
      (pgr_strongComponents): each of its vertices can reach every other.</span>
    <b>{n['crossings']}</b><span>points inside the city where two edges cross (ST_Crosses) without a shared
      vertex; at {crossing_scope}, at least one of the two edges is tagged <strong>bridge or tunnel</strong>.</span>
    <b>{n['shared_coordinates']}</b><span>edge endpoints where two different OSM nodes share coordinates, so
      joining edges at equal endpoints (pgr_extractVertices) created <strong>no false junctions</strong>.</span>
  </div>
</div>"""

    # Sentences spell the unit out ("miles"); compact labels use "mi".
    title = f"{title_length} of Dallas roads became a directed graph weighted by travel time"
    subtitle = ("Each road inside the city limits is colored by its modeled free-flow speed; an edge's cost "
                "is its length ÷ that speed, in seconds, per open direction.")
    caption = (f"{title_length} of OpenStreetMap roads inside the City of Dallas, colored by modeled "
               f"free-flow speed. Each edge costs length ÷ speed per open direction; {n['scc_share']} of in-city "
               "road length lies in the largest strongly connected component.")
    alt = ("Map of the City of Dallas with roads colored in four blue shades by modeled speed, freeways "
           "darkest; side panel shows graph size, speed sources and connectivity checks.")
    assert len(title) <= 80, (len(title), title)   # 80 characters still set on one line at 34 px
    assert len(subtitle) <= 150, (len(subtitle), subtitle)
    assert len(caption) <= 230 and 70 < len(alt) <= 260, (len(caption), len(alt))
    html = kit.page(eyebrow=EYEBROW, title=title, subtitle=subtitle, map_html=map_html,
                    map_size=(MAP_W, MAP_H), side_html=side_html, folio=FOLIO, extra_css=EXTRA_CSS)
    summary = {
        "figure": NAME, "folio": FOLIO, "eyebrow": EYEBROW, "title": title, "subtitle": subtitle,
        "caption": caption, "alt": alt,
        "display_units": display_units,
        "rendered_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "network_built_at": built_at.isoformat() if built_at else None,
        "network_road_count": road_count,
        "city": {"table": "osm.boundaries", "wikidata": CITY_WIKIDATA, "area_m2": city_area_m2,
                 "bbox_wsen": [west, south, east, north]},
        "speed_bands": {"rule": "mph = 5 * round(speed_kph / 1.609344 / 5), then <=30, 35-40, 45-50, >=55",
                        "colors": {b["label"]: b["color"] for b in BANDS}},
        "numbers": numbers,
        "labels": label_records,
        "water": {"table": "osm.water",
                  "rivers": {"names": list(TRINITY_NAMES), "stroke_px": RIVER_PX},
                  "other_streams": {"stroke_px": STREAM_PX}, "drawn_under_roads": True},
        "frame": {"width": MAP_W, "height": MAP_H, "px_per_m": frame.s,
                  "scale_bar": {"length_m": scale_m, "shown": scale_text, "px": scale_m * frame.s,
                                "rule": "kit.scale_bar(frame, max_px=120)"}},
    }
    conn.close()
    kit.render(NAME, html, summary)
    print(f"done in {time.monotonic() - started:.1f} s")


if __name__ == "__main__":
    main()
