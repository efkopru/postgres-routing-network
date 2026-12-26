# Publication boundaries

This repository contains a sanitized network-building prototype, a synthetic test fixture, and the tools that run the same workflow on OpenStreetMap roads for Dallas, Texas. Its first GitHub release, in October 2026, was private. The owner made the repository public on December 8, 2026, to publish the interactive map with GitHub Pages (https://efkopru.github.io/postgres-routing-network/). Public visibility does not change what may be uploaded: credentials and operational records stay out.

## Included contents

Python and SQL source, the synthetic SQL fixture, tests, dependency requirements, example configuration with blank secrets, documentation, the six portfolio figures (PNG) and the numbers each one displays (`portfolio-screenshots/figure-data/`), the scripts that rebuild them, the published interactive map in `docs/` (the page and its four data files), and the published report in `docs/report/` (the page, its PDF, copies of the six figures, a picture of the map, and `report.json` with their hashes). GitHub Pages serves both. The figures, the graphs and the report are produced works from OpenStreetMap data and carry its attribution beside the credit of their author, Esad Kopru. The map's simplified road data is derived from OpenStreetMap and offered under the Open Database License (ODbL) 1.0, as the map states. The demo runs without a TomTom account.

## Local-only contents

- `.env`, passwords, API keys, and connection files.
- `.local-original/`, preserving the six original files and SHA-256 hashes.
- `.local-validation/`, containing the local PostgreSQL cluster (the synthetic test database and the Dallas demonstration database) and local test output.
- `.venv/`, raw road files, database dumps, API response exports, and operational logs.
- `data/`: the OpenStreetMap extract (© OpenStreetMap contributors, ODbL), the City of Dallas fire-station layer, and figure caches. The extracted database and the figure pages, which embed full road geometry, are rebuilt locally rather than committed.
- Earlier image sets in `portfolio-screenshots/versions/` and local editor configuration.

These locations and common data formats are covered by `.gitignore`. An ignore file does not establish ownership or scan arbitrary files for secrets. Inspect the actual staged file list before publication.

## Publication controls

1. The initial history is created from an explicit file allowlist; historical source archives are not imported.
2. Staged source and image metadata are checked before the first push. Secret values, private local paths, internal hosts, operational data, and private contact details are excluded.
3. A repository-scoped GitHub noreply address is used for commit authorship rather than a personal email address.
4. Repository visibility and the remote commit are verified after pushing. Check [VALIDATION.md](VALIDATION.md) for hosted-check evidence.
5. The owner decided the ownership question and released the code under the BSD 2-Clause License (`LICENSE`) on December 8, 2026. Since December 25, 2026 the copyright notice names Esad Kopru, and the documents, the figures, the report and the text and pictures of the map are offered under CC BY 4.0, so every reuse has to credit Esad Kopru; [CREDITS.md](CREDITS.md) holds the terms. The figures are produced works from OpenStreetMap data and carry its attribution as well, and the map's simplified road data in `docs/data/` is offered under the Open Database License (ODbL) 1.0. Vendor roads and API exports remain excluded.
6. Describe this as a network-building prototype tested on Dallas OpenStreetMap roads with modeled free-flow times. Traffic-aware routing and isochrone polygons remain unfinished.
7. Keep the credit of Esad Kopru and the OpenStreetMap attribution with every published figure and with the published map; `tests/test_credits.py` checks both. The NCTCOG Roads 2024 layer was considered and not used: its terms prohibit reproduction or redistribution without NCTCOG's written consent.
8. The report's PDF is written only when no local file path, local web address or user name is found in it (`tools/report/print_report.mjs`), and its links lead to public addresses.
9. Before the repository was made public, its full history (every commit and file) was checked for secret values, private local paths, personal e-mail addresses and internal hosts; none were found, and every commit uses the GitHub noreply address.

No paid API request is required to demonstrate graph construction, routes, reachability, or mocked ingestion tests.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
