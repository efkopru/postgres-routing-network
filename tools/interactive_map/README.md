# Interactive Dallas drive-time map

Data and tools for a pan-and-zoom map of the Dallas network with three views that repeat figures 04, 05 and 06: road reached within 8 modeled minutes of City Hall, in-city road within 4 modeled minutes of the nearest of 59 fire stations, and the reach lost when I-35E's Trinity River bridges are closed. A time slider in each view shows the result at any limit up to 8 minutes. All times are modeled free-flow times from posted or class-default speeds, with no traffic, signals or turn delays; the fire-station view is road length within a drive time, not response time or service coverage.

| Path | Role |
| --- | --- |
| `tools/interactive_map/export_map_data.py` | Reads the Dallas database and writes the four data files, after checking every displayed number against the figures |
| `tools/interactive_map/page/index.html` | The page source: one HTML document with inline CSS and JavaScript and no data |
| `tools/interactive_map/build_page.py` | Copies the page next to the data and writes the single-file variant |
| `tools/interactive_map/publish_pages.py` | Copies the page and its four data files into `docs/`, which GitHub Pages publishes |
| `tools/interactive_map/check_page.mjs` | Opens the built page in headless Chrome, checks it and saves screenshots (Node, no dependencies) |
| `tools/interactive_map/README.md` | This file: rebuild commands, the data format, the page (appearance, basemaps, colors) and its checks, licensing |
| `tests/test_interactive_map.py` | Unit tests of the exporter's helpers and of its agreement with the figure scripts (no database) |
| `tests/test_interactive_map_page.py` | Unit tests of the page source and of the build step (no database, no browser) |
| `docs/` | The published map: `index.html`, `data/` and `.nojekyll`, served at https://efkopru.github.io/postgres-routing-network/ |
| `outputs/dallas-map/data/` | `meta.json`, `context.json`, `network.json`, `reach.json` (`outputs/` is ignored by Git) |
| `outputs/dallas-map/index.html` | The built page, next to `data/`; it fetches the four files by relative path |
| `outputs/dallas-drive-time-map.html` | The single-file variant: the same page with the four files inlined, opens from disk |
| `outputs/dallas-map/checks/` | Screenshots from the last run of `check_page.mjs` (not part of the page) |
| `data/interactive-cache/` | Routing rows saved by the last full export, for `--reuse-routing` (`data/` is ignored by Git) |

## Open the map

The published map is at https://efkopru.github.io/postgres-routing-network/: GitHub Pages serves `docs/` from `main`. The local builds:

- `outputs/dallas-drive-time-map.html` holds the page and its data in one file. It opens from disk: double-click it.
- `outputs/dallas-map/` is the same page with its data in four separate files, for a web server. To look at it locally:

```powershell
.\.venv\Scripts\python.exe -m http.server 8791 --bind 127.0.0.1 --directory outputs\dallas-map
```

  Then open `http://127.0.0.1:8791/`.

Both need an internet connection, because the page loads its map library, its typefaces and its basemaps from public hosts (see *Rebuild and check*). Without the basemap hosts the map still works: it draws its own roads, water and place names (see *Basemaps*).

## Rebuild the data

