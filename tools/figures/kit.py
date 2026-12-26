# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Shared building blocks for the Dallas portfolio figures.

Every figure is an HTML page with inline SVG map layers that PostGIS writes
directly (ST_AsSVG after projecting to UTM zone 14N and scaling to pixels).
Pages are 1600x900 CSS px and render through headless Chrome at 1.5x to
2400x1350 PNG, the frame size the portfolio gallery expects.

Run figure scripts with the project environment and an isolated database:
    $env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
    .venv\\Scripts\\python.exe tools/figures/<figure>.py
"""
from __future__ import annotations

from dataclasses import dataclass
import html
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

import psycopg2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools import credits  # noqa: E402

OUT = ROOT / "portfolio-screenshots"
PAGES = OUT / "pages"
PNG = OUT / "png"
FIGURE_DATA = OUT / "figure-data"
CSS = Path(__file__).with_name("style.css").read_text(encoding="utf-8")
EPSG = 32614  # WGS 84 / UTM zone 14N, meters; all of Dallas lies in zone 14
CHROME = os.environ.get("CHROME_PATH", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
WIDTH, HEIGHT, SCALE = 1600, 900, 1.5

# Validated with the dataviz palette checker (blue/orange categorical pair on
# white and on the map surface; the four drive-time bands as an ordinal ramp
# on the map surface). Text never uses these series colors.
PALETTE = {
    "ink": "#101126", "muted": "#43505d", "faint": "#6b7884", "hair": "#d9e1e8",
    "map": "#f2f5f8", "water": "#d3e2ee", "water_line": "#a9c3da",
    "road": "#c5cdd5", "road_major": "#9ba8b4", "boundary": "#101126",
    "blue": "#257de0", "orange": "#f47230", "critical": "#dc3c3d",
    "bands": ["#0e3d7e", "#1b64be", "#338ced", "#6aabf1"],
}
ATTRIBUTION = "Road data © OpenStreetMap contributors, Open Database License (ODbL) 1.0"
SOURCE_NOTE = ("Road data © OpenStreetMap contributors (ODbL), Geofabrik Texas extract of "
               "Dec. 6, 2026 · Modeled free-flow speeds; no traffic, signals or turn delays · "
               "PostgreSQL 18, PostGIS 3.6, pgRouting 4.0")


def connect(readonly: bool = True):
    """Open the figure database. Read-only by default; PostgreSQL refuses even
    CREATE TEMP TABLE in a read-only session, so scripts that need session temp
    tables pass readonly=False and must still never write to permanent tables."""
    dsn = os.environ.get("ROUTING_DSN")
    if not dsn:
        raise SystemExit("Set ROUTING_DSN to the isolated Dallas demonstration database.")
    conn = psycopg2.connect(dsn)
    conn.set_session(readonly=readonly, autocommit=True)
    return conn


def esc(value) -> str:
    return html.escape(str(value), quote=True)


@dataclass
class Frame:
    """North-up, equal-scale mapping from a lon/lat box into a map panel."""
    width: int
    height: int
    s: float      # pixels per meter
    tx: float
    ty: float     # px_y = ty - s * y_utm

    @classmethod
    def fit(cls, cur, bbox, width, height, pad=14):
        """bbox = (west, south, east, north) in degrees; centered, uniform scale."""
        cur.execute(
            """SELECT ST_XMin(b),ST_YMin(b),ST_XMax(b),ST_YMax(b)
               FROM (SELECT ST_Transform(ST_MakeEnvelope(%s,%s,%s,%s,4326),%s) b) s""",
            (*bbox, EPSG))
        x0, y0, x1, y1 = cur.fetchone()
        s = min((width - 2 * pad) / (x1 - x0), (height - 2 * pad) / (y1 - y0))
        tx = (width - s * (x1 - x0)) / 2 - s * x0
        ty = (height + s * (y1 - y0)) / 2 + s * y0
        return cls(width, height, s, tx, ty)

    def svg_sql(self, geom: str = "geom", decimals: int = 1) -> str:
        """SQL expression giving SVG path data in panel pixels for a 4326 geometry."""
        # ST_AsSVG writes -y, so feed y' = s*y - ty to obtain ty - s*y.
        return (f"ST_AsSVG(ST_Affine(ST_Transform({geom},{EPSG}),"
                f"{self.s!r},0,0,{self.s!r},{self.tx!r},{-self.ty!r}),0,{decimals})")

    def xy_sql(self, geom: str) -> str:
        """SQL select-list giving x, y pixel positions of a point geometry."""
        g = f"ST_Transform({geom},{EPSG})"
        return f"{self.s!r}*ST_X({g})+{self.tx!r}, {self.ty!r}-{self.s!r}*ST_Y({g})"

    def envelope_sql(self) -> str:
        """The panel's extent as an EPSG:4326 polygon, for spatial filters."""
        x0, x1 = -self.tx / self.s, (self.width - self.tx) / self.s
        y1, y0 = self.ty / self.s, (self.ty - self.height) / self.s
        return f"ST_Transform(ST_MakeEnvelope({x0!r},{y0!r},{x1!r},{y1!r},{EPSG}),4326)"

    def simplify_m(self, px: float = 0.4) -> float:
        return px / self.s


