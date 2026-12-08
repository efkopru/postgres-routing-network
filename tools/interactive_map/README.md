# Interactive Dallas drive-time map

Data and tools for a pan-and-zoom map of the Dallas network with three views that repeat figures 04, 05 and 06: road reached within 8 modeled minutes of City Hall, in-city road within 4 modeled minutes of the nearest of 59 fire stations, and the reach lost when I-35E's Trinity River bridges are closed. All times are modeled free-flow times from posted or class-default speeds, with no traffic, signals or turn delays; the fire-station view is road length within a drive time, not response time or service coverage.

| Path | Role |
| --- | --- |
| `tools/interactive_map/export_map_data.py` | Reads the Dallas database and writes the four data files, after checking every displayed number against the figures |
| `tools/interactive_map/page/index.html` | The page source: one HTML document with inline CSS and JavaScript and no data |
| `tools/interactive_map/build_page.py` | Copies the page next to the data and writes the single-file variant |
| `tools/interactive_map/check_page.mjs` | Opens the built page in headless Chrome, checks it and saves screenshots (Node, no dependencies) |
| `tools/interactive_map/README.md` | This file: rebuild commands, the data format, the page and its checks, licensing |
| `tests/test_interactive_map.py` | Unit tests of the exporter's helpers and of its agreement with the figure scripts (no database) |
| `tests/test_interactive_map_page.py` | Unit tests of the page source and of the build step (no database, no browser) |
| `outputs/dallas-map/data/` | `meta.json`, `context.json`, `network.json`, `reach.json` (`outputs/` is ignored by Git) |
| `outputs/dallas-map/index.html` | The built page, next to `data/`; it fetches the four files by relative path |
| `outputs/dallas-drive-time-map.html` | The single-file variant: the same page with the four files inlined, opens from disk |
| `outputs/dallas-map/checks/` | Screenshots from the last run of `check_page.mjs` (not part of the page) |
| `data/interactive-cache/` | Routing rows saved by the last full export, for `--reuse-routing` (`data/` is ignored by Git) |

## Open the map

The map is a local page; nothing is hosted.

- `outputs/dallas-drive-time-map.html` holds the page and its data in one file. It opens from disk: double-click it.
- `outputs/dallas-map/` is the same page with its data in four separate files, for a web server. To look at it locally:

```powershell
.\.venv\Scripts\python.exe -m http.server 8791 --bind 127.0.0.1 --directory outputs\dallas-map
```

  Then open `http://127.0.0.1:8791/`.

Both need an internet connection, because the page loads its map library and its typefaces from public hosts (see *Rebuild and check*).

## Rebuild the data

The exporter needs the isolated database that holds the imported Dallas extract and the fire stations (see *Real roads: Dallas from OpenStreetMap* in the project README), the extract's `data/osm/dallas/manifest.json`, and the figures' recorded numbers in `portfolio-screenshots/figure-data/`.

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
| 04 | Road within 2, 4, 6 and 8 minutes of City Hall, the piece counts, the start node's distance from City Hall, the 8-minute reach outside the city limits |
| 05 | In-city total, road within and beyond 4 minutes, the share, the nine per-minute bars, freeway lanes beyond 4 minutes, closed express lanes, station count and median snap distance |
| 06 | The closed segment IDs, reach with the bridges open and closed, the piece counts, road lost and its share south of the river, the trip both ways (seconds, and miles for the outbound trip) |

It also checks that the lost pieces add up to the open total minus the closed total (within 0.5 m, about 1.6 feet), that the in-city pieces add up to the in-city total, and that the geometry streams decode back to the lines they were built from. Each check is printed with both values. The SQL that these numbers depend on is copied from the figure scripts; `tests/test_interactive_map.py` fails when a copy and its original differ.

## Data format

Four UTF-8 files with LF line ends. Each is one JSON array written with **one record per line**: the first line is `[`, the last is `]`, and every line between holds one record (followed by a comma, except the last). The whole file parses with `JSON.parse`. The first record of every file is a header with `"format": 1`, the file's short name in `"file"`, and counts or the list of record names.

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
| `credits` | `map` (`"© OpenStreetMap contributors"`), `statement` (the licensing sentence below), `links` (`{"text", "href"}` for the two license pages) |

