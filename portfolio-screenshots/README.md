# Portfolio figures

Six matching **2400 × 1350 pixel PNGs** (16:9) computed from the Dallas, Texas street network in OpenStreetMap. Each figure explains one step of the workflow: how roads become a graph, where its costs come from, directed routing, drive-time reach from one start and from many, and a closure scenario. Lengths are reported in miles (feet at block scale) and speeds in mph; all times are modeled free-flow times.

Open [index.html](index.html) in a browser to review the collection. Select any image to enlarge it; use the arrow keys or Previous and Next buttons to browse. Escape closes the viewer and returns focus to the selected thumbnail. Full-size and download links are available under every image.

## Image files and captions

| Figure | Caption |
| --- | --- |
| [01: Junctions only where OpenStreetMap nodes are shared](png/01-graph-building.png) | Blocks beside Dallas City Hall: OpenStreetMap way 10011403 (Cadiz St) is cut into 5 routable edges where it shares nodes with cross streets. Street bridges cross I-30 and freeway ramps 13 times with no shared node: 0 junctions. |
| [02: The Dallas network and where its costs come from](png/02-dallas-network.png) | 5,229.8 miles of OpenStreetMap roads inside the City of Dallas, colored by modeled free-flow speed. Each edge costs length ÷ speed per open direction; 99.6% of in-city road length lies in the largest strongly connected component. |
| [03: One-way streets and the trip back](png/03-one-way-return.png) | Fastest modeled routes both ways between two Dallas street corners on the directed OSM graph: 1:58 min out over the one-way Houston Street Viaduct, 3:38 min back via Commerce Street. One-way rules account for the whole gap. |
| [04: Drive-time reach from City Hall, partial blocks included](png/04-drive-time.png) | From Dallas City Hall, routing.reachable_edges finds 1,671.2 miles of OpenStreetMap road within 8 modeled free-flow minutes (84.8 miles outside the Dallas city limits), partial blocks included, colored in 2-minute bands. |
| [05: Road within 4 modeled minutes of a fire station](png/05-fire-station-reach.png) | One routing call from 59 City of Dallas fire stations: 92.5% of the city's 5,229.8 miles of road lies within 4 modeled minutes of the nearest station; the largest areas beyond lie along Mountain Creek Parkway and Dowdy Ferry Road. |
| [06: What closing I-35E's Trinity River bridges changes](png/06-bridge-closure.png) | A rolled-back what-if on the real Dallas network: closing the five open segments of I-35E's Trinity River bridges adds 54.7 seconds to the modeled City Hall–Tenth Street trip and cuts City Hall's 8-minute reach by 159.4 miles. |

## Use on a portfolio

Copy the individual PNG files from `png/` into the portfolio's image directory. Keep their 16:9 proportions, set image width to 100% of the available frame, and use `object-fit: contain` when a fixed frame is required. The gallery preserves each complete image without cropping or stretching.

Use the captions above and the alternative text in [captions.json](captions.json). Keep the credits and the modeled free-flow qualifier with the figures: © 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), road data © OpenStreetMap contributors (ODbL), fire station locations from City of Dallas Open Data, and times from posted or class-default speeds with no traffic, signals or turn delays. Figure 05 shows road length within a drive time, not response times or service coverage.

`index.html`, `gallery.css`, and `captions.json` form a self-contained local gallery with no external fonts, libraries, or network dependencies. This gallery has not been deployed.

Every figure shows both credits and carries the author, the copyright notice and the license inside the PNG file, so they stay with a copy. A crop that loses the footer needs them in its caption; [CREDITS.md](../CREDITS.md) has the line to use.

## Sources and reproduction

The figures are drawn by the scripts in [tools/figures/](../tools/figures/README.md) from an isolated database holding the imported Dallas extract. Map layers come straight from PostGIS (`ST_AsSVG` after projecting to UTM zone 14N); headless Chrome renders each HTML page at 1600 × 900 with a 1.5 device scale, producing true 2400 × 1350 PNGs. No web fonts or map tiles are used.

| Path | Content |
| --- | --- |
| `png/` | The six figures |
| `figure-data/` | Every number shown on each figure, with the SQL or parameters that produced it and, under `display_units`, the unrounded meters behind each shown mile, foot or mph value |
| `captions.json` | Gallery titles, captions and alternative text; `tools/figures/build_gallery.py` rebuilds `index.html` from it |
| `provenance.json` | PNG dimensions and SHA-256 hashes, the hashes of each figure's data file and script, the data snapshots and software versions |

The HTML pages behind the PNGs are written to `pages/`, which Git ignores; rerunning a script recreates its page. To rebuild everything, follow [tools/figures/README.md](../tools/figures/README.md).

## Visual checks

Every figure was looked at full size and as a 438-pixel gallery thumbnail after its final render, and each was checked independently for data and for design; [design-qa.md](../design-qa.md) is the review record. All six PNGs are 2400 × 1350. Every map carries a scale bar in miles or feet and the OpenStreetMap attribution, and every footer the credit of Esad Kopru; the smallest text is 12 CSS pixels; no metric unit appears in any figure. Colors come from one validated palette: blue and orange for a two-way comparison, a four-step blue ramp for drive-time bands, red only for a closed road.

The gallery page was rebuilt from `captions.json`, and a headless Chrome render of it at 1440 pixels wide shows all six cards with their captions and links.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](../CREDITS.md).
