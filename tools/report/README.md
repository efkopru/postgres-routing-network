# Dallas road network report

One page that brings the Dallas results together: key findings, four graphs, the interactive drive-time map, the six portfolio figures with their captions and key numbers, how the results are computed and checked, their limits, and the sources. It is published at https://efkopru.github.io/postgres-routing-network/report/ and as a [PDF](../../docs/report/dallas-road-network-report.pdf). All times on it are modeled free-flow times; nothing on it is a response time, service coverage, traffic or live data.

| Path | Role |
| --- | --- |
| `tools/report/build_report.py` | Builds the report from the sources below; stops with a clear message when a source or a value it needs is missing |
| `tools/report/graphs.py` | Draws the four graphs as HTML and inline SVG |
| `tools/report/template.html` | The page structure, styles, print styles and the small inline script; its prose holds no digits |
| `tools/report/export_graph_data.py` | Writes `graph-data.json` from the published map's numbers and the Dallas database, after comparing its totals with the figures |
| `tools/report/graph-data.json` | The numbers behind the graphs, with their display strings |
| `tools/report/publish_report.py` | Writes the published copy into `docs/report/` |
| `tools/report/print_report.mjs` | Prints the published copy to PDF with headless Chrome and takes the picture of the map that stands in it (Node 24, no dependencies) |
| `tools/report/check_report.mjs` | Opens the built report in headless Chrome, checks it and saves screenshots (Node 24, no dependencies) |
| `tests/test_report.py` | Unit tests of the build, the graphs and the published copy (no database, browser or Node; a stub map in a temporary folder) |
| `docs/report/` | The published copy: `index.html`, the PDF, `figures/` (the six PNGs and the picture of the map) and `report.json` (the build date and the hashes that tie the PDF to the page) |
| `outputs/dallas-report.html`, `outputs/report-figures/` | The local copy, which opens from disk with the single-file map `outputs/dallas-drive-time-map.html` (`outputs/` is ignored by Git) |
| `outputs/report-checks/` | Screenshots from the last run of `check_report.mjs` |

## Build

Neither copy needs the database. Both embed the map, so build and publish the map first when it changed (see [tools/interactive_map/README.md](../interactive_map/README.md)).

```powershell
.\.venv\Scripts\python.exe -B tools\report\publish_report.py     # docs/report/index.html and the figures
node tools\report\print_report.mjs                               # the PDF; --map takes the map's picture again
.\.venv\Scripts\python.exe -B tools\report\build_report.py       # the local copy, with the new PDF beside it
```

`publish_report.py` keeps the date of the last build while nothing else on the page changes. `tests/test_report.py` fails when `docs/report/` is not what the sources give, or when the PDF was printed from another version of the page. Commit `docs/report/` with the change.

The graphs' numbers change only with the network or the routing results. To write them again, start the database that holds the Dallas network, export the map's data, and run:

```powershell
$env:ROUTING_DSN = 'host=localhost port=5441 dbname=routing_dallas user=postgres'
.\.venv\Scripts\python.exe -B tools\report\export_graph_data.py
```

## The page

- **Graphs**: road within reach of City Hall by modeled minute with the I-35E bridges open and closed; in-city road near a fire station by minute; the same by road class; and in-city road by class with a posted speed limit or a default. The lines and bars are drawn at build time, so they need no script and print as vectors. The page's script adds a reading line to the two line graphs, under the pointer or, with the keyboard's focus on a graph, by the arrow keys. *Show the numbers* opens the values as a table. The graphs wear the map's blue, orange and gray, which pass a check for the common color-vision deficiencies against both page backgrounds.
- **Map**: the three buttons above the map, and *Explore on the map* under two graphs and three figures, switch the embedded map by its address fragment (`#drive-time`, `#fire-stations`, `#bridge-closure`) without reloading it and without adding to the browser history. The map's own View control can change the view as well, and the local copy cannot read the map's state back from a file opened from disk, so the buttons show no selected state.
- **Scrolling**: a transparent shield over the map keeps the mouse wheel and drags on the page until the map is clicked or tapped; it comes back when the pointer is on the page outside the map. Keyboard users can Tab into the map directly.
- **Appearance**: Auto, Light or Dark, stored under the map's own key (`dallas-map-appearance`), so the report and the map keep the same choice. Auto follows the system setting. A change reloads the embedded map if it has loaded, so that it picks the choice up.
- **Connection**: the page loads its typefaces from Google Fonts, and the embedded map loads its map library and basemaps from their public hosts. Without a connection the report still reads in fallback fonts.

## Print and PDF

