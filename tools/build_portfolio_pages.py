"""Render reproducible presentation pages from exported synthetic SQL results."""
from html import escape
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "portfolio-screenshots"
DATA = json.loads((OUT / "data.json").read_text(encoding="utf-8"))
PALETTE = json.loads((OUT / "palette.json").read_text(encoding="utf-8"))
C = PALETTE["colors"] | PALETTE["derived"]
PRIMARY, NAVY, SECONDARY, CORAL = C["forward"], C["ink"], C["return"], C["closed"]


def metric(value, label, accent=False):
    return f'<div class="metric {"green" if accent else ""}"><b>{value}</b><span>{label}</span></div>'


def network_svg(width=800, height=478, route=None, reach=False, inset=False, dark=False):
    """Draw actual GeoJSON geometry with a local longitude-scale correction."""
    main_width = width - (160 if inset else 0)
    center_x = (width + 135) / 2 if inset else width / 2
    scale = min((height - 100) / 2, (main_width - 140) / (2 * math.cos(math.radians(33))))
    def xy(point):
        lon, lat = point
        return center_x + (lon + 96.999) * 1000 * math.cos(math.radians(33)) * scale, height / 2 - (lat - 33) * 1000 * scale
    def line(points, color, weight, dash=""):
        coords = " ".join(f"{x:.2f},{y:.2f}" for x, y in map(xy, points))
        return f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{weight}" stroke-linecap="round" stroke-linejoin="round" {dash}/>'
    def arrow(points, color, t=0.72):
        (x1,y1),(x2,y2) = xy(points[0]),xy(points[-1])
        x,y=x1+(x2-x1)*t,y1+(y2-y1)*t
        a=math.atan2(y2-y1,x2-x1)
        wing=[]
        for side in (-1,1):
            wing.append((x-9*math.cos(a)+side*5*math.sin(a),y-9*math.sin(a)-side*5*math.cos(a)))
        return f'<path d="M {wing[0][0]:.2f} {wing[0][1]:.2f} L {x:.2f} {y:.2f} L {wing[1][0]:.2f} {wing[1][1]:.2f}" fill="none" stroke="{color}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>'
    nodes = {f["properties"]["label"]: f["geometry"]["coordinates"] for f in DATA["vertices"]["features"]}
    reached = {n["label"] for n in DATA["reachable"]["nodes"]}
    path = DATA["routes"][route] if route else None
    active = set(path["edge_ids"]) if path else ({1,2,5} if reach else set())
    color = SECONDARY if route == "return" else (C["accent"] if dark else PRIMARY)
    selected_nodes = ({s["from_label"] for s in path["steps"]} | {path["end_label"]}) if path else (reached if reach else set(nodes))
    offsets={1:(0,-22),2:(0,-22),3:(27,0),4:(0,-22),5:(-27,0),6:(-31,0),7:(27,8)}
    background, grid = (C["dark"], C["grid_dark"]) if dark else (C["graph"], C["grid"])
    svg=[f'<svg class="network" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="Synthetic directed network diagram">',
         f'<defs><pattern id="grid" width="28" height="28" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="{grid}"/></pattern></defs>',
         f'<rect width="{width}" height="{height}" fill="{background}"/><rect width="{width}" height="{height}" fill="url(#grid)"/>']
    for f in DATA["edges"]["features"]:
        p=f["properties"]; eid=p["id"]
        if eid==8:
            continue
        points=f["geometry"]["coordinates"]
        closed=p["one_way"]=="N"
        svg.append(line(points,C["edge_case_dark"] if dark else C["edge_case"],14))
        svg.append(line(points,(C["closed_dark"] if dark else CORAL) if closed else (C["edge_dark"] if dark else C["edge"]),4.5,'stroke-dasharray="8 8"' if closed else ""))
        if eid in active:
            order=next((s["geometry"]["coordinates"] for s in path["steps"] if s["edge_id"]==eid),points) if path else points
            if reach and eid==5:
                order=list(reversed(points))
            svg.append(line(order,color,7))
            svg.append(arrow(order,color))
        elif p["one_way"] in {"FT","TF"}:
            svg.append(arrow(points if p["one_way"]=="FT" else list(reversed(points)),C["dark_muted"] if dark else C["ink"]))
        x1,y1=xy(points[0]);x2,y2=xy(points[-1]);dx,dy=offsets[eid];x=(x1+x2)/2+dx;y=(y1+y2)/2+dy
        label_color = (C["closed_dark"] if closed else C["dark_muted"]) if dark else (CORAL if closed else C["muted"])
        svg.append(f'<rect x="{x-15:.2f}" y="{y-12:.2f}" width="30" height="24" rx="3" fill="{background if dark else "white"}"/><text x="{x:.2f}" y="{y+5:.2f}" text-anchor="middle" fill="{label_color}" font-size="14" font-family="Consolas,monospace">{eid:02}</text>')
    for label,pt in nodes.items():
        if label in {"G","H"}:
            continue
        x,y=xy(pt); selected=label in selected_nodes
        fill=color if selected and (path or reach) else (background if dark else "white")
        stroke=color if selected else C["edge"]
        if (path and label == path["start_label"]) or (reach and label == "A"):
            svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="25" fill="none" stroke="{color}" stroke-width="1.5"/>')
        svg.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="18" fill="{fill}" stroke="{stroke}" stroke-width="3"/><text x="{x:.2f}" y="{y+6:.2f}" text-anchor="middle" font-family="Segoe UI,Arial,sans-serif" font-size="18" font-weight="700" fill="{("#FFFFFF" if dark else NAVY) if not (path or reach) or not selected else "white"}">{label}</text>')
    if inset:
        inset_bg, inset_text = (C["dark_elevated"], "#FFFFFF") if dark else ("white", NAVY)
        inset_edge = C["edge_dark"] if dark else C["edge"]
        svg.append(f'<rect x="18" y="18" width="200" height="132" rx="3" fill="{inset_bg}"/><text x="35" y="44" font-size="14" font-weight="600" fill="{inset_text}">Separate component</text><line x1="58" y1="80" x2="174" y2="80" stroke="{inset_edge}" stroke-width="5"/>')
        for lab,x in (("G",58),("H",174)):
            svg.append(f'<circle cx="{x}" cy="80" r="16" fill="{inset_bg}" stroke="{inset_edge}" stroke-width="2.5"/><text x="{x}" y="86" text-anchor="middle" font-size="17" font-weight="650" fill="{inset_text}">{lab}</text>')
        svg.append(f'<text x="35" y="127" font-size="12" fill="{C["dark_muted"] if dark else C["muted"]}">Edge 08 · inset, separate scale</text>')
    svg.append('</svg>')
    return "".join(svg)


