# Portfolio copy

## Project card

**Title:** Road Network Building with PostGIS and pgRouting

**Description:** A PostgreSQL workflow that turns OpenStreetMap roads into a directed routing graph. It calculates travel-time costs, returns shortest paths with ordered geometry, and measures how much road can be reached within a time budget, including blocks reached only partway. It runs on the Dallas, Texas street network: 5,229.8 miles of drivable road inside the city limits, counting each side of a divided road. A separate Python collector prepares traffic observations for future integration.

**Author:** Esad Kopru

**Tools:** PostgreSQL, PostGIS, pgRouting, SQL, Python, OpenStreetMap, TomTom Traffic API.

**Status:** Prototype run on the Dallas OpenStreetMap network with modeled free-flow speeds, plus a synthetic fixture for automated checks. Traffic-adjusted routing and isochrone polygons remain future work.

## Case study

Road linework must encode connectivity, direction, and cost before it supports route analysis. Traffic observations also need a reliable association with local roads before they can change routing results.

The original project explored network preparation and shortest-path queries in PostgreSQL, alongside Python collection of traffic flow and incident data. A subsequent review added a normalized input schema, explicit direction and speed rules, graph rebuild checks, and a reproducible synthetic dataset. A later revision imported the Dallas street network from OpenStreetMap and added drive-time reach along partial edges.

The importer splits OpenStreetMap ways only at nodes they share with another road, so a street bridge never joins the freeway beneath it. It maps one-way, roundabout and motorway tags to explicit directions and takes speeds from posted limits or documented class defaults, recording the source of every value. The 112,519 drivable ways in the extract (of 114,100 road ways) became 184,020 edges of a directed graph; 99.6% of the in-city road length lies in one strongly connected component.

Route output preserves edge order and travel direction. Between two corners across the Trinity River, the fastest modeled trip takes 1:58 over 1.27 miles, almost entirely on one-way streets; the trip back takes 3:38 over 2.22 miles. Drive-time reach returns the road length within a time budget, cut exactly where the budget runs out: 1,671.2 miles within 8 modeled minutes of City Hall. The same function accepts many starts, so one call computes that 92.5% of the city's road length is within 4 modeled minutes of one of its 59 fire stations. Closing I-35E's Trinity River bridges in a rolled-back transaction removes 159.4 miles from the 8-minute reach.

Traffic collection remains a separate stage. Bounded requests, response validation, atomic writes, and freshness views support observation handling while making the remaining matching and cost-model work explicit.

The synthetic fixture exercises one-way travel, closed edges, disconnected components, geometry orientation, partial edges, and time-cost calculations under automated SQL checks; Python tests cover the importer rules and use mocked responses for the collector. Executed checks and software versions are recorded in `VALIDATION.md`.

The Dallas results are modeled free-flow times from OpenStreetMap tags, not measured travel times; the tags were not audited against an authoritative road inventory. The public example does not establish production deployment, adoption, or emergency response performance. It does not model turn restrictions or signals, build isochrone polygons, or apply unverified traffic observations to route costs.

## Prepared figures

Six PNG figures use identical **2400 × 1350 pixel, 16:9 frames** with the same typography and palette. Every number on them is queried from the Dallas network at render time; lengths are reported in miles (feet at block scale) and speeds in mph.

Open the [local gallery](portfolio-screenshots/index.html) to inspect or download individual figures. Use the [captions and alternative text](portfolio-screenshots/captions.json) when placing them in a portfolio.

| File | Content |
| --- | --- |
| [01-graph-building.png](portfolio-screenshots/png/01-graph-building.png) | OpenStreetMap ways beside Dallas City Hall before and after splitting at shared nodes; I-30 and its ramps pass under street bridges without a junction |
| [02-dallas-network.png](portfolio-screenshots/png/02-dallas-network.png) | The in-city network colored by modeled speed, where each speed comes from, and connectivity checks |
| [03-one-way-return.png](portfolio-screenshots/png/03-one-way-return.png) | Fastest routes both ways between two corners: 1:58 out over the one-way Houston Street Viaduct, 3:38 back |
| [04-drive-time.png](portfolio-screenshots/png/04-drive-time.png) | Road within 2, 4, 6 and 8 modeled minutes of City Hall, with one block cut where the budget runs out |
| [05-fire-station-reach.png](portfolio-screenshots/png/05-fire-station-reach.png) | Road within 4 modeled minutes of the nearest of 59 City of Dallas fire stations |
| [06-bridge-closure.png](portfolio-screenshots/png/06-bridge-closure.png) | A rolled-back closure of I-35E's Trinity River bridges: the detour and the reach it removes |

Figures © 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); road data © OpenStreetMap contributors (ODbL); fire station locations from City of Dallas Open Data. Keep these credits and the modeled free-flow qualifier with the figures. They are produced maps, not screenshots of an operational GIS application.

## Map and report

| Piece | Content |
| --- | --- |
| [Interactive map](https://efkopru.github.io/postgres-routing-network/) | Drive time from City Hall, road near fire stations and the bridge closure on one pan-and-zoom map. A time slider with a graph sets the limit, up to 8 modeled minutes; pointing at a road shows its name and modeled time |
| [Report](https://efkopru.github.io/postgres-routing-network/report/) | Key findings, four graphs with their numbers as tables, the map, the six figures, the method, the checks and the limits |
| [Report as PDF](docs/report/dallas-road-network-report.pdf) | The same report on 13 US Letter pages, with a picture of the map in place of the live one |

The four graphs: road within reach of City Hall by minute with the I-35E bridges open and closed; road near a fire station by minute; the same by road class; and where the speeds come from. They repeat the qualifier of the figures: modeled free-flow times, not response times or measured travel times.

## Evidence map

| Claim | Source |
| --- | --- |
| Directed graph and seconds-based costs | `create_routing_network.sql` |
| Ordered geometry, reachable vertices and partial-edge reach | Routing functions, `find_shortest_path.sql`, `sql/reachable_nodes.sql`, `sql/reachable_edges.sql` |
| OpenStreetMap import rules | `tools/import_osm_roads.py`, `tests/test_osm_import.py` |
| Dallas results | `sql/dallas_examples.sql`, `tools/figures/`, `portfolio-screenshots/figure-data/`, `tools/report/graph-data.json` (the report's graphs), `tools/interactive_map/` (interactive map of figures 04 to 06); fire stations loaded by `tools/load_fire_stations.py` |
| Synthetic demonstration | `sql/demo_roads.sql`, `tests/test_network.sql` |
| Traffic observation collection | `flow.py`, `sql/traffic_schema.sql` |
| Executed validation | `VALIDATION.md` |
| Original versus reviewed implementation | `REVIEW.md`; originals retained locally |

The original project was supplied by its author, Esad Kopru. Review revisions, test fixtures, and documentation were added in later reviews. Preserve that distinction when describing the development history.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
