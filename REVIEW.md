# Review and revisions

Reviewed October 6, 2026. Original scope: six files containing a traffic collector, graph-building SQL, shortest-path SQL, a README, environment template, and minimal ignore rules. Originals and SHA-256 hashes are retained locally in `.local-original/2026-10-06/`.

## Assessment

The strongest portfolio contribution is road-network construction and spatial SQL with PostgreSQL, PostGIS, and pgRouting. The original files show that workflow, but did not form a reproducible package and overstated the completion of traffic-aware isochrones. The reviewed version establishes an explicit input contract and demonstrates routing behavior on synthetic data.

## Findings addressed

| Priority | Original finding | Revision |
| --- | --- | --- |
| High | Topology builder and graph analyzer removed from installed pgRouting 4 | Endpoint extraction and explicit graph construction; diagnostic queries |
| High | Geometry named `Shape`/`shape` in SQL and `geom` in Python | Canonical EPSG:4326 `routing.roads` contract |
| High | No traffic-table definitions or conflict-key constraints | Separate observation DDL with keys, types, and constraints |
| High | Every road bidirectional and all costs based on a fixed 50 km/h (31 mph) | Explicit B/FT/TF/N direction and per-road speed rules |
| High | Wrong incident identifier location and severity category used as seconds | `properties.id`, separate `delay_seconds` and `magnitude_of_delay` |
| High | Raw HTTP exceptions could print API-key URLs | Sanitized errors, fixed HTTPS destination, disabled redirects |
| High | Traffic-aware isochrone claim exceeded implementation | Network-building title, reachable-node queries, explicit unfinished scope |
| Medium | Arithmetic endpoint midpoint could fall off a curved road | Along-line interpolation on canonical geometry |
| Medium | Wrong flow road-class field and omitted closure flag | Documented `frc` and `roadClosure` fields |
| Medium | Row-by-row commits and no stale-data policy | Validated atomic batches and freshness views |
| Medium | Repeated schema setup failed and new ID sequence could collide | Separate input/derived tables, repeatable install, importer-supplied IDs |
| Medium | Unbounded vertex snapping and geometry aggregation lost travel order | Distance-bounded matching, ordered and direction-correct route geometry |
| Medium | Edited roads could leave stale graph costs | Input-change trigger and explicit rebuild requirement |
| Medium | Initial revision used snapshot-unsafe derived-table truncation | Transactional deletion and a two-session regression check |

## Behavior changes

The collector now previews its request budget by default. Execution is explicit and samples a bounded number of eligible roads in ID order. It is not the original unbounded whole-table job. Road imports require an explicit field mapping and are never inferred from a vendor schema.

Observation timestamps filter stale data but do not create a complete history or authoritative incident snapshot. Incidents missing from later responses can remain in the current view until their freshness window expires. Unverified observations do not alter graph costs.

## December 7, 2026 revision: real roads and drive-time reach

The October portfolio figures showed the eight-segment synthetic fixture, a collector diagram and a validation record, so they could not show what the workflow does with a real network. This revision runs the same schema on the Dallas, Texas street network from OpenStreetMap (© OpenStreetMap contributors, Open Database License 1.0) and replaces the figures.

| Change | Detail |
| --- | --- |
| OpenStreetMap import | `tools/extract_osm_pbf.py` cuts one city (by Wikidata ID) plus a margin from a PBF extract; `tools/fetch_osm.py` asks Overpass for the same files (not yet exercised end to end). `tools/import_osm_roads.py` splits ways only at shared OSM nodes, maps direction and speed tags with explicit rules, loads `routing.roads` through the existing contract, and records every decision per road in the `osm` schema |
| Speed rules from data review | Unit-less `maxspeed` values read as mph for the US extract (133 ways); a 5 mph tag on 0.7 miles of a secondary road treated as a tagging error; untagged freeway ramps fixed at 45 mph instead of the 65 mph median of tagged ramps, which mostly carry the mainline limit |
| Partial-edge reach | `routing.reachable_edges(start_vertices, budget_seconds)` returns directed edge pieces reachable from one or many starts, cut where the budget runs out and split where arrivals from both ends meet, so reachable length is never double counted |
| Defect found at city scale | Cut pieces shorter than 0.04 inch (1 mm) collapsed to points and broke the typed result; they are now omitted, with a regression test |
| Figures | Six maps computed from the Dallas network replace the five October panels (three synthetic-fixture maps, a collector diagram and a validation record); every number on them is queried at render time and saved in `portfolio-screenshots/figure-data/`. They report US customary units (miles, feet at block scale, mph); PostGIS still computes in meters, and each shown value is stored with its unrounded meters |

Data limits found while reviewing the Dallas network, and left as documented limits: node barriers such as gates and bollards are not modeled; toll and managed lanes carry no price; reversible express lanes are closed; OpenStreetMap lists 50 of the city's 59 fire stations, so figure 05 uses the City of Dallas station layer instead.

## Remaining work

- Audit the OpenStreetMap import (connectivity, grade separation, speed units and direction tags) against an authoritative road inventory; the Dallas run checked them only for internal consistency.
- Add authoritative connectivity and turn/access restrictions where needed.
- Validate traffic segment and travel-direction matching, then define freshness, closure, and speed-fallback policies before changing costs.
- Add justified polygon construction if area isochrones are needed; partial-edge reach along the network is implemented.
- Benchmark a stated dataset and workload. Original README timings were historical notes with no reproducible request counts, hardware record, or measurement procedure.

These are scope boundaries, not claims of completed functionality. The original review accessed no existing operational database and made no TomTom requests. Subsequent repository publication is documented in [PUBLICATION.md](PUBLICATION.md).

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
