# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Download a drivable OpenStreetMap road extract for one city from Overpass.

The default target is the City of Dallas, Texas (Wikidata Q16557). Raw
responses are written under data/osm/<name>/ (ignored by Git) together with a
manifest that records every query, the OSM snapshot timestamp, byte sizes and
SHA-256 hashes. OpenStreetMap data is (c) OpenStreetMap contributors and is
available under the Open Database License (ODbL); keep that attribution with
anything derived from these files.

Requests are tiled and retried with exponential backoff because the public
Overpass service rejects work when it is busy. The script never sends
credentials or personal details; it identifies itself with a generic agent.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import time

import requests

ENDPOINT = "https://overpass-api.de/api/interpreter"
USER_AGENT = "routing-network-portfolio/1.0 (one-off city extract)"
RETRY_STATUS = {429, 500, 502, 503, 504}
# Drivable public-road classes. Service roads (parking aisles, driveways,
# alleys, drive-throughs), tracks, paths and unclassified "road" are excluded.
DRIVE_CLASSES = (
    "motorway|motorway_link|trunk|trunk_link|primary|primary_link|"
    "secondary|secondary_link|tertiary|tertiary_link|unclassified|"
    "residential|living_street"
)


def post(query: str, *, endpoint: str, max_wait: float, log) -> bytes:
    """POST one Overpass query, retrying busy-server responses with backoff."""
    delay, waited = 30.0, 0.0
    while True:
        try:
            response = requests.post(
                endpoint, data={"data": query}, timeout=900,
                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"},
            )
            body = response.content
            if response.status_code == 200:
                try:
                    payload = json.loads(body)
                except ValueError:
                    # Busy or faulty workers can answer 200 with an HTML error page.
                    if b"runtime error" in body or b"rate_limited" in body or b"Dispatcher" in body:
                        payload = None
                    else:
                        raise RuntimeError("Overpass returned a non-JSON response") from None
                if payload is not None:
                    remark = payload.get("remark", "")
                    if "runtime error" in remark.lower():
                        if "timeout" in remark.lower() or "out of memory" in remark.lower():
                            raise RuntimeError("Overpass query too large: " + remark[:300])
                        raise RuntimeError("Overpass runtime error: " + remark[:300])
                    return body
                reason = "server-side error page"
            elif response.status_code not in RETRY_STATUS:
                raise RuntimeError(f"Overpass returned HTTP {response.status_code}")
            else:
                reason = f"HTTP {response.status_code}"
        except (requests.ConnectionError, requests.Timeout) as exc:
            reason = type(exc).__name__
        if waited + delay > max_wait:
            raise RuntimeError(f"Overpass still unavailable after {waited:.0f} s ({reason})")
        log(f"  busy ({reason}); retrying in {delay:.0f} s")
        time.sleep(delay)
        waited += delay
        delay = min(delay * 2, 300.0)


def bbox_of_geometry(elements) -> tuple[float, float, float, float]:
    lats, lons = [], []
    for element in elements:
        for member in element.get("members", []):
            for point in member.get("geometry", []) or []:
                lats.append(point["lat"])
                lons.append(point["lon"])
    if not lats:
        raise RuntimeError("Boundary response contained no geometry")
    return min(lats), min(lons), max(lats), max(lons)


def expand(bbox, margin_m: float):
    south, west, north, east = bbox
    dlat = margin_m / 111_320.0
    dlon = margin_m / (111_320.0 * math.cos(math.radians((south + north) / 2)))
    return round(south - dlat, 5), round(west - dlon, 5), round(north + dlat, 5), round(east + dlon, 5)


