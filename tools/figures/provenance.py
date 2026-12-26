# Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
# SPDX-License-Identifier: BSD-2-Clause
"""Write portfolio-screenshots/provenance.json for the current figure set.

Records, for every figure in captions.json, the PNG's pixel size and SHA-256,
the SHA-256 of the numbers it displays (figure-data/<name>.json) and of the
script that drew it, plus the data snapshots and software versions they came
from. Run after rendering; it reads the database only for version strings.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import kit

ROOT = kit.ROOT
GALLERY = ROOT / "portfolio-screenshots"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    captions = json.loads((GALLERY / "captions.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "data/osm/dallas/manifest.json").read_text(encoding="utf-8"))
    stations = ROOT / "data/dallas-open-data/fire_stations.geojson"
    conn = kit.connect()
    with conn.cursor() as cur:
        cur.execute("""SELECT current_setting('server_version'),
                              (SELECT extversion FROM pg_extension WHERE extname='postgis'),
                              (SELECT extversion FROM pg_extension WHERE extname='pgrouting'),
                              (SELECT road_count FROM routing.network_state WHERE singleton),
                              obj_description('ref.fire_stations'::regclass)""")
        postgres, postgis, pgrouting, roads, stations_comment = cur.fetchone()
    conn.close()
    figures = []
    for image in captions["images"]:
        png = GALLERY / image["file"]
        name = png.stem
        data = png.read_bytes()
        record = {
            "file": image["file"],
            "width": int.from_bytes(data[16:20], "big"),
            "height": int.from_bytes(data[20:24], "big"),
            "png_sha256": sha256(png),
            "figure_data_sha256": sha256(GALLERY / "figure-data" / f"{name}.json"),
        }
        script = ROOT / "tools" / "figures" / f"{name}.py"
        if not script.exists():
            raise SystemExit(f"Missing figure script {script.relative_to(ROOT)}")
        record["script"] = script.relative_to(ROOT).as_posix()
        record["script_sha256"] = sha256(script)
        figures.append(record)
    provenance = {
        "title": "Road network portfolio figures, Dallas, Texas",
        "credit": kit.credits.CONTENT_CREDIT,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "render": {"css_viewport": [kit.WIDTH, kit.HEIGHT], "device_scale_factor": kit.SCALE,
                   "browser": "headless Google Chrome", "fonts": "Segoe UI (system)", "network_requests": "none"},
        "data": {
            "roads": {"source": manifest["source"], "license": manifest["license"], "osm_base": manifest["osm_base"],
                      "pbf_sha256": manifest["pbf_sha256"], "extract_bbox_s_w_n_e": manifest["extract_bbox"],
                      "routing_roads": roads},
            # Source and download date as tools/load_fire_stations.py recorded them in the table comment.
            "fire_stations": {"source_and_download": stations_comment,
                              "sha256": sha256(stations) if stations.exists() else None,
                              "used": "59 numbered stations; the training academy (TR) excluded"},
        },
        "software": {"PostgreSQL": postgres, "PostGIS": postgis, "pgRouting": pgrouting},
        "kit": {"tools/figures/kit.py": sha256(ROOT / "tools/figures/kit.py"),
                "tools/figures/style.css": sha256(ROOT / "tools/figures/style.css")},
        "figures": figures,
    }
    (GALLERY / "provenance.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote provenance for {len(figures)} figures")


if __name__ == "__main__":
    main()
