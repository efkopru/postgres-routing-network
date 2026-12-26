# Road Network Building with PostGIS and pgRouting: full details

By **Esad Kopru**

This file keeps the project's complete write-up; [README.md](README.md) has the short summary.


A PostgreSQL workflow for building a directed road graph, calculating travel-time costs, finding shortest paths, and measuring how much of the network is reachable within a time budget, including partially reachable streets. It runs on the real Dallas, Texas street network from OpenStreetMap and on an eight-segment synthetic fixture used by the tests. A separate Python collector stores TomTom traffic observations for future matching and cost-model development.

Travel times are **modeled free-flow times** from posted speed limits or documented class defaults. **Traffic-adjusted routing and isochrone polygons are not implemented**: drive-time reach is reported as road length and drawn along the streets, not as an area boundary.

## Capabilities

The [portfolio figure gallery](portfolio-screenshots/index.html) contains six 2400 × 1350 figures computed from the Dallas network. [Captions and usage](portfolio-screenshots/README.md) explain what each one shows. An [interactive map](https://efkopru.github.io/postgres-routing-network/) of the reach, fire-station and closure results is built from the same database ([how it is built](tools/interactive_map/README.md)) and published with GitHub Pages from `docs/`. Its time slider shows the road reached within any limit up to 8 minutes. The [report](https://efkopru.github.io/postgres-routing-network/report/) brings the findings, four graphs, the map and the figures together, and is also a [PDF](docs/report/dallas-road-network-report.pdf) ([how it is built](tools/report/README.md)).

- OpenStreetMap import for one city: ways split only at shared OSM nodes (so bridges never join the roads beneath them), explicit direction and speed rules, and a per-road record of every mapping decision.
- Validated road inputs with explicit geometry, speed, and direction rules.
- Endpoint graph construction with `pgr_extractVertices`.
- Geodesic lengths (stored in meters, reported in miles) and travel costs in seconds.
- Bidirectional, forward-only, reverse-only, and closed edges.
- Directed Dijkstra routes with ordered, correctly oriented geometry.
- Explicit unreachable results, bounded vertex snapping, reachable-node queries, and graph diagnostics.
- Drive-time reach along edges from one or many start points (`routing.reachable_edges`), with edges cut exactly where the time budget runs out.
- Bounded traffic collection, atomic observation writes, and freshness filtering.
- Synthetic SQL regression checks, importer unit tests, and mocked collector tests.

```mermaid
flowchart LR
    O[OpenStreetMap extract] --> I[Import rules: split at shared nodes, direction, speed]
    I --> A[Normalized road segments]
    A --> B[Input validation]
    B --> C[Vertices and directed edges]
    C --> D[Shortest paths]
    C --> E[Reachable vertices and edge pieces]
    A --> F[Bounded traffic sampling]
    G[TomTom API] --> F
    F --> H[Separate observation tables]
```

Traffic observations do not change graph costs. A nearest-segment response does not establish a verified match to a local road or its travel direction.

## Requirements

PostgreSQL with PostGIS 3.4 or later (geography line substrings) and pgRouting, the `psql` client, and Python 3.11 or later. SQL uses APIs available in pgRouting 3.8 and later. The OpenStreetMap path also needs the packages in `requirements-osm.txt`, and the figures need Google Chrome. See [VALIDATION.md](VALIDATION.md) for the versions actually tested.

Use an empty, dedicated demonstration database and a role permitted to create its extensions and `routing` schema. The scripts do not import or modify an existing `public.tomtom` table. Rebuilding replaces derived `routing.edges` and `routing.vertices`; input roads stay in `routing.roads`.

## Run the synthetic demonstration

These commands assume PostgreSQL tools on PATH, a local server, a suitable `postgres` role, and standard PostgreSQL password handling. Adapt the host, port, and role to your installation. Python's `.env` file is not read by `psql`.

```powershell
createdb -h localhost -U postgres routing_demo
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f create_routing_network.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f sql/traffic_schema.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 --single-transaction -f sql/demo_roads.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f find_shortest_path.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f sql/reachable_nodes.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f sql/reachable_edges.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f sql/network_diagnostics.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f tests/test_network.sql
```

The fixture rejects different existing road inputs. Installation and rebuilding can be repeated for this schema version; this is not a migration framework for unrelated tables. SQL tests change synthetic rows inside a transaction and roll the changes back.

## Real roads: Dallas from OpenStreetMap

The same schema runs on the drivable street network of Dallas, Texas: the city's bounding box plus a margin of about 1.2 miles (`--margin-m 2000`), so trips near the edge are not cut short. Road data is © OpenStreetMap contributors under the [Open Database License](https://opendatacommons.org/licenses/odbl/). Downloads stay local in ignored `data/`, and the loaded database lives in your own local PostgreSQL cluster; neither is committed.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-osm.txt
# 1. Download: Geofabrik's Texas extract (about 730 MB; verify its published MD5), or use
#    tools/fetch_osm.py, which asks an Overpass API server for the same data in tiles
#    (not yet exercised end to end; see VALIDATION.md).
# 2. Cut Dallas (Wikidata Q16557) plus a 1.2-mile margin into Overpass-style JSON:
.\.venv\Scripts\python.exe -I tools/extract_osm_pbf.py data/osm/geofabrik/texas-261206.osm.pbf --wikidata Q16557 --name dallas
# 3. Load an empty dedicated database that has create_routing_network.sql installed:
$env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
.\.venv\Scripts\python.exe -I tools/import_osm_roads.py data/osm/dallas --bare-speed-unit mph
# 4. For figure 05 and the fire-station example query: export the City of Dallas Open Data layer
#    "Fire Stations" (dataset aiuh-nfe2) as GeoJSON, then load it into ref.fire_stations:
.\.venv\Scripts\python.exe -I tools/load_fire_stations.py data/dallas-open-data/fire_stations.geojson --downloaded 2026-12-07 --replace
```

`-I` keeps Python from importing modules out of the data folders. The importer writes `routing.roads` through the normal input contract, rebuilds the graph, and keeps every mapping decision in an `osm` schema (`osm.road_segments`, `osm.speed_defaults`, `osm.import_stats`) next to the city boundary, water, and named places used for map context.

| Rule | Mapping |
| --- | --- |
| Roads | Public drivable classes (motorway to residential and living streets, with their links); service roads, tracks and paths are left out; the most specific of `motorcar`, `motor_vehicle`, `vehicle` and `access` decides car access, and `no` or `private` excludes the way |
| Junctions | Ways are split only at OSM nodes shared with another included way. A bridge that crosses a road without a shared node never becomes a junction |
| Direction | `oneway=yes/1/true` → `FT`, `-1/reverse` → `TF`, `no` → `B`, `reversible/alternating` → `N`; untagged roundabouts and motorways are one-way by OSM convention; anything else untagged is two-way |
| Speed | Posted `maxspeed` (unit-less values read as mph in this US extract); a posted value under 10 mph on a secondary or higher road is treated as a tagging error; untagged freeway ramps 45 mph; other untagged roads take the length-weighted median posted speed of their class, or the Texas prima facie urban limit of 30 mph when fewer than 25 ways of the class are tagged |

### What the Dallas network shows

Lengths are measured in meters by PostGIS and reported here in miles (1 mi = 1,609.344 m); speeds are in mph. Every number below is shown on one of the [six figures](portfolio-screenshots/index.html) or the report's graphs and recorded with its unrounded meters in `portfolio-screenshots/figure-data/` or `tools/report/graph-data.json`.

| Question | Result on the Dallas network | Figure |
| --- | --- | --- |
| How large is the graph? | 112,519 OSM ways became 184,020 edges of a directed graph, joined at 133,497 vertices; 5,229.8 miles of drivable road lie inside the city limits, counting each side of a divided road | [02](portfolio-screenshots/png/02-dallas-network.png) |
| Where do the speeds come from? | 29.0% of in-city road length has a posted limit in OpenStreetMap; the rest uses a default for its road class. Posted limits cover 95% of freeway lane miles but 6% of residential miles | [02](portfolio-screenshots/png/02-dallas-network.png) and graph 4 of the report |
| Do bridges stay separate from the roads below? | Yes: 0 segment ends where two different OSM nodes share a coordinate, and all 3,034 in-city crossings without a shared vertex involve a bridge or tunnel. Beside City Hall, street bridges cross I-30 and its ramps 13 times with no junction | [01](portfolio-screenshots/png/01-graph-building.png), [02](portfolio-screenshots/png/02-dallas-network.png) |
| Is the graph connected? | 99.6% of in-city road length lies in the largest strongly connected component | [02](portfolio-screenshots/png/02-dallas-network.png) |
| Do one-way streets matter? | Between two corners across the Trinity River the fastest trip takes 1:58 over 1.27 miles, 98% of it on one-way streets including the Houston Street Viaduct; the trip back cannot retrace it and takes 3:38 over 2.22 miles | [03](portfolio-screenshots/png/03-one-way-return.png) |
| How far do 8 minutes reach? | From the node nearest City Hall: 78.8, 354.7, 904.8 and 1,671.2 miles of road within 2, 4, 6 and 8 modeled minutes, 84.8 of the 1,671.2 miles outside the city limits; the farthest point is 8.0 miles away in a straight line on US 67. Counting only whole edges would give 1,633.9 miles at 8 minutes, 2.2% less | [04](portfolio-screenshots/png/04-drive-time.png) |
| How much road is near a fire station? | One call from all 59 numbered City of Dallas fire stations: 4,838.2 of the 5,229.8 in-city miles (92.5%) are within 4 modeled minutes of the nearest station | [05](portfolio-screenshots/png/05-fire-station-reach.png) |
| What does a closure change? | Closing the five open segments of I-35E's Trinity River bridges (inside a rolled-back transaction; the reversible express lanes are closed in both runs) lengthens the City Hall to Tenth Street trip by 54.7 s, from 2.57 to 2.93 miles, and cuts the 8-minute reach from 1,671.2 to 1,511.8 miles (−159.4 miles, −9.5%), 98% of it south of the river | [06](portfolio-screenshots/png/06-bridge-closure.png) |

These are modeled free-flow results: posted or class-default speeds with no traffic, signals or turn delays, so real drives would usually cover less road. Fire-station reach is road length within a drive time, not response time or service coverage.

[sql/dallas_examples.sql](sql/dallas_examples.sql) reproduces the route, reach and fire-station numbers in `psql`; [tools/figures/README.md](tools/figures/README.md) rebuilds the figures. [tools/interactive_map/README.md](tools/interactive_map/README.md) builds a pan-and-zoom map of figures 04, 05 and 06 that shows the modeled time of the road under the pointer; its exporter stops unless every number it writes equals the figures' recorded values.

## Road input contract

| Field | Meaning |
| --- | --- |
| `id` | Unique positive bigint supplied by the importer |
| `geom` | Valid, nonempty, positive-length 2D `LineString`, EPSG:4326 |
| `speed_kph` | Finite positive modeled speed in kilometers per hour |
| `one_way` | `B`: both; `FT`: geometry direction; `TF`: reverse; `N`: closed |

Permitted travel costs use `length_m * 3.6 / speed_kph`; a prohibited direction has cost `-1`. There is no silent fixed-speed fallback.

Roads must already be split at intended junctions. Exactly equal endpoints connect; interior crossings and near misses do not. Equal XY endpoints connect even at different bridge or tunnel levels. Resolve grade separation upstream or extend the model with authoritative node IDs; the OpenStreetMap importer does this by splitting only at shared OSM nodes and reports any endpoint coordinates shared by different nodes. Split closed rings into segments with distinct endpoints.

The template in [sql/import_roads_example.sql](sql/import_roads_example.sql) requires explicit mapping of source geometry, speed units, and direction codes. Vendor fields are not assumed. Transform a known source CRS; do not relabel projected coordinates as EPSG:4326.

After editing input roads, run `SELECT routing.rebuild_network();`. Routing helpers reject stale graphs. Derived vertex IDs can change after rebuilding, so resolve them again. Direct edits to derived tables are outside the supported workflow.

## Optional traffic collection

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe flow.py
```

The default is a dry run with no database connection or API calls. To collect actual observations, populate `.env`, import authorized real roads, install `sql/traffic_schema.sql`, and explicitly execute a bounded sample:

```powershell
.\.venv\Scripts\python.exe flow.py --execute --max-segments 10
```

Do not collect against the synthetic fixture. Its coordinates and attributes do not describe real roads. Live collection consumes the account's API allowance. The default is at most ten eligible roads and three HTTP attempts per request. `--help` describes the speed filter, pacing, and optional incident bounding box. Sampling always starts with the lowest eligible IDs; this is not a whole-network refresh or representative sample.

`routing.traffic_flow` and `routing.traffic_incidents` retain the latest observations per identifier. The `current_traffic_*` views use a 15-minute demonstration freshness policy. A disappeared incident may remain visible until that window expires unless its reported end time has passed. Raw tables are not an observation history.

API travel times describe the returned vendor segment, which can differ from the sampled local road. Incident severity and delay seconds are stored separately. Observed traffic and closures do not automatically change routes.

Use a database role restricted to the required tables for collection. `DB_SSLMODE=prefer` is a local-development default; use the deployment's verified TLS configuration for remote connections. Keep passwords and API keys out of commands and source files.

## Tests and evidence

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -v
```

Python tests cover the OpenStreetMap mapping rules on small synthetic OSM records, mock HTTP and database access for the collector, the interactive map's export helpers, page source and build step, and the report: that every number on it comes from a recorded value, that its graphs are drawn to scale, and that the published page and its PDF are up to date. SQL tests exercise the synthetic fixture in a real PostGIS/pgRouting database, including partial-edge reach. The GitHub workflow runs the Python tests on Windows and Linux. On Linux it also runs the synthetic demonstration, the SQL tests and the integration check below in two database containers: PostgreSQL 15 with PostGIS 3.5 and pgRouting 3.8, and PostgreSQL 18 with PostGIS 3.7 and pgRouting 4.0. VALIDATION.md records the passed hosted checks of the [database](VALIDATION.md#december-24-2026-hosted-database-checks) and of [Python](VALIDATION.md#hosted-python-checks).

For the additional real-database ingestion and concurrent-reader checks, use a dedicated, unchanged synthetic fixture with empty observation tables. Standard PostgreSQL password handling applies:

```powershell
$env:ROUTING_TEST_DSN = 'host=localhost dbname=routing_demo user=postgres'
.\.venv\Scripts\python.exe tests/check_database_integration.py
```

This opt-in check rebuilds the synthetic graph, tests two database sessions, and temporarily writes and removes synthetic observations. It makes no API calls.

See [VALIDATION.md](VALIDATION.md), [REVIEW.md](REVIEW.md), and [PROJECT_DETAILS.md](PROJECT_DETAILS.md).

## Limits and publication

The model omits turn and vehicle restrictions, junction delays, signals, departure-time routing, verified traffic matching, and isochrone polygons. Free-flow speeds from posted limits make modeled times generally optimistic. On OpenStreetMap data, node barriers (gates, bollards) are not modeled, toll and managed lanes carry no price, and reversible express lanes are closed because their direction depends on the time of day. Vertex snapping is distance-bounded but excludes access travel time and does not insert a start point inside an edge. The Dallas run shows the workflow at city scale; it is not a measured travel-time study or a production deployment.

This source package excludes road datasets, API responses, credentials, and database dumps; the OpenStreetMap extract and the City of Dallas fire-station layer used by figure 05 stay in ignored `data/`, and the local builds of the map and the report stay in ignored `outputs/`. The published map in `docs/` carries its simplified road data, and `docs/report/` holds the published report and its PDF. Original files and hashes are preserved locally in ignored `.local-original/`. Historical runtime notes were not reproduced and are not benchmarks. Publication is described in [PUBLICATION.md](PUBLICATION.md).

## Credit and reuse

© 2026 **Esad Kopru**. You may reuse any part of this project if you credit Esad Kopru; each license makes that a condition:

- **Code**: [BSD 2-Clause License](LICENSE). Keep the notice "Copyright (c) 2026, Esad Kopru" with the license text.
- **Documents, figures, graphs, the report, and the text and pictures of the map**: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Name Esad Kopru, link to the source and the license, and say what you changed.
- **Map data** in `docs/data/`, derived from OpenStreetMap: [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/). Keep the notices in the files.

[CREDITS.md](CREDITS.md) has ready-made credit lines. To cite the project:

> Kopru, Esad (2026). Road Network Building with PostGIS and pgRouting. https://github.com/efkopru/postgres-routing-network

The figures, the graphs, the report and their recorded numbers are produced from OpenStreetMap data, so they also carry its credit: © OpenStreetMap contributors. Fire station locations come from City of Dallas Open Data. The map loads MapLibre GL JS and its basemaps (OpenFreeMap, © OpenMapTiles, data from OpenStreetMap; USDA and USGS, The National Map: Orthoimagery) from their own hosts.

## References

- [pgRouting topology migration](https://docs.pgrouting.org/latest/en/migration.html)
- [pgRouting Dijkstra](https://docs.pgrouting.org/latest/en/pgr_dijkstra.html)
- [pgRouting driving distance](https://docs.pgrouting.org/latest/en/pgr_drivingDistance.html)
- [PostGIS geography length](https://postgis.net/docs/ST_Length.html)
- [TomTom Flow Segment Data](https://docs.tomtom.com/traffic-api/documentation/tomtom-maps/v1/traffic-flow/flow-segment-data)
- [TomTom Incident Details](https://docs.tomtom.com/traffic-api/documentation/tomtom-maps/v1/traffic-incidents/incident-details)

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