def path_layer(cur, frame: Frame, from_where: str, params=(), *, geom="geom", simplify_px=0.4,
               **attrs) -> str:
    """One <path> holding every geometry selected by ``FROM ... WHERE ...``."""
    tolerance = frame.simplify_m(simplify_px)
    g = f"ST_Transform(ST_Simplify(ST_Transform({geom},{EPSG}),{tolerance!r}),4326)" if simplify_px else geom
    cur.execute(f"SELECT string_agg({frame.svg_sql(g)},' ') {from_where}", params)
    data = cur.fetchone()[0]
    if not data:
        return ""
    defaults = {"fill": "none", "stroke-linecap": "round", "stroke-linejoin": "round"}
    defaults.update({k.replace("_", "-"): v for k, v in attrs.items()})
    attributes = " ".join(f'{k}="{esc(v)}"' for k, v in defaults.items())
    return f'<path d="{data}" {attributes}/>'


METERS_PER_MILE = 1609.344
METERS_PER_FOOT = 0.3048


def scale_bar(frame: Frame, max_px: float = 170) -> str:
    """A US-unit scale bar: miles, or feet when a quarter mile does not fit (HTML overlay)."""
    mile_steps = (0.25, 0.5, 1, 2, 5, 10, 20, 50)
    foot_steps = (10, 20, 25, 50, 100, 200, 250, 500, 1000)
    max_m = max_px / frame.s
    miles_fit = [step for step in mile_steps if step * METERS_PER_MILE <= max_m]
    if miles_fit:
        length_m, label = miles_fit[-1] * METERS_PER_MILE, f"{miles_fit[-1]:g} mi"
    else:
        feet_fit = [step for step in foot_steps if step * METERS_PER_FOOT <= max_m] or [foot_steps[0]]
        length_m, label = feet_fit[-1] * METERS_PER_FOOT, f"{feet_fit[-1]:,} ft"
    bar = 'height:5px;border:1.5px solid #43505d;border-top:0;'
    return (f'<div class="scalebar"><div style="width:{length_m * frame.s:.1f}px;{bar}"></div>'
            f'<div style="margin-top:2px">{label}</div></div>')


def svg(frame: Frame, *layers: str, extra: str = "") -> str:
    return (f'<svg width="{frame.width}" height="{frame.height}" viewBox="0 0 {frame.width} {frame.height}" '
            f'xmlns="http://www.w3.org/2000/svg">{"".join(layers)}{extra}</svg>')


