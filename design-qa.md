# Portfolio figure design QA

Final result: passed, with the known limits listed at the end.

Current set: six figures computed from the Dallas, Texas OpenStreetMap network, rendered December 7, 2026. They replace the five October panels (three synthetic-fixture maps, a collector diagram and a validation record); that set and its QA record remain in Git history.

## Evidence

- Exports: `portfolio-screenshots/png/01-graph-building.png`, `02-dallas-network.png`, `03-one-way-return.png`, `04-drive-time.png`, `05-fire-station-reach.png`, `06-bridge-closure.png`.
- Size: 2400 × 1350 pixels each, from a 1600 × 900 CSS page at a 1.5 device scale in headless Chrome.
- Numbers: `portfolio-screenshots/figure-data/<name>.json` holds every shown number with its SQL, and under `display_units` the unrounded meters behind each shown mile, foot or mph value. `portfolio-screenshots/provenance.json` records the PNG, data and script hashes.
- Final render: all six in sequence on an otherwise idle database, from fresh queries (figures 05 and 06 with `--refresh`).

## Review process

1. Each figure was built from the database by its own script, with every number queried at render time.
2. An independent reviewer per figure re-derived the numbers with separate SQL, and another reviewed the design: readability at full size and at the 438-pixel gallery thumbnail, collisions, legends, scale bars and attribution. Confirmed findings were fixed.
3. All displayed measurements were converted to US customary units: miles for road length, feet at block scale, mph for speeds.
4. A second round re-verified figure 05 from its own routing call (its routing rows were byte-identical to the figure's), reviewed figure 05's design, reviewed the six figures as one set, and audited every published claim in the documentation and the website text. It returned 67 findings.
5. The confirmed findings were fixed in all six figures and in the text; an independent checker confirmed each figure's fixes and looked for regressions.
6. After the final render, every PNG was inspected at full size and as a 438-pixel thumbnail, and all 82 display values were recomputed from their meters.

## Visual assessment

| Surface | Result |
| --- | --- |
| Typography | Segoe UI throughout; titles state the finding, subtitles say how to read the figure. Smallest text 12 CSS pixels. No clipped or colliding text found after the final render. |
| Layout | Shared header, side panel and footer; maps north-up at equal scale within a figure; callouts placed by query where they cover the least emphasized road. |
| Color | Blue `#257de0` and orange `#f47230` for two-way comparisons; a four-step blue ramp for drive-time bands (darker is nearer); red `#dc3c3d` only for the closed bridges. Text uses the ink and muted tokens only. |
| Maps | Every map carries a scale bar in miles or feet and "© OpenStreetMap contributors"; figure 05's footer also credits City of Dallas Open Data. |
| Units | Miles with one decimal for road length, two for trip length, whole feet at block scale, whole mph. Sentences spell out miles, feet and minutes; compact labels use mi, ft, min. No metric unit appears in any figure. |
| Copy and evidence | All times are labeled modeled free-flow times. A shown length difference equals the difference of the shown values; time gaps computed from unrounded times say so. |

## Verification

- All six PNGs are 2400 × 1350.
- 82 display values recompute from their unrounded meters. Figure 05's "> 8" bar is the shown total minus the other shown bars (67.0; 66.9 before rounding), so its bars add up to the totals beside them.
- Shared numbers agree across figures: 5,229.8 miles in 02 and 05; 1,671.2 miles in 04 and 06; 184,020 edges in 01, 02 and 06; 59 stations; the 40 mph secondary-road default in 01 and 02.
- `sql/dallas_examples.sql` reproduces the figure 03, 04 and 05 numbers.
- The local gallery was rebuilt from `captions.json`; a headless Chrome render at 1440 pixels shows all six cards, captions and links.
- The map attribution now uses the muted text token (`#43505d`, about 7.5:1 on the map surface); footer and fine print use `#6b7884` (about 4.5:1 on white). These are scoped contrast checks, not an accessibility certification.

## Second-round changes

- Figure 01: the inset header counts the crossings it shows ("4 of the 13 crossings"); the two bridge-deck junctions are drawn as diamonds above the crossing rings, with their own legend row; one-way legend wording; one street-name style; S Akard St labeled.
- Figure 02: class medians marked as computed across the Dallas-area extract; "each side of a divided road counts separately"; code identifiers kept lowercase.
- Figure 03: "modeled" in the title.
- Figure 04: notes that 84.8 of the 1,671.2 miles lie outside the city limits; inset attribution and "out at 4:11"; minutes spelled out in sentences; no line breaks inside proper names.
- Figure 05: times measured "from" the nearest station (the search runs outward from the stations); the 14.1 miles of closed express lanes disclosed inside the freeway figure; bars that add up; callouts named as areas ("Shaded area along ...") instead of street corners; the city-limits caveat placed in the legend and fine print, including a Duncanville station 0.8 miles from the southwest area; outlined shaded areas; the Highland Park and University Park enclave labeled; the length of orange drawn under blue stated (150.7 miles); legend heading, water row, subtitle and wording fixes.
- Figure 06: five open bridge segments closed (the reversible express lanes are closed in both runs); "from unrounded times" beside the time changes; "US 67 · Marvin D Love Freeway" naming as in figure 04; a legend row for roads beyond the reach; return-trip and compute-time wording; italic water labels.
- All figures: the footer date reads "Dec. 6, 2026"; darker attribution text.

## Credit line, December 25, 2026

- All figures: the footer ends with "© 2026 Esad Kopru" before the figure number. The six were drawn again for it from the same network (figures 05 and 06 from their saved routing rows) and compared with the earlier ones pixel by pixel: figures 01 and 03 differ only in the footer; in the other four the map's antialiasing also differs, by at most 13 of 255 steps and nearly everywhere by 2 or less, because the database returns the streets in no fixed order. Every recorded number stayed the same.

## Known limits

- Figure 05: the shaded areas are outlined at full size but still faint in the 438-pixel thumbnail; the "Downtown" label is omitted because its point sits among station markers; thin orange lines are about 2.6:1 against the map surface, so the bars, legend and labels carry the same information.
- Figure 06: the callout box covers about 1.3 miles of a still-reached freeway south-east of downtown.
- Figure 01: one deck junction lies about 1 foot from two crossing rings in the data, so at full size its diamond sits inside them; the legend explains the symbols.
- The gallery's keyboard viewer was not re-tested in a browser; its script is unchanged and the static render was checked.

---

© 2026 Esad Kopru, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Reuse must credit Esad Kopru: [CREDITS.md](CREDITS.md).
