# Credits and reuse

*Road Network Building with PostGIS and pgRouting* is by **Esad Kopru**, © 2026: the code, the documents, the figures, the interactive map and the report.

You may copy, share and adapt any part of it, also commercially, **if you credit Esad Kopru**. The licenses below make that a condition, not a courtesy: a copy without the credit is not licensed.

## What your copy must carry

| You reuse | License | Your copy must carry |
| --- | --- | --- |
| **Code**: Python, SQL, JavaScript, style sheets and the code of the pages | [BSD 2-Clause](LICENSE) | The copyright notice "Copyright (c) 2026, Esad Kopru" with the license's conditions and disclaimer: in the source, and in the documentation of anything you ship without source |
| **Documents, figures, graphs, the report and its PDF, and the text and pictures of the map** | [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/) | Esad Kopru's name and copyright notice, a link to the source, the name of the license with its link, and a note if you changed something |
| **Map data** in `docs/data/`: the simplified roads and the modeled times | [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/) | The notices in the files, "© 2026 Esad Kopru" and "© OpenStreetMap contributors", with a link to the license. A database made from it must be offered under the same license |

Figures, graphs and pictures of the map also need the road data credit, "Road data © OpenStreetMap contributors (ODbL)". Don't crop either credit off a figure; if you must, put both in the caption.

These terms don't limit what copyright law allows without permission, such as a short quotation. For those uses, and for a number or a method taken from this work, please cite it as shown below.

## Credit lines to copy

**A figure or a graph**

> Figure: Esad Kopru, [Dallas road network report](https://efkopru.github.io/postgres-routing-network/report/), 2026, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Road data © OpenStreetMap contributors (ODbL).

**A picture of the interactive map**

> Map: Esad Kopru, [Dallas Drive-Time Map](https://efkopru.github.io/postgres-routing-network/), 2026, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Road data © OpenStreetMap contributors (ODbL). Basemap: OpenFreeMap © OpenMapTiles.

If the picture shows the Imagery basemap, name "USDA, USGS The National Map: Orthoimagery" as well.

**Text**

> From "Road Network Building with PostGIS and pgRouting" by Esad Kopru, 2026, https://github.com/efkopru/postgres-routing-network, CC BY 4.0. Shortened.

End with what you changed, or leave the last word out if you changed nothing.

**Code**: keep the two lines at the top of each file and copy [LICENSE](LICENSE) along.

```text
Copyright (c) 2026, Esad Kopru (https://github.com/efkopru/postgres-routing-network). Copies must keep this notice.
SPDX-License-Identifier: BSD-2-Clause
```

## How to cite this work

> Kopru, Esad (2026). Road Network Building with PostGIS and pgRouting. https://github.com/efkopru/postgres-routing-network

> Kopru, Esad (2026). Dallas road network report. https://efkopru.github.io/postgres-routing-network/report/

> Kopru, Esad (2026). Dallas Drive-Time Map. https://efkopru.github.io/postgres-routing-network/

[CITATION.cff](CITATION.cff) holds the first one in the format that GitHub's "Cite this repository" button and reference managers read.

## Work by others

The licenses above cover this project's own work. These parts belong to others, keep their own terms, and need their own credit:

- **Road data**: © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright), from Geofabrik's Texas extract.
- **Fire station locations**: City of Dallas Open Data, *Fire Stations* (dataset aiuh-nfe2).
- **Basemaps of the interactive map**, loaded from their own hosts: [OpenFreeMap](https://openfreemap.org/), [© OpenMapTiles](https://www.openmaptiles.org/), data from OpenStreetMap; USDA and USGS, [The National Map](https://www.usgs.gov/programs/national-geospatial-program/national-map): Orthoimagery.
- **Map library**, loaded from its own host: MapLibre GL JS.
- **Typefaces**, served by Google Fonts under the SIL Open Font License: Barlow Semi Condensed and Public Sans.
- **Software it runs on**, installed separately: PostgreSQL, PostGIS, pgRouting, Python and the packages in `requirements.txt` and `requirements-osm.txt`.

## Where the credit stands

The credit is on every page and figure, at the foot of every page of the PDF, at the top of every code file and at the end of every document. The figures, the picture of the map and the PDF also carry it inside the file, as author, copyright and license fields. [tools/credits.py](tools/credits.py) holds the wording, and `tests/test_credits.py` fails when one of these places lacks it.
