# Validation record

Executed October 6, 2026 on Windows using an isolated temporary PostgreSQL cluster and wholly synthetic data. No existing operational database or TomTom account was used.

## Observed environment

| Component | Version |
| --- | --- |
| Python | 3.11.6 |
| PostgreSQL | 18.4 |
| PostGIS | 3.6.2 |
| pgRouting | 4.0.1 |
| psycopg2-binary | 2.9.13 |
| requests | 2.34.2 |
| python-dotenv | 1.2.4 |

Dependency ranges are in `requirements.txt`; this record identifies the versions used for this run, not a cross-platform lockfile. pgRouting 3.8 API compatibility is intended but that runtime was not executed.

## Results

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

## Demonstration results

On the synthetic fixture, the A-to-C route uses edges `[1, 2]`, measures approximately **186.906 meters**, and costs **18.691 seconds** at 36 km/h. The reverse trip uses `[3, 4, 5]` and costs approximately **40.871 seconds** because edge 2 permits travel only in its forward direction. These are fixture expectations, not real-world travel-time estimates.

## Limits of the evidence

No live API response, real-road import, real-world route accuracy, traffic matching, polygon isochrone, large-network performance, or hosted deployment was validated. The GitHub workflow is prepared but has not run on GitHub. Local Windows results do not establish Linux or other database-version compatibility.

The temporary cluster was stopped after validation; it and local logs are excluded from publication. No original operational dataset was modified. The credential-pattern check is limited to common key formats and is not a comprehensive secret detector.
