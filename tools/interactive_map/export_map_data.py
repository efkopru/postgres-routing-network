# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Export the data files of the interactive Dallas drive-time map from PostGIS.

Writes four JSON files to outputs/dallas-map/data/ (format: README.md in this
folder, section "Data format"):

    meta.json     snapshot, quantization, counts, the numbers of the three
                  views with the strings the page shows, labels, credits
    context.json  lakes, rivers and the City of Dallas limit
    network.json  every road edge: simplified geometry and attributes
    reach.json    modeled reach as edge pieces with times: from City Hall with
                  I-35E's Trinity River bridges open and closed, the part the
                  closure removes, and from the 59 fire stations

The three views repeat figures 04, 05 and 06 (tools/figures/), with the same
parameters and the same SQL logic, copied here where a number depends on it.
Before anything is written, every number the page shows is compared with the
figures' recorded values in portfolio-screenshots/figure-data/; the export
stops if one differs by more than 0.05 m or 0.05 s.

PostGIS measures in meters and seconds. The page shows US customary units, so
meta.json keeps the meters or seconds next to every string built for display
(kit.miles, kit.feet, kit.minutes).

Database use: session TEMP tables in a transaction that is rolled back, plus
the closure scenario, which sets one_way = 'N' on six segments, rebuilds the
graph, measures and rolls back in a connection of its own (the procedure of
figure 06, with the same checks that the stored network is unchanged
afterwards). Nothing is committed.

The routing calls take two to four minutes (the 59-station call most of it).
A default run recomputes everything and saves the routing rows under
data/interactive-cache/ (ignored by Git); --reuse-routing reads them back
while the stored network and the start vertices are unchanged.

    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe -B tools/interactive_map/export_map_data.py
    .venv\\Scripts\\python.exe -B tools/interactive_map/export_map_data.py --reuse-routing
"""
from __future__ import annotations

import argparse
import array
import base64
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import re
import struct
import sys
import time
from typing import NamedTuple
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "figures"))
import kit  # noqa: E402

ROOT = kit.ROOT
OUT_DIR = ROOT / "outputs" / "dallas-map" / "data"
CACHE_DIR = ROOT / "data" / "interactive-cache"
MANIFEST = ROOT / "data" / "osm" / "dallas" / "manifest.json"
FIGURES = ("04-drive-time", "05-fire-station-reach", "06-bridge-closure")

FORMAT = 1
STEP = 1e-5                      # degrees per coordinate step (about 3.6 ft north-south in Dallas)
FRACTION_STEPS = 65535           # fractions along an edge are stored as round(f * 65535)
TIME_SCALE = 100                 # times are stored as round(seconds * 100)
NOT_REACHED = 65535              # stored time of road no start reaches within the budget
NO_STATION = 255
ROAD_SIMPLIFY_M = 2.0            # ST_Simplify tolerance for road edges, in UTM meters
CONTEXT_SIMPLIFY_M = 5.0         # ... for lakes, rivers and the city limit
MIN_SPAN = 1e-9                  # shorter differences of two fraction intervals are rounding noise (figure 06)
TOLERANCE_M = 0.05               # required agreement with the figures' recorded meters ...
TOLERANCE_S = 0.05               # ... and seconds
LOST_TOLERANCE_M = 0.5           # lost pieces against open total minus closed total
CACHE_LAYOUT = 1                 # raise when the rows saved under data/interactive-cache/ change shape

# Scenario parameters, identical to the figures.
BUDGET_S = 480
CITY_WIKIDATA = "Q16557"                     # City of Dallas in osm.boundaries
ORIGIN_PLACE = "Dallas City Hall"            # figure 04: osm.places name (amenity=townhall)
ORIGIN_SNAP_M = 150
DRIVE_BANDS_S = (120, 240, 360, 480)         # figure 04: upper ends of the 2-minute bands
STATION_SNAP_M = 300                         # figure 05: routing.nearest_vertex search radius
STATION_THRESHOLD_S = 240                    # figure 05: the 4-minute line
CURVE_STEP_S = 15                            # step of the time limit and of the curves in meta.json
# Figure 06: stable edge IDs (osm_way_id * 1000 + sequence) of the I-35E Trinity River crossing;
# the export re-derives the set from the river line and stops if it differs.
CLOSED_IDS = [28030655001, 28030726001, 90961544001, 558596543001, 449914968001, 558596548001]
CORRIDOR_REF = "I 35E"
CROSSING_RADIUS_M = 200
RIVER = "Trinity River"
START_PLACE = ("way", 27129838, "Dallas City Hall")
END_PLACE = ("node", 10800513189, "Tenth Street Historic District")
TRIP_SNAP_M = 150

# Orientation labels in priority order (the page may drop later ones where labels collide):
# kind, OSM name. A place is its osm.places point, a lake the center of the largest circle
# that fits in its osm.water polygon, the river the point of its line nearest RIVER_LABEL_AT.
LABELS = [("place", "Downtown"), ("lake", "White Rock Lake"), ("river", RIVER), ("place", "Oak Cliff"),
          ("lake", "Lake Ray Hubbard"), ("place", "Fair Park"), ("place", "Lakewood"),
          ("lake", "Mountain Creek Lake"), ("place", "Lake Highlands"), ("place", "Las Colinas")]
RIVER_LABEL_AT = (-96.875, 32.797)           # an empty stretch west of downtown (figure 06's reach map)

MAP_CREDIT = kit.credits.ROAD_DATA
LICENSE_LINKS = [{"text": "OpenStreetMap copyright", "href": "https://www.openstreetmap.org/copyright"},
                 {"text": "Open Database License (ODbL) 1.0", "href": "https://opendatacommons.org/licenses/odbl/"}]
AP_MONTHS = ("Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec.")


class ExportError(RuntimeError):
    """An input is missing or inconsistent, or a required equality with the figures fails."""


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/test_interactive_map.py; no database)
# ---------------------------------------------------------------------------
def quantize(value: float, origin: float, step: float = STEP) -> int:
    """Whole steps from the origin, rounded to the nearest step."""
    return math.floor((value - origin) / step + 0.5)


def dequantize(steps: int, origin: float, step: float = STEP) -> float:
    """The coordinate a step count stands for, as the page computes it (5 decimals at the default step)."""
    return round(origin + steps * step, 5)


def quantize_line(coords, lon0: float, lat0: float, step: float = STEP) -> list[tuple[int, int]]:
    """Integer (x, y) steps of a line given as flat (lon, lat, lon, lat, ...) coordinates.

    Consecutive points that fall on the same step are dropped, but the first and the last
    vertex always stay (connected edges keep sharing their end coordinates), so a line
    shorter than one step comes out as two equal points."""
    points = [(quantize(coords[i], lon0, step), quantize(coords[i + 1], lat0, step))
              for i in range(0, len(coords), 2)]
    if len(points) < 2:
        raise ValueError("a line needs at least two points")
    last = points[-1]
    line = [points[0]]
    for point in points[1:-1]:
        if point != line[-1]:
            line.append(point)
    while len(line) > 1 and line[-1] == last:
        line.pop()
    line.append(last)
    return line


def encode_lines(lines) -> tuple[list[int], list[int], list[int]]:
    """vertex_count, first_xy and delta_xy streams of quantized lines, concatenated in order."""
    vertex_count, first_xy, delta_xy = [], [], []
    for line in lines:
        vertex_count.append(len(line))
        first_xy.extend(line[0])
        for (x0, y0), (x1, y1) in zip(line, line[1:]):
            delta_xy.extend((x1 - x0, y1 - y0))
    return vertex_count, first_xy, delta_xy


def decode_lines(vertex_count, first_xy, delta_xy) -> list[list[tuple[int, int]]]:
    """Inverse of encode_lines."""
    lines, at = [], 0
    for edge, count in enumerate(vertex_count):
        x, y = first_xy[2 * edge], first_xy[2 * edge + 1]
        line = [(x, y)]
        for _ in range(count - 1):
            x, y = x + delta_xy[at], y + delta_xy[at + 1]
            at += 2
            line.append((x, y))
        lines.append(line)
    if at != len(delta_xy):
        raise ValueError("delta_xy holds more values than vertex_count accounts for")
    return lines


def parse_linestring_wkb(wkb: bytes) -> tuple[float, ...]:
    """Flat (x, y, x, y, ...) coordinates of a little-endian 2D LineString in WKB."""
    if len(wkb) < 9:
        raise ValueError("not a LineString WKB")
    order, kind, count = struct.unpack_from("<BII", wkb, 0)
    if order != 1 or kind != 2 or count < 2 or len(wkb) != 9 + 16 * count:
        raise ValueError("expected a little-endian 2D LineString with at least two points")
    return struct.unpack_from(f"<{2 * count}d", wkb, 9)


def gzip_bytes(data: bytes) -> bytes:
    """One gzip member with a fixed header (no time stamp, no file name): equal input, equal output."""
    deflate = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    body = deflate.compress(data) + deflate.flush()
    return (b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff" + body
            + struct.pack("<II", zlib.crc32(data) & 0xFFFFFFFF, len(data) & 0xFFFFFFFF))


DTYPES = {"u8": "B", "u16": "H", "i16": "h", "u32": "I", "f32": "f"}


def pack_array(name: str, dtype: str, values) -> dict:
    """A typed-array record: little-endian values, gzip, base64."""
    try:
        data = array.array(DTYPES[dtype], values)
    except OverflowError as error:
        raise ExportError(f"{name}: a value does not fit {dtype} ({error})") from None
    if data.itemsize != int(dtype[1:]) // 8:
        raise ExportError(f"{name}: this platform stores {dtype} in {data.itemsize} bytes")
    if sys.byteorder != "little":
        data.byteswap()
    return {"name": name, "dtype": dtype, "length": len(data),
            "gzip_base64": base64.b64encode(gzip_bytes(data.tobytes())).decode("ascii")}


def pack_json(name: str, value: list) -> dict:
    """A list as gzip + base64 of its UTF-8 JSON text; length is the number of entries."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return {"name": name, "dtype": "json", "length": len(value),
            "gzip_base64": base64.b64encode(gzip_bytes(text.encode("utf-8"))).decode("ascii")}


def unpack(record: dict) -> list:
    """Values of a pack_array or pack_json record (the export re-reads its own records before writing)."""
    raw = zlib.decompress(base64.b64decode(record["gzip_base64"]), 16 + zlib.MAX_WBITS)
    if record["dtype"] == "json":
        return json.loads(raw.decode("utf-8"))
    data = array.array(DTYPES[record["dtype"]])
    data.frombytes(raw)
    if sys.byteorder != "little":
        data.byteswap()
    return data.tolist()


def ref_label(ref: str) -> str:
    """Display form of an OSM ref: Interstates take a hyphen ('I 35E' -> 'I-35E', also at the
    start of a name such as 'I 35E Express'); US and state routes keep OSM's space ('US 67'),
    as in figures 04 and 06. OSM lists the routes of a shared road with semicolons; they are
    shown as 'I-30 / US 67'."""
    parts = [re.sub(r"^I (?=\d)", "I-", part.strip()) for part in ref.split(";")]
    return " / ".join(part for part in parts if part)


