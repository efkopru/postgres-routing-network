# Validation record

Four local runs and a hosted database run are recorded here. On December 25, 2026 a local run checked the author's credit on every page, document and file. On December 24, 2026 the hosted run tested the SQL on two versions of the database software, and a local run checked the report, its graphs and the map's time limit; the December 7, 2026 local run added the OpenStreetMap import, partial-edge reach and the Dallas figures; the October 6, 2026 local run validated the synthetic fixture and the collector. The local runs used an isolated temporary PostgreSQL cluster on Windows. No existing operational database or TomTom account was used.

## December 25, 2026: credit and reuse terms

The credit of the author, Esad Kopru, was added to every page, figure, document, data file and code file, with the terms in [CREDITS.md](CREDITS.md). The checks ran locally on Windows 11 with Python 3.11.6, Node.js 24.15.0 and Google Chrome 159, against the Dallas database of December 7, whose stored network was only read.

| Check | Result |
| --- | --- |
| Python tests | 186 passed: the 176 earlier tests and 10 for the credit (`tests/test_credits.py`). In throwaway copies the credit was taken out or changed in 13 places, one at a time; the new tests noticed each one |
| Code files | 46 files got the copyright notice as a comment. The parsed Python code was the same before and after; the SQL files, the SQL tests and the integration check ran on a new local database with the synthetic roads |
| Figures | Drawn again with the credit in the footer. Every recorded number is the same as before. Compared pixel by pixel, two figures differ only in the footer; the other four also differ in the map's antialiasing, by at most 13 of 255 steps |
| Map data (`export_map_data.py --reuse-routing`) | 94 of 94 checks passed; apart from the notice in each header, the author in `credits` and the time stamps, the four files hold the same records as before |
| Map in the browser (`check_page.mjs`) | 179 checks passed. New ones: the author under the title and beside the reuse terms, and at 390 and 320 px a credit line that leaves the scale bar free. The scale bar had stood under that line on narrow screens since the map was published; it now moves above it as intended |
| Report in the browser (`check_report.mjs`) | 53 checks passed on the local copy and 53 on the published copy over a local web server, three of them new: the author under the title, under each graph, with the terms and at the end |
| PDF (`print_report.mjs`) | 13 pages; every page was looked at. The author, the copyright notice and the license stand in its properties, and the notice at the foot of each page |

## December 24, 2026: hosted database checks