`scenarios.cityhall` (figure 04; drawn from the `open` pieces):

| Field | Content |
| --- | --- |
| `place` | `{"name": "Dallas City Hall", "lon", "lat"}`: the building's point in `osm.places` |
| `start` | The network node the reach starts from: `lon`, `lat`; `snap` (its distance from City Hall, feet shape); `snap_radius_m` (150); `streets` (names of the streets meeting there) |
| `budget_seconds` | 480 |
| `cumulative` | Four entries `{"seconds": 120, "minutes": 2, "meters", "shown", "shown_long"}` for road within 2, 4, 6 and 8 minutes |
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
| `lost_south_of_river` | `meters`, `percent` and `shown` (`"98%"`): lost road on the Tenth Street side of the Trinity River |
| `trip`, `return_trip` | City Hall to the Tenth Street Historic District and back: `open` and `closed`, each `{"time": <time shape>, "length": <length shape, two decimals>}`, and `added` (`seconds`, `shown` such as `"+54.7 s"`, `percent`, `percent_shown`), computed from the unrounded times |
| `routes` | `open` and `closed`: the outbound trip as `[lon, lat]` points with 5 decimals. They are built from the exported edge geometry, so they lie exactly on the drawn roads and start and end at `start` and `end` |
| `route_edge_indices` | `open` and `closed`: the edge indices of the outbound trip in travel order |
| `start`, `end` | `{"name", "lon", "lat", "snap", "place"}`: the trip's network nodes with the names of the places they stand for; `place` is the place's own point |
| `compute` | `rebuild_edges` and `rebuild_edges_shown` (`"184,020"`); `rebuild_seconds` and `rebuild_shown`: the time `routing.rebuild_network()` took in the scenario run behind this export (`measured_utc`); `figure_rebuild_seconds` and `figure_rebuild_shown` (`"15.0 s"`): the time figure 06 reports from its own run. A measured time differs from run to run |

### context.json

Plain GeoJSON-like records for the base map. Geometry is simplified with a tolerance of about 16 feet (`5.0` in UTM zone 14N meters) and written with 5 decimals. The header holds `counts` and `"decimals": 5`.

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

- The drive-time view uses `open` with band limits at 12000, 24000 and 36000 (2, 4 and 6 minutes). The fire-station view uses `stations` with the limit at 24000; never-reached pieces count as beyond. The bridge-closure view uses `closed` for road still reached, `lost` for road lost, and both `open` and `closed` for the two times at a point.
- To cut a piece where time crosses a limit `T`, use the fraction `f0 + (T - t0) / (t1 - t0) * (f1 - f0)`.
- A cut made at a fraction of the simplified line's length (segment lengths taken as `dx * cos(lat) * 111320` and `dy * 110540` meters per degree) lies within about 8 feet of the cut PostGIS makes on the full geometry, and within about 1 foot at the median of 4,000 sampled cut ends per set.
- In `stations`, the 50 closed express-lane edges (flag bits 0–1 equal to 3) appear as never-reached pieces because they belong to the statistics. Figure 05 does not draw them: they run in freeway medians and would color a reached corridor.
- A point of an edge can lie in no piece of a set (not reached, or outside the city limits in `stations`).
- Three pieces of `stations` are shorter than one fraction step and were widened to one step so that `f0 < f1` holds everywhere; two of them overlap the next piece of their edge by that step. All three are never-reached stretches shorter than one step, so a lookup that finds such a piece and another piece at the same fraction should take the other one, as the page does.
- Lengths computed from the stored fractions with the edges' lengths in the database agree with the totals in `meta.json` to about an inch. Lengths measured on the stored lines with the meters per degree given above are about 0.25% shorter than the database lengths: about 0.04% comes from simplifying the lines and rounding them to coordinate steps, the rest from the two fixed meters-per-degree constants.

## Rebuild and check

The page is `page/index.html`: one HTML document with inline CSS and JavaScript and no data. It draws with MapLibre GL JS 4.7.1 and sets its text in Barlow Semi Condensed and Public Sans. Those come from `cdnjs.cloudflare.com`, `fonts.googleapis.com` and `fonts.gstatic.com`; the page asks no other host for anything, and its map style has no tiles, sprite or glyphs, so the map is drawn from the four data files alone and the labels are HTML.

