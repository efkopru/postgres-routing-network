# Portfolio copy

## Project card

**Title:** Road Network Building with PostGIS and pgRouting

**Description:** A PostgreSQL workflow that turns normalized road segments into a directed routing graph. It calculates travel-time costs, returns shortest paths with ordered geometry, and identifies reachable vertices within a time budget. A separate Python collector prepares traffic observations for future integration.

**Tools:** PostgreSQL, PostGIS, pgRouting, SQL, Python, TomTom Traffic API.

**Status:** Prototype with a synthetic demonstration and automated checks. Traffic-adjusted routing and isochrone polygons remain future work.

## Case study

Road linework must encode connectivity, direction, and cost before it supports route analysis. Traffic observations also need a reliable association with local roads before they can change routing results.

The original project explored network preparation and shortest-path queries in PostgreSQL, alongside Python collection of traffic flow and incident data. A subsequent review added a normalized input schema, explicit direction and speed rules, graph rebuild checks, and a reproducible synthetic dataset.

The current workflow derives vertices from segment endpoints and calculates travel costs from geodesic length and modeled speed. Route output preserves edge order and travel direction. Reachability queries return vertices within a time budget; diagnostic queries expose connectivity and direction information.

Traffic collection remains a separate stage. Bounded requests, response validation, atomic writes, and freshness views support observation handling while making the remaining matching and cost-model work explicit.

The demonstration exercises one-way travel, closed edges, disconnected components, geometry orientation, and time-cost calculations on synthetic roads. Python tests use mocked responses and database calls. Executed checks and software versions are recorded in `VALIDATION.md`.

The public example does not establish real-road accuracy, production deployment, adoption, or city-scale throughput. It does not model turn restrictions, build isochrone polygons, or apply unverified traffic observations to route costs.

## Prepared screenshots

Five PNG images use identical **2400 × 1350 pixel, 16:9 frames**, with consistent light backgrounds, typography, and spacing.

Open the [local gallery](portfolio-screenshots/index.html) to inspect or download individual images. Use the [captions and alternative text](portfolio-screenshots/captions.json) when placing them in a portfolio.

| File | Content |
| --- | --- |
| [01-network-overview.png](portfolio-screenshots/png/01-network-overview.png) | Synthetic graph, endpoint vertices, direction rules, and separate component |
| [02-directed-routes.png](portfolio-screenshots/png/02-directed-routes.png) | Forward and return paths with actual synthetic database distances and costs |
| [03-time-budget.png](portfolio-screenshots/png/03-time-budget.png) | Four vertices reachable within 20 modeled seconds |
| [04-traffic-observations.png](portfolio-screenshots/png/04-traffic-observations.png) | Collection workflow and observation schema, without live vendor responses |
| [05-validation-evidence.png](portfolio-screenshots/png/05-validation-evidence.png) | Recorded local tests and software versions |

These are portfolio presentation screenshots rendered from synthetic query results and documented code behavior. Keep their aspect ratio and complete frames, with full-size viewing for readable detail. They are not screenshots of an operational GIS application.

## Evidence map

| Claim | Source |
| --- | --- |
| Directed graph and seconds-based costs | `create_routing_network.sql` |
| Ordered geometry and reachability | Routing functions, `find_shortest_path.sql`, `sql/reachable_nodes.sql` |
| Synthetic demonstration | `sql/demo_roads.sql`, `tests/test_network.sql` |
| Traffic observation collection | `flow.py`, `sql/traffic_schema.sql` |
| Executed validation | `VALIDATION.md` |
| Original versus reviewed implementation | `REVIEW.md`; originals retained locally |

The original project was supplied by its author. Review revisions, test fixtures, and documentation were developed with Codex assistance. Preserve that distinction when describing the development history.