[GitHub Actions run 51683370349](https://github.com/efkopru/postgres-routing-network/actions/runs/51683370349) passed on December 24, 2026 (UTC) for commit `6473c7f04558ac167d9ea71135822717708bbdf6`. Hosted runs first used a database that day: two containers on Ubuntu 24.04, each starting from an empty database.

| Component | Older setup | Current setup |
| --- | --- | --- |
| Image | `pgrouting/pgrouting:15-3.5-3.8.0` | `pgrouting/pgrouting:18-3.7-4.0.3` |
| PostgreSQL | 15.13 | 18.7 |
| PostGIS | 3.5.2 | 3.7.0 |
| pgRouting | 3.8.0 | 4.0.3 |

On both setups the schema and the synthetic fixture were installed, the four example query files ran, and `tests/test_network.sql` and `tests/check_database_integration.py` passed. The A-to-C route measured 613.2 feet (186.906 m) and took 18.691 seconds on both, the same as the local result below. The Python jobs of the same run passed the 154 Python tests and the dry run in all four combinations of Windows 2025 and Ubuntu 24.04 with Python 3.11 and 3.13.

These checks use only the eight-segment synthetic fixture: they do not load the Dallas network or measure speed. PostGIS 3.4, the lowest version the README names, was not run, because the oldest `pgrouting/pgrouting` image with pgRouting 3.8 has PostGIS 3.5.

## December 24, 2026: report, graphs and time limit

The report was published with four graphs and a PDF, and the interactive map got a time slider in each view. The checks ran locally on Windows 11 with Python 3.11.6, Node.js 24.15.0 and Google Chrome 159.0.8154.113, against the Dallas database of December 7 (PostgreSQL 18.4, PostGIS 3.6.2, pgRouting 4.0.1), whose stored network was only read.

| Check | Result |
| --- | --- |
| Map export (`export_map_data.py --reuse-routing`) | 94 of 94 checks passed; 21 of them are new and hold the curves of road length by time limit to the figures' recorded values. `context.json`, `network.json` and `reach.json` are byte for byte the files published on December 8; `meta.json` gained the curves |
| Curves against the database | At six limits that no figure records (0:45, 1:45, 3:15, 4:30, 5:45 and 7:15), fresh `routing.reachable_edges` calls from the City Hall node gave the curve's road length to the millimeter |
| Graph data (`export_graph_data.py`) | 15 totals compared with the figures' recorded values; the largest difference is 0.05 m (2 inches) |
| Map in the browser (`check_page.mjs`) | 174 checks passed, in three runs side by side. New ones: at seven limits per view, the slider, the sentence beside it, the legend and the map's filters agree with `meta.json`; the road drawn at five limits adds up to 99.67% to 99.78% of the curves in all three views (the drawn lines are simplified); a block crossed at 4:00 is colored up to the cut and bare past it; the slider works by key, pointer and button |
| Report in the browser (`check_report.mjs`) | 50 checks passed on the local copy and 50 on the published copy over a local web server, at 1440, 834 and 390 px: the graphs' lines and bars against their numbers, the labels, the tables, the reading line under the pointer and with the arrow keys, the PDF link, and the earlier checks of the figures, the embedded map, the appearance and the print styles |
| PDF (`print_report.mjs`) | 13 US Letter pages in landscape, printed from the published page. Every page was looked at. Its 19 bookmarks are the page's 19 headings, after a first version showed some of them doubled or with a space missing. No local path, local address or user name was found in it, its compressed parts included |
| Python tests | 176 passed: the 154 earlier tests, 8 for the curves and the time limit, and 14 for the graphs, the published report and its PDF |
| Hosted tests | [GitHub Actions run 51723805363](https://github.com/efkopru/postgres-routing-network/actions/runs/51723805363) passed on December 25, 2026 (UTC) for commit `f84305cd87d494b5dddeaffbe95e0ec4e04e6c08`: the 176 Python tests in all four combinations of Windows 2025 and Ubuntu 24.04 with Python 3.11 and 3.13, and the database checks above on both setups |
| Published pages | After that commit GitHub Pages served the map, its data, the report, its pictures and the PDF, 15 files, with status 200 and byte for byte equal to the committed copies. Opened in a browser there, the graphs' reading line, the jump from a graph to the map and the map's slider worked, and no console error was logged |

The PDF carries tags and a text for every figure and graph, but it was not tried with a screen reader or against an accessibility standard. Its figures are JPEG copies at the figures' full size.

## December 7, 2026: Dallas OpenStreetMap network

### Environment

| Component | Version |
| --- | --- |
| Python | 3.11.6 |
| PostgreSQL | 18.4 |
| PostGIS | 3.6.2 |
| pgRouting | 4.0.1 |
| osmium (pyosmium) | 4.3.2 |
| psycopg2-binary | 2.9.13 |
| Google Chrome (figure rendering, interactive map checks) | 158.0.8127.108 |
| Node.js (interactive map browser check) | 24.15.0 |
| Hardware | Intel Core i9-13905H (14 cores, 20 threads), 32 GB RAM, NVMe SSD, Windows 11 |

The cluster ran on port 5441 with local trust authentication, separate from any other PostgreSQL server on the machine, and was used only for the synthetic fixture (`routing_demo`) and the Dallas network (`routing_dallas`).

### Data

| Item | Record |
| --- | --- |
| Source | OpenStreetMap data, © OpenStreetMap contributors, Open Database License 1.0: Geofabrik `texas-261206.osm.pbf`, 730,276,575 bytes, downloaded over HTTPS; MD5 matched Geofabrik's published checksum |
| OSM snapshot | 2026-12-06T21:21:20Z |
| Extract | Bounding box of the City of Dallas boundary (Wikidata Q16557) plus about 1.2 miles (`--margin-m 2000`): S 32.59525, W -97.02186, N 33.0419, E -96.44225 |
| Fire stations (figure 05 only) | City of Dallas Open Data "Fire Stations" (dataset `aiuh-nfe2`, updated December 6, 2026): 60 points; 59 numbered stations used, the training academy left out |

The public Overpass servers were unavailable during this run (all requests rejected or failing), so `tools/fetch_osm.py` was not exercised end to end; `tools/extract_osm_pbf.py` produced the same file layout from the PBF.

### Results

| Check | Result |
| --- | --- |
| `python -m unittest discover -s tests -p "test_*.py" -v` | 36 tests passed: 21 collector tests and 15 importer tests |
| `tests/test_network.sql` | All assertions passed, including the new partial-edge block (two branches of 492 feet (exactly 150 m) at 22.4 mph (10 m/s), one-way and closed edges, multiple starts, edges reached from both ends, a degenerate piece shorter than 0.04 inch (1 mm)) |
| `tests/check_database_integration.py` | Passed on the synthetic fixture after the schema change |
| `python flow.py` | Dry run passed without database or API access |
| PBF extraction | 2 passes in 231 s: 114,100 road ways and 567,144 nodes kept; 0 ways without node locations |
| Import | 112,519 ways included (1,581 excluded for no car access) became 184,020 segments in 4.1 s; `routing.rebuild_network()` took 15.9 s; 32.2 s in total |
| Junction integrity | 133,497 vertices; 0 endpoint coordinates shared by different OSM nodes |
| Direction rules | 72,198 ways with a `oneway` tag, 90 roundabouts one-way by convention, 40,231 untagged two-way; 121 segments of reversible express lanes closed |
| Speed rules | 133 unit-less limits read as mph; 2 ways (0.7 miles of Greenville Avenue) with an implausible 5 mph tag replaced; 20 unparseable tags; untagged ramps 45 mph |

### Figures

All six figures were rendered on December 7, 2026, one after another on the otherwise idle cluster, from fresh queries (figures 05 and 06 reran their cached routing steps with `--refresh`). Every PNG is 2400 × 1350 pixels. Lengths are shown in miles (feet at block scale) and speeds in mph; each shown value is stored with its unrounded meters in `portfolio-screenshots/figure-data/`, and all 82 were recomputed after the final render.

| Figure | Recorded result |
| --- | --- |
| 01 Graph building | Beside Dallas City Hall, 87 OSM ways become 120 edges and 69 vertices; 13 crossings without a shared node, 5 of them with the I-30 main lanes, create 0 junctions. Edge 10011403002 (Cadiz St): 455 ft, 40 mph class default, 7.8 s, reverse cost −1; the trip back around the block is 1,133 ft and 21.2 s |
| 02 Network and costs | 5,229.8 miles of drivable road inside the city limits on 73,377 edges, counting each side of a divided road; speed source by length: posted 29.0%, class median 66.8%, ramp default 3.7%, Texas prima facie 0.5%; 99.6% of in-city length in the largest strongly connected component; 3,034 in-city crossings without a shared vertex, each with a bridge or tunnel tag |
| 03 One-way return | 1:58 and 1.27 miles out, 3:38 and 2.22 miles back (+99 s from unrounded times, +84%); 98% of the outbound on one-way streets; the two routes share no road |
| 04 Drive-time reach | 78.8, 354.7, 904.8 and 1,671.2 miles within 2, 4, 6 and 8 minutes of the node 403 ft from City Hall, 84.8 miles of it outside the city limits; counting whole edges only gives 1,633.9 miles at 8 minutes (2.2% less; 6.2% less at 2 minutes) |
| 05 Fire stations | 59 numbered stations snapped (median 143 ft; the farthest, station 51, 653 ft); one `routing.reachable_edges` call over 480 s took 155.9 s; 4,838.2 of 5,229.8 in-city miles (92.5%) lie within 4 minutes; 391.6 miles lie beyond, including 118.8 miles of freeway lanes, 14.1 of them reversible express lanes that stay closed |
| 06 Closure | The five open segments of I-35E's Trinity River bridges closed in a rolled-back transaction (the reversible express lanes are closed in both runs); `routing.rebuild_network()` took 15.0 s for 184,020 edges; City Hall to Tenth Street 3:41 → 4:35 (+54.7 s), 2.57 → 2.93 miles; return +36.8 s; 8-minute reach 1,671.2 → 1,511.8 miles (−159.4 miles, −9.5%), 98% of the loss south of the river; after the rollback the network state was current and the six direction codes unchanged |

`sql/dallas_examples.sql`, run read-only after the final render, reproduces the figure 03, 04 and 05 numbers: 118.4 s over 1.27 miles and 217.8 s over 2.22 miles; 78.8, 354.7, 904.8 and 1,671.2 miles; 4,838.2 of 5,229.8 miles, 92.5%.

Each figure's numbers were re-derived by an independent reviewer with separate SQL, and a design review checked readability, collisions, legends, scale bars and attribution. A second round re-verified figure 05 from its own routing call, reviewed the six figures as a set and audited every published claim; [design-qa.md](design-qa.md) records the findings and what changed.

### Interactive map

`tools/interactive_map/` turns the results of figures 04, 05 and 06 into a pan-and-zoom page that shows the modeled time of the road under the pointer. It is published with GitHub Pages at https://efkopru.github.io/postgres-routing-network/, from the page and its four data files in `docs/`, which `publish_pages.py` copies from the build. The local build is one file of 4.4 MB, `outputs/dallas-drive-time-map.html`, which stays in ignored `outputs/` and is rebuilt by `build_page.py`. Its basemaps (OpenFreeMap; USGS The National Map imagery) load from public hosts when it is opened. It was built on December 7, 2026; the checks below are those of December 8, before the [time limit](#december-24-2026-report-graphs-and-time-limit) was added.

| Check | Result |
| --- | --- |
| Export (`export_map_data.py`, full run, 211 s) | 73 of 73 checks passed: every number the page shows equals the figures' recorded value within 0.05 m or 0.05 s, and every shown string equals the figure's text. Four data files, 4,249,399 bytes; `context.json`, `network.json` and `reach.json` were byte-identical across four runs |
| Reach pieces against the database | A separate decoder compared the files with fresh `routing.reachable_edges` calls. All 31,473 City Hall pieces match piece for piece, and all 84,012 reached fire-station pieces lie inside the rows of a fresh call with the same times and the same nearest station (fractions within one stored step, times within 0.006 s). Recomputed from the stored fractions, the in-city total and the 4-minute total differ from figure 05 by 0.03 m and 0.76 m |
| Closure run | The 28,838 pieces of the closed run equal the rows the export saved. A shortest-time run written separately in Python on the `routing.edges` costs gave the same reach with and without the six segments (0.000 m from figure 06) and the same four trip times |
| Geometry and attributes | The simplified lines stay within 2.6 m of `routing.edges.geom` on 20,415 edges. Speeds, road classes, direction codes, bridge and tunnel flags and the in-city flag have 0 mismatches on all 184,020 edges; names differ only by the documented hyphen in `I-35E Express` and `I-30 TEXpress` (51 edges) |
| Tooltips under a real mouse pointer | 59 positions at street zoom and the same 59 at the opening zoom, in headless Chrome, repeated on the final build on each of the three basemaps against a fresh `routing.reachable_edges` call (equal to the rows the export saved) and the saved fire-station and closure rows. At street zoom the page picked the intended edge at all 59 positions, and street name, speed, nearest station and time matched the database (largest time difference 0.48 s, from rounding to the second; names differ only by the documented hyphen in `I-35E Express`). At the opening zoom every reading matched the database at the edge and position the page picked (largest time difference 0.50 s), which lay within 1.8 pixels of the pointer. The three basemaps gave identical tooltips |
| Browser check (`check_page.mjs`) | 161 checks passed on the final build: the three views, the panel numbers against `meta.json`, hover, tap and keyboard picks, the light and dark appearance with Auto, the three basemaps with their credit lines, the fallback to the page's own base map when the basemap host is blocked, the withdrawal of imagery that does not load, a time just past a limit where the colors change, an address hash that names no view, layouts at 1440, 390 and 375 px, and the page's messages when the map library, a data file or WebGL is missing or the browser cannot unpack the data |
| Python tests | 154 passed on Python 3.11.6: the 39 earlier tests, 102 for the map's export helpers, page source, build step and published copy, and 13 for the report page. The page and report tests also passed on Python 3.12 and 3.14 |
| Published map | On December 8, 2026 the repository was made public and GitHub Pages first built `docs/`. The page and its four data files were served with status 200 and were byte for byte equal to the committed copies. Opened in a browser, the map was ready in 1.8 s with its tile basemaps, loaded its map library through the integrity hashes, and logged no console message |

The tooltip readings were first taken before two rounds of changes and then repeated on the final build. The first round followed the review: labels move instead of being cut at the map's edge, the tooltip stands beside the road it describes, and a pointer on a freeway line at the opening zoom names the freeway (1,436 of 1,436 lane midpoints; 1,023 before). The second added the appearance switch, the basemaps and the new colors. A last change makes a time just past a limit where the colors change read one second past it (4:01, not 4:00), so a tooltip never contradicts the color of the road under it.

Known limits of the page. At the opening zoom a local street within about a pixel of a larger road's line is named as the larger road (376 of 1,450 local-street midpoints) until the map is zoomed in. The 84.8 miles of the 8-minute reach outside the city limits follow figure 04's rule; figure 05's in-city intervals give 84.7 miles, and the difference is 713 feet on roads that run along the city limit line.

### Defect found and fixed

On the full network, a budget that ran out a hair past a junction produced a cut piece so short that `ST_LineSubstring` returned a point, and `routing.reachable_edges` failed on its typed `LineString` result. Pieces shorter than 0.04 inch (1 mm) are now omitted, and `tests/test_network.sql` reproduces the case on the synthetic fixture.

### Hosted Python checks

A GitHub Actions run passed on December 8, 2026 (UTC) for the version GitHub Pages first published. All four combinations of Windows 2025 and Ubuntu 24.04 with Python 3.11 and 3.13 passed the 154 Python tests (21 collector, 15 importer, 3 fire-station loader, 58 map export, 44 map page, build and published-copy tests, and 13 report tests) and the default collector dry run. The runs for the six earlier December commits passed in the same four combinations, as the suite grew from 39 to 148 tests.

These runs covered only the Python tests and the dry run: they connected to no database and opened no browser. The Dallas results, the figures and the map's browser check (`check_page.mjs`) rest on the local runs recorded above.

### Limits of this evidence

The Dallas results come from modeled free-flow costs on OpenStreetMap data. They were not compared with measured travel times, and the OSM tags were not audited against an authoritative road inventory. The [hosted database checks](#december-24-2026-hosted-database-checks) cover the synthetic fixture only, not the Dallas network.

## October 6, 2026: synthetic fixture and collector

Executed October 6, 2026 on Windows using an isolated temporary PostgreSQL cluster and wholly synthetic data. No existing operational database or TomTom account was used.

### Observed environment

| Component | Version |
| --- | --- |
| Python | 3.11.6 |
| PostgreSQL | 18.4 |
| PostGIS | 3.6.2 |
| pgRouting | 4.0.1 |
| psycopg2-binary | 2.9.13 |
| requests | 2.34.2 |
| python-dotenv | 1.2.4 |

Dependency ranges are in `requirements.txt`; this record identifies the versions used for this run, not a cross-platform lockfile. pgRouting 3.8 was not executed in this run; the [hosted run of December 24, 2026](#december-24-2026-hosted-database-checks) covers it.

### Results

| Check | Result |
| --- | --- |
| `python -m unittest discover -s tests -p "test_*.py" -v` | 21 mocked tests passed |
| `python flow.py` | Dry run passed without database or API access |
| Schema installation and reinstallation | Passed on the same schema version |
| Synthetic fixture and repeated graph rebuild | Passed |
| `tests/test_network.sql` | All assertions passed; mutations rolled back |
| `find_shortest_path.sql` | Forward and directed return examples executed |
| `sql/reachable_nodes.sql` | Four expected vertices returned for 20 seconds |
| `sql/network_diagnostics.sql` | Eight edges, one closed edge, two one-way edges, two connected components |
| `tests/check_database_integration.py` | Older reader snapshot preserved through rebuild; actual observation writes and rollback passed |
| Source-package audit | Six preserved originals match their SHA-256 hashes; relative documentation links resolve; formatting and common credential-pattern checks passed |

The SQL checks cover cost units, forward/reverse permissions, closures, unreachable and same-vertex trips, geometry order and orientation, invalid inputs, off-network snapping, stale builds, speed changes, freshness filtering, and rejected empty-input rebuilds. Assertions are explicitly enabled during that script.

The real-database Python check verifies the sampling query, SQL parameter compatibility, incident geometry and delay fields, protection against older observations, and rollback of both observation types after an invalid incident. It also opens two sessions to test a repeatable-read route across a concurrent rebuild.

### Demonstration results

On the synthetic fixture, the A-to-C route uses edges `[1, 2]`, measures approximately **613.2 feet (186.906 m)**, and costs **18.691 seconds** at 22.4 mph (36 km/h). The reverse trip uses `[3, 4, 5]` and costs approximately **40.871 seconds** because edge 2 permits travel only in its forward direction. These are fixture expectations, not real-world travel-time estimates.

### Hosted Python checks

A GitHub Actions run passed on October 7, 2026 (UTC) for the project's first commit. All four combinations of Windows 2025 and Ubuntu 24.04 with Python 3.11 and 3.13 passed the 21 mocked Python tests and the default collector dry run.

These hosted jobs did not connect to a database or call TomTom. Until the [hosted run of December 24, 2026](#december-24-2026-hosted-database-checks), database integration evidence was limited to the local Windows environment recorded above.

### Limits of the evidence

No live API response, real-road import, real-world route accuracy, traffic matching, polygon isochrone, large-network performance, or hosted deployment was validated. Hosted Python results do not establish Linux database compatibility or compatibility with other database versions.

The temporary cluster was stopped after validation; it and local logs are excluded from publication. No original operational dataset was modified. The credential-pattern check is limited to common key formats and is not a comprehensive secret detector.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
