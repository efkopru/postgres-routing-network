# Portfolio figures from the Dallas network

Each script in this folder renders one 2400 × 1350 PNG from the Dallas OpenStreetMap network loaded by `tools/import_osm_roads.py`. Map layers are written by PostGIS (`ST_AsSVG` after projecting to UTM zone 14N and scaling to pixels), laid out in HTML, and captured with headless Chrome at a 1.5 device scale.

| File | Role |
| --- | --- |
| `../credits.py`, `../credit.xmp` | The author, the notice and the license that the footers, the files' own fields and the numbers' `credit` entry take |
| `kit.py` | Database connection, map framing (`Frame`), SVG layers from SQL (`path_layer`), scale bar, page templates, rendering and size check (`render`), the validated `PALETTE` |
| `style.css` | Shared frame: header, map panel, side panel, legend, callouts, footer |
| `0N-*.py` | One figure each; every displayed number is queried at render time and written to `portfolio-screenshots/figure-data/<name>.json` |
| `build_gallery.py` | Rebuilds the local review gallery `portfolio-screenshots/index.html` from `captions.json` |
| `provenance.py` | Writes `portfolio-screenshots/provenance.json`: PNG, figure-data and script hashes, the data snapshots and software versions |

## Rebuild

Use an isolated database that holds the imported Dallas extract and, for figure 05, the fire stations loaded with `tools/load_fire_stations.py` (see the [DETAILS.md](../../DETAILS.md#real-roads-dallas-from-openstreetmap) section *Real roads: Dallas from OpenStreetMap*):

```powershell
$env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
Get-ChildItem tools\figures\0?-*.py | ForEach-Object { .\.venv\Scripts\python.exe $_.FullName --refresh }
.\.venv\Scripts\python.exe tools\figures\build_gallery.py
.\.venv\Scripts\python.exe tools\figures\provenance.py
```

Chrome is expected at its default Windows location; set `CHROME_PATH` for another Chromium build. No web fonts, map tiles or network requests are used; text is set in Segoe UI.

## Conventions

- Titles state the finding the figure supports; subtitles say how to read it. Times are modeled free-flow times and are labeled as such.
- Measurements are shown in US customary units: road length in miles, block-scale lengths in feet, speeds in mph. PostGIS computes in meters and seconds; the scripts convert only for display (`kit.miles`, `kit.feet`, `kit.mph`) and keep the unrounded meters next to each shown value in `figure-data/<name>.json` under `display_units`. A shown difference is the difference of the shown values, so readers can check it.
- Colors come only from `PALETTE`: blue and orange for a two-way comparison, the four-step blue ramp for drive-time bands (darker is nearer), red only for a closed road. The pairs and the ramp were checked for color-vision deficiency separation and surface contrast.
- Every map carries a scale bar and the OpenStreetMap attribution; the footer repeats the data source, snapshot date and cost assumptions and ends with the author's credit.
- `kit.render` writes the author, the copyright notice, the license and the title into the PNG as text fields and as an XMP packet, the block that picture software and search engines read. The pixels stay as Chrome drew them.
- Road data © OpenStreetMap contributors, available under the Open Database License. The figures are produced works, © 2026 Esad Kopru, CC BY 4.0 ([CREDITS.md](../../CREDITS.md)); the extracted database itself stays local (`data/`, ignored by Git).

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](../../CREDITS.md).
