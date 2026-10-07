# Publication boundaries

This repository contains a sanitized network-building prototype and synthetic demonstration. Its initial GitHub release is private. Private visibility is an access setting, not permission to upload credentials or operational records.

## Included contents

Python and SQL source, the synthetic SQL fixture, tests, dependency requirements, example configuration with blank secrets, documentation, and the current five portfolio images with their synthetic export and editable layouts. Synthetic coordinates do not constitute a released municipal road network. The demo runs without a TomTom account.

## Local-only contents

- `.env`, passwords, API keys, and connection files.
- `.local-original/`, preserving the six original files and SHA-256 hashes.
- `.local-validation/`, containing the synthetic test database and local test output.
- `.venv/`, raw road files, database dumps, API response exports, and operational logs.
- Earlier image sets in `portfolio-screenshots/versions/` and local agent/editor configuration.

These locations and common data formats are covered by `.gitignore`. An ignore file does not establish ownership or scan arbitrary files for secrets. Inspect the actual staged file list before publication.

## Publication controls

1. The initial history is created from an explicit file allowlist; historical source archives are not imported.
2. Staged source and image metadata are checked before the first push. Secret values, private local paths, internal hosts, operational data, and private contact details are excluded.
3. A repository-scoped GitHub noreply address is used for commit authorship rather than a personal email address.
4. Repository visibility and the remote commit are verified after pushing. Check [VALIDATION.md](VALIDATION.md) for hosted-check evidence.
5. No license grant is included. Public redistribution and a license require a separate ownership decision. Vendor roads and API exports remain excluded.
6. Describe this as a network-building prototype with synthetic validation. Traffic-aware isochrones remain unfinished.

No paid API request is required to demonstrate graph construction, routes, reachability, or mocked ingestion tests.