def display_name(name: str | None, ref: str | None) -> str:
    """The name the page shows for a road: its OSM name, else its ref, else '' (unnamed). A name
    that begins with an Interstate ref ('I 35E Express') takes the hyphen too, as figure 06 writes it."""
    if name and name.strip():
        return re.sub(r"^I (?=\d)", "I-", name.strip())
    if ref and ref.strip():
        return ref_label(ref)
    return ""


ROAD_CLASSES = {"motorway": 0, "motorway_link": 1, "trunk": 2, "trunk_link": 2, "primary": 2, "primary_link": 2,
                "secondary": 3, "secondary_link": 3, "tertiary": 4, "tertiary_link": 4}
ONE_WAY_CODES = {"B": 0, "FT": 1, "TF": 2, "N": 3}


def road_class(highway: str) -> int:
    """0 motorway, 1 motorway_link, 2 trunk and primary, 3 secondary, 4 tertiary (each with its
    links), 5 everything else."""
    return ROAD_CLASSES.get(highway, 5)


def edge_flags(one_way: str, mostly_in_city: bool, bridge: bool, tunnel: bool, closed_in_scenario: bool) -> int:
    """Bits 0-1 one-way code, bit 2 mostly inside the city limits, bit 3 bridge, bit 4 tunnel,
    bit 5 closed in the closure scenario."""
    return (ONE_WAY_CODES[one_way] | (mostly_in_city << 2) | (bridge << 3) | (tunnel << 4)
            | (closed_in_scenario << 5))


class Piece(NamedTuple):
    """One row of routing.reachable_edges without its geometry. The piece covers the edge
    fractions f0..f1 (f0 < f1, along the stored geometry); modeled time grows linearly in
    travel direction from seconds_from to seconds_to."""
    edge_id: int
    direction: str          # 'forward' runs f0 -> f1, 'reverse' runs f1 -> f0
    start: int              # nearest start vertex
    f0: float
    f1: float
    seconds_from: float
    seconds_to: float
    meters: float


def time_at(piece: Piece, fraction: float) -> float:
    """Modeled seconds at an edge fraction inside the piece."""
    forward = piece.direction == "forward"
    if fraction == piece.f0:
        return piece.seconds_from if forward else piece.seconds_to
    if fraction == piece.f1:
        return piece.seconds_to if forward else piece.seconds_from
    span = piece.f1 - piece.f0
    share = (fraction - piece.f0) / span if forward else (piece.f1 - fraction) / span
    return piece.seconds_from + share * (piece.seconds_to - piece.seconds_from)


def oriented_times(piece: Piece) -> tuple[float, float]:
    """(time at f0, time at f1): a forward piece is entered at f0, a reverse piece at f1."""
    return time_at(piece, piece.f0), time_at(piece, piece.f1)


def merge_spans(spans) -> list[tuple[float, float]]:
    """Union of fraction intervals as sorted, disjoint intervals (figure 06's merge)."""
    merged: list[list[float]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1] + 1e-12:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]


def interval_difference(spans, cut, min_span: float = MIN_SPAN) -> list[tuple[float, float]]:
    """The parts of `spans` that no interval of `cut` covers (figure 06's subtract); parts no
    longer than min_span are rounding noise and are dropped."""
    result = []
    for start, end in spans:
        parts = [(start, end)]
        for c0, c1 in cut:
            kept = []
            for s0, s1 in parts:
                if c1 <= s0 or c0 >= s1:
                    kept.append((s0, s1))
                else:
                    if c0 > s0:
                        kept.append((s0, c0))
                    if c1 < s1:
                        kept.append((c1, s1))
            parts = kept
        result.extend(parts)
    return [(a, b) for a, b in result if b - a > min_span]


def lost_parts(piece: Piece, closed_spans) -> list[tuple[float, float, float, float]]:
    """(f0, f1, time at f0, time at f1) of the parts of an open-bridges piece that no
    closed-bridges piece on the same edge covers; the times are the open ones at the cut ends."""
    return [(a, b, time_at(piece, a), time_at(piece, b))
            for a, b in interval_difference([(piece.f0, piece.f1)], closed_spans)]


def partition_span(lo: float, hi: float, pieces) -> list[tuple[float, float, Piece | None]]:
    """Split the edge span lo..hi into the parts its pieces cover and the parts between them
    (piece None: never reached), ordered along the edge."""
    parts: list[tuple[float, float, Piece | None]] = []
    for piece in pieces:
        a, b = max(piece.f0, lo), min(piece.f1, hi)
        if b > a:
            parts.append((a, b, piece))
    covered = merge_spans((a, b) for a, b, _ in parts)
    parts.extend((a, b, None) for a, b in interval_difference([(lo, hi)], covered))
    return sorted(parts, key=lambda part: (part[0], part[1]))


def band_lengths(length: float, t_a: float, t_b: float, bounds) -> list[float]:
    """Split a road length whose modeled time runs linearly from t_a to t_b (either order)
    into the time bands between consecutive bounds; time outside the bounds is not counted."""
    lo, hi = min(t_a, t_b), max(t_a, t_b)
    out = []
    for b0, b1 in zip(bounds, bounds[1:]):
        if hi > lo:
            share = (min(hi, b1) - max(lo, b0)) / (hi - lo)
        else:
            share = 1.0 if b0 <= lo < b1 or lo == b1 == bounds[-1] else 0.0
        out.append(length * max(0.0, share))
    return out


