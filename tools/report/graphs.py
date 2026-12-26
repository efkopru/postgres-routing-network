# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""The report's graphs, drawn at build time as HTML and inline SVG.

A line graph's SVG is stretched to its box while its lines keep their width, and every label is HTML placed by
percentage, so text keeps its size at any width: on a phone, on a wide screen and on paper. The graphs need no
script; the page's script only adds the reading line under the pointer.

Labels of an axis carry the class "tick". They are round values of a scale, computed here, or whole minutes, and
the only numbers on the page that are not data. Text and shown numbers come from the caller.
"""
from __future__ import annotations

import html
import json
import math

SIZE = 100      # the SVG's units: a graph's box is 100 wide and 100 high, whatever its size on the page


def esc(value) -> str:
    return html.escape(str(value), quote=True)


def ticks(maximum: float, count: int = 4) -> list[float]:
    """Zero and the round steps up to maximum, at most `count` of them: 0, 500, 1000, 1500 for 1,671.2."""
    raw = maximum / count
    power = 10 ** math.floor(math.log10(raw))
    step = next(factor * power for factor in (1, 2, 2.5, 5, 10) if factor * power >= raw * (1 - 1e-9))
    return [step * k for k in range(int(maximum / step + 1e-9) + 1)]


def whole(value: float) -> str:
    return f"{value:,.0f}"


def percent(value: float) -> str:
    return f"{value:.0f}%"


def script_json(value) -> str:
    """JSON that can stand inside a script element."""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def points(values, step: int, budget: int, top: float) -> list[str]:
    return [f"{SIZE * k * step / budget:.3f},{SIZE - SIZE * value / top:.3f}" for k, value in enumerate(values)]


def svg(body: str) -> str:
    return f'<svg viewBox="0 0 {SIZE} {SIZE}" preserveAspectRatio="none" aria-hidden="true">{body}</svg>'


def line_graph(name: str, label: str, series: list[dict], *, step: int, budget: int, top: float, y_ticks: list[float],
               y_text, x_title: str, mark: dict | None = None) -> str:
    """Lines over modeled minutes. series: {values, end, color}, the first one on top; two lines have the strip
    between them shaded in the second's color, one has the area under it shaded. mark: {seconds, value, text}, a
    dashed line at a time limit with its label."""
    curves = [points(one["values"], step, budget, top) for one in series]
    corner = f"L{SIZE},{SIZE} L0,{SIZE}"
    if len(series) > 1:
        shade = f'<path class="wash strip" style="fill:var(--{series[1]["color"]})" d="M{" L".join(curves[0])} L{" L".join(reversed(curves[1]))} Z"/>'
    else:
        shade = f'<path class="wash" style="fill:var(--{series[0]["color"]})" d="M{" L".join(curves[0])} {corner} Z"/>'
    lines = "".join(f'<path class="line" style="stroke:var(--{one["color"]})" d="M{" L".join(curve)}"/>'
                    for one, curve in reversed(list(zip(series, curves))))
    height = lambda value: f"{SIZE * value / top:.3f}%"
    rules = "".join(f'<i class="rule" style="bottom:{height(value)}"></i>' for value in y_ticks)
    y_axis = "".join(f'<span class="tick" style="bottom:{height(value)}">{esc(y_text(value))}</span>' for value in y_ticks)
    minutes = "".join(f'<span class="tick" style="left:{SIZE * minute * 60 / budget:.3f}%">{minute}</span>'
                      for minute in range(budget // 60 + 1))
    ends = "".join(f'<i class="end" style="bottom:{height(one["values"][-1])};--c:var(--{one["color"]})"></i>'
                   f'<b class="end-text" style="bottom:{height(one["values"][-1])}">{esc(one["end"])}</b>' for one in series)
    reference = ""
    if mark:
        left = f'{SIZE * mark["seconds"] / budget:.3f}%'
        reference = (f'<i class="mark" style="left:{left}"></i><span class="mark-text" style="left:{left};bottom:{height(mark["value"])}">'
                     f'{mark["text"]}</span>')
    dots = "".join(f'<i class="dot" style="--c:var(--{one["color"]})"></i>' for one in series)
    return (f'<div class="plot" data-graph="{esc(name)}">'
            f'<div class="y-axis" aria-hidden="true">{y_axis}</div>'
            f'<div class="box" role="img" tabindex="0" aria-label="{esc(label)}">{rules}{svg(shade + lines)}{reference}{ends}'
            f'<i class="cross"></i>{dots}<div class="tip" aria-hidden="true"></div></div>'
            f'<div class="x-axis" aria-hidden="true">{minutes}</div>'
            f'<p class="axis-title">{esc(x_title)}</p></div>')


def bar_graph(label: str, rows: list[dict], *, axis: list[float] | None = None, top: float = SIZE, axis_text=whole,
              value_title: str = "", axis_title: str = "") -> str:
    """Horizontal bars of stacked parts on one scale. rows: {name, parts: [(length, color)], value, tip}."""
    lines = []
    for row in rows:
        parts = "".join(f'<i style="width:{SIZE * length / top:.3f}%;--c:var(--{color})"></i>' for length, color in row["parts"] if length > 0)
        lines.append(f'<div class="bar-row" data-tip="{esc(row["tip"])}"><span class="bar-name">{esc(row["name"])}</span>'
                     f'<span class="bar">{parts}</span><b class="bar-value">{esc(row["value"])}</b></div>')
    head = f'<div class="bar-head" aria-hidden="true"><span></span><span></span><span>{esc(value_title)}</span></div>' if value_title else ""
    foot = ""
    if axis:
        marks = "".join(f'<span class="tick" style="left:{SIZE * value / top:.3f}%">{esc(axis_text(value))}</span>' for value in axis)
        rules = "".join(f'<i class="rule" style="left:{SIZE * value / top:.3f}%"></i>' for value in axis)
        foot = f'<div class="bar-axis" aria-hidden="true"><span></span><span class="scale">{marks}</span><span></span></div>'
        lines.insert(0, f'<div class="bar-rules" aria-hidden="true"><span></span><span class="scale">{rules}</span><span></span></div>')
        if axis_title:
            foot += f'<p class="axis-title">{esc(axis_title)}</p>'
    return f'<div class="bars" role="img" aria-label="{esc(label)}">{head}{"".join(lines)}{foot}</div>'


def legend(entries) -> str:
    """entries: (text, color, "line" or "bar"); a key looks like its mark."""
    return '<ul class="graph-key">' + "".join(
        f'<li><i class="{shape}" style="--c:var(--{color})"></i>{esc(text)}</li>' for text, color, shape in entries) + "</ul>"


def table(caption: str, head: list[str], rows: list[list[str]], minutes: bool = False) -> str:
    """The numbers behind a graph; the first column names the row. Whole minutes are marked like an axis's labels."""
    tick = ' class="tick"' if minutes else ""
    body = "".join(f'<tr><th scope="row"{tick}>{esc(row[0])}</th>{"".join(f"<td>{esc(cell)}</td>" for cell in row[1:])}</tr>' for row in rows)
    return (f'<table><caption class="sr-only">{esc(caption)}</caption><thead><tr>{"".join(f"<th scope={chr(34)}col{chr(34)}>{esc(cell)}</th>" for cell in head)}</tr></thead>'
            f"<tbody>{body}</tbody></table>")
