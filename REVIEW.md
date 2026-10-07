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
| High | Every road bidirectional and all costs based on 50 km/h | Explicit B/FT/TF/N direction and per-road speed rules |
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

## Remaining work

- Validate import mapping, topology, grade separation, speed units, and direction codes on authorized real roads.
- Add authoritative connectivity and turn/access restrictions where needed.
- Validate traffic segment and travel-direction matching, then define freshness, closure, and speed-fallback policies before changing costs.
- Add partial-edge reachability and justified polygon construction to produce isochrones.
- Benchmark a stated dataset and workload. Original README timings were historical notes with no reproducible request counts, hardware record, or measurement procedure.
- Confirm code ownership and select a release license before publication.

These are scope boundaries, not claims of completed functionality. The original review accessed no existing operational database and made no TomTom requests. Subsequent repository publication is documented in [PUBLICATION.md](PUBLICATION.md).