def tiles(bbox, rows: int, cols: int):
    south, west, north, east = bbox
    for r in range(rows):
        for c in range(cols):
            yield (r, c), (
                round(south + (north - south) * r / rows, 5),
                round(west + (east - west) * c / cols, 5),
                round(south + (north - south) * (r + 1) / rows, 5),
                round(west + (east - west) * (c + 1) / cols, 5),
            )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default="dallas")
    parser.add_argument("--wikidata", default="Q16557", help="Wikidata ID of the city boundary")
    parser.add_argument("--margin-m", type=float, default=2000.0)
    parser.add_argument("--grid", type=int, default=3, help="Road tiles per axis")
    parser.add_argument("--max-wait", type=float, default=3600.0, help="Seconds of backoff per query")
    parser.add_argument("--out", type=Path, default=Path("data/osm"))
    parser.add_argument("--endpoint", default=ENDPOINT,
                        help="Overpass interpreter URL (another public instance if the default is busy)")
    args = parser.parse_args()
    if not args.endpoint.startswith("https://") or not args.endpoint.endswith("/api/interpreter"):
        raise SystemExit("Use an HTTPS Overpass interpreter URL ending in /api/interpreter.")

    out = args.out / args.name
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {
        "source": "OpenStreetMap via Overpass API",
        "license": "ODbL 1.0; (c) OpenStreetMap contributors",
        "files": {},
    }

    def log(message: str) -> None:
        print(message, flush=True)

    def fetch(name: str, query: str) -> dict:
        path = out / f"{name}.json"
        if path.exists() and name in manifest["files"]:
            log(f"{name}: kept existing download")
            return json.loads(path.read_bytes())
        log(f"{name}: requesting")
        started = time.monotonic()
        body = post(query, endpoint=args.endpoint, max_wait=args.max_wait, log=log)
        payload = json.loads(body)
        path.write_bytes(body)
        manifest["files"][name] = {
            "file": path.name,
            "endpoint": args.endpoint,
            "query": query,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "elements": len(payload.get("elements", [])),
            "osm_base": payload.get("osm3s", {}).get("timestamp_osm_base"),
            "downloaded_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "seconds": round(time.monotonic() - started, 1),
        }
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
        log(f"{name}: {len(body) / 1e6:.1f} MB, {manifest['files'][name]['elements']} elements")
        return payload

    boundary = fetch("boundary", (
        "[out:json][timeout:180];\n"
        f'rel["boundary"="administrative"]["wikidata"="{args.wikidata}"];\n'
        "out geom;"
    ))
    city_bbox = bbox_of_geometry(boundary["elements"])
    bbox = expand(city_bbox, args.margin_m)
    manifest["city_bbox"] = city_bbox
    manifest["extract_bbox"] = bbox
    manifest["margin_m"] = args.margin_m
    bbox_text = ",".join(str(v) for v in bbox)
    log(f"extract bbox (S,W,N,E): {bbox_text}")

    fetch("municipalities", (
        f"[out:json][timeout:300][bbox:{bbox_text}];\n"
        'rel["boundary"="administrative"]["admin_level"="8"];\n'
        "out geom;"
    ))
    for (r, c), tile in tiles(bbox, args.grid, args.grid):
        tile_text = ",".join(str(v) for v in tile)
        fetch(f"roads_r{r}c{c}", (
            f"[out:json][timeout:900][maxsize:1073741824][bbox:{tile_text}];\n"
            f'way["highway"~"^({DRIVE_CLASSES})$"];\n'
            "out body qt;\n>;\nout skel qt;"
        ))
    fetch("places", (
        f"[out:json][timeout:300][bbox:{bbox_text}];\n"
        "(\n"
        '  nwr["amenity"~"^(fire_station|townhall|hospital)$"];\n'
        '  nwr["aeroway"="aerodrome"];\n'
        '  node["place"~"^(suburb|neighbourhood|quarter)$"];\n'
        ");\n"
        "out center tags;"
    ))
    fetch("water", (
        f"[out:json][timeout:300][bbox:{bbox_text}];\n"
        "(\n"
        '  way["natural"="water"]["name"];\n'
        '  rel["natural"="water"]["name"];\n'
        '  way["waterway"="river"];\n'
        ");\n"
        "out geom;"
    ))
    manifest["completed_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", "utf-8")
    total = sum(item["bytes"] for item in manifest["files"].values())
    log(f"done: {len(manifest['files'])} files, {total / 1e6:.1f} MB in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