```powershell
.\.venv\Scripts\python.exe -B tools\interactive_map\build_page.py    # no database; writes the two outputs below
node tools\interactive_map\check_page.mjs                            # headless Chrome, about half a minute
node tools\interactive_map\check_page.mjs --software-gl              # the same with software WebGL (SwiftShader), two to three minutes
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p "test_*.py"
```

`build_page.py` checks the page source and the header record of each data file, then writes two outputs with LF line ends:

| Output | Use |
| --- | --- |
| `outputs/dallas-map/index.html` | A copy of the page next to `data/`. It fetches `data/meta.json`, `data/context.json`, `data/network.json` and `data/reach.json` by relative path, so it needs a web server. To publish the page, serve this file and the four data files; `checks/` is not part of it |
| `outputs/dallas-drive-time-map.html` | The single-file variant (4.3 MB): the same page with each data file in a `<script type="application/json" id="data-meta">` tag (`data-context`, `data-network`, `data-reach`) where the page source has its `inline-data` comment. It opens from disk. The files' text is unchanged except that every `<` is written as the JSON escape `\u003c`, so no name in the data can end the tag; the parsed values are the same. The page's loader uses a tag when it finds one and fetches the file otherwise |

Run `build_page.py` again after every change to the page or to the data; `check_page.mjs` fails when the built files do not match the page source.

### What the page does with the data

- Base map: lakes, rivers and the city limit from `context.json`, and every edge of `network.json` in gray in four widths (freeway lanes; ramps with trunk and primary roads; secondary and tertiary roads; everything else), lighter outside the city limits (flag bit 2). The lines reach the map as a handful of `MultiLineString` features, never one feature per edge. They are spread over a few GeoJSON sources by road tier, so that the map's worker threads prepare them side by side; the pieces of each view are spread the same way.
- A view's pieces are cut from the edge lines by fraction of length and cut again where the time crosses a limit (2, 4 and 6 minutes for drive time, 4 minutes for fire stations), as described under *reach.json*. Parts shorter than 1 m (3.3 feet) are not drawn, because under round line ends they would show as dots; the figures use the same limit. In the fire-station view the never-reached pieces on roads closed both ways in the model are not drawn, as in figure 05.
- Pointing at the map picks the nearest edge within 8 pixels (14 for a finger and for the keyboard crosshair) from a uniform grid over the line segments, and reads the modeled time at that point by interpolating inside the piece that holds it. Where the pointer is also on the drawn line of a road of a higher tier (within half its width, plus half a pixel), that road is picked instead, because its line is the one drawn on top: freeway lanes, then ramps and highways, arterials, local streets. The tooltip and `window.__dallasMap.pick()` are built from the same record. The tooltip stands on the side of the picked point where it covers least of the highlighted road.
- A view's own labels (City Hall, the closed bridges, the trip's ends) stand beside their marks and move to the other side, below or above where the map's edge, a control, another label or a mark is in the way; a label with no free place is left out. The three zoom buttons of the panel fit their area beside or below the map's own buttons where it would otherwise reach under them.
- Every number in the panel is a display string of `meta.json` (`shown`, `shown_long`, `percent_shown` and the like); whole minutes and counts come from its `budget_seconds`, `threshold_seconds`, `station_count` and list lengths. Colors are the tokens in the `:root` block of the page's style sheet, which the map's paint reads at start, so the legend and the lines cannot differ.
- The address hash names the view: `#drive-time` (the default), `#fire-stations`, `#bridge-closure`.
- The roads and the first view appear together, in one frame, once both are loaded; lakes, rivers and the city limit show before. A view's lines load unseen and then replace the view before in one frame; a view that was shown once stays loaded, so going back to it takes a frame. Below zoom 13.5 road lines have flat ends, which halves the triangles to draw where the lines are too thin to show the difference; from there on the ends are round.

