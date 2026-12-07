# Publication boundaries

This repository contains a sanitized network-building prototype, a synthetic test fixture, and the tools that run the same workflow on OpenStreetMap roads for Dallas, Texas. Its initial GitHub release is private. Private visibility is an access setting, not permission to upload credentials or operational records.

## Included contents

Python and SQL source, the synthetic SQL fixture, tests, dependency requirements, example configuration with blank secrets, documentation, the six portfolio figures (PNG) and the numbers each one displays (`portfolio-screenshots/figure-data/`), and the scripts that rebuild them. The figures are produced works from OpenStreetMap data and carry its attribution. The demo runs without a TomTom account.

## Local-only contents

- `.env`, passwords, API keys, and connection files.
- `.local-original/`, preserving the six original files and SHA-256 hashes.
- `.local-validation/`, containing the local PostgreSQL cluster (the synthetic test database and the Dallas demonstration database) and local test output.
- `.venv/`, raw road files, database dumps, API response exports, and operational logs.
- `data/`: the OpenStreetMap extract (© OpenStreetMap contributors, ODbL), the City of Dallas fire-station layer, and figure caches. The extracted database and the figure pages, which embed full road geometry, are rebuilt locally rather than committed.
- Earlier image sets in `portfolio-screenshots/versions/` and local agent/editor configuration.

These locations and common data formats are covered by `.gitignore`. An ignore file does not establish ownership or scan arbitrary files for secrets. Inspect the actual staged file list before publication.

## Publication controls

1. The initial history is created from an explicit file allowlist; historical source archives are not imported.
2. Staged source and image metadata are checked before the first push. Secret values, private local paths, internal hosts, operational data, and private contact details are excluded.
3. A repository-scoped GitHub noreply address is used for commit authorship rather than a personal email address.
4. Repository visibility and the remote commit are verified after pushing. Check [VALIDATION.md](VALIDATION.md) for hosted-check evidence.
5. No license grant is included. Public redistribution and a license require a separate ownership decision. Vendor roads and API exports remain excluded.
6. Describe this as a network-building prototype tested on Dallas OpenStreetMap roads with modeled free-flow times. Traffic-aware routing and isochrone polygons remain unfinished.
7. Keep the OpenStreetMap attribution with every published figure. The NCTCOG Roads 2024 layer was considered and not used: its terms prohibit reproduction or redistribution without NCTCOG's written consent.

No paid API request is required to demonstrate graph construction, routes, reachability, or mocked ingestion tests.
