# Dallas road network report

One local page that brings the Dallas results, the six portfolio figures and the interactive drive-time map together: a header with the data snapshot, key findings, the figures with their captions and key numbers, the embedded map, how the results are computed and checked, their limits, and the sources. All times on the page are modeled free-flow times; nothing on it is a response time, service coverage, traffic or live data.

| Path | Role |
| --- | --- |
| `tools/report/build_report.py` | Builds the report from the sources below; stops with a clear message when a source or a value it needs is missing |
| `tools/report/template.html` | The page structure, styles and the small inline script; its prose holds no digits |
| `tools/report/check_report.mjs` | Opens the built report in headless Chrome, checks it and saves screenshots (Node 24, no dependencies) |
| `tests/test_report.py` | Unit tests of the build (no database, browser or Node; a stub map in a temporary folder) |
| `outputs/dallas-report.html` | The built report (`outputs/` is ignored by Git) |
| `outputs/report-figures/` | Copies of the six figure PNGs, so `outputs/` is self-contained |
| `outputs/dallas-drive-time-map.html` | The single-file map from `tools/interactive_map/build_page.py`, embedded by the report |
| `outputs/report-checks/` | Screenshots from the last run of `check_report.mjs` |

## Build and open

The report embeds the single-file map, so build the map first (see [tools/interactive_map/README.md](../interactive_map/README.md)); the database is not needed for the report itself.

```powershell
.\.venv\Scripts\python.exe -B tools\interactive_map\build_page.py   # only if outputs\dallas-drive-time-map.html is missing
.\.venv\Scripts\python.exe -B tools\report\build_report.py          # --out <folder> writes elsewhere
```

Open `outputs/dallas-report.html` by double-clicking it; nothing is hosted. The page loads its typefaces from Google Fonts, and the embedded map loads its map library and basemaps from their public hosts, so both want an internet connection. Without one the report still reads in fallback fonts.

- **Appearance**: Auto, Light or Dark, stored under the map's own key (`dallas-map-appearance`), so the report and the map keep the same choice. Auto follows the system setting. A change reloads the embedded map if it has loaded, so that it picks the choice up.
- **Map views**: the three buttons above the map, and *Explore on the map* under figures 04, 05 and 06, switch the embedded map by its address fragment (`#drive-time`, `#fire-stations`, `#bridge-closure`) without reloading it and without adding to the browser history. The map's own View control can change the view as well, and the report cannot read the map's state back from a file opened from disk, so the buttons show no selected state. *Open the map full screen* opens the map file itself, in its default view.
- **Scrolling**: a transparent shield over the map keeps the mouse wheel and drags on the page until the map is clicked or tapped; it comes back when the pointer is on the page outside the map. Keyboard users can Tab into the map directly.
- **Print**: light colors, figures at full width with their captions, the method text even when its section is closed, the addresses of the source links, and one line naming the map file in place of the map.

## Where the numbers come from

Every number on the page is read from a data file at build time; none is typed by hand.

| Source | What the report takes from it |
| --- | --- |
| `portfolio-screenshots/figure-data/0N-*.json` | The findings, the stat tiles and each figure's key numbers, as the figures' own display strings (for example `numbers.cumulative_8_min_m.display`); raw counts get thousands separators; time budgets come from the recorded parameters in seconds |
| `portfolio-screenshots/captions.json` | The summary (`intro`), and each figure's step label, title, caption and alt text |
| `portfolio-screenshots/provenance.json` | The OpenStreetMap snapshot date and extract, the license version, the fire-station download and the software versions |
| `tools/interactive_map/page/index.html` | Not numbers: the interface color tokens (light and dark) and the Google Fonts link, so the report and the map cannot drift apart |

Figure headings use the figure number from the file name, and the footer gives the date the report was built. `tests/test_report.py` enforces the rule: it renders the report, takes every number-like token, with its sign, from the visible text (and from alt texts), and requires each one to appear in the source fields the page may draw on: display strings, names, captions and texts, the counts, budgets and dates the build formats itself, and the figure numbers. SQL, queries, hashes, coordinates and ids stored in the same files do not count. It also requires that `template.html` and the `TEXT` prose hold no digit at all, and that no other string in `build_report.py` does either, apart from docstrings, error messages, format specs, regular expressions and figure numbers.

## Checks

```powershell
.\.venv\Scripts\python.exe -B -m unittest tests.test_report -v
node tools\report\check_report.mjs
```

`check_report.mjs` opens `outputs/dallas-report.html` from disk at 1440 × 900, 834 × 860 and 390 × 844 (phone emulation) and checks that the report logs no console error or uncaught exception, that all six figures load, that nothing scrolls sideways, that the appearance switch works (Light, Dark, and Auto under an emulated system setting) and that a loaded map follows it, that the three view buttons and the three *Explore on the map* buttons switch the embedded map by its hash without reloading it or adding a history entry (the latter also scroll to the map), that the shield keeps the wheel on the page until a click, that print shows the method text and the map line but not the map or the controls, and that nothing scrolls sideways at 320 px either. It saves screenshots of the top, the findings, a figure, the map section, the dark theme, the printed method and the phone layout to `outputs/report-checks/`. Set `CHROME` to use a browser at another path, or `REPORT` to check a report file elsewhere.

## Licensing

Road data © OpenStreetMap contributors, available under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/); see [openstreetmap.org/copyright](https://www.openstreetmap.org/copyright). The report and the figures are derived from OpenStreetMap data and carry that attribution. Fire stations are from City of Dallas Open Data. The embedded map's basemaps are OpenFreeMap (© OpenMapTiles, data from OpenStreetMap) and USDA and USGS, The National Map: Orthoimagery. The typefaces, Barlow Semi Condensed and Public Sans, are served by Google Fonts under the SIL Open Font License.