For tests the page sets `window.__dallasMap`: `map` (the MapLibre map), `ready` (a promise that resolves when the first view is drawn, and rejects when the map cannot start), `setView(name)` (resolves when that view is drawn), `pick(lon, lat, radiusPx = 8)` (the tooltip's record at a position, or `null`), `shown` (the record of the open tooltip), `edgePoint(edgeIndex, fraction)`, `data` (`meta`, `context`, `network`, `reach` as decoded) and `timings`.

### The browser check

`check_page.mjs` needs Node 22 or later and Chrome (`CHROME_PATH`, default `C:/Program Files/Google/Chrome/Application/chrome.exe`); it has no dependencies and drives headless Chrome over the DevTools Protocol. A run has five parts:

1. Timings: the single-file variant is loaded a few times in pages that the check only drives (no network log and no attached workers, which slow a page down).
2. The single file at 1440×900.
3. The single file at 390×844 with touch emulation, and at 375 px.
4. `outputs/dallas-map/index.html` over a local HTTP server, fetching its four data files.
5. The page when it cannot start: the map library blocked, a data file blocked, `meta.json` blocked, and a browser without WebGL.

Its exit code is 0 only when every check passes:

- in parts 2 to 5, no console error, uncaught exception, failed request or request to a host other than the three named above, workers included (the requests part 5 blocks on purpose excepted);
- the document basics (title, description, viewport, no `100vh`), the controls, the licensing statement with its two links, and the attribution on the map;
- each view: radio button, panel and hash follow; every number of the view appears in the panel as `meta.json` gives it; no two map labels touch;
- `pick()` at sample points, printed as the tooltip would say them: the City Hall start node, a road beside a fire station, a stretch no station reaches, the closed express lanes, a road outside the city limits, a closed bridge segment, the end of the trip (against the trip times in `meta.json`), a road in the lost area; at the opening zoom, a pointer on the middle of a freeway line names freeway lanes;
- a real mouse move and a real tap open the tooltip, and its time equals the linear interpolation of the piece's two end times;
- screen pixels against the palette: a block that the 8-minute budget cuts mid-block is colored up to the cut and gray after it, a block changes band where the time crosses 4:00, lost road is orange, the two trips have their colors, station dots are ink with a white ring;
- the length of the lines handed to the map, per band and class, against `meta.json` (they are about 0.25% shorter: about 0.04% from simplifying the lines, the rest from the page's fixed meters-per-degree constants);
- keyboard use (arrow keys on the view switch and on the map, plus and minus, the crosshair that reads out the road at the center), reduced motion, switches asked for in quick succession, and the lowest zoom showing the whole extract after dragging and after a window resize;
- at 390 px and 375 px, nothing reaches past the screen, nothing scrolls sideways and no text is under 12 px; at 390 px, after each of the closure view's two zoom buttons, no map label is cut by the map's edge or lies under a control;
- when the map cannot start, a plain message stands in the map area and the panel keeps its numbers, its view switch and the credits; without `meta.json` the panel says that the numbers did not load and keeps its title, view switch and method;
- every load in part 1 draws the map within 10 seconds and every view switch finishes within 5 seconds.

It prints what it measured in part 1 and saves screenshots to `outputs/dallas-map/checks/`. The times vary from run to run. On the machine these files were written on (Intel Iris Xe graphics, headless Chrome 158) the map was drawn 0.9 to 2.0 seconds after navigation; a view opened in 0.1 to 0.5 second the first time and in less than 0.1 second once it had been shown. With software WebGL (`--software-gl`, SwiftShader) the same steps took 3.2 to 6.1 seconds, 1.3 to 3.3 seconds and up to 0.2 second at 1440×900.

## Licensing

Road data © OpenStreetMap contributors, Open Database License (ODbL) 1.0, Geofabrik Texas extract of Dec. 6, 2026. The simplified road data used by this page is offered under the same license. Fire station locations: City of Dallas Open Data.

- [OpenStreetMap copyright and license](https://www.openstreetmap.org/copyright)
- [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/)

`meta.json` carries the same statement and links under `credits`; the map must show them, and `© OpenStreetMap contributors` on the map itself. The data files in `outputs/` are derived from the OpenStreetMap extract and stay out of Git with it.

The page shows the statement, taken from `credits`, with both links as plain `<a href>` at the foot of its panel, and `© OpenStreetMap contributors`, linked to the copyright page, in the corner of the map. The single-file variant contains the simplified road data and is covered by the same statement. The page loads MapLibre GL JS (BSD 3-Clause license) and the typefaces Barlow Semi Condensed and Public Sans (SIL Open Font License 1.1) from the hosts named above; none of them is stored in this repository.