def time_curve(parts, step: int = CURVE_STEP_S, budget: int = BUDGET_S) -> list[float]:
    """Road length within each time limit 0, step, 2 * step, ... budget. `parts` yields (length,
    time at one end, time at the other); a part counts up to the point where the limit falls."""
    bounds = list(range(0, budget + step, step))
    bins: list[list[float]] = [[] for _ in bounds[1:]]
    for length, t_a, t_b in parts:
        first = min(int(min(t_a, t_b) // step), len(bins) - 1)
        last = min(int(max(t_a, t_b) // step), len(bins) - 1)
        for k, meters in enumerate(band_lengths(length, t_a, t_b, bounds[first:last + 2]), start=first):
            bins[k].append(meters)
    curve = [0.0]
    for values in bins:
        curve.append(curve[-1] + math.fsum(values))
    return curve


def quantize_fraction(fraction: float) -> int:
    """A fraction of an edge's length as a whole number of 1/65535 steps."""
    return math.floor(fraction * FRACTION_STEPS + 0.5)


def quantize_span(f0: float, f1: float) -> tuple[int, int]:
    """Both ends of a piece as u16 steps. A piece shorter than one step would get two equal
    values; it is widened to one step so that every stored piece keeps f0 < f1."""
    q0, q1 = quantize_fraction(f0), quantize_fraction(f1)
    if not 0 <= q0 <= q1 <= FRACTION_STEPS:
        raise ExportError(f"fractions {f0!r}..{f1!r} are not ordered inside 0..1")
    if q0 == q1:
        if q1 < FRACTION_STEPS:
            q1 += 1
        else:
            q0 -= 1
    return q0, q1


def quantize_seconds(seconds: float | None) -> int:
    """Hundredths of a second as u16; None (never reached) is 65535."""
    if seconds is None:
        return NOT_REACHED
    value = math.floor(seconds * TIME_SCALE + 0.5)
    if not 0 <= value <= BUDGET_S * TIME_SCALE:
        raise ExportError(f"modeled time {seconds!r} s is outside 0..{BUDGET_S} s")
    return value


def encode_set(name: str, parts, stations: bool = False) -> tuple[list[dict], int]:
    """Records <name>_edge, <name>_f, <name>_t (and <name>_station) for parts given as
    (edge index, f0, f1, time at f0, time at f1, station index), ordered by edge index, then f0.
    Returns the records and how many pieces were widened to one fraction step."""
    edges, fractions, times, station = [], [], [], []
    widened = 0
    for index, f0, f1, t0, t1, who in sorted(parts, key=lambda part: part[:3]):
        q0, q1 = quantize_span(f0, f1)
        widened += quantize_fraction(f0) == quantize_fraction(f1)
        edges.append(index)
        fractions.extend((q0, q1))
        times.extend((quantize_seconds(t0), quantize_seconds(t1)))
        station.append(NO_STATION if who is None else who)
    records = [pack_array(f"{name}_edge", "u32", edges), pack_array(f"{name}_f", "u16", fractions),
               pack_array(f"{name}_t", "u16", times)]
    if stations:
        records.append(pack_array(f"{name}_station", "u8", station))
    return records, widened


def shown_number(text: str) -> Decimal:
    """The number of a shown value ('1,671.2 mi' or '1,671.2') as an exact decimal."""
    return Decimal(text.split()[0].replace(",", ""))


def miles_value(meters: float, digits: int = 1, number: str | None = None) -> dict:
    """A length for display in miles: the meters, the compact label ('78.8 mi') and the sentence
    form ('78.8 miles'). `number` replaces kit.miles where the figure derives the shown number
    from other shown numbers."""
    number = kit.miles(meters, digits) if number is None else number
    return {"meters": round(meters, 3), "shown": f"{number} mi", "shown_long": f"{number} miles"}


def curve_value(curve) -> dict:
    """A curve of road lengths for display: the meters and the compact labels, one per time limit."""
    return {"meters": [round(meters, 3) for meters in curve], "shown": [miles_value(meters)["shown"] for meters in curve]}


def feet_value(meters: float) -> dict:
    """A block-scale length for display in whole feet."""
    return {"meters": round(meters, 3), "shown": f"{kit.feet(meters)} ft", "shown_long": f"{kit.feet(meters)} feet"}


def time_value(seconds: float) -> dict:
    """A modeled time for display as m:ss."""
    return {"seconds": round(seconds, 3), "shown": kit.minutes(seconds)}


def signed(value, fmt: str) -> str:
    """'+54.7', '−9.5' (a real minus sign), as figure 06 writes changes."""
    return ("+" if value > 0 else "−" if value < 0 else "±") + format(abs(value), fmt)


def ap_date(day: date) -> str:
    """'Dec. 6, 2026', the date style of the figures' source notes."""
    return f"{AP_MONTHS[day.month - 1]} {day.day}, {day.year}"


def records_text(records, spaced: bool = False) -> str:
    """A JSON array with one record per line; LF line ends."""
    separators = (", ", ": ") if spaced else (",", ":")
    lines = [json.dumps(record, ensure_ascii=False, allow_nan=False, separators=separators) for record in records]
    return "[\n" + ",\n".join(lines) + "\n]\n"


class Checks:
    """Equalities with the figures' recorded values. Each is printed with both values; any
    failure stops the export before a file is written."""

    def __init__(self) -> None:
        self.rows: list[tuple[bool, str, str, str, str]] = []

    def close(self, what: str, value: float, expected: float, tolerance: float, unit: str = "m",
              decimals: int = 3) -> None:
        ok = abs(value - expected) <= tolerance
        self.rows.append((ok, what, f"{value:,.{decimals}f} {unit}".strip(),
                          f"{expected:,.{decimals}f} {unit}".strip(), f"tolerance {tolerance:g}"))

    def same(self, what: str, value, expected) -> None:
        self.rows.append((value == expected, what, str(value), str(expected), "must be equal"))

    def failures(self) -> list[str]:
        return [f"{what}: {value} here, {expected} expected ({rule})"
                for ok, what, value, expected, rule in self.rows if not ok]


# ---------------------------------------------------------------------------
# Queries. Those marked with a figure number are that figure's SQL, kept as it
# is there so the results are the same numbers.
# ---------------------------------------------------------------------------
Q_VERSIONS = """SELECT current_setting('server_version'),
                       (SELECT extversion FROM pg_extension WHERE extname = 'postgis'),
                       (SELECT extversion FROM pg_extension WHERE extname = 'pgrouting'),
                       obj_description('ref.fire_stations'::regclass)"""
Q_STATE = "SELECT is_current, built_at::text, road_count FROM routing.network_state"          # figure 06
Q_CODES = "SELECT id, one_way FROM routing.roads WHERE id = ANY(%s) ORDER BY id"              # figure 06
Q_COSTS = "SELECT id, cost, reverse_cost FROM routing.edges WHERE id = ANY(%s) ORDER BY id"   # figure 06
Q_EXTENT = """SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b)
              FROM (SELECT ST_Extent(geom) AS b FROM routing.edges) s"""
Q_CITY_EXTENT = """SELECT ST_XMin(geom), ST_YMin(geom), ST_XMax(geom), ST_YMax(geom)
                   FROM osm.boundaries WHERE wikidata = %s"""
# Every edge in ascending id order with its simplified geometry as little-endian WKB.
Q_EDGES = f"""
SELECT e.id, e.length_m, (e.cost < 0 AND e.reverse_cost < 0) AS closed,
       rs.highway, rs.name, rs.ref, rs.one_way, rs.speed_kph,
       coalesce(rs.bridge, 'no') <> 'no' AS bridge, coalesce(rs.tunnel, 'no') <> 'no' AS tunnel,
       ST_AsBinary(ST_Transform(ST_Simplify(ST_Transform(e.geom, {kit.EPSG}), {ROAD_SIMPLIFY_M!r}), 4326), 'NDR')
FROM routing.edges e JOIN osm.road_segments rs ON rs.id = e.id
ORDER BY e.id"""
# A vertex through the same projection round trip as the edge geometry, so that it lands on
# the same coordinate step as the ends of its edges.
Q_VERTEX_POINT = f"""SELECT ST_X(g), ST_Y(g)
                     FROM (SELECT ST_Transform(ST_Transform(geom, {kit.EPSG}), 4326) AS g
                           FROM routing.vertices WHERE id = %s) s"""

PIECE_COLUMNS = ("edge_id, travel_direction, nearest_start, start_fraction, end_fraction, "
                 "seconds_from, seconds_to, meters")
Q_REACH = f"""SELECT {PIECE_COLUMNS} FROM routing.reachable_edges(ARRAY[%s]::bigint[], %s)
              ORDER BY edge_id, travel_direction"""

# --- figure 04: start vertex, its distance from City Hall, and the reach outside the city ---
Q_ORIGIN = """SELECT routing.nearest_vertex(p.geom,%s) FROM osm.places p
              WHERE p.name = %s AND p.kind = 'townhall' ORDER BY p.osm_id LIMIT 1"""
# (figure 04's query plus the place's own position)
Q_SNAP = """SELECT ST_Distance(v.geom::geography,p.geom::geography),
                   (SELECT array_agg(DISTINCT rs.name ORDER BY rs.name)
                    FROM routing.edges e JOIN osm.road_segments rs ON rs.id = e.id
                    WHERE (e.source = v.id OR e.target = v.id) AND rs.name IS NOT NULL),
                   ST_X(p.geom), ST_Y(p.geom)
            FROM routing.vertices v, osm.places p
            WHERE v.id = %s AND p.name = %s AND p.kind = 'townhall'"""
# The pieces as a TEMP table with the geometry routing.reachable_edges returns for them
# (the same ST_LineSubstring call, in travel direction).
Q_REACH_TABLE = """CREATE TEMP TABLE reach AS
    SELECT u.meters,
           (CASE WHEN u.direction = 'forward'
                 THEN ST_LineSubstring(e.geom::geography, u.f0, u.f1)::geometry
                 ELSE ST_Reverse(ST_LineSubstring(e.geom::geography, u.f0, u.f1)::geometry)
            END)::geometry(LineString,4326) AS geom
    FROM unnest(%s::bigint[], %s::text[], %s::float8[], %s::float8[], %s::float8[])
         AS u(id, direction, f0, f1, meters)
    JOIN routing.edges e ON e.id = u.id"""
# Reached road inside and outside the City of Dallas limits, measured the way figure 04
# measures it: a piece covered by the city polygon keeps its stored meters, a piece crossing
# the limit is clipped and its in-city part measured on the geography; outside = total - inside.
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

# --- figure 05: stations, in-city edges and their in-city fraction intervals -----------------
# (the station list without its address column, which the map never reads)
STATIONS_SQL = f"""
CREATE TEMP TABLE st AS
SELECT s.station_num, s.geom, s.vid,
       ST_Distance(s.geom::geography, v.geom::geography) AS snap_m
FROM (
    SELECT f.station_num, f.geom,
           -- routing.nearest_vertex raises when no vertex is within reach; record NULL instead
           CASE WHEN EXISTS (SELECT 1 FROM routing.vertices v
                             WHERE ST_DWithin(v.geom::geography, f.geom::geography, {STATION_SNAP_M}))
                THEN routing.nearest_vertex(f.geom, {STATION_SNAP_M}) END AS vid
    FROM ref.fire_stations f
    WHERE f.station_num ~ '^[0-9]+$'
) s
LEFT JOIN routing.vertices v ON v.id = s.vid"""
Q_STATIONS = "SELECT station_num, ST_X(geom), ST_Y(geom), vid, snap_m FROM st ORDER BY station_num"
Q_SNAP_MEDIAN = "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY snap_m) FROM st WHERE vid IS NOT NULL"
Q_STATION_REACH = f"""
SELECT {PIECE_COLUMNS}
FROM routing.reachable_edges(ARRAY(SELECT vid FROM st WHERE vid IS NOT NULL ORDER BY vid), {BUDGET_S})
ORDER BY edge_id, travel_direction"""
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
Q_CITY_TOTAL = "SELECT sum(len_in) FROM ec"
Q_INTERVALS = "SELECT id, fa, fb FROM eci ORDER BY id, fa, fb"
Q_CLOSED_LANES = "SELECT count(*), coalesce(sum(len_in), 0) FROM ec WHERE closed AND len_in > 0"

# --- figure 06: the crossing, the trip, the scenario, and where the loss lies ----------------
Q_PLACE = "SELECT name, ST_X(geom), ST_Y(geom) FROM osm.places WHERE osm_type=%s AND osm_id=%s"
Q_VERTEX = """WITH n AS MATERIALIZED (
                  SELECT routing.nearest_vertex(geom, %s) AS id, geom FROM osm.places
                  WHERE osm_type=%s AND osm_id=%s)
              SELECT v.id, ST_Distance(v.geom::geography, n.geom::geography)
              FROM n JOIN routing.vertices v ON v.id = n.id"""
Q_SUMMARY = "SELECT status, total_seconds, total_meters FROM routing.route_summary(%s,%s)"
# Route steps in travel order; forward says whether a step runs along its edge's stored geometry.
Q_ROUTE = """SELECT r.step, r.edge_id, r.from_vertex = e.source AS forward, r.seconds, r.meters
             FROM routing.route(%s,%s) r JOIN routing.edges e ON e.id = r.edge_id ORDER BY r.step"""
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
# Where the closed segments cross the river (the figure's X marker).
Q_CROSSING_POINT = """SELECT ST_X(p), ST_Y(p) FROM (
    SELECT ST_Centroid(ST_Collect(ST_Intersection(e.geom, r.g))) AS p
    FROM routing.edges e, (SELECT ST_Union(geom) g FROM osm.water WHERE kind='river' AND name=%s) r
    WHERE e.id = ANY(%s)) s"""
# Where the loss sits: the river (forks included) splits the extent of the lost pieces; a lost
# piece counts as south of the river when its midpoint lies on the Tenth Street side.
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

# --- map context and labels --------------------------------------------------------------
Q_WATER = f"""
SELECT name, ST_AsGeoJSON(ST_ForcePolygonCCW(ST_Transform(
           ST_SimplifyPreserveTopology(ST_Transform(geom, {kit.EPSG}), %s), 4326)), 5)
FROM osm.water WHERE kind = 'water' AND GeometryType(geom) IN ('POLYGON', 'MULTIPOLYGON')
ORDER BY osm_type, osm_id"""
Q_RIVERS = f"""
SELECT name, ST_AsGeoJSON(ST_Transform(ST_Simplify(ST_Transform(geom, {kit.EPSG}), %s), 4326), 5)
FROM osm.water WHERE kind = 'river' ORDER BY osm_type, osm_id"""
Q_CITY_LIMIT = f"""
SELECT ST_AsGeoJSON(ST_ForcePolygonCCW(ST_Transform(
           ST_SimplifyPreserveTopology(ST_Transform(geom, {kit.EPSG}), %s), 4326)), 5)
FROM osm.boundaries WHERE wikidata = %s"""
Q_LABEL_PLACE = """SELECT ST_X(geom), ST_Y(geom) FROM osm.places
                   WHERE name = %s AND kind IN ('quarter', 'neighbourhood', 'suburb') ORDER BY osm_id LIMIT 1"""
Q_LABEL_LAKE = """SELECT ST_X(c), ST_Y(c) FROM (
                      SELECT (ST_MaximumInscribedCircle(geom)).center AS c FROM osm.water
                      WHERE kind = 'water' AND name = %s ORDER BY ST_Area(geom) DESC LIMIT 1) s"""
Q_LABEL_RIVER = """SELECT ST_X(p), ST_Y(p) FROM (
                       SELECT ST_ClosestPoint(ST_Collect(geom), ST_SetSRID(ST_MakePoint(%s, %s), 4326)) AS p
                       FROM osm.water WHERE kind = 'river' AND name = %s) s WHERE p IS NOT NULL"""


def fetch(cur, sql: str, params=None):
    cur.execute(sql, params)
    return cur.fetchall()


def say(text: str = "") -> None:
    """Print a line; a console that cannot show a character gets its escape instead."""
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        print(text.encode("ascii", "backslashreplace").decode("ascii"), flush=True)


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Inputs recorded outside the database
# ---------------------------------------------------------------------------
def load_expected() -> dict:
    """The figures' recorded values (portfolio-screenshots/figure-data/)."""
    expected = {}
    for name in FIGURES:
        path = kit.FIGURE_DATA / f"{name}.json"
        if not path.exists():
            raise ExportError(f"{relative(path)} is missing; render the figures first (tools/figures/README.md)")
        expected[name[:2]] = json.loads(path.read_text(encoding="utf-8"))
    return expected


def recorded(figure: dict, path: str):
    """A value a figure recorded, by its dotted path in figure-data/<figure>.json."""
    node = figure
    for key in path.split("."):
        try:
            node = node[int(key)] if isinstance(node, list) else node[key]
        except (KeyError, IndexError, ValueError):
            raise ExportError(f"figure-data/{figure.get('figure', '?')}.json has no value at {path}; "
                              "render the figure again (tools/figures/README.md)") from None
    return node


def load_snapshot() -> dict:
    """OSM base time and extract name from the extract's manifest."""
    if not MANIFEST.exists():
        raise ExportError(f"{relative(MANIFEST)} is missing; it records the OpenStreetMap snapshot")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    extract = re.search(r"([\w.-]+\.osm\.pbf)", manifest["source"])
    if not extract:
        raise ExportError(f"no extract file name in the manifest source {manifest['source']!r}")
    base = datetime.fromisoformat(manifest["osm_base"].replace("Z", "+00:00"))
    region = extract.group(1).split("-")[0].capitalize()
    return {"osm_base": manifest["osm_base"], "extract": extract.group(1), "source": manifest["source"],
            "region": region, "extract_date_shown": ap_date(base.date())}


# ---------------------------------------------------------------------------
# The closure scenario (the only write: inside a transaction that is rolled back)
# ---------------------------------------------------------------------------
def scenario_key() -> dict:
    """What the saved scenario rows depend on besides the stored network."""
    return {"layout": CACHE_LAYOUT, "closed_ids": CLOSED_IDS, "start_place": list(START_PLACE),
            "end_place": list(END_PLACE), "snap_m": TRIP_SNAP_M, "budget_s": BUDGET_S, "columns": PIECE_COLUMNS}


def read_cache(path: Path) -> dict | None:
    """Rows saved by an earlier run, or None if the file cannot be read as such."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "key" in data else None


def network_state(cur) -> dict:
    """What must be the same before and after the scenario."""
    return {"state": list(fetch(cur, Q_STATE)[0]),
            "codes": [list(r) for r in fetch(cur, Q_CODES, (CLOSED_IDS,))],
            "costs": [list(r) for r in fetch(cur, Q_COSTS, (CLOSED_IDS,))]}


def measure(cur) -> dict:
    """Resolve the trip ends on the current graph and run the trip both ways and the reach."""
    out = {}
    for key, (osm_type, osm_id, _) in {"start": START_PLACE, "end": END_PLACE}.items():
        vertex, snap = fetch(cur, Q_VERTEX, (TRIP_SNAP_M, osm_type, osm_id))[0]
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
    """Baseline, then the closed bridges inside one transaction that is always rolled back."""
    conn = kit.connect(readonly=False)
    conn.autocommit = False  # psycopg2 opens a transaction before the first statement
    cur = conn.cursor()
    data: dict = {"computed_at": now_utc(), "key": scenario_key()}
    try:
        before = network_state(cur)
        data["state_before"], data["codes_before"] = before["state"], before["codes"]
        if not data["state_before"][0]:
            raise ExportError("routing.network_state.is_current is false before the scenario")
        started = time.perf_counter()
        data["baseline"] = measure(cur)
        say(f"  baseline measured in {time.perf_counter() - started:.1f} s")
        conn.rollback()  # end the read-only baseline transaction

        # --- closed scenario: one transaction, always rolled back ----------
        try:
            cur.execute("SET LOCAL lock_timeout = '15s'")
            cur.execute("SET LOCAL statement_timeout = '600s'")
            cur.execute(Q_UPDATE, (CLOSED_IDS,))
            data["updated_rows"] = cur.rowcount
            if cur.rowcount != len(CLOSED_IDS):
                raise ExportError(f"UPDATE touched {cur.rowcount} rows, expected {len(CLOSED_IDS)}")
            started = time.perf_counter()
            cur.execute(Q_REBUILD)
            data["rebuild_edges"] = cur.fetchone()[0]
            data["rebuild_s"] = time.perf_counter() - started
            say(f"  routing.rebuild_network(): {data['rebuild_edges']:,} edges in {data['rebuild_s']:.1f} s")
            started = time.perf_counter()
            data["closed"] = measure(cur)  # every row is fetched into Python before the rollback
            say(f"  closed scenario measured in {time.perf_counter() - started:.1f} s")
        finally:
            conn.rollback()  # never commit: the stored network stays as it was

        after = network_state(cur)
        data["state_after"], data["codes_after"], data["costs_after"] = after["state"], after["codes"], after["costs"]
        conn.rollback()
    finally:
        conn.close()
    if data["state_after"] != data["state_before"] or not data["state_after"][0]:
        raise ExportError(f"network_state changed: {data['state_before']} -> {data['state_after']}")
    if data["codes_after"] != data["codes_before"]:
        raise ExportError(f"one_way codes changed: {data['codes_before']} -> {data['codes_after']}")
    if data["costs_after"] != data["baseline"]["closed_edge_costs"]:
        raise ExportError("edge costs of the closed segments differ after rollback")
    say("  rolled back: network_state, one_way codes and edge costs unchanged")
    return data


def load_scenario(reuse: bool) -> tuple[dict, str]:
    """The scenario rows, fresh or (with --reuse-routing) from the cache while it still matches."""
    path = CACHE_DIR / "scenario.json"
    if reuse:
        data = read_cache(path) if path.exists() else None
        if data is not None:
            conn = kit.connect()
            try:
                now = network_state(conn.cursor())
            finally:
                conn.close()
            if (data["key"] == scenario_key() and data["state_before"] == now["state"]
                    and data["codes_before"] == now["codes"]
                    and data["baseline"]["closed_edge_costs"] == now["costs"]):
                say(f"closure scenario: reusing {relative(path)} computed {data['computed_at']} (no database write)")
                return data, f"cache of {data['computed_at']}"
            say(f"closure scenario: {relative(path)} does not match the stored network; recomputing")
        else:
            say(f"closure scenario: no usable {relative(path)}; computing")
    else:
        say("closure scenario: baseline, close the bridges, rebuild, measure, roll back")
    data = run_scenario()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle)
    say(f"  routing rows saved to {relative(path)} for --reuse-routing")
    return data, "fresh run"


# ---------------------------------------------------------------------------
# Database readers of the main session (TEMP tables only; rolled back at the end)
# ---------------------------------------------------------------------------
@dataclass
class Network:
    lon0: float
    lat0: float
    bounds: list[float]                                   # west, south, east, north of all edge geometry
    ids: list[int] = field(default_factory=list)
    index: dict[int, int] = field(default_factory=dict)   # edge id -> edge index
    lines: list[list[tuple[int, int]]] = field(default_factory=list)
    length_m: list[float] = field(default_factory=list)
    closed: list[bool] = field(default_factory=list)      # no direction open in the stored graph
    highway: list[str] = field(default_factory=list)
    one_way: list[str] = field(default_factory=list)
    label: list[str] = field(default_factory=list)
    mph: list[int] = field(default_factory=list)
    bridge: list[bool] = field(default_factory=list)
    tunnel: list[bool] = field(default_factory=list)

    def point(self, lon: float, lat: float) -> dict:
        """A position as the map draws it: snapped to the coordinate steps of the road geometry."""
        return {"lon": dequantize(quantize(lon, self.lon0), self.lon0),
                "lat": dequantize(quantize(lat, self.lat0), self.lat0)}


def read_network(cur) -> Network:
    west, south, east, north = fetch(cur, Q_EXTENT)[0]
    # The south-west corner floored and the north-east corner raised to whole steps.
    bounds = [round(math.floor(west / STEP) * STEP, 5), round(math.floor(south / STEP) * STEP, 5),
              round(math.ceil(east / STEP) * STEP, 5), round(math.ceil(north / STEP) * STEP, 5)]
    network = Network(lon0=bounds[0], lat0=bounds[1], bounds=bounds)
    mph: dict[float, int] = {}
    cur.execute(Q_EDGES)
    for edge_id, length_m, closed, highway, name, ref, one_way, kph, bridge, tunnel, wkb in cur:
        if wkb is None:
            raise ExportError(f"edge {edge_id}: simplification left no geometry")
        try:
            line = quantize_line(parse_linestring_wkb(bytes(wkb)), network.lon0, network.lat0)
        except ValueError as error:
            raise ExportError(f"edge {edge_id}: {error}") from None
        if kph not in mph:
            mph[kph] = int(kit.mph(kph).replace(",", ""))
        network.index[edge_id] = len(network.ids)
        network.ids.append(edge_id)
        network.lines.append(line)
        network.length_m.append(length_m)
        network.closed.append(closed)
        network.highway.append(highway)
        network.one_way.append(one_way)
        network.label.append(display_name(name, ref))
        network.mph.append(mph[kph])
        network.bridge.append(bridge)
        network.tunnel.append(tunnel)
    if not network.ids:
        raise ExportError("routing.edges is empty")
    for edge_id, line in zip(network.ids, network.lines):
        if len(line) > 65535 or any(not (0 <= x <= 65535 and 0 <= y <= 65535) for x, y in line):
            raise ExportError(f"edge {edge_id}: its vertices do not fit 16-bit steps from the south-west corner")
        if any(abs(x1 - x0) > 32767 or abs(y1 - y0) > 32767 for (x0, y0), (x1, y1) in zip(line, line[1:])):
            raise ExportError(f"edge {edge_id}: a segment is longer than a 16-bit delta")
    return network


def read_city(cur) -> dict:
    """Figure 05's in-city tables: every edge's in-city fraction intervals and the in-city total."""
    for sql in (CITY_SQL, EDGES_IN_CITY_SQL):
        cur.execute(sql)
    cur.execute("CREATE INDEX ON ec (id)")
    cur.execute(EDGE_INTERVALS_SQL)
    cur.execute("CREATE INDEX ON eci (id)")
    for table in ("ec", "eci"):
        cur.execute(f"ANALYZE {table}")
    edges, worst, frac_total, _geodesic_total, overlaps = fetch(cur, INTERVAL_CHECK_SQL)[0]
    total = fetch(cur, Q_CITY_TOTAL)[0][0]
    if worst > 0.05 or overlaps or abs(frac_total - total) > 1:
        raise ExportError(f"in-city fraction intervals do not rebuild the in-city lengths: {edges} edges, worst "
                          f"edge {worst} m, {overlaps} overlaps, {frac_total} m vs {total} m")
    intervals: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for edge_id, fa, fb in fetch(cur, Q_INTERVALS):
        if fb > fa:
            intervals[edge_id].append((fa, fb))
    closed_edges, closed_m = fetch(cur, Q_CLOSED_LANES)[0]
    return {"intervals": dict(intervals), "total_m": total, "edges": edges, "worst_edge_m": worst,
            "closed_edges": closed_edges, "closed_m": closed_m}


def read_stations(cur) -> dict:
    cur.execute(STATIONS_SQL)
    rows = fetch(cur, Q_STATIONS)
    unsnapped = [num for num, _lon, _lat, vid, _snap in rows if vid is None]
    if unsnapped:
        raise ExportError(f"no network vertex within {STATION_SNAP_M} m of station(s) {', '.join(unsnapped)}")
    vertices = [vid for _num, _lon, _lat, vid, _snap in rows]
    if len(set(vertices)) != len(vertices):
        raise ExportError("two fire stations share a network vertex; a piece's nearest station would be ambiguous")
    return {"rows": rows, "snap_median_m": fetch(cur, Q_SNAP_MEDIAN)[0][0],
            "by_vertex": {vid: i for i, vid in enumerate(vertices)}}


def load_station_pieces(cur, stations: dict, built_at: str, reuse: bool) -> tuple[list, str]:
    """Rows of the one routing.reachable_edges call from all station vertices (fresh or cached)."""
    key = {"layout": CACHE_LAYOUT, "budget_s": BUDGET_S, "network_built_at": built_at, "columns": PIECE_COLUMNS,
           "station_vertices": {num: vid for num, _lon, _lat, vid, _snap in stations["rows"]}}
    path = CACHE_DIR / "stations.json"
    if reuse:
        data = read_cache(path) if path.exists() else None
        if data is not None:
            if data["key"] == key:
                say(f"fire stations: reusing {relative(path)} computed {data['computed_at']} "
                    f"({len(data['rows']):,} pieces)")
                return data["rows"], f"cache of {data['computed_at']}"
            say(f"fire stations: {relative(path)} does not match the stored network or stations; recomputing")
        else:
            say(f"fire stations: no usable {relative(path)}; computing")
    say(f"fire stations: one routing.reachable_edges call from {len(stations['rows'])} vertices (1 to 3 minutes)")
    started = time.perf_counter()
    rows = [list(r) for r in fetch(cur, Q_STATION_REACH)]
    seconds = time.perf_counter() - started
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"key": key, "computed_at": now_utc(), "seconds": round(seconds, 1), "rows": rows}, handle)
    say(f"  {len(rows):,} pieces in {seconds:.1f} s; saved to {relative(path)} for --reuse-routing")
    return rows, "fresh run"


def clean_ring(ring) -> list[list[float]] | None:
    """A polygon ring at 5 decimals without repeated points; None if it no longer encloses an area."""
    points = []
    for lon, lat in ring:
        point = [round(lon, 5), round(lat, 5)]
        if not points or point != points[-1]:
            points.append(point)
    if len(points) >= 2 and points[0] != points[-1]:
        points.append(list(points[0]))
    return points if len(points) >= 4 else None


def clean_polygons(geojson: str) -> list:
    """Polygons (outer ring first, then holes) of a Polygon or MultiPolygon GeoJSON text."""
    geometry = json.loads(geojson)
    polygons = {"Polygon": [geometry["coordinates"]], "MultiPolygon": geometry["coordinates"]}.get(geometry["type"])
    if polygons is None:
        raise ExportError(f"expected a polygon geometry, got {geometry['type']}")
    out = []
    for rings in polygons:
        outer = clean_ring(rings[0]) if rings else None
        if outer:
            out.append([outer] + [hole for hole in map(clean_ring, rings[1:]) if hole])
    return out


def clean_lines(geojson: str) -> list:
    """Lines of a LineString or MultiLineString GeoJSON text at 5 decimals, repeated points dropped."""
    geometry = json.loads(geojson)
    lines = {"LineString": [geometry["coordinates"]], "MultiLineString": geometry["coordinates"]}.get(geometry["type"])
    if lines is None:
        raise ExportError(f"expected a line geometry, got {geometry['type']}")
    out = []
    for line in lines:
        points = []
        for lon, lat in line:
            point = [round(lon, 5), round(lat, 5)]
            if not points or point != points[-1]:
                points.append(point)
        if len(points) >= 2:
            out.append(points)
    return out


def read_context(cur) -> list[dict]:
    """Lakes, rivers and the city limit as GeoJSON-like records."""
    records = []
    for name, geojson in fetch(cur, Q_WATER, (CONTEXT_SIMPLIFY_M,)):
        polygons = clean_polygons(geojson) if geojson else []
        if polygons:
            records.append({"kind": "water", "name": name, "polygons": polygons})
    for name, geojson in fetch(cur, Q_RIVERS, (CONTEXT_SIMPLIFY_M,)):
        lines = clean_lines(geojson) if geojson else []
        if lines:
            records.append({"kind": "river", "name": name, "lines": lines})
    limits = fetch(cur, Q_CITY_LIMIT, (CONTEXT_SIMPLIFY_M, CITY_WIKIDATA))
    if len(limits) != 1:
        raise ExportError(f"expected one City of Dallas boundary ({CITY_WIKIDATA}), found {len(limits)}")
    records.append({"kind": "city_limit", "polygons": clean_polygons(limits[0][0])})
    return records


def read_labels(cur) -> list[dict]:
    labels = []
    for kind, name in LABELS:
        if kind == "place":
            rows = fetch(cur, Q_LABEL_PLACE, (name,))
        elif kind == "lake":
            rows = fetch(cur, Q_LABEL_LAKE, (name,))
        else:
            rows = fetch(cur, Q_LABEL_RIVER, (*RIVER_LABEL_AT, name))
        if not rows:
            raise ExportError(f"label {name!r} not found in the OSM tables")
        lon, lat = rows[0]
        labels.append({"name": name, "kind": "place" if kind == "place" else "water",
                       "lon": round(lon, 5), "lat": round(lat, 5)})
    return labels


# ---------------------------------------------------------------------------
# The three views
# ---------------------------------------------------------------------------
def to_pieces(rows) -> list[Piece]:
    return [Piece(*row) for row in rows]


def by_edge(pieces) -> dict[int, list[Piece]]:
    out: dict[int, list[Piece]] = defaultdict(list)
    for piece in pieces:
        out[piece.edge_id].append(piece)
    return out


def reach_parts(network: Network, pieces) -> list[tuple]:
    """Every piece as (edge index, f0, f1, time at f0, time at f1, None)."""
    return [(network.index[p.edge_id], p.f0, p.f1, *oriented_times(p), None) for p in pieces]


def drive_time(cur, network: Network, pieces, checks: Checks, figure: dict) -> dict:
    """Figure 04: cumulative reach from City Hall per 2-minute band and the part outside the city."""
    origin = fetch(cur, Q_ORIGIN, (ORIGIN_SNAP_M, ORIGIN_PLACE))
    if not origin:
        raise ExportError(f"{ORIGIN_PLACE!r} (townhall) not found in osm.places")
    vertex = origin[0][0]
    snap_m, streets, place_lon, place_lat = fetch(cur, Q_SNAP, (vertex, ORIGIN_PLACE))[0]
    lon, lat = fetch(cur, Q_VERTEX_POINT, (vertex,))[0]

    bounds = (0, *DRIVE_BANDS_S)
    sums: list[list[float]] = [[] for _ in DRIVE_BANDS_S]
    for piece in pieces:
        for k, meters in enumerate(band_lengths(piece.meters, piece.seconds_from, piece.seconds_to, bounds)):
            sums[k].append(meters)
    bands = [math.fsum(values) for values in sums]
    cumulative, running = [], 0.0
    for seconds, meters in zip(DRIVE_BANDS_S, bands):
        running += meters
        cumulative.append({"seconds": seconds, "minutes": seconds // 60, **miles_value(running)})
        key = f"numbers.cumulative_{seconds // 60}_min_m"
        checks.close(f"figure 04 · road within {seconds // 60} min of City Hall", running,
                     recorded(figure, f"{key}.value"), TOLERANCE_M)
        checks.same(f"figure 04 · shown within {seconds // 60} min", cumulative[-1]["shown"],
                    recorded(figure, f"{key}.display"))
    curve = time_curve((p.meters, p.seconds_from, p.seconds_to) for p in pieces)
    for entry in cumulative:
        k = entry["seconds"] // CURVE_STEP_S
        checks.close(f"figure 04 · curve at {entry['minutes']} min", curve[k],
                     recorded(figure, f"numbers.cumulative_{entry['minutes']}_min_m.value"), TOLERANCE_M)
        checks.same(f"figure 04 · shown on the curve at {entry['minutes']} min", curve_value(curve)["shown"][k], entry["shown"])
    total = math.fsum(p.meters for p in pieces)
    checks.close("figure 04 · 8-minute total (sum of piece meters)", total,
                 recorded(figure, "numbers.total_8min_m.value"), TOLERANCE_M)
    checks.same("figure 04 · pieces from routing.reachable_edges", len(pieces),
                recorded(figure, "checks.pieces.pieces"))
    partial = sum(1 for p in pieces if p.f0 > 0 or p.f1 < 1)
    checks.same("figure 04 · partial pieces", partial, recorded(figure, "checks.pieces.partial_pieces"))
    checks.close("figure 04 · start node to City Hall", snap_m, recorded(figure, "numbers.origin_snap_m.value"),
                 TOLERANCE_M)
    checks.same("figure 04 · shown snap distance", feet_value(snap_m)["shown"],
                recorded(figure, "numbers.origin_snap_m.display"))

    # The part of the 8-minute reach outside the city limits, by figure 04's query.
    cur.execute(Q_REACH_TABLE, ([p.edge_id for p in pieces], [p.direction for p in pieces],
                                [p.f0 for p in pieces], [p.f1 for p in pieces], [p.meters for p in pieces]))
    split_total, inside, crossing, beyond, cities = fetch(cur, Q_CITY_SPLIT, (CITY_WIKIDATA,))[0]
    if cities != 1 or abs(split_total - total) > 1.0:
        raise ExportError(f"city split: {cities} boundary rows, total {split_total:.1f} m vs {total:.1f} m")
    outside = split_total - inside
    checks.close("figure 04 · 8-minute reach outside the city limits", outside,
                 recorded(figure, "numbers.outside_city_8min_m.value"), TOLERANCE_M)
    outside_value = miles_value(outside)
    checks.same("figure 04 · shown outside the city limits", outside_value["shown_long"],
                recorded(figure, "numbers.outside_city_8min_m.display"))
    return {
        "vertex": vertex,
        "meta": {
            "place": {"name": ORIGIN_PLACE, "lon": round(place_lon, 5), "lat": round(place_lat, 5)},
            "start": {**network.point(lon, lat), "snap": feet_value(snap_m), "snap_radius_m": ORIGIN_SNAP_M,
                      "streets": list(streets or [])},
            "budget_seconds": BUDGET_S,
            "cumulative": cumulative,
            "curve": {"step_seconds": CURVE_STEP_S, **curve_value(curve)},
            "total": miles_value(running),
            "outside_city": outside_value,
            "pieces": len(pieces), "partial_pieces": partial,
            "pieces_crossing_city_limit": crossing, "pieces_outside_city": beyond,
        },
    }


def fire_stations(network: Network, city: dict, stations: dict, pieces, checks: Checks, figure: dict) -> dict:
    """Figure 05: all in-city road as pieces with the modeled time from the nearest station, or
    never reached, and the statistics the figure reports."""
    minutes = BUDGET_S // 60
    threshold = STATION_THRESHOLD_S // 60
    bounds = [60 * k for k in range(minutes + 1)]
    on_edge = by_edge(pieces)
    parts = []
    band_sums: list[list[float]] = [[] for _ in range(minutes)]
    freeway_bands: list[list[float]] = [[] for _ in range(minutes)]
    lengths, never, freeway_total, closed_reached, reached = [], [], [], 0, []
    for edge_id in sorted(city["intervals"]):
        index = network.index[edge_id]
        edge_m = network.length_m[index]
        freeway = network.highway[index] == "motorway"
        for lo, hi in city["intervals"][edge_id]:
            for f0, f1, piece in partition_span(lo, hi, on_edge.get(edge_id, ())):
                meters = edge_m * (f1 - f0)
                lengths.append(meters)
                if freeway:
                    freeway_total.append(meters)
                if piece is None:
                    never.append(meters)
                    parts.append((index, f0, f1, None, None, None))
                    continue
                closed_reached += network.closed[index]
                t0, t1 = time_at(piece, f0), time_at(piece, f1)
                parts.append((index, f0, f1, t0, t1, stations["by_vertex"][piece.start]))
                reached.append((meters, t0, t1))
                for k, part_m in enumerate(band_lengths(meters, t0, t1, bounds)):
                    band_sums[k].append(part_m)
                    if freeway:
                        freeway_bands[k].append(part_m)
    if closed_reached:
        raise ExportError("a closed reversible lane was reached; figure 05 counts them as never reached")

    total = math.fsum(lengths)
    bands = [math.fsum(values) for values in band_sums]
    within = sum(bands[:threshold])
    covered = sum(bands)
    over = math.fsum(never)                      # in-city road no station reaches within the budget
    beyond = total - within
    share = within / total
    freeway_beyond = math.fsum(freeway_total) - sum(math.fsum(v) for v in freeway_bands[:threshold])

    rows = recorded(figure, "displayed.length_by_minute.rows")
    if len(rows) != minutes + 1:
        raise ExportError(f"figure 05 recorded {len(rows)} bars, expected {minutes + 1}")
    checks.close("figure 05 · road inside the city limits (sum of the partition)", total,
                 recorded(figure, "displayed.total_in_city.value_m"), TOLERANCE_M)
    checks.close("spec · in-city partition against sum(ec.len_in)", total, city["total_m"], TOLERANCE_M)
    checks.close("figure 05 · road within 4 min (pieces cut at 240 s)", within,
                 recorded(figure, "displayed.within_4_min.value_m"), TOLERANCE_M)
    checks.close("figure 05 · road beyond 4 min", beyond, recorded(figure, "displayed.beyond_4_min.value_m"),
                 TOLERANCE_M)
    checks.close("figure 05 · share within 4 min", share, recorded(figure, "displayed.share_within_4_min.value"),
                 1e-8, "", 9)
    for k, meters in enumerate(bands):
        checks.close(f"figure 05 · bar {k}–{k + 1} min", meters,
                     recorded(figure, f"displayed.length_by_minute.rows.{k}.value_m"), TOLERANCE_M)
    checks.close(f"figure 05 · bar > {minutes} min (never reached)", over,
                 recorded(figure, f"displayed.length_by_minute.rows.{minutes}.value_m"), TOLERANCE_M)
    checks.close("spec · in-city pieces reached plus never reached against their total", covered + over, total,
                 TOLERANCE_M)
    checks.close("figure 05 · freeway lanes beyond 4 min", freeway_beyond,
                 recorded(figure, "displayed.beyond_4_min_motorway.value_m"), TOLERANCE_M)
    checks.close("figure 05 · closed express lanes", city["closed_m"],
                 recorded(figure, "displayed.closed_reversible_lanes.value_m"), TOLERANCE_M)
    checks.same("figure 05 · closed express lane edges", city["closed_edges"],
                recorded(figure, "displayed.closed_reversible_lanes.edges"))
    checks.same("figure 05 · stations", len(stations["rows"]), recorded(figure, "displayed.stations.listed"))
    checks.close("figure 05 · median snap distance", stations["snap_median_m"],
                 recorded(figure, "displayed.stations.snap_median.value_m"), TOLERANCE_M)

    # Shown strings by the figure's rules: road beyond is shown total minus shown within; the
    # open '> 8' bar is shown total minus shown within minus the other bars beyond 4 minutes, so
    # the bars add up as shown.
    total_v, within_v = miles_value(total), miles_value(within)
    beyond_number = f"{shown_number(total_v['shown']) - shown_number(within_v['shown']):,.1f}"
    if beyond_number != kit.miles(beyond):
        raise ExportError(f"shown road beyond ({kit.miles(beyond)}) is not shown total minus shown within "
                          f"({beyond_number})")
    bar_numbers = [kit.miles(m) for m in bands]
    if sum(map(shown_number, bar_numbers[:threshold])) != shown_number(within_v["shown"]):
        raise ExportError(f"shown bars {bar_numbers[:threshold]} do not add up to the shown {within_v['shown']}")
    over_number = (shown_number(total_v["shown"]) - shown_number(within_v["shown"])
                   - sum(map(shown_number, bar_numbers[threshold:])))
    if abs(over_number - shown_number(kit.miles(over))) > Decimal("0.05") * (minutes - threshold + 2):
        raise ExportError(f"'> {minutes}' bar from shown values ({over_number}) is off its own rounding")
    bar_numbers.append(f"{over_number:,.1f}")
    if sum(map(shown_number, bar_numbers[threshold:])) != shown_number(beyond_number):
        raise ExportError("shown bars beyond 4 minutes do not add up to the shown road beyond")
    share_shown = f"{100 * share:.1f}%"
    checks.same("figure 05 · shown total", total_v["shown"],
                f"{recorded(figure, 'displayed.total_in_city.shown_mi')} mi")
    checks.same("figure 05 · shown within", within_v["shown"],
                f"{recorded(figure, 'displayed.within_4_min.shown_mi')} mi")
    checks.same("figure 05 · shown beyond", beyond_number, recorded(figure, "displayed.beyond_4_min.shown_mi"))
    checks.same("figure 05 · shown share", share_shown, recorded(figure, "displayed.share_within_4_min.shown"))
    checks.same("figure 05 · shown bars", bar_numbers,
                [recorded(figure, f"displayed.length_by_minute.rows.{k}.shown_mi") for k in range(minutes + 1)])
    checks.same("figure 05 · shown freeway lanes beyond", kit.miles(freeway_beyond),
                recorded(figure, "displayed.beyond_4_min_motorway.shown_mi"))
    checks.same("figure 05 · shown closed express lanes", kit.miles(city["closed_m"]),
                recorded(figure, "displayed.closed_reversible_lanes.shown_mi"))
    checks.same("figure 05 · shown median snap", kit.feet(stations["snap_median_m"]),
                recorded(figure, "displayed.stations.snap_median.shown_ft"))

    # The same road by time limit: within, beyond (shown total minus shown within, as above) and the share.
    curve = time_curve(reached)
    within_curve = curve_value(curve)
    for k in range(minutes + 1):
        checks.close(f"figure 05 · curve at {k} min (bars up to it)", curve[60 * k // CURVE_STEP_S], sum(bands[:k]), TOLERANCE_M)
    limit = STATION_THRESHOLD_S // CURVE_STEP_S
    beyond_curve = [f"{shown_number(total_v['shown']) - shown_number(shown):,.1f} mi" for shown in within_curve["shown"]]
    share_curve = [f"{100 * meters / total:.1f}%" for meters in curve]
    checks.same("figure 05 · shown on the curve at 4 min", (within_curve["shown"][limit], beyond_curve[limit], share_curve[limit]),
                (within_v["shown"], f"{beyond_number} mi", share_shown))

    bars = [{"label": f"{k}–{k + 1}", "from_minute": k, "to_minute": k + 1, "within": k < threshold,
             **miles_value(meters, number=bar_numbers[k])} for k, meters in enumerate(bands)]
    bars.append({"label": f"> {minutes}", "from_minute": minutes, "to_minute": None, "within": False,
                 **miles_value(over, number=bar_numbers[minutes])})
    return {
        "parts": parts,
        "meta": {
            "budget_seconds": BUDGET_S, "threshold_seconds": STATION_THRESHOLD_S,
            "station_count": len(stations["rows"]),
            "stations": [{"num": num, "lon": round(lon, 5), "lat": round(lat, 5)}
                         for num, lon, lat, _vid, _snap in stations["rows"]],
            "snap_radius_m": STATION_SNAP_M, "snap_median": feet_value(stations["snap_median_m"]),
            "total": total_v, "within": within_v, "beyond": miles_value(beyond, number=beyond_number),
            "share": {"value": round(share, 6), "shown": share_shown},
            "bars": bars,
            "curve": {"step_seconds": CURVE_STEP_S, **within_curve, "beyond_shown": beyond_curve, "share_shown": share_curve},
            "freeway_beyond": miles_value(freeway_beyond),
            "closed_express_lanes": {"edges": city["closed_edges"], **miles_value(city["closed_m"])},
        },
    }


def trip_value(run: dict) -> dict:
    return {"time": time_value(run["seconds"]), "length": miles_value(run["meters"], 2)}


def trip_change(open_run: dict, closed_run: dict) -> dict:
    """The change in seconds and percent, from the unrounded times (as figure 06 labels it)."""
    delta = closed_run["seconds"] - open_run["seconds"]
    percent = 100 * delta / open_run["seconds"]
    return {"seconds": round(delta, 3), "shown": f"{signed(delta, '.1f')} s", "percent": round(percent, 3),
            "percent_shown": f"{signed(percent, '.1f')}%"}


def route_line(network: Network, steps) -> list[list[float]]:
    """A route as [lon, lat] points built from the exported edge geometry, so it lies exactly
    on the roads the map draws."""
    points: list[tuple[int, int]] = []
    for _step, edge_id, forward, _seconds, _meters in steps:
        line = network.lines[network.index[edge_id]]
        line = line if forward else line[::-1]
        if points and points[-1] != line[0]:
            raise ExportError(f"route steps do not connect at edge {edge_id}")
        for point in line:
            if not points or point != points[-1]:
                points.append(point)
    return [[dequantize(x, network.lon0), dequantize(y, network.lat0)] for x, y in points]


def bridge_closure(cur, network: Network, scenario: dict, origin_vertex: int, checks: Checks, figure: dict) -> dict:
    """Figure 06: reach with the bridges closed, the road lost, and the trip both ways."""
    base, closed = scenario["baseline"], scenario["closed"]

    # The closed set must still be the I-35E river crossing, as the figure re-derives it.
    crossings = fetch(cur, Q_CROSSINGS, {"river": RIVER, "ref": CORRIDOR_REF})
    found = sorted(r[0] for r in crossings if r[8] <= CROSSING_RADIUS_M)
    if found != sorted(CLOSED_IDS):
        raise ExportError(f"I-35E crossing segments changed: {found} != {sorted(CLOSED_IDS)}")
    checks.same("figure 06 · closed edge ids", CLOSED_IDS, recorded(figure, "scenario.closed_edge_ids"))
    if any(cost != -1 or reverse != -1 for _, cost, reverse in closed["closed_edge_costs"]):
        raise ExportError("closed segments are not closed in the rebuilt graph")
    for run in (base, closed):
        for key in ("out", "back"):
            if run[key]["status"] != "ok":
                raise ExportError(f"trip status {run[key]['status']!r} in the closure scenario")
    if (base["start"]["vertex"], base["end"]["vertex"]) != (closed["start"]["vertex"], closed["end"]["vertex"]):
        raise ExportError("the trip's end vertices differ between the open and the closed graph")
    if not {step[1] for step in base["out"]["steps"]} & set(CLOSED_IDS):
        raise ExportError("the open trip does not use the bridges; the scenario would not show a detour")
    already_closed = sorted(e for e, cost, reverse in base["closed_edge_costs"] if cost == -1 and reverse == -1)
    if already_closed != sorted(e for e, code in scenario["codes_before"] if code == "N"):
        raise ExportError("segments closed in the baseline graph disagree with their one_way codes")

    open_pieces, closed_pieces = to_pieces(base["reach"]), to_pieces(closed["reach"])
    reach_open = math.fsum(p.meters for p in open_pieces)
    reach_closed = math.fsum(p.meters for p in closed_pieces)
    closed_spans = {e: merge_spans((p.f0, p.f1) for p in ps) for e, ps in by_edge(closed_pieces).items()}
    open_spans = {e: merge_spans((p.f0, p.f1) for p in ps) for e, ps in by_edge(open_pieces).items()}
    lost = []
    for piece in open_pieces:
        index = network.index[piece.edge_id]
        lost.extend((index, f0, f1, t0, t1, None)
                    for f0, f1, t0, t1 in lost_parts(piece, closed_spans.get(piece.edge_id, ())))
    lost_m = math.fsum(network.length_m[index] * (f1 - f0) for index, f0, f1, *_ in lost)
    gained_m = math.fsum(network.length_m[network.index[e]] * (b - a) for e, spans in closed_spans.items()
                         for a, b in interval_difference(spans, open_spans.get(e, ())))
    if gained_m > 1.0:
        raise ExportError(f"closing the bridges adds {gained_m:.1f} m of reach; expected none")

    # Lost road as merged spans per edge (the figure's pieces), for the share south of the river.
    lost_spans: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for index, f0, f1, *_ in lost:
        lost_spans[network.ids[index]].append((f0, f1))
    ids, starts, ends = [], [], []
    for edge_id in sorted(lost_spans):
        for a, b in merge_spans(lost_spans[edge_id]):
            ids.append(edge_id)
            starts.append(a)
            ends.append(b)
    far_m, sides, far_sides, hall_on_far = fetch(
        cur, Q_BANK, (RIVER, ids, starts, ends, *END_PLACE[:2], *START_PLACE[:2]))[0]
    if sides < 2 or far_sides != 1 or hall_on_far:
        raise ExportError(f"river split failed: {sides} sides, {far_sides} far sides, City Hall on the far "
                          f"side: {hall_on_far}")
    far_pct = 100 * far_m / lost_m
    reach_pct = 100 * (reach_closed - reach_open) / reach_open

    def number(key: str, what: str = "value"):
        return recorded(figure, f"numbers.{key}.{what}")

    checks.close("figure 06 · 8-minute reach, bridges open", reach_open, number("reach_open_m"), TOLERANCE_M)
    checks.close("figure 06 · 8-minute reach, bridges closed", reach_closed, number("reach_closed_m"), TOLERANCE_M)
    checks.same("figure 06 · pieces, bridges open", len(open_pieces),
                recorded(figure, "checks.lost_pieces.pieces_open"))
    checks.same("figure 06 · pieces, bridges closed", len(closed_pieces),
                recorded(figure, "checks.lost_pieces.pieces_closed"))
    checks.close("spec · lost pieces against open minus closed", lost_m, reach_open - reach_closed, LOST_TOLERANCE_M)
    checks.close("figure 06 · road lost (sum of the lost pieces)", lost_m, number("reach_lost_m"), TOLERANCE_M)
    checks.same("figure 06 · edges with lost road", len(lost_spans), recorded(figure, "checks.lost_pieces.lost_edges"))
    checks.close("figure 06 · reach change, percent", reach_pct, number("reach_delta_pct"), 1e-4, "%", 5)
    checks.close("figure 06 · share of the loss south of the river, percent", far_pct, number("lost_far_bank_pct"),
                 1e-4, "%", 5)
    for label, run, key, with_length in (("trip, bridges open", base["out"], "trip_open", True),
                                         ("trip, bridges closed", closed["out"], "trip_closed", True),
                                         ("return trip, bridges open", base["back"], "return_open", False),
                                         ("return trip, bridges closed", closed["back"], "return_closed", False)):
        checks.close(f"figure 06 · {label}", run["seconds"], number(f"{key}_s"), TOLERANCE_S, "s")
        checks.same(f"figure 06 · shown {label}", kit.minutes(run["seconds"]), number(f"{key}_s", "display"))
        if with_length:      # the figure shows the length of the outbound trip only
            checks.close(f"figure 06 · {label}, length", run["meters"], number(f"{key}_m"), TOLERANCE_M)
            checks.same(f"figure 06 · shown {label}, length", miles_value(run["meters"], 2)["shown"],
                        number(f"{key}_m", "display"))

    # Shown strings by the figure's rule: the loss is shown open minus shown closed.
    open_v, closed_v = miles_value(reach_open), miles_value(reach_closed)
    lost_number = f"{shown_number(open_v['shown']) - shown_number(closed_v['shown']):,.1f}"
    lost_v = miles_value(reach_open - reach_closed, number=lost_number)
    checks.same("figure 06 · shown reach, bridges open", open_v["shown"], number("reach_open_m", "display"))
    checks.same("figure 06 · shown reach, bridges closed", closed_v["shown"], number("reach_closed_m", "display"))
    checks.same("figure 06 · shown road lost", lost_v["shown_long"], number("reach_lost_m", "display"))
    checks.same("figure 06 · shown reach change", f"{signed(-shown_number(lost_number), ',.1f')} mi",
                number("reach_delta_m", "display"))
    checks.same("figure 06 · shown reach change, percent", f"{signed(reach_pct, '.1f')}%",
                number("reach_delta_pct", "display"))
    checks.same("figure 06 · shown share south of the river", f"{far_pct:.0f}%",
                number("lost_far_bank_pct", "display"))
    checks.same("figures 04 and 06 · same start vertex", base["start"]["vertex"], origin_vertex)

    # Reach by time limit with the bridges open and closed; the loss is shown open minus shown closed.
    curves = {name: time_curve((p.meters, p.seconds_from, p.seconds_to) for p in pieces)
              for name, pieces in (("open", open_pieces), ("closed", closed_pieces))}
    checks.close("figure 06 · curve at 8 min, bridges open", curves["open"][-1], number("reach_open_m"), TOLERANCE_M)
    checks.close("figure 06 · curve at 8 min, bridges closed", curves["closed"][-1], number("reach_closed_m"), TOLERANCE_M)
    if any(a < b - TOLERANCE_M for a, b in zip(curves["open"], curves["closed"])):
        raise ExportError("the reach with the bridges closed is larger than with them open at some time limit")
    shown_curves = {name: curve_value(curve) for name, curve in curves.items()}
    lost_curve = [shown_number(a) - shown_number(b) for a, b in zip(shown_curves["open"]["shown"], shown_curves["closed"]["shown"])]
    checks.same("figure 06 · shown road lost on the curve at 8 min", f"{lost_curve[-1]:,.1f}", lost_number)

    start_name, start_lon, start_lat = fetch(cur, Q_PLACE, START_PLACE[:2])[0]
    end_name, end_lon, end_lat = fetch(cur, Q_PLACE, END_PLACE[:2])[0]
    if (start_name, end_name) != (START_PLACE[2], END_PLACE[2]):
        raise ExportError(f"trip places are now named {start_name!r} and {end_name!r}")
    routes = {"open": route_line(network, base["out"]["steps"]),
              "closed": route_line(network, closed["out"]["steps"])}
    ends = {}
    for key, name, place in (("start", start_name, (start_lon, start_lat)), ("end", end_name, (end_lon, end_lat))):
        lon, lat = fetch(cur, Q_VERTEX_POINT, (base[key]["vertex"],))[0]
        ends[key] = {"name": name, **network.point(lon, lat), "snap": feet_value(base[key]["snap_m"]),
                     "place": {"lon": round(place[0], 5), "lat": round(place[1], 5)}}
    for line in routes.values():
        if (line[0] != [ends["start"]["lon"], ends["start"]["lat"]]
                or line[-1] != [ends["end"]["lon"], ends["end"]["lat"]]):
            raise ExportError("a trip route does not run between the trip's start and end vertices")
    marker_lon, marker_lat = fetch(cur, Q_CROSSING_POINT, (RIVER, CLOSED_IDS))[0]
    return {
        "open": reach_parts(network, open_pieces), "closed": reach_parts(network, closed_pieces), "lost": lost,
        "meta": {
            "corridor": ref_label(CORRIDOR_REF), "river": RIVER, "budget_seconds": BUDGET_S,
            "closed_edge_ids": CLOSED_IDS,
            "closed_edge_indices": [network.index[e] for e in CLOSED_IDS],
            "already_closed_edge_ids": already_closed,
            "already_closed_edge_indices": [network.index[e] for e in already_closed],
            "marker": {"lon": round(marker_lon, 5), "lat": round(marker_lat, 5)},
            "reach_open": open_v, "reach_closed": closed_v,
            "lost": {**lost_v, "percent": round(-reach_pct, 3), "percent_shown": f"{-reach_pct:.1f}%",
                     "change_shown": f"{signed(-shown_number(lost_number), ',.1f')} mi",
                     "change_percent_shown": f"{signed(reach_pct, '.1f')}%", "edges": len(lost_spans)},
            "curve": {"step_seconds": CURVE_STEP_S, **shown_curves, "lost_shown": [f"{value:,.1f} mi" for value in lost_curve]},
            "lost_south_of_river": {"meters": round(far_m, 3), "percent": round(far_pct, 3),
                                    "shown": f"{far_pct:.0f}%"},
            "trip": {"open": trip_value(base["out"]), "closed": trip_value(closed["out"]),
                     "added": trip_change(base["out"], closed["out"])},
            "return_trip": {"open": trip_value(base["back"]), "closed": trip_value(closed["back"]),
                            "added": trip_change(base["back"], closed["back"])},
            "routes": routes,
            "route_edge_indices": {"open": [network.index[s[1]] for s in base["out"]["steps"]],
                                   "closed": [network.index[s[1]] for s in closed["out"]["steps"]]},
            "start": ends["start"], "end": ends["end"],
            "compute": {"rebuild_edges": scenario["rebuild_edges"],
                        "rebuild_edges_shown": f"{scenario['rebuild_edges']:,}",
                        "rebuild_seconds": round(scenario["rebuild_s"], 3),
                        "rebuild_shown": f"{scenario['rebuild_s']:.1f} s",
                        "measured_utc": scenario["computed_at"],
                        "figure_rebuild_seconds": round(number("rebuild_s"), 3),
                        "figure_rebuild_shown": number("rebuild_s", "display")},
        },
    }


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------
def network_records(network: Network, city: dict) -> tuple[list[dict], dict]:
    names = [""] + sorted(set(network.label) - {""})
    if len(names) > 65535:
        raise ExportError(f"{len(names):,} road names do not fit a 16-bit index")
    name_index = {name: i for i, name in enumerate(names)}
    vertex_count, first_xy, delta_xy = encode_lines(network.lines)
    closed_in_scenario = set(CLOSED_IDS)
    flags = []
    for index, edge_id in enumerate(network.ids):
        in_city = sum(fb - fa for fa, fb in city["intervals"].get(edge_id, ())) > 0.5
        flags.append(edge_flags(network.one_way[index], in_city, network.bridge[index], network.tunnel[index],
                                edge_id in closed_in_scenario))
    records = [
        pack_array("vertex_count", "u16", vertex_count),
        pack_array("first_xy", "u16", first_xy),
        pack_array("delta_xy", "i16", delta_xy),
        pack_array("name_idx", "u16", [name_index[label] for label in network.label]),
        pack_json("names", names),
        pack_array("mph", "u8", network.mph),
        pack_array("cls", "u8", [road_class(highway) for highway in network.highway]),
        pack_array("flags", "u8", flags),
    ]
    if decode_lines(unpack(records[0]), unpack(records[1]), unpack(records[2])) != network.lines:
        raise ExportError("the geometry streams do not decode back to the quantized lines")
    counts = {"edges": len(network.ids), "vertices": sum(vertex_count), "names": len(names) - 1,
              "unnamed_edges": network.label.count(""),
              "zero_length_edges": sum(1 for line in network.lines if len(line) == 2 and line[0] == line[1])}
    header = {"format": FORMAT, "file": "network", "edges": counts["edges"], "vertices": counts["vertices"],
              "lon0": network.lon0, "lat0": network.lat0, "step": STEP,
              "records": [record["name"] for record in records], "credit": kit.credits.DATA_CREDIT}
    return [header] + records, counts


def write_files(out_dir: Path, files: dict) -> dict[str, int]:
    """Write every file under a temporary name first, then put them all in place, so a failed
    write leaves the previous set untouched. Returns the sizes in bytes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for name, (records, spaced) in files.items():
        text = records_text(records, spaced)
        with open(out_dir / f"{name}.tmp", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        sizes[name] = len(text.encode("utf-8"))
    for name in files:
        os.replace(out_dir / f"{name}.tmp", out_dir / name)
    return sizes


def export(reuse: bool, out_dir: Path) -> None:
    started = time.time()
    expected = load_expected()
    snapshot = load_snapshot()
    checks = Checks()
    say("Interactive Dallas map: data export")

    # 1. closure scenario in its own connection (the only write, always rolled back)
    scenario, scenario_source = load_scenario(reuse)

    # 2. everything else: one session, TEMP tables only, rolled back at the end
    conn = kit.connect(readonly=False)
    conn.autocommit = False
    cur = conn.cursor()
    try:
        postgres, postgis, pgrouting, stations_comment = fetch(cur, Q_VERSIONS)[0]
        state_before = network_state(cur)
        if not state_before["state"][0]:
            raise ExportError("routing.network_state.is_current is false; run routing.rebuild_network() first")
        built_at, road_count = state_before["state"][1], state_before["state"][2]
        say(f"database: PostgreSQL {postgres}, PostGIS {postgis}, pgRouting {pgrouting}; "
            f"network of {road_count:,} roads built {built_at}")

        network = read_network(cur)
        if len(network.ids) != road_count:
            raise ExportError(f"{len(network.ids):,} edges with road attributes, {road_count:,} roads in the network")
        city = read_city(cur)
        stations = read_stations(cur)
        station_rows, stations_source = load_station_pieces(cur, stations, built_at, reuse)

        open_pieces = to_pieces(scenario["baseline"]["reach"])
        drive = drive_time(cur, network, open_pieces, checks, expected["04"])
        station = fire_stations(network, city, stations, to_pieces(station_rows), checks, expected["05"])
        closure = bridge_closure(cur, network, scenario, drive["vertex"], checks, expected["06"])
        context = read_context(cur)
        labels = read_labels(cur)
        city_bounds = [round(v, 5) for v in fetch(cur, Q_CITY_EXTENT, (CITY_WIKIDATA,))[0]]
        state_after = network_state(cur)
    finally:
        conn.rollback()
        conn.close()
    if state_after != state_before:
        raise ExportError(f"the stored network changed during the export: {state_before} -> {state_after}")
    if state_before["state"] != scenario["state_before"] or state_before["codes"] != scenario["codes_before"]:
        raise ExportError("the stored network is not the one the closure scenario ran on")

    # 3. records
    network_file, counts = network_records(network, city)
    reach_file, widened = [], {}
    pieces = {}
    for name, parts in (("open", closure["open"]), ("closed", closure["closed"]), ("lost", closure["lost"]),
                        ("stations", station["parts"])):
        records, widened[name] = encode_set(name, parts, stations=name == "stations")
        reach_file.extend(records)
        pieces[name] = len(parts)
    reach_file.insert(0, {"format": FORMAT, "file": "reach", "pieces": pieces, "fraction_steps": FRACTION_STEPS,
                          "time_scale": TIME_SCALE, "not_reached": NOT_REACHED, "no_station": NO_STATION,
                          "records": [record["name"] for record in reach_file], "credit": kit.credits.DATA_CREDIT})
    context_counts = {kind: sum(1 for record in context if record["kind"] == kind)
                      for kind in ("water", "river", "city_limit")}
    context_file = [{"format": FORMAT, "file": "context", "counts": context_counts, "decimals": 5,
                     "credit": kit.credits.DATA_CREDIT}] + context

    credit = (f"{kit.ATTRIBUTION}, Geofabrik {snapshot['region']} extract of {snapshot['extract_date_shown']}. "
              "The simplified road data used by this page is offered under the same license. "
              "Fire station locations: City of Dallas Open Data.")
    checks.same("figures · snapshot date in the source note",
                f"Geofabrik {snapshot['region']} extract of {snapshot['extract_date_shown']}" in kit.SOURCE_NOTE, True)
    generated = now_utc()
    meta = {
        "snapshot": {"osm_base": snapshot["osm_base"], "extract": snapshot["extract"], "source": snapshot["source"],
                     "extract_date_shown": snapshot["extract_date_shown"], "fire_stations": stations_comment,
                     "software": {"PostgreSQL": postgres, "PostGIS": postgis, "pgRouting": pgrouting},
                     "network_built_at": built_at, "generated_utc": generated},
        "quantization": {"lon0": network.lon0, "lat0": network.lat0, "step": STEP},
        "bounds": {"network": network.bounds, "city": city_bounds},
        "counts": {**counts, "pieces": pieces, "context": context_counts, "labels": len(labels)},
        "scenarios.cityhall": drive["meta"],
        "scenarios.stations": station["meta"],
        "scenarios.closure": closure["meta"],
        "labels": labels,
        "credits": {"author": kit.credits.AUTHOR, "notice": kit.credits.NOTICE, "terms": kit.credits.TERMS,
                    "map": MAP_CREDIT, "statement": credit, "links": LICENSE_LINKS},
    }
    meta_file = [{"format": FORMAT, "file": "meta", "generated_utc": generated, "records": list(meta),
                  "credit": kit.credits.DATA_CREDIT}]
    meta_file += [{"name": name, "value": value} for name, value in meta.items()]

    # 4. checks, then files
    say()
    say("checks against the figures' recorded values (here | figure):")
    for ok, what, value, wanted, rule in checks.rows:
        say(f"  [{'ok' if ok else 'FAILED'}] {what}: {value} | {wanted} ({rule})")
    failures = checks.failures()
    if failures:
        raise ExportError(f"{len(failures)} required equalit{'y' if len(failures) == 1 else 'ies'} failed, "
                          "nothing written:\n  " + "\n  ".join(failures))

    sizes = write_files(out_dir, {"meta.json": (meta_file, True), "context.json": (context_file, False),
                                  "network.json": (network_file, False), "reach.json": (reach_file, False)})

    say()
    say(f"routing rows: closure scenario from a {scenario_source}; fire stations from a {stations_source}")
    say(f"network: {counts['edges']:,} edges, {counts['vertices']:,} vertices, {counts['names']:,} names, "
        f"{counts['unnamed_edges']:,} unnamed edges, {counts['zero_length_edges']} edges shorter than one step")
    say("pieces: " + ", ".join(f"{name} {count:,}" for name, count in pieces.items()))
    say("pieces shorter than one fraction step, widened to one: "
        + ", ".join(f"{name} {count}" for name, count in widened.items()))
    say(f"in-city intervals: {city['edges']:,} edges, worst edge {city['worst_edge_m']:.6f} m off its in-city length")
    say(f"context: {context_counts['water']} lakes, {context_counts['river']} river lines, the city limit; "
        f"{len(labels)} labels")
    say("stored network after the export (unchanged):")
    say(f"  routing.network_state {state_after['state']}")
    say(f"  one_way of the six segments {state_after['codes']}")
    say(f"  scenario before {scenario['state_before']} | after its rollback {scenario['state_after']}")
    say(f"files in {relative(out_dir)}:")
    for name, size in sizes.items():
        say(f"  {name:<13}{size:>11,} bytes")
    total = sum(sizes.values())
    say(f"  {'total':<13}{total:>11,} bytes ({total / 1e6:.2f} MB)")
    say(f"{len(checks.rows)} checks passed; {time.time() - started:.0f} s")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reuse-routing", action="store_true",
                        help="reuse the routing rows saved under data/interactive-cache/ by an earlier run instead "
                             "of rerunning the closure scenario and the fire-station call")
    parser.add_argument("--out", type=Path, default=OUT_DIR, help=f"output folder (default {relative(OUT_DIR)})")
    args = parser.parse_args()
    import psycopg2

    if hasattr(sys.stdout, "reconfigure"):    # a console that cannot show '−' prints its escape
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        export(args.reuse_routing, args.out.resolve())
    except ExportError as error:
        raise SystemExit(f"export stopped: {error}") from None
    except psycopg2.Error as error:
        raise SystemExit(f"export stopped by the database: {error}") from None


if __name__ == "__main__":
    main()
