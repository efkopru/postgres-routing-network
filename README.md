# Road Network Building with PostGIS and pgRouting

A PostgreSQL workflow for building a directed road graph, calculating travel-time costs, finding shortest paths, and querying vertices reachable within a time budget. A separate Python collector stores TomTom traffic observations for future matching and cost-model development.

The demonstration uses eight synthetic road segments and requires no vendor data or API key. **Traffic-adjusted routing and isochrone polygons are not implemented.** Reachable vertices are a foundation for that work, not an area boundary.

## Capabilities

The [portfolio screenshot gallery](portfolio-screenshots/index.html) contains five matching 2400 × 1350 images. [Captions and usage](portfolio-screenshots/README.md) explain their synthetic-data context.

- Validated road inputs with explicit geometry, speed, and direction rules.
- Endpoint graph construction with `pgr_extractVertices`.
- Geodesic lengths in meters and travel costs in seconds.
- Bidirectional, forward-only, reverse-only, and closed edges.
- Directed Dijkstra routes with ordered, correctly oriented geometry.
- Explicit unreachable results, bounded vertex snapping, reachable-node queries, and graph diagnostics.
- Bounded traffic collection, atomic observation writes, and freshness filtering.
- Synthetic SQL regression checks and mocked Python tests.

```mermaid
flowchart LR
    A[Normalized road segments] --> B[Input validation]
    B --> C[Vertices and directed edges]
    C --> D[Shortest paths]
    C --> E[Reachable vertices]
    A --> F[Bounded traffic sampling]
    G[TomTom API] --> F
    F --> H[Separate observation tables]
```

Traffic observations do not change graph costs. A nearest-segment response does not establish a verified match to a local road or its travel direction.

## Requirements

PostgreSQL with PostGIS and pgRouting, the `psql` client, and Python 3.11 or later for the collector. SQL uses APIs available in pgRouting 3.8 and later. See [VALIDATION.md](VALIDATION.md) for the versions actually tested.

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
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f sql/network_diagnostics.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f tests/test_network.sql
```

The fixture rejects different existing road inputs. Installation and rebuilding can be repeated for this schema version; this is not a migration framework for unrelated tables. SQL tests change synthetic rows inside a transaction and roll the changes back.

## Road input contract

| Field | Meaning |
| --- | --- |
| `id` | Unique positive bigint supplied by the importer |
| `geom` | Valid, nonempty, positive-length 2D `LineString`, EPSG:4326 |
| `speed_kph` | Finite positive modeled speed in kilometers per hour |
| `one_way` | `B`: both; `FT`: geometry direction; `TF`: reverse; `N`: closed |

Permitted travel costs use `length_m * 3.6 / speed_kph`; a prohibited direction has cost `-1`. There is no silent fixed-speed fallback.

Roads must already be split at intended junctions. Exactly equal endpoints connect; interior crossings and near misses do not. Equal XY endpoints connect even at different bridge or tunnel levels. Resolve grade separation upstream or extend the model with authoritative node IDs. Split closed rings into segments with distinct endpoints.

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

Python tests mock HTTP and database access. SQL tests exercise the synthetic fixture in a real PostGIS/pgRouting database. The GitHub workflow covers Python on Windows and Linux; database validation is separate. Passed hosted checks are recorded in [VALIDATION.md](VALIDATION.md#hosted-python-checks).

For the additional real-database ingestion and concurrent-reader checks, use a dedicated, unchanged synthetic fixture with empty observation tables. Standard PostgreSQL password handling applies:

```powershell
$env:ROUTING_TEST_DSN = 'host=localhost dbname=routing_demo user=postgres'
.\.venv\Scripts\python.exe tests/check_database_integration.py
```

This opt-in check rebuilds the synthetic graph, tests two database sessions, and temporarily writes and removes synthetic observations. It makes no API calls.

See [VALIDATION.md](VALIDATION.md), [REVIEW.md](REVIEW.md), and [PROJECT_DETAILS.md](PROJECT_DETAILS.md).

## Limits and publication

The model omits turn and vehicle restrictions, junction delays, departure-time routing, verified traffic matching, partial-edge reachability, and isochrone polygons. Vertex snapping is distance-bounded but excludes access travel time and does not insert a start point inside an edge. Synthetic tests do not establish real-road accuracy or production scale.

This private source package excludes road datasets, API responses, credentials, and database dumps. Original files and hashes are preserved locally in ignored `.local-original/`. Historical runtime notes were not reproduced and are not benchmarks. Code ownership and a release license remain unconfirmed; see [PUBLICATION.md](PUBLICATION.md).

## References

- [pgRouting topology migration](https://docs.pgrouting.org/latest/en/migration.html)
- [pgRouting Dijkstra](https://docs.pgrouting.org/latest/en/pgr_dijkstra.html)
- [pgRouting driving distance](https://docs.pgrouting.org/latest/en/pgr_drivingDistance.html)
- [PostGIS geography length](https://postgis.net/docs/ST_Length.html)
- [TomTom Flow Segment Data](https://docs.tomtom.com/traffic-api/documentation/tomtom-maps/v1/traffic-flow/flow-segment-data)
- [TomTom Incident Details](https://docs.tomtom.com/traffic-api/documentation/tomtom-maps/v1/traffic-incidents/incident-details)