The exporter needs the isolated database that holds the imported Dallas extract and the fire stations (see *Real roads: Dallas from OpenStreetMap* in [DETAILS.md](../../DETAILS.md#real-roads-dallas-from-openstreetmap)), the extract's `data/osm/dallas/manifest.json`, and the figures' recorded numbers in `portfolio-screenshots/figure-data/`.

```powershell
$env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
.\.venv\Scripts\python.exe -B tools\interactive_map\export_map_data.py                  # recomputes everything, 3 to 4 minutes
.\.venv\Scripts\python.exe -B tools\interactive_map\export_map_data.py --reuse-routing  # reuses the saved routing rows, 10 to 30 seconds
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py"
```

A default run makes every routing call again: the closure scenario (baseline, close the bridges, `routing.rebuild_network()`, measure, roll back) and one `routing.reachable_edges` call from all 59 station vertices, which takes most of the time. It saves the returned rows in `data/interactive-cache/` and says so. `--reuse-routing` reads them back, but only while the stored network (`routing.network_state`), the six segments' direction codes and the start vertices are the ones the rows were computed on; otherwise it says why and recomputes. Geometry, in-city intervals, statistics and checks are always computed again. `--out <folder>` writes somewhere else.

Database use: the exporter creates session TEMP tables inside a transaction that it rolls back. The closure scenario is the only write. It follows figure 06's procedure in a connection of its own: the six segments get `one_way = 'N'`, the graph is rebuilt and measured, and the transaction is rolled back, never committed. Afterwards the exporter compares `routing.network_state`, the six `one_way` codes and the six edges' costs with their values from before, and prints them.

The same input gives the same `context.json`, `network.json` and `reach.json`, byte for byte; `meta.json` differs only in its time stamps and, after a fresh scenario run, the measured rebuild time.

### Checks before anything is written

The exporter reads the expected values from `portfolio-screenshots/figure-data/0N-*.json` and stops without writing a file if one differs by more than 0.05 m (2 inches) or 0.05 s, or if a displayed string differs at all:

| Figure | Compared |
| --- | --- |
| 04 | Road within 2, 4, 6 and 8 minutes of City Hall, on the bands and on the curve by time limit, the piece counts, the start node's distance from City Hall, the 8-minute reach outside the city limits |
| 05 | In-city total, road within and beyond 4 minutes, the share, the nine per-minute bars and the curve at every whole minute, freeway lanes beyond 4 minutes, closed express lanes, station count and median snap distance |
| 06 | The closed segment IDs, reach with the bridges open and closed, also as the ends of the two curves, the piece counts, road lost and its share south of the river, the trip both ways (seconds, and miles for the outbound trip) |

It also checks that the lost pieces add up to the open total minus the closed total (within 0.5 m, about 1.6 feet), that the in-city pieces add up to the in-city total, and that the geometry streams decode back to the lines they were built from. Each check is printed with both values. The SQL that these numbers depend on is copied from the figure scripts; `tests/test_interactive_map.py` fails when a copy and its original differ.

## Data format

Four UTF-8 files with LF line ends. Each is one JSON array written with **one record per line**: the first line is `[`, the last is `]`, and every line between holds one record (followed by a comma, except the last). The whole file parses with `JSON.parse`. The first record of every file is a header with `"format": 1`, the file's short name in `"file"`, counts or the list of record names, and in `"credit"` the notice that a copy of the file has to keep.

PostGIS measures in meters and seconds. Fields named `meters` and `seconds` hold those values rounded to 0.001; every string for display is next to them in `shown`. Positions are longitude and latitude in degrees (EPSG:4326).

### Edges and positions along them

- An **edge** is one row of `routing.edges` (one segment of an OpenStreetMap way between two junctions). All 184,020 are exported. Their order in every array is ascending `id`, and the **edge index** is the 0-based position in that order. The files hold no edge IDs except those of the six closed segments in `meta.json`.
- A **fraction** is a position along an edge: 0 at its first vertex, 1 at its last, proportional to length along the edge. PostGIS computed the fractions on the full geometry; on the simplified line, use the same fraction of the simplified line's length.
- A **piece** is a stretch of one edge between two fractions `f0 < f1`, with a modeled time at each end. Time changes linearly with the fraction in between: `t(f) = t0 + (f - f0) / (f1 - f0) * (t1 - t0)`. A piece with `t0 < t1` is driven from `f0` to `f1`, one with `t0 > t1` the other way.

### Typed-array records

`network.json` and `reach.json` carry arrays as records of this shape:

```json
{"name": "vertex_count", "dtype": "u16", "length": 184020, "gzip_base64": "H4sIAAAA..."}
```

`dtype` is `u8`, `u16`, `i16`, `u32` or `f32` (none of the current arrays uses `f32`); `length` is the number of values. The bytes are the values in little-endian order, compressed as one gzip member, then base64. One record, `names`, has `"dtype": "json"`: its bytes are the UTF-8 text of a JSON array, and `length` is the number of entries. In a browser:

```js
const TYPES = { u8: Uint8Array, u16: Uint16Array, i16: Int16Array, u32: Uint32Array, f32: Float32Array };
async function decode(record) {
  const bytes = Uint8Array.from(atob(record.gzip_base64), c => c.charCodeAt(0));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  const buffer = await new Response(stream).arrayBuffer();
  if (record.dtype === 'json') return JSON.parse(new TextDecoder().decode(buffer));
  return new TYPES[record.dtype](buffer);          // record.length values
}
```

### meta.json

Small and plain: no compressed arrays. After the header, each record is `{"name": <path>, "value": <JSON value>}`. A name with a dot is a path, so the records assemble into one object with `snapshot`, `quantization`, `bounds`, `counts`, `scenarios.cityhall`, `scenarios.stations`, `scenarios.closure`, `labels` and `credits`:

```js
const meta = {};
for (const { name, value } of records.slice(1)) {
  const keys = name.split('.');
  let node = meta;
  for (const key of keys.slice(0, -1)) node = node[key] ??= {};
  node[keys.at(-1)] = value;
}
```

Display values use three shapes. `shown` is the compact label, `shown_long` the form for sentences; both are built with `tools/figures/kit.py` (`kit.miles`, `kit.feet`, `kit.minutes`), so they equal the figures' text. The number alone is `shown.split(' ')[0]`.

| Shape | Example |
| --- | --- |
| Length in miles | `{"meters": 126755.946, "shown": "78.8 mi", "shown_long": "78.8 miles"}` (trip lengths have two decimals: `"2.57 mi"`) |
| Length in feet | `{"meters": 122.856, "shown": "403 ft", "shown_long": "403 feet"}` |
| Time | `{"seconds": 220.578, "shown": "3:41"}` (minutes:seconds) |

Where a figure derives a shown number from other shown numbers, so does the exporter: road beyond 4 minutes is the shown total minus the shown within, the `> 8` bar is the shown total minus the shown within minus the other four bars beyond 4 minutes, and road lost is the shown open reach minus the shown closed reach. In those cases `meters` is still the measured value.

| Record | Fields |
| --- | --- |
| `snapshot` | `osm_base` (OpenStreetMap time stamp of the extract), `extract` (file name) and `source` from `data/osm/dallas/manifest.json`; `extract_date_shown` (`"Dec. 6, 2026"`); `fire_stations` (source and download date of the station list); `software` (`PostgreSQL`, `PostGIS`, `pgRouting` versions); `network_built_at`; `generated_utc` |
| `quantization` | `lon0`, `lat0`: the south-west corner of all edge geometry, floored to 0.00001°; `step`: 0.00001 (degrees per coordinate step, about 3.6 feet north to south and 3.1 feet east to west) |
| `bounds` | `network` and `city`: `[west, south, east, north]` of all edge geometry and of the City of Dallas limit |
| `counts` | `edges`; `vertices` (all vertices of the coordinate streams); `names` (display names, not counting the empty entry 0); `unnamed_edges`; `zero_length_edges`; `pieces` (`open`, `closed`, `lost`, `stations`); `context` (`water`, `river`, `city_limit`); `labels` |
| `labels` | Ten orientation labels `{"name", "kind", "lon", "lat"}` in priority order (drop later ones where labels collide). `kind` is `"place"` (an `osm.places` point) or `"water"` (a lake at the center of the largest circle that fits in it; the Trinity River at a point on its line west of downtown). Names are as in OpenStreetMap |
| `credits` | `author`, `notice` (`"© 2026 Esad Kopru"`) and `terms` (the address of CREDITS.md), from `tools/credits.py`; `map` (`"© OpenStreetMap contributors"`), `statement` (the licensing sentence below), `links` (`{"text", "href"}` for the two license pages) |

`scenarios.cityhall` (figure 04; drawn from the `open` pieces):

| Field | Content |
| --- | --- |
| `place` | `{"name": "Dallas City Hall", "lon", "lat"}`: the building's point in `osm.places` |
| `start` | The network node the reach starts from: `lon`, `lat`; `snap` (its distance from City Hall, feet shape); `snap_radius_m` (150); `streets` (names of the streets meeting there) |
| `budget_seconds` | 480 |
| `cumulative` | Four entries `{"seconds": 120, "minutes": 2, "meters", "shown", "shown_long"}` for road within 2, 4, 6 and 8 minutes |
| `curve` | Road within every time limit from 0 to 480 seconds in steps of `step_seconds` (15): `meters` and `shown`, 33 entries each. A piece counts up to the point where the limit falls |
| `total` | Road within 8 minutes (equal to the last `cumulative` entry and to `scenarios.closure.reach_open`) |
| `outside_city` | The part of `total` outside the Dallas city limits |
| `pieces`, `partial_pieces`, `pieces_crossing_city_limit`, `pieces_outside_city` | Piece counts of the routing call |

`scenarios.stations` (figure 05; drawn from the `stations` pieces):

| Field | Content |
| --- | --- |
| `budget_seconds`, `threshold_seconds` | 480 and 240 |
| `station_count`, `stations` | 59 and their list `{"num": "01", "lon", "lat"}` in ascending `num`: the station points of the City of Dallas list, `num` zero-padded as in the list, no addresses. `stations_station` in `reach.json` indexes this list |
| `snap_radius_m`, `snap_median` | 300, and the median distance from a station to its network node (feet shape) |
| `total`, `within`, `beyond` | Road inside the city limits, within 4 minutes of the nearest station, and beyond (never reached included) |
| `share` | `{"value": 0.92513, "shown": "92.5%"}`: `within` over `total` |
| `bars` | Nine entries `{"label": "0–1", "from_minute": 0, "to_minute": 1, "within": true, "meters", "shown", "shown_long"}`: one per modeled minute from `"0–1"` to `"7–8"`, then `"> 8"` (`"to_minute": null`) for road no station reaches within 8 minutes. `within` says whether the bar counts toward road within 4 minutes |
| `curve` | As in `scenarios.cityhall`, for in-city road by time from the nearest station, with `beyond_shown` (shown total minus shown within) and `share_shown` for every limit |
| `freeway_beyond` | Freeway main lanes (`highway=motorway`) beyond 4 minutes, closed express lanes included |
| `closed_express_lanes` | `edges` (50) and the in-city length of the reversible express lanes, which are closed in the model and never reached |

`scenarios.closure` (figure 06; drawn from the `closed` and `lost` pieces):

| Field | Content |
| --- | --- |
| `corridor`, `river`, `budget_seconds` | `"I-35E"`, `"Trinity River"`, 480 |
| `closed_edge_ids`, `closed_edge_indices` | The six closed segments, as `routing.edges` IDs and as edge indices (the edges with flag bit 5) |
| `already_closed_edge_ids`, `already_closed_edge_indices` | The one of the six that is closed in both runs (the reversible I-35E Express lanes) |
| `marker` | `{"lon", "lat"}` where the closed segments cross the river |
| `reach_open`, `reach_closed` | Road within 8 minutes of City Hall with the bridges open and closed |
| `lost` | Length shape for the road lost, plus `percent` and `percent_shown` (`"9.5%"`), `change_shown` (`"−159.4 mi"`), `change_percent_shown` (`"−9.5%"`) and `edges` (edges with lost road) |
| `curve` | `step_seconds`, the curves `open` and `closed` (`meters` and `shown` as in `scenarios.cityhall`), and `lost_shown` (shown open minus shown closed) for every limit |
| `lost_south_of_river` | `meters`, `percent` and `shown` (`"98%"`): lost road on the Tenth Street side of the Trinity River |
| `trip`, `return_trip` | City Hall to the Tenth Street Historic District and back: `open` and `closed`, each `{"time": <time shape>, "length": <length shape, two decimals>}`, and `added` (`seconds`, `shown` such as `"+54.7 s"`, `percent`, `percent_shown`), computed from the unrounded times |
| `routes` | `open` and `closed`: the outbound trip as `[lon, lat]` points with 5 decimals. They are built from the exported edge geometry, so they lie exactly on the drawn roads and start and end at `start` and `end` |
| `route_edge_indices` | `open` and `closed`: the edge indices of the outbound trip in travel order |
| `start`, `end` | `{"name", "lon", "lat", "snap", "place"}`: the trip's network nodes with the names of the places they stand for; `place` is the place's own point |
| `compute` | `rebuild_edges` and `rebuild_edges_shown` (`"184,020"`); `rebuild_seconds` and `rebuild_shown`: the time `routing.rebuild_network()` took in the scenario run behind this export (`measured_utc`); `figure_rebuild_seconds` and `figure_rebuild_shown` (`"15.0 s"`): the time figure 06 reports from its own run. A measured time differs from run to run |

### context.json

Plain GeoJSON-like records for the city limit and for the page's own base map (lakes and rivers, drawn only in the fallback without a tile basemap). Geometry is simplified with a tolerance of about 16 feet (`5.0` in UTM zone 14N meters) and written with 5 decimals. The header holds `counts` and `"decimals": 5`.

| Record | Geometry |
| --- | --- |
| `{"kind": "water", "name", "polygons"}` | One per lake or pond (`osm.water`, kind `water`; 152 records). `polygons` is a list of polygons, each a list of rings, each a list of `[lon, lat]`: the outer ring first (counterclockwise), then holes (clockwise), every ring closed |
| `{"kind": "river", "name", "lines"}` | One per river or creek way (`osm.water`, kind `river`; 484 records, `name` is `null` on 86). `lines` is a list of lines, each a list of `[lon, lat]` |
| `{"kind": "city_limit", "polygons"}` | The City of Dallas boundary: two polygons, the larger with two holes (Highland Park with University Park, and Cockrell Hill) |

Water reaches past the road network on some sides (Lavon Lake, Joe Pool Lake); nothing is clipped.

### network.json

The header repeats `edges`, `vertices`, `lon0`, `lat0` and `step`, and lists the record names. `E` is the number of edges, `V` the number of vertices.

Geometry: each edge's line is simplified with a tolerance of about 6.6 feet (`ST_Simplify(ST_Transform(geom, 32614), 2.0)`, back to EPSG:4326) and stored in whole coordinate steps from the south-west corner: `x = round((lon - lon0) / step)`, `y = round((lat - lat0) / step)`, so `lon = lon0 + x * step` and `lat = lat0 + y * step`. Consecutive vertices on the same step are dropped, but the first and last vertex always stay. Edges that meet at a junction therefore share that end's `x, y` exactly. Three edges are shorter than one step and have two equal vertices (`counts.zero_length_edges`); their length on the map is zero.

| Record | Type | Content |
| --- | --- | --- |
| `vertex_count` | `u16[E]` | Vertices of each edge, at least 2 |
| `first_xy` | `u16[2E]` | `x, y` of each edge's first vertex |
| `delta_xy` | `i16[2(V - E)]` | `dx, dy` of every later vertex from the vertex before it on the same edge; edges follow one another in order, edge `i` taking the next `vertex_count[i] - 1` pairs |
| `name_idx` | `u16[E]` | Index into `names`; 0 means unnamed |
| `names` | `json` | Sorted list of display names; entry 0 is `""`. A name is the OpenStreetMap `name`, else the `ref`, else none. Interstate refs are written with a hyphen as in the figures (`I 35E` becomes `I-35E`, also at the start of the two names `I 35E Express` and `I 30 TEXpress`); other refs keep OpenStreetMap's space (`US 175`); a ref that lists two routes is joined with a slash (`I 30;US 67` becomes `I-30 / US 67`) |
| `mph` | `u8[E]` | Modeled speed, `round(speed_kph / 1.609344)` |
| `cls` | `u8[E]` | Road class: 0 `motorway`, 1 `motorway_link`, 2 `trunk` and `primary` with their links, 3 `secondary` and link, 4 `tertiary` and link, 5 everything else |
| `flags` | `u8[E]` | Bits 0–1: direction code of the stored network (0 `B` both ways, 1 `FT` one-way along the line, 2 `TF` one-way against it, 3 `N` closed both ways); bit 2 (value 4): more than half of the edge's length is inside the city limits; bit 3 (8): bridge; bit 4 (16): tunnel; bit 5 (32): closed in the closure scenario |

To walk the geometry, keep a running offset into `delta_xy`:

```js
let at = 0;
for (let i = 0; i < E; i++) {
  let x = first_xy[2 * i], y = first_xy[2 * i + 1];           // first vertex
  for (let k = 1; k < vertex_count[i]; k++) { x += delta_xy[at++]; y += delta_xy[at++]; }
}
```

### reach.json

Four sets of pieces. The header holds the piece count of each set in `pieces`, and `fraction_steps` (65535), `time_scale` (100), `not_reached` (65535) and `no_station` (255). A set `<set>` with `n` pieces has these records, with piece `k` at `<set>_edge[k]`, `<set>_f[2k]`, `<set>_f[2k + 1]`, `<set>_t[2k]` and `<set>_t[2k + 1]`:

| Record | Type | Content |
| --- | --- | --- |
| `<set>_edge` | `u32[n]` | Edge index, ascending; pieces of one edge are ordered by `f0`, so the pieces of an edge are found by binary search |
| `<set>_f` | `u16[2n]` | `f0, f1` as `round(fraction * 65535)`, always `f0 < f1` |
| `<set>_t` | `u16[2n]` | Modeled time at `f0` and at `f1` as `round(seconds * 100)`; 65535 in both places means no start reaches the piece within 480 s. Reached times are at most 48000 |
| `stations_station` | `u8[n]` | Only for `stations`: index into `meta.scenarios.stations.stations` of the station that reaches the piece first, or 255 on a never-reached piece |

| Set | Pieces | Content |
| --- | --- | --- |
| `open` | 31,473 | Every piece `routing.reachable_edges` returns from the City Hall node with a 480 s budget on the stored network (figure 04, and figure 06's baseline). An edge has at most one piece entered from its first vertex and one entered from its last; they do not overlap |
| `closed` | 28,838 | The same call with the six bridge segments closed |
| `lost` | 2,779 | The parts of `open` pieces that no `closed` piece on the same edge covers, with the open times at their ends. The lengths add up to the open total minus the closed total |
| `stations` | 84,610 | All road inside the city limits, each stretch exactly once: the pieces reached from the 59 station nodes, cut at the city limit, plus 598 stretches no station reaches (time 65535, station 255). Road outside the city limits is not in the set |

Notes for drawing and lookups:

- The drive-time view uses `open` with band limits at 12000, 24000 and 36000 (2, 4 and 6 minutes). The fire-station view uses `stations` with the time limit at 24000 unless the reader moves it; never-reached pieces count as beyond. The bridge-closure view uses `closed` for road still reached, `lost` for road lost, and both `open` and `closed` for the two times at a point.
- To cut a piece where time crosses a limit `T`, use the fraction `f0 + (T - t0) / (t1 - t0) * (f1 - f0)`.
- A cut made at a fraction of the simplified line's length (segment lengths taken as `dx * cos(lat) * 111320` and `dy * 110540` meters per degree) lies within about 8 feet of the cut PostGIS makes on the full geometry, and within about 1 foot at the median of 4,000 sampled cut ends per set.
- In `stations`, the 50 closed express-lane edges (flag bits 0–1 equal to 3) appear as never-reached pieces because they belong to the statistics. Figure 05 does not draw them: they run in freeway medians and would color a reached corridor.
- A point of an edge can lie in no piece of a set (not reached, or outside the city limits in `stations`).
- Three pieces of `stations` are shorter than one fraction step and were widened to one step so that `f0 < f1` holds everywhere; two of them overlap the next piece of their edge by that step. All three are never-reached stretches shorter than one step, so a lookup that finds such a piece and another piece at the same fraction should take the other one, as the page does.
- Lengths computed from the stored fractions with the edges' lengths in the database agree with the totals in `meta.json` to about an inch. Lengths measured on the stored lines with the meters per degree given above are about 0.25% shorter than the database lengths: about 0.04% comes from simplifying the lines and rounding them to coordinate steps, the rest from the two fixed meters-per-degree constants.

## Rebuild and check

The page is `page/index.html`: one HTML document with inline CSS and JavaScript and no data. It draws with MapLibre GL JS 4.7.1 and sets its text in Barlow Semi Condensed and Public Sans. Those come from `cdnjs.cloudflare.com`, `fonts.googleapis.com` and `fonts.gstatic.com`; the map library's script and stylesheet carry integrity hashes, so a browser refuses a changed file. The basemaps come from three more hosts: `tiles.openfreemap.org` (two style documents, vector tiles, glyphs and a sprite), `basemap.nationalmap.gov` and `imagery.nationalmap.gov` (imagery). The page asks no other host for anything. Everything the views show (colored roads, marks, the city limit, the numbers) is drawn from the four data files; the basemap lies under and around it, and its names above the colored roads.

```powershell
.\.venv\Scripts\python.exe -B tools\interactive_map\build_page.py    # no database; writes the two outputs below
node tools\interactive_map\check_page.mjs                            # headless Chrome, about half a minute; needs the network for the basemaps
node tools\interactive_map\check_page.mjs --software-gl              # the same with software WebGL (SwiftShader), slower
node tools\interactive_map\check_page.mjs --only=desktop             # some parts only (timings, desktop, basemaps, phone, served, fallback)
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py"
```

`build_page.py` checks the page source and the header record of each data file, then writes two outputs with LF line ends:

| Output | Use |
| --- | --- |
| `outputs/dallas-map/index.html` | A copy of the page next to `data/`. It fetches `data/meta.json`, `data/context.json`, `data/network.json` and `data/reach.json` by relative path, so it needs a web server. To publish the page, serve this file and the four data files; `checks/` is not part of it |
| `outputs/dallas-drive-time-map.html` | The single-file variant (4.4 MB): the same page with each data file in a `<script type="application/json" id="data-meta">` tag (`data-context`, `data-network`, `data-reach`) where the page source has its `inline-data` comment. It opens from disk. The files' text is unchanged except that every `<` is written as the JSON escape `\u003c`, so no name in the data can end the tag; the parsed values are the same. The page's loader uses a tag when it finds one and fetches the file otherwise |

Run `build_page.py` again after every change to the page or to the data; `check_page.mjs` fails when the built files do not match the page source. Then run `publish_pages.py`, which copies the page and the four data files into `docs/`, and commit `docs/` with the change; a unit test fails while `docs/index.html` differs from the page source.

### Appearance

The panel's header has a radio group *Appearance* with Auto, Light and Dark. Auto follows the system setting (`prefers-color-scheme`) and keeps following it while the page is open. The choice is kept in `localStorage` under `dallas-map-appearance`; where storage is not allowed it lasts for the visit. A short script in the document's head sets `data-appearance` (`auto`, `light` or `dark`) and `data-theme` (`light` or `dark`) on the `html` element before the first paint, so the page does not flash in the other appearance.

Every interface color is a token with a light value in the `:root` block of the style sheet and a dark value in the `:root[data-theme="dark"]` block: page, ink, muted and faint text, hairlines, raised and pressed surfaces, the focus ring, the translucent backing of the scale bar, the credit line and the map labels, edges and shadows. The segmented controls, buttons, tooltip, status messages, the map's own labels and MapLibre's controls (zoom buttons with their icons, *Reset view*, scale bar, credit line) all use these tokens.

### Basemaps

A radio group *Basemap* with Light, Dark and Imagery stands on the map, top left. At the start the basemap matches the appearance, unless Imagery was chosen on an earlier visit (`localStorage`, `dallas-map-basemap`). A Light or Dark choice is stored as well but not read at the start: on the next visit the basemap follows the appearance again. When the appearance changes, a Light or Dark basemap follows it and Imagery stays. A choice made on the control always wins and is stored.

| Basemap | Source | Terms |
| --- | --- | --- |
| Light | OpenFreeMap vector tiles in the style `https://tiles.openfreemap.org/styles/positron` | Free, no key and no limit, commercial use allowed; attribution required: OpenFreeMap, © OpenMapTiles, data from OpenStreetMap |
| Dark | The same tiles in the style `https://tiles.openfreemap.org/styles/dark` | As above |
| Imagery | USGS The National Map: the cached tiles of `USGSImageryOnly` on `basemap.nationalmap.gov` (levels 0 to 16) and, from map zoom 15.5 on, the `USGSNAIPImagery` image service on `imagery.nationalmap.gov`, drawn over the cached tiles, which keep showing while it answers (0.5 to 3 seconds per tile) | Public domain; credit: USDA, USGS The National Map: Orthoimagery |

The sources were checked on Dec. 7, 2026; none needs a key.

- The page fetches the two style documents before it creates the map (4 seconds at most) and builds one style from them: the vector source `openmaptiles`, the glyphs and the sprite, both styles' layers with prefixed ids (`bl-` light, `bd-` dark), and the two imagery sources. A basemap switch only flips the visibility of layers, so the page's own sources and the camera stay.
- Order from the bottom: the surface; the light and the dark basemap without their names; the imagery; the view's colored lines on their casings and the city limit; the basemaps' names; the trip routes, the closed bridges, the outline of the road under the pointer and the dots. The names therefore stay readable on the colored roads. Each name gets a halo, white on the light basemap and black on the dark one. On the light basemap the street names, which stand right on the colored lines, are also darkened (`#2b2f36`) and get a wider, opaque halo. Imagery shows the dark style's names, in white with a dark halo. The basemap's own label for the city of Dallas is left out, because the page's start mark and its callout stand there.
- The imagery is muted a little (less saturation, a lower brightest value) so that the lines read on the photos.
- Two small changes keep the console clean with the OpenFreeMap styles as they are: a filter that compares a property with a number first asks whether the feature has the property (the feature is left out either way), and an icon or pattern that a style names but the sprite lacks is replaced by an empty image.
- The credit line on the map is the page's own: always `© 2026 Esad Kopru` (linked to the terms) and `Road data © OpenStreetMap contributors` (linked), then `OpenFreeMap © OpenMapTiles Data from OpenStreetMap` while a vector basemap or its names show, then `USDA, USGS The National Map: Orthoimagery` on Imagery. On a narrow map, where the line would reach over the scale bar, the scale bar moves up above it.
- Fallback: when either style document does not arrive, or the vector source fails before its first tile is drawn, the page draws its own base map as it did before it had basemaps: surface, lakes, rivers and every edge of `network.json` in gray, in a light and a dark variant, with the ten place names of `meta.json` as HTML labels. One `console.warn` says so; nothing is logged as an error and `ready` still resolves. `window.__dallasMap.basemapMode` is then `"canvas"` instead of `"tiles"`. Imagery is still offered, and its credit shows while it is chosen. A failed tile, sprite or glyph request later on is logged with the same single warning and changes nothing else: the map keeps the basemap it has.
- Imagery that does not load is withdrawn. When a tile of the cached imagery fails and none has arrived 1.5 seconds later, the map goes back to the appearance's basemap, the Imagery choice is switched off for the visit, a note on the map says *Imagery is not available right now.*, and the failed choice is not kept for the next visit. Once an imagery tile has arrived, a later failure only logs the warning.
- With a tile basemap the page does not draw its gray road network, its lakes and rivers or its own place names, and does not hand the 184,020 gray lines to the map at all. The legend's row for uncolored roads is then a plain note (*Roads without color: ...*).

### Colors

The map colors follow the **basemap**, not the appearance: one palette for the light basemap (`[data-tone="light"]` in the style sheet), one for the dark basemap and for imagery (`[data-tone="dark"]`). The map's paint reads these tokens, and the legend keys and the panel's two small charts stand on an inset in the tone's surface color (`#f2f3f0`, the light basemap's ground; `#14181d` for the dark basemap and imagery), so a key looks like its line on the map even when the appearance and the basemap differ. Text never uses a series color.

| Role | On the light basemap | On the dark basemap and imagery |
| --- | --- | --- |
| Drive time 0–2, 2–4, 4–6, 6–8 min | `#d6a100`, `#e04e00`, `#b81419`, `#6e061a` | `#fff3b0`, `#ffb84a`, `#ff7433`, `#e5334a` |
| Fire stations: within 4 min, beyond | `#0072b2`, `#d55e00` | `#4aa3df`, `#e67d2a` |
| Closure: still reached, lost, closed bridges | `#5d6b78`, `#d55e00`, `#b0103a` | `#8d9eae`, `#e67d2a`, `#dd2440` |
| Trip with the bridges open, closed (dashed) | `#0072b2`, `#d55e00` | `#4aa3df`, `#e67d2a` |
| Backing of the two trip lines | white | `#dfe5ea`; `#0b0e12` on imagery |
| City limit (dashed) | `#101126` at 50% | `#ffffff` at 40%; at 55% on imagery |
| Marks (dots, crosshair, outline of the picked road) | ink `#101126` with a white ring | white with a dark ring `#0b0e12` |
| Own road network in the fallback, in the city and outside | `#9ba8b4` and `#c5cdd5`, `#bcc5ce` and `#d7dde3` | `#5c6773` and `#414b55`, `#3d4650` and `#2f373f` |

- The time ramp is a heat ramp, from yellow (nearest) through orange and red to dark red (farthest) in both palettes, and gets darker step by step; blue and vermilion separate within from beyond for the common color-vision deficiencies; red is used only for the closed bridges; road still reached is a neutral gray.
- From zoom 11.5 on every colored road piece of a view stands on a casing 1.4 pixels wider than the line: ink at 45% on the light basemap, black at 60% on the dark one and at 75% on imagery. It keeps the light end of the ramp and lines over photos legible.
- The two trip lines stand, at every zoom, on a backing of their own that shows as an edge on both sides, and the closed bridges on a wider backing in the ring color of the marks. Lost road and the trip with the bridges closed share one orange, so that trip is drawn dashed, on the map and in its key.
- The palettes were run through a palette validator (OKLCH lightness, color distance under simulated color-vision deficiencies, contrast with the surface). Both blue and vermilion pairs pass every check. The two time ramps pass the ramp checks for monotone lightness, step size and contrast of the end nearest the surface; both span more hue than the validator's single-hue rule allows, which is intended for a multi-hue ramp. The validator's lightness band for unordered categories does not apply to a ramp, whose ends leave it by design. Neighboring bands stay apart under simulated color-vision deficiencies (smallest distance 11.6 for deuteranopia on the light ramp; 7.6 for tritanopia on the dark ramp, where the lightness step also separates them). The yellow of the light ramp has 2.1:1 contrast with the surface, which the casing makes up for. In the closure view the gray is below the validator's chroma floor on purpose, and lost road and closed bridges differ by more than its floor for normal vision in both palettes.

### What the page does with the data

- Road lines reach the map as `MultiLineString` features per time step and road tier, at most a few hundred per source, never one feature per edge. They are spread over a few GeoJSON sources by road tier, so that the map's worker threads prepare them side by side. This holds for the pieces of each view and, in the fallback without a tile basemap, for the gray road network (four widths: freeway lanes; ramps with trunk and primary roads; secondary and tertiary roads; everything else; fainter outside the city limits, flag bit 2: lighter in the light variant, darker in the dark one). The city limit from `context.json` is always drawn, as a dashed line.
- A view's pieces are cut from the edge lines by fraction of length and cut again at every step the time limit can take (15 seconds), as described under *reach.json*. Each line carries the end of its step in seconds (`t`; 9999 for road never reached), so moving the time limit only renews the layers' filters. In the closure view, lost road carries two steps, the one that reaches it with the bridges open (`from`) and the one that does with them closed (`until`). Parts shorter than 1 m (3.3 feet) are not drawn, because under round line ends they would show as dots; the figures use the same limit. In the fire-station view the never-reached pieces on roads closed both ways in the model are not drawn, as in figure 05.
- Pointing at the map picks the nearest edge within 8 pixels (14 for a finger and for the keyboard crosshair) from a uniform grid over the line segments, and reads the modeled time at that point by interpolating inside the piece that holds it. The tooltip shows it as minutes and seconds, rounded to the second; a time just past a limit where the view's colors change reads one second past the limit, so 240.3 seconds on a road drawn beyond 4 minutes reads 4:01, never 4:00. Where the pointer is also on the drawn line of a road of a higher tier (within half its width, plus half a pixel), that road is picked instead, because its line is the one drawn on top: freeway lanes, then ramps and highways, arterials, local streets. The tooltip and `window.__dallasMap.pick()` are built from the same record. The tooltip stands on the side of the picked point where it covers least of the highlighted road.
- A view's own labels (City Hall, the closed bridges, the trip's ends) stand beside their marks and move to the other side, below or above where the map's edge, a control, another label or a mark is in the way; a label with no free place is left out. The three zoom buttons of the panel fit their area beside or below the map's own buttons where it would otherwise reach under them.
- Every number in the panel is a display string of `meta.json` (`shown`, `shown_long`, `percent_shown` and the like); whole minutes and counts come from its `budget_seconds`, `threshold_seconds`, `station_count` and list lengths. Colors are the tokens described under *Colors*, which the map's paint reads, so the legend and the lines cannot differ.
- Each view has a time limit, set by a slider that is the axis of a small graph of road length by limit (*curve* in `meta.json`). It starts at the limit of the view's finding: 8 minutes from City Hall, 4 from a station, 8 for the closure. The sentence above the graph, the legend, the columns of the fire-station view and the map follow it; the finding and the figures' numbers below stay. The graph can be dragged as well, and a button leads back to the start. The labels of the closure graph's axis (500, 1,000 and 1,500 miles) are round values, not data.
- A link in the panel's header leads to the [report](../report/README.md); it is hidden where the report itself embeds the page.
- The address hash names the view: `#drive-time` (the default), `#fire-stations`, `#bridge-closure`. A hash that names no view leaves the view as it is and is replaced by the view's name, without a new history entry.
- *How it's computed* is a `<details>` block that is closed at first and opens from its heading; the credits below it always show.
- The first view appears in one frame once its lines are loaded (in the fallback together with the gray roads); the basemap and the city limit show before. A view's lines load unseen and then replace the view before in one frame; a view that was shown once stays loaded, so going back to it takes a frame. Below zoom 13.5 road lines have flat ends, which halves the triangles to draw where the lines are too thin to show the difference; from there on the ends are round.

For tests the page sets `window.__dallasMap`: `map` (the MapLibre map), `ready` (a promise that resolves when the first view is drawn, and rejects when the map cannot start), `setView(name)` (resolves when that view is drawn), `pick(lon, lat, radiusPx = 8)` (the tooltip's record at a position, or `null`), `shown` (the record of the open tooltip), `edgePoint(edgeIndex, fraction)`, `data` (`meta`, `context`, `network`, `reach` as decoded), `timings`, `setAppearance(name)`, `setBasemap(name)` and `setLimit(seconds, view)` (the last two resolve when the map is drawn), and the read-only `limit` (of the view shown, in seconds), `appearance`, `theme`, `basemap` and `basemapMode`.

### The browser check

`check_page.mjs` needs Node 22 or later and Chrome (`CHROME_PATH`, default `C:/Program Files/Google/Chrome/Application/chrome.exe`); it has no dependencies and drives headless Chrome over the DevTools Protocol. It needs the network, because every part but the second loads the basemap styles or tiles. Every page starts with the light appearance emulated, whatever the machine's setting. A run has six parts:

1. Timings: the single-file variant is loaded a few times in pages that the check only drives (no network log and no attached workers, which slow a page down).
2. The single file at 1440×900 with the OpenFreeMap host blocked, so that the page falls back to its own base map. The pixel checks need this: on a tile basemap the basemap's names lie above the colored lines.
3. The single file at 1440×900 with its tile basemaps: appearance, basemap switching, credit line, stored choices, key presses on the new controls, and the withdrawal of imagery with the USGS hosts blocked.
4. The single file at 390×844 with touch emulation, and at 375 px.
5. `outputs/dallas-map/index.html` over a local HTTP server, fetching its four data files.
6. The page when it cannot start: the map library blocked, a data file blocked, `meta.json` blocked, a browser that cannot unpack the data (no `DecompressionStream`), and a browser without WebGL.

Its exit code is 0 only when every check passes:

- in parts 2 to 6, no console error, uncaught exception, failed request or request to a host other than the six named above, workers included (the requests a part blocks on purpose excepted);
- with the OpenFreeMap host blocked: the page draws its own gray roads and place names, shows the legend row for other roads, logs one warning and no error, and its style has no glyphs, sprite or text layer;
- appearance and basemap: with the system set to dark the page and the basemap start dark; Auto follows a change of the system setting while the page is open; a choice of Dark is stored and repaints the lines in the dark palette; Imagery shows the photos under the dark style's names, stays when the appearance changes, is stored and comes back on the next visit, while a stored Light or Dark basemap does not; at street zoom the NAIP service is asked; the credit line reads as described for each basemap; `setAppearance` and `setBasemap` work and refuse unknown names; with the two USGS hosts blocked, Imagery is withdrawn with its note and the map is back on the appearance's basemap; real key presses move the appearance and the basemap choice (arrow key) and open and close *How it's computed* (Enter, Space);
- *How it's computed* is closed at first and opens and closes from its heading;
- the document basics (title, description, viewport, no `100vh`), the controls, the author under the title and beside the reuse terms, the licensing statement with its two links, the basemap credits with theirs, and the attribution on the map;
- each view: radio button, panel and hash follow; every number of the view appears in the panel as `meta.json` gives it; no two map labels touch;
- `pick()` at sample points, printed as the tooltip would say them: the City Hall start node, a road beside a fire station, a stretch no station reaches, the closed express lanes, a road outside the city limits, a closed bridge segment, the end of the trip (against the trip times in `meta.json`), a road in the lost area; at the opening zoom, a pointer on the middle of a freeway line names freeway lanes;
- a real mouse move and a real tap open the tooltip, and its time equals the linear interpolation of the piece's two end times;
- screen pixels against the palette for the light basemap, in part 2: a block that the 8-minute budget cuts mid-block is colored up to the cut and gray after it, a block changes band where the time crosses 4:00, lost road is orange, the two trips have their colors, station dots are ink with a white ring. For the dark palette, part 2 counts screen pixels of the fire-station view at street zoom on the page's own dark base map (the dark tone's blue on the dark surface, nothing in the light tone's blue), and part 3 compares one layer's paint (the fire-station view's within color) with its token; the other dark colors are not checked on screen;
- the length of the lines handed to the map, per band and class, against `meta.json` (they are about 0.25% shorter: about 0.04% from simplifying the lines, the rest from the page's fixed meters-per-degree constants);
- the time limit: its start, the sentence, the legend, the marker and the layers' filters at seven limits per view against `meta.json`; the length of the road drawn at five limits against the curves; the color of a block crossed at 4:00 on both sides of the cut; the slider by arrow key, the graph by press and drag, and the button back;
- keyboard use (arrow keys on the view switch and on the map, plus and minus, the crosshair that reads out the road at the center), reduced motion, switches asked for in quick succession, and the lowest zoom showing the whole extract after dragging and after a window resize;
- at 390 px and 375 px, nothing reaches past the screen or past the map-key inset it stands in, nothing scrolls sideways and no text is under 12 px; at 390 px, after each of the closure view's two zoom buttons, no map label is cut by the map's edge or lies under a control;
- when the map cannot start, a plain message stands in the map area and the panel keeps its numbers, its view switch and the credits; without `meta.json` the panel says that the numbers did not load and keeps its title, view switch and method;
- every load in part 1 draws the map within 10 seconds and every view switch finishes within 5 seconds.

It prints what it measured in part 1 and saves screenshots to `outputs/dallas-map/checks/`. The times vary from run to run and, with a tile basemap, with the network. On the machine these files were written on (Intel Iris Xe graphics, headless Chrome 158) the map with a tile basemap was drawn 0.5 to 1.4 seconds after navigation; a view opened in 0.1 to 0.3 second the first time and in less than 0.1 second once it had been shown. With software WebGL (`--software-gl`, SwiftShader) the same checks passed on the final build; there the map was drawn 1.2 to 2.6 seconds after navigation, and a view opened in 0.4 to 1.5 seconds the first time and in less than 0.25 second once it had been shown. Console warnings are printed as notes; the only ones expected are the fallback's in part 2 and the one for the blocked imagery in part 3.

## Licensing

The map is by Esad Kopru, © 2026: its code under the BSD 2-Clause License, its text and pictures under CC BY 4.0, both with credit ([CREDITS.md](../../CREDITS.md)). The page names the author under its title, in the credit line on the map and with the terms at the foot of its panel.

Road data © OpenStreetMap contributors, Open Database License (ODbL) 1.0, Geofabrik Texas extract of Dec. 6, 2026. The simplified road data used by this page is offered under the same license. Fire station locations: City of Dallas Open Data.

- [OpenStreetMap copyright and license](https://www.openstreetmap.org/copyright)
- [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/)

Basemaps: OpenFreeMap, © OpenMapTiles, data from OpenStreetMap. Imagery: USDA and USGS, The National Map: Orthoimagery; map services and data available from U.S. Geological Survey, National Geospatial Program.

- [OpenFreeMap](https://openfreemap.org/)
- [USGS The National Map](https://www.usgs.gov/programs/national-geospatial-program/national-map)

`meta.json` carries the road-data statement and its links under `credits`; the map must show them, and `© OpenStreetMap contributors` on the map itself. The data files are derived from the OpenStreetMap extract. The copies in `docs/data/` are published with the map under the ODbL; those in `outputs/` stay out of Git.

After the author's notice and terms the page shows the statement, taken from `credits`, with both links as plain `<a href>` at the foot of its panel, followed by the basemap credits with their two links, and `Road data © OpenStreetMap contributors`, linked to the copyright page, in the corner of the map together with the credit of the basemap that is showing (see *Basemaps*). The single-file variant contains the simplified road data and is covered by the same statement. The page loads MapLibre GL JS (BSD 3-Clause license), the typefaces Barlow Semi Condensed and Public Sans (SIL Open Font License 1.1), the OpenFreeMap styles, tiles, glyphs and sprite and the USGS imagery from the hosts named above; none of them is stored in this repository.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](../../CREDITS.md).