def wrap(number, title, content, hero=False, subtitle="", source="Synthetic database export · Modeled base travel times"):
    sections = ["Network construction", "Directed routing", "Time-based reachability", "Traffic observations", "Validation record"]
    ratio = DATA["routes"]["return"]["total_seconds"] / DATA["routes"]["forward"]["total_seconds"]
    comparison = f'<aside class="comparison-stat"><b>{ratio:.2f}<span>×</span></b><p>return time<br>vs outward</p></aside>' if number == 2 else ""
    heading = "" if hero else f'<div class="heading"><div><div class="eyebrow">{sections[number-1]}</div><h1>{title}</h1><p class="subtitle">{subtitle}</p></div>{comparison}</div>'
    return f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=1600"><title>{escape(title)}</title><link rel="stylesheet" href="../palette.css"><link rel="stylesheet" href="../screenshots.css"></head><body><main class="frame page-{number} {"hero" if hero else ""}"><header><div class="brand">NETWORK <b>ATLAS</b><span>PostgreSQL / PostGIS / pgRouting</span></div><div class="meta"><span class="tag">Synthetic demonstration</span><span class="folio">{number:02} <i>/ 05</i></span></div></header>{heading}<div class="content">{content}</div><footer><span>{source}</span><span>SPATIAL ENGINEERING <b>{number:02}</b></span></footer></main></body></html>'''


