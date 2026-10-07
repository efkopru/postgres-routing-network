# Portfolio screenshots

Five matching **2400 × 1350 pixel PNGs**, with a 16:9 aspect ratio, warm neutral backgrounds, white panels, navy text, and cobalt and violet route accents. The images present the project's synthetic demonstration and documented local validation.

**Current design: v4, Routing Atlas Light.** The second image is the visual reference and remains byte-identical to v3. The overview, reachability summary, traffic schema, and validation panels now share its white surfaces, dark text, and restrained colored rules. Earlier image sets and their generator snapshots are retained only in the author's ignored local archive. They are not included in the repository; the current set and its editable sources are included.

Open [index.html](index.html) in a browser to review the collection. Select any image to enlarge it; use the arrow keys or Previous and Next buttons to browse. Escape closes the viewer and returns focus to the selected thumbnail. Full-size and download links are available under every image.

## Image files and captions

| Image | Portfolio caption |
| --- | --- |
| [01: Network overview](png/01-network-overview.png) | Eight synthetic road segments become a directed graph with explicit direction permissions, geodesic lengths, and travel costs in seconds. |
| [02: Directed route comparison](png/02-directed-routes.png) | The A-to-C route uses edges 1 and 2 at 18.691 seconds. The return uses edges 3, 4, and 5 at 40.871 seconds under the fixture's modeled base costs. |
| [03: Reachable vertices within a time budget](png/03-time-budget.png) | A 20-second query returns four reachable vertices using current modeled base costs. This output represents network vertices, not an isochrone polygon. |
| [04: Traffic observation workflow](png/04-traffic-observations.png) | The separate Python collector supports bounded requests, validated observations, atomic writes, and freshness filtering. Observations do not currently change route costs. |
| [05: Validation evidence](png/05-validation-evidence.png) | The October 6, 2026 local record includes 21 mocked Python tests, synthetic SQL assertions, and database integration checks on PostgreSQL 18.4, PostGIS 3.6.2, and pgRouting 4.0.1. |

## Use on a portfolio

Copy the individual PNG files from `png/` into the portfolio's image directory. Keep their 16:9 proportions, set image width to 100% of the available frame, and use `object-fit: contain` when a fixed frame is required. The gallery preserves each complete image without cropping or stretching.

Use the captions above and the alternative text in [captions.json](captions.json). Keep the synthetic demonstration context with the images. Routes use modeled base costs; the traffic workflow is separate and the reachability output contains vertices. The evidence image summarizes the executed local checks recorded in [VALIDATION.md](../VALIDATION.md).

`index.html`, `gallery.css`, and `captions.json` form a self-contained local gallery with no external fonts, libraries, or network dependencies. This gallery has not been deployed.

## Sources and reproduction

[palette.json](palette.json) is the editable source of the presentation colors and semantic roles. The page builder writes [palette.css](palette.css) from those tokens and uses the same values in the graph diagrams. The gallery's colors are synchronized with this palette.

| Role | Historical v2 | v3 palette retained for v4 |
| --- | --- | --- |
| Canvas | `#F6F5F0` | `#F7F5EE` |
| Dark panels | `#142F3A` | `#10263D` |
| Outward route / reachable vertices | `#078779` | `#2459D3` |
| Return route | `#586CAD` | `#7552A3` |
| Accent on dark panels | `#8EDAC5` | `#DDF38B` |
| Secondary text on light | `#52676E` | `#536574` |
| Closed road on light | `#BD644C` | `#B74F3E` |
| Closed road on dark | `#EBAD8F` | `#F5A28A` |

The current light panels use white surfaces, navy text, cobalt and violet route colors, and green validation labels. Citron remains only in the small folio marker. Dark-surface tokens are retained for archived-theme support; current map closures use dashed red strokes on light backgrounds.

`data.json` contains an actual read-only export from the isolated synthetic database. The exporter rejects altered road inputs and inconsistent derived costs. The validation screenshot references the existing October 6, 2026 validation record; exporting visuals does not rerun the test suite.

The five presentation pages are in `pages/`; `screenshots.css` defines their shared layout. `provenance.json` records PNG dimensions and SHA-256 hashes of images, rendered pages, palette, exported data, and source files. `render-audit.json` records browser errors and layout bounds. `design-audit.json` records calculated color contrast, baseline preservation, image dimensions, and static gallery checks.

To rebuild from the included data export, run from the project root:

```powershell
.\.venv\Scripts\python.exe tools/build_portfolio_pages.py
node tools/render_portfolio_screenshots.cjs
```

Rendering requires Playwright available to Node.js and an installed Chrome browser. Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to use another compatible Chromium executable. No external fonts, map tiles, or image-generation service is used. The browser renders at 1600 × 900 with a 1.5 device scale, producing true 2400 × 1350 PNGs.

To refresh the data, use a dedicated database with the unchanged synthetic fixture, set `ROUTING_TEST_DSN` through the environment, and run `tools/export_portfolio_data.py` before rebuilding pages. Do not point the exporter at an operational database.

## Visual checks

All five v4 images were inspected for layout, readability, and preserved data. Every PNG was verified at 2400 × 1350. The final render reported no browser errors and no content crossing the shared footer or frame boundaries. Both route diagrams retain identical scale and framing. The comparison uses the exported unrounded route costs: return / outward = 2.1867265, displayed as 2.19×. The 20-second axis places its midpoint at exactly half the bar width, and A retains a zero-length bar. See [design-qa.md](../design-qa.md) for the review record.

Twenty-three explicit foreground/background checks passed: 19 normal-text pairings meet 4.5:1, and four graph-stroke pairings meet 3:1. The lowest checked normal-text ratio is 4.805:1. This is a scoped contrast check, not a claim of complete accessibility certification.

The gallery is unchanged from v3, retaining its existing light theme. Static checks confirm all 16 local asset references resolve, the five images remain intact, and the viewer JavaScript is unchanged from v2. The earlier interaction checks at 1600 × 1000 and 390 × 844 remain historical evidence. They were not rerun during this design pass; the in-app browser blocks local `file:` URLs. The PNG exports were reviewed directly.
