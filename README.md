# Road Network Building with PostGIS and pgRouting

By **Esad Kopru** · [Interactive map](https://efkopru.github.io/postgres-routing-network/) · [Report](https://efkopru.github.io/postgres-routing-network/report/) · [Credit and reuse](CREDITS.md)

A PostgreSQL workflow for building a directed road graph, calculating travel-time costs, finding shortest paths, and measuring how much of the network is reachable within a time budget, including partially reachable streets. It runs on the real Dallas, Texas street network from OpenStreetMap and on an eight-segment synthetic fixture used by the tests. A separate Python collector stores TomTom traffic observations for future matching and cost-model development.

Travel times are **modeled free-flow times** from posted speed limits or documented class defaults. **Traffic-adjusted routing and isochrone polygons are not implemented**: drive-time reach is reported as road length and drawn along the streets, not as an area boundary.

## Real roads: Dallas from OpenStreetMap

Road data is © OpenStreetMap contributors under the [Open Database License](https://opendatacommons.org/licenses/odbl/). See the [interactive map](https://efkopru.github.io/postgres-routing-network/), the [report](https://efkopru.github.io/postgres-routing-network/report/) with its graphs (also as a [PDF](docs/report/dallas-road-network-report.pdf)), and the [six figures](portfolio-screenshots/index.html).

- 112,519 OSM ways became 184,020 edges of a directed graph, joined at 133,497 vertices; 5,229.8 miles of drivable road lie inside the city limits, counting each side of a divided road.
- From the node nearest City Hall, 1,671.2 miles of road are within 8 modeled minutes.
- Speed limits are posted on 29.0% of the in-city road length; the rest uses a default for its road class.
- One call from all 59 numbered City of Dallas fire stations: 4,838.2 of the 5,229.8 in-city miles (92.5%) are within 4 modeled minutes of the nearest station.
- Closing the five open segments of I-35E's Trinity River bridges (inside a rolled-back transaction; the reversible express lanes are closed in both runs) cuts the 8-minute reach from 1,671.2 to 1,511.8 miles (−159.4 miles, −9.5%).

These are modeled free-flow results, so real drives would usually cover less road. Fire-station reach is road length within a drive time, not response time or service coverage. The import commands and mapping rules are in [DETAILS.md](DETAILS.md#real-roads-dallas-from-openstreetmap).

## Quick start

Requirements: PostgreSQL with PostGIS 3.4 or later and pgRouting 3.8 or later, and the `psql` client. Run a short synthetic demonstration and its SQL tests in an empty, dedicated database:

```powershell
createdb -h localhost -U postgres routing_demo
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f create_routing_network.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f sql/traffic_schema.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 --single-transaction -f sql/demo_roads.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f find_shortest_path.sql
psql -X -h localhost -U postgres -d routing_demo -v ON_ERROR_STOP=1 -f tests/test_network.sql
```

Without a PostgreSQL server, start one in Docker first, from an image the hosted checks use, and give it a few seconds. `docker rm -f routing-demo` removes it again.

```powershell
$env:PGPASSWORD = 'choose-a-password'
docker run -d --name routing-demo -p 127.0.0.1:5432:5432 -e POSTGRES_PASSWORD=$env:PGPASSWORD pgrouting/pgrouting:18-3.7-4.0.3
```

## Limits

The model omits turn and vehicle restrictions, junction delays, signals, departure-time routing, verified traffic matching, and isochrone polygons. The Dallas run shows the workflow at city scale; it is not a measured travel-time study or a production deployment.

## Credit and reuse

© 2026 **Esad Kopru**. You may reuse any part of this project if you credit Esad Kopru; each license makes that a condition:

- **Code**: [BSD 2-Clause License](LICENSE). Keep the notice "Copyright (c) 2026, Esad Kopru" with the license text.
- **Documents, figures, graphs, the report, and the text and pictures of the map**: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Name Esad Kopru, link to the source and the license, and say what you changed.
- **Map data** in `docs/data/`, derived from OpenStreetMap: [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/). Keep the notices in the files.

[CREDITS.md](CREDITS.md) has ready-made credit lines. To cite the project:

> Kopru, Esad (2026). Road Network Building with PostGIS and pgRouting. https://github.com/efkopru/postgres-routing-network

The figures, the graphs, the report and their recorded numbers are produced from OpenStreetMap data, so they also carry its credit: © OpenStreetMap contributors. Fire station locations come from City of Dallas Open Data. The map loads MapLibre GL JS and its basemaps (OpenFreeMap, © OpenMapTiles, data from OpenStreetMap; USDA and USGS, The National Map: Orthoimagery) from their own hosts.

## More detail

[DETAILS.md](DETAILS.md) keeps the complete write-up, including the whole demonstration and the Python tests. See also [VALIDATION.md](VALIDATION.md), [PUBLICATION.md](PUBLICATION.md), [how the map is built](tools/interactive_map/README.md) and [how the report is built](tools/report/README.md).

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