def build():
    (OUT/"pages").mkdir(parents=True, exist_ok=True)
    variables = "\n".join(f'  --{name.replace("_", "-")}: {value};' for name, value in C.items())
    (OUT/"palette.css").write_text(f"/* Generated from palette.json. */\n:root {{\n{variables}\n}}\n", encoding="utf-8", newline="\n")
    counts = DATA["counts"]
    pages = {}
    pages["01-network-overview"] = wrap(1, "From roads to routes.", f'''
    <div class="hero-grid">
      <section class="hero-copy">
        <div class="eyebrow">01 / Network construction</div>
        <h1>From roads<br>to <em class="accent">routes.</em></h1>
        <p class="hero-description">A directed road network built in PostgreSQL, with explicit connectivity and travel-time costs.</p>
        <div class="metrics">{metric(counts['edges'], 'Road segments')}{metric(counts['vertices'], 'Vertices')}{metric(counts['connected_components'], 'Components')}</div>
        <div class="process-summary"><span class="label">GEOMETRY → CONNECTIVITY → ANALYSIS</span><p>Normalize roads. Build vertices.<br>Assign costs. Query the graph.</p></div>
        <div class="techline">EPSG:4326 <span>Meters</span><span>Seconds</span></div>
      </section>
      <section class="map-board">
        <div class="board-heading"><div><div class="eyebrow">01 / TOPOLOGY</div><h2>Connectivity, made explicit.</h2></div><span class="board-label">8 EDGES · 8 VERTICES</span></div>
        {network_svg(830,500,inset=True)}
        <div class="legend"><span><i class="swatch"></i>Road edge</span><span><i class="swatch closed"></i>Closed edge</span><span>Arrow = one-way travel</span></div>
        <div class="map-facts"><div><b>02</b><span>One-way edges</span></div><div><b>01</b><span>Closed edge</span></div><div><b>36 <small>km/h</small></b><span>Declared speed</span></div></div>
      </section>
    </div>''', hero=True)

    def route_card(key, label):
        r = DATA["routes"][key]
        cls = "return-route" if key == "return" else ""
        chips = '<span class="arrow-text">→</span>'.join(f'<span class="edge-chip">{v:02}</span>' for v in r["edge_ids"])
        explanation = "One-way edge 02 permits the direct path." if key == "forward" else "The return uses the perimeter because edge 02 is one-way."
        return f'''<section class="route-panel {cls}"><div class="route-head"><span class="eyebrow">{label}</span><h2>{r['start_label']} <span>→</span> {r['end_label']}</h2></div><div class="route-body"><div class="route-stats"><span class="label">TRAVEL TIME</span><div class="route-value">{r['total_seconds']:.3f}<span>seconds</span></div><div class="route-distance"><b>{r['total_meters']:.3f}</b><span>meters</span></div><div class="route-order"><span class="label">EDGE SEQUENCE</span><div class="chips">{chips}</div></div></div>{network_svg(458,368,route=key)}</div><p class="route-explanation">{explanation}</p></section>'''
    pages["02-directed-routes"] = wrap(2, "Direction changes the journey.", f'''
      <div class="route-grid">{route_card("forward", "OUTWARD ROUTE")}{route_card("return", "RETURN ROUTE")}</div>
      <div class="method-line"><b>Directed Dijkstra</b><span>Origin marked with a double ring</span><span>Same speed model</span><span>One-way permissions enforced</span></div>
      ''', subtitle="Travel direction changes the available path and its modeled cost.")

    reached = DATA["reachable"]["nodes"]
    rows = "".join(f'''<div class="reach-row"><span class="node-key">{n["label"]}</span><div class="reach-bar"><div><span>{"Origin" if n["label"] == "A" else "Vertex " + n["label"]}</span><b>{n["travel_seconds"]:.3f} <small>s</small></b></div><span class="mini-track"><i style="width:{n["travel_seconds"]/20*100:.3f}%"></i></span></div></div>''' for n in reached)
    pages["03-time-budget"] = wrap(3, "A time budget. A reachable network.", f'''
      <div class="reach-grid">
        <section class="reach-map"><div class="section-head"><h2>Start at A</h2><span class="label">BASE TRAVEL-TIME MODEL</span></div>{network_svg(804,424,reach=True)}<div class="legend"><span><i class="node-swatch"></i>Within budget</span><span><i class="node-swatch hollow"></i>Beyond budget</span><span><i class="swatch closed"></i>Closed</span></div></section>
        <section class="reach-results"><div class="budget-summary"><div><b>20<span>s</span></b><span>Travel budget</span></div><div><b>{len(reached)}</b><span>Reachable vertices</span></div></div>
        <div class="budget-axis"><span>0</span><span>10</span><span>20 seconds</span></div><div class="reach-list">{rows}</div><div class="scope-note"><b>Reachable vertices, measured from A</b><p>Double ring = origin. The result contains nodes, without an area polygon or partial-edge coverage.</p></div></section>
      </div>''', subtitle="A 20-second query returns four vertices, including the origin.")

    flow_steps = "".join(f'''<div class="flow-step"><span class="step-num">{i:02}</span><div><h3>{a}</h3><p>{b}</p></div><span class="step-detail">{c}</span></div>''' for i,a,b,c in [
        (1, "Sample a road", "Select an along-line point.", "Spatial input"),
        (2, "Request observations", "Bound requests and retry failures.", "Controlled budget"),
        (3, "Validate the response", "Check field types and preserve units.", "Data integrity"),
        (4, "Commit the batch", "Store valid records in one transaction.", "Atomic writes")
    ])
    pages["04-traffic-observations"] = wrap(4, "From observation to stored record.", f'''
      <div class="traffic-grid">
        <section class="collection"><div class="section-head"><h2>Collection pipeline</h2><span class="label">PYTHON → POSTGRESQL</span></div><div class="flow">{flow_steps}</div><div class="collection-limits">{metric("10", "Default samples")}{metric("3", "Attempts / request")}{metric("15 min", "Freshness view")}</div></section>
        <section class="observation-board"><div class="eyebrow">SEPARATE OBSERVATION TABLES</div><div class="contract"><div class="contract-head"><h2>Flow</h2><code>routing.traffic_flow</code></div><dl><div><dt>Current speed</dt><dd>km/h</dd></div><div><dt>Closure status</dt><dd>boolean</dd></div><div><dt>Road class</dt><dd>frc</dd></div><div><dt>Sample time</dt><dd>timestamp</dd></div></dl></div><div class="contract"><div class="contract-head"><h2>Incidents</h2><code>routing.traffic_incidents</code></div><dl><div><dt>Identifier + geometry</dt><dd>text / EPSG:4326</dd></div><div><dt>Delay duration</dt><dd>seconds</dd></div><div><dt>Delay severity</dt><dd>category</dd></div></dl></div><p class="dark-note">Road matching and traffic-adjusted route costs remain future work.</p></section>
      </div><div class="method-line"><b>Preview by default</b><span>Collection requires explicit execution.</span><span>No live vendor responses are shown.</span></div>
      ''', subtitle="Validated flow and incident records remain separate from routing costs.", source="Source: flow.py + traffic_schema.sql · Collection design")

    validation = DATA["metadata"]["recorded_validation"]
    tests = validation["mocked_python_tests_passed"]
    checks = [
        ("Direction rules", "One-way travel and closed edges"),
        ("Route output", "Ordered geometry and consistent units"),
        ("Input protection", "Invalid inputs and stale graphs"),
        ("Observation storage", "Database writes and rollback"),
        ("Concurrent access", "Reader consistency during rebuild"),
    ]
    check_rows = "".join(f'<div class="check-row"><div><h3>{a}</h3><p>{b}</p></div><span class="pass">PASSED</span></div>' for a,b in checks)
    versions = "".join(f'<div><span>{escape(k)}</span><b>{escape(v)}</b></div>' for k,v in DATA["versions"].items())
    pages["05-validation-evidence"] = wrap(5, "A network backed by checks.", f'''
      <div class="validation-grid">
        <section class="test-board"><div class="eyebrow">RECORDED LOCAL VALIDATION</div><div class="test-stat">{tests}<span>Python tests passed</span></div><p>Mocked HTTP covers collection<br>behavior and failure handling.</p><div class="test-rule"><span>SQL assertions</span><b>Passed</b></div><div class="test-rule"><span>Database integration</span><b>Passed</b></div><div class="record-date">06 OCT 2026 <span>Windows · Synthetic fixtures</span></div></section>
        <section class="verified-behavior"><div class="section-head"><h2>Verified behavior</h2><span class="label">LOCAL RESULTS</span></div>{check_rows}<div class="version-grid">{versions}</div></section>
      </div><div class="evidence-scope"><b>Evidence scope</b><p>Local synthetic validation. Real-road accuracy, live traffic matching, and hosted deployment are not established.</p></div>
      ''', subtitle="Tests cover routing behavior, data integrity, and predictable failure modes.", source="Source: VALIDATION.md + tests · Recorded 06 October 2026")

    for name, html in pages.items():
        (OUT/"pages"/f"{name}.html").write_text(html, encoding="utf-8", newline="\n")
    print(f"Built {len(pages)} portfolio presentation pages from synthetic database evidence.")


if __name__ == "__main__":
    build()