def page(*, eyebrow: str, title: str, subtitle: str, map_html: str, map_size: tuple[int, int],
         side_html: str, folio: str, footer_note: str = SOURCE_NOTE, extra_css: str = "") -> str:
    w, h = map_size
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>{CSS}{extra_css}</style></head>
<body><div class="frame">
<header><p class="eyebrow">{esc(eyebrow)}</p><h1>{esc(title)}</h1><p class="subtitle">{esc(subtitle)}</p></header>
<main><div class="map" style="width:{w}px;height:{h}px">{map_html}</div><div class="side">{side_html}</div></main>
<footer><span>{esc(footer_note)}</span><span class="folio">{esc(credits.NOTICE)} · {esc(folio)}</span></footer>
</div></body></html>"""


def page_custom(*, eyebrow: str, title: str, subtitle: str, main_html: str, folio: str,
                footer_note: str = SOURCE_NOTE, extra_css: str = "") -> str:
    """Same header and footer as page(); the figure supplies its own <main> content."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>{CSS}{extra_css}</style></head>
<body><div class="frame">
<header><p class="eyebrow">{esc(eyebrow)}</p><h1>{esc(title)}</h1><p class="subtitle">{esc(subtitle)}</p></header>
<main>{main_html}</main>
<footer><span>{esc(footer_note)}</span><span class="folio">{esc(credits.NOTICE)} · {esc(folio)}</span></footer>
</div></body></html>"""


def render(name: str, document: str, summary: dict | None = None) -> Path:
    """Write pages/<name>.html, render png/<name>.png at 2400x1350, check it and write the author's credit into it."""
    for directory in (PAGES, PNG, FIGURE_DATA):
        directory.mkdir(parents=True, exist_ok=True)
    page_path = PAGES / f"{name}.html"
    png_path = PNG / f"{name}.png"
    page_path.write_text(document, encoding="utf-8", newline="\n")
    with tempfile.TemporaryDirectory() as profile:
        subprocess.run([
            CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={profile}",
            f"--force-device-scale-factor={SCALE}", f"--window-size={WIDTH},{HEIGHT}",
            "--virtual-time-budget=4000", f"--screenshot={png_path}", page_path.as_uri(),
        ], check=True, capture_output=True, timeout=180)
    data = png_path.read_bytes()
    size = (int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big"))
    if size != (int(WIDTH * SCALE), int(HEIGHT * SCALE)):
        raise RuntimeError(f"{png_path.name} rendered at {size}, expected 2400x1350")
    data = credits.png(data, html.unescape(re.search(r"<title>(.*?)</title>", document, flags=re.S).group(1)))
    png_path.write_bytes(data)
    if summary is not None:
        summary.setdefault("attribution", ATTRIBUTION)
        summary["credit"] = credits.CONTENT_CREDIT
        (FIGURE_DATA / f"{name}.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8", newline="\n")
    shown = png_path.relative_to(ROOT) if png_path.is_relative_to(ROOT) else png_path
    print(f"rendered {shown} ({len(data) / 1e6:.1f} MB)")
    return png_path


def minutes(seconds: float) -> str:
    """Format seconds as m:ss for compact labels."""
    seconds = round(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"



# Figures report US customary units: lengths in miles (feet at block scale),
# speeds in mph. PostGIS measures in meters; convert only for display.
def miles(meters: float, digits: int = 1) -> str:
    """Meters as miles with thousands separators, e.g. 2,689,541.8 -> '1,671.2'."""
    return f"{meters / METERS_PER_MILE:,.{digits}f}"


def feet(meters: float, round_to: int = 1) -> str:
    """Meters as whole feet (optionally rounded to a multiple), e.g. 138.7 -> '455'."""
    value = meters / METERS_PER_FOOT
    return f"{round(value / round_to) * round_to:,.0f}"


def mph(kph: float, digits: int = 0) -> str:
    return f"{kph / 1.609344:,.{digits}f}"