The print styles set US Letter in landscape, so that a figure fills the width of a page: the summary, the findings, two pages of graphs with their tables, a picture of the map with its address, one page per figure, the method with the checks, and the limits with the credit and the sources. Buttons, the live map and the appearance switch are left out, and the author's notice and the page number stand at the foot of every page. The PDF's bookmarks are the page's headings; `tests/test_report.py` compares the two.

`print_report.mjs` serves `docs/` on a local port, opens the report there and prints it. Before that it opens the tables and the method, replaces the PNG figures by JPEG copies of the same size, and gives every link its public address. It adds the author and the license to the PDF's properties, and to the picture of the map, because the browser writes neither. It writes nothing when it finds a local path, a local address or the user name anywhere in the PDF. The picture of the map is kept until `--map` asks for a new one, because the basemap changes from day to day.

## Where the numbers come from

Every number on the page is read from a file at build time; none is typed by hand.

| Source | What the report takes from it |
| --- | --- |
| `portfolio-screenshots/figure-data/0N-*.json` | The findings, the stat tiles and each figure's key numbers, as the figures' own display strings (for example `numbers.cumulative_8_min_m.display`); raw counts get thousands separators; time budgets come from the recorded parameters in seconds |
| `tools/report/graph-data.json` | The graphs, their tables and titles. The two curves are copied from `docs/data/meta.json`, so a graph and the map's time slider show the same values; lengths by road class and speed source come from the database |
| `portfolio-screenshots/captions.json` | Each figure's step label, title, caption and alt text |
| `portfolio-screenshots/provenance.json` | The OpenStreetMap snapshot date and extract, the license version, the fire-station download and the software versions |
| `VALIDATION.md` | The date and the software versions of the hosted database checks |
| `tools/credits.py` | The author, the year and the license of the credit |
| `tools/interactive_map/page/index.html` | Not numbers: the interface color tokens (light and dark), the graphs' three colors and the Google Fonts link, so the report and the map cannot drift apart |

Headings use the figure number from the file name, and the footer gives the date the report was built. The one exception is the labels of the graphs' axes, which are round values that `graphs.py` computes.

`tests/test_report.py` enforces the rule. It renders the report, takes every number-like token, with its sign, from the visible text, alt texts and tooltips, and requires each one to appear in the source fields the page may draw on. SQL, queries, hashes, coordinates and ids stored in the same files do not count. It also requires that `template.html`, the `TEXT` prose and the other strings of `build_report.py` hold no digit, apart from docstrings, error messages, format specs, regular expressions and figure numbers. For the graphs it compares every point of the lines and every bar with the data, checks that the axis labels stand on the same scale, and compares the curves and totals with the map's numbers and the figures.

## Checks

```powershell
.\.venv\Scripts\python.exe -B -m unittest tests.test_report -v
node tools\report\check_report.mjs                 # the local copy, from disk
node tools\report\check_report.mjs --published     # docs/report/ over a local web server
```

`check_report.mjs` opens the report at 1440 × 900, 834 × 860 and 390 × 844 (phone emulation); `--only=desktop`, `tablet` or `phone` runs one size, so that runs can go side by side. It checks that the report logs no console error or uncaught exception, that all six figures load, that nothing scrolls sideways (also at 320 px), that the graphs' lines, bars, labels and tables hold the values of `graph-data.json`, that the reading line works by pointer, touch and arrow keys and stays on the page, that the PDF link leads to the PDF, that the appearance switch works (Light, Dark, and Auto under an emulated system setting) and that a loaded map follows it, that the view buttons and the *Explore on the map* buttons switch the embedded map by its hash without reloading it or adding a history entry (the latter also scroll to the map), that the shield keeps the wheel on the page until a click, and that print shows the method text and the map's picture but not the live map or the controls. It saves screenshots to `outputs/report-checks/`. Set `CHROME` to use a browser at another path, or `REPORT` to check a report file elsewhere.

## Licensing

The report is by Esad Kopru, © 2026. Its text, graphs and figures may be reused under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) with that credit; [CREDITS.md](../../CREDITS.md) has the terms and ready-made lines. The page names the author under its title, under every graph and in *Credit and reuse*, with a reference to copy.

Road data © OpenStreetMap contributors, available under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/); see [openstreetmap.org/copyright](https://www.openstreetmap.org/copyright). The report, the graphs and the figures are derived from OpenStreetMap data and carry that attribution. Fire stations are from City of Dallas Open Data. The embedded map's basemaps are OpenFreeMap (© OpenMapTiles, data from OpenStreetMap) and USDA and USGS, The National Map: Orthoimagery; the picture of the map in the PDF shows the first and carries its credit line. The typefaces, Barlow Semi Condensed and Public Sans, are served by Google Fonts under the SIL Open Font License.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](../../CREDITS.md).
