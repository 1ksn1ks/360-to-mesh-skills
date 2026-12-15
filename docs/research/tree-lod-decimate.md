# Tree LOD decimate study: can Blender's Decimate reach the 3k `low` budget from TreeGen mobile?

Date: 2026-12-15 — full-coverage rerun of the 2026-12-14 sample study. Branch: `tree-lod`.
Research only — no pipeline code changed, no rule picked.
Question (from [tree-source.md](tree-source.md) open item 1 and method §2.4): the `low` tier allows
≤ 3k triangles per tree; TreeGen's `mobile` profile measures 5–12k for typical trees. Can Blender's
Decimate modifier get a mobile tree to ≤ 3k without ruining it — for **every** preset, not a sample?

Environment: Ubuntu, Blender 5.3.1 (hash 6dba84d904e6), Node v22.22.1. **Blender background mode
only** (`blender -b --factory-startup`), Cycles **CPU** (5 threads/render) — no bridge (9876/9877),
no browser, no GPU. Kit copy `/tmp/treelod` verified with `sha256sum -c SHA256SUMS`:
`TreeGen-Blender.zip` OK, `TreeGen-Engines.zip` OK (the other release zips are absent and not needed).

## Method

**Presets** — all 1362 entries of the kit's `species.json` (the generator's full preset list),
including non-tree kinds (shrub, palm, fern, cactus, …) so coverage is complete. Recipe per tree:
`{"species": …, "height": <catalog default height>, "seed": <23 conifer / 17 otherwise>,
"lod": {"profile": "mobile"}}`; height/seed/kind from the MIT repo catalogue (`repo/src/catalog.js`,
dumped with `work/dump_catalog.mjs`). The 8 presets of the 2026-12-14 sample run were already in
`results.csv` and were skipped (resume rule), keeping their measured rows.

**Profile class** — assigned geometrically from the generated mesh (`work/classify.py`), because the
catalogue's per-species `shape` field is a leaf shape (oak/needle/…), not a crown class. Rule:
leaf-vertex crown z-span `z0..z1`, max horizontal radius `r(f)` in the height band at fraction `f`
of the span, `rmax` overall. `columnar`: span ≥ 2·rmax and r(0.75) ≥ 0.7·rmax; `conical`:
r(0.25) ≥ 1.5·r(0.75) and r(0.25) > 0.5·rmax; otherwise `round`. Validated on the 8 sample trees:
6/8 match their nominal labels (oak/beech round, Lombardy/cypress columnar, spruce/redwood conical);
Ginkgo is geometrically columnar (narrow tall crown, r 3.9 m at h 10.9 m) and Scots Pine geometrically
round (broad, r25/r75 = 1.01 — no taper). The 8 sample rows keep their nominal labels.

**Decimate** — COLLAPSE only, one ratio `3000 / total_tris` on every mesh object (the only variant
that can reach the budget). Planar was dropped for full coverage on the sample run's structural
negative result: TreeGen leaf cards are isolated islands with no coplanar neighbours, so DISSOLVE
removes 0 % at 10–50° and the whole canopy at 90° (sample note, commit 84f2f45).

**Exact commands** (per tree, from `work/full_run.py`, 4 parallel workers):

```bash
node /tmp/treelod/blender/dist/blender/generator.cjs <slug>.ptt <slug>-recipe.json
blender -b --factory-startup --python-exit-code 1 \
  --python /tmp/treelod/blender/plugins/blender/treegen.py -- <slug>.ptt <slug>.blend
blender -b --factory-startup <slug>.blend --python work/stats.py      # tris, height, crown r, leaf health
blender -b --factory-startup <slug>.blend --python work/classify.py   # round/conical/columnar
blender -b --factory-startup <slug>.blend --python work/render_views.py -- work/renders <slug>_orig
blender -b --factory-startup <slug>.blend --python work/decimate.py -- <slug>_dec_collapse.blend collapse
blender -b --factory-startup <slug>.blend --python work/render_views.py -- work/renders <slug>_collapse
# IoU: alpha>127 masks, 8 side views at k*45 deg + 1 top view, fixed distance D = frame_r/tan(atan(18/50))
```

Measurements per blend: triangles, height (max z), crown radius (max horizontal distance from the Z
axis), leaf-card health (degenerate-face fraction, leaf bbox x-span change, leaf triangle retention).
`leaf_broken` uses the structural rule (degenerate fraction ≥ 0.20 or crown/bbox shrink > 15 %);
density loss is carried by IoU and retention, as in the sample run.

## Results (full coverage)

- Rows: 1365 collapse rows (8 planar-mix rows from the sample
  run are kept). Presets measured: 1365 of 1362; failures: 0.
- Budget: 1365/1365 rows reach ≤ 3,000 triangles after collapse.
- Silhouette IoU (9 views): median 0.949, mean 0.919,
  p10 0.786, min 0.461, max 1.000.

| class | n | IoU mean | IoU median | IoU min | budget ok | median Δh % | median Δcrown % | broken | median leaf retention |
|---|---|---|---|---|---|---|---|---|---|
| round | 1139 | 0.917 | 0.947 | 0.461 | 1139/1139 | 0.0 | 0.0 | 0 | 0.682 |
| conical | 144 | 0.916 | 0.926 | 0.69 | 144/144 | 0.0 | 0.0 | 0 | 0.586 |
| columnar | 82 | 0.959 | 1.0 | 0.693 | 82/82 | 0.0 | 0.0 | 0 | 0.94 |

## Worst 30 cases

Side-by-side sheets (original left / decimated right, 9 views) in `/tmp/treelod/renders/`,
raw per-view renders in `/tmp/treelod/work/renders/`:

- `common-heather` (Common Heather, round/shrub): IoU 0.4607 (min 0.4159), 10464 → 2999 tris — `/tmp/treelod/renders/common-heather_collapse_side0..7.png`, `common-heather_collapse_top.png`
- `kerda` (Kerda, round/shrub): IoU 0.5535 (min 0.4431), 9978 → 2999 tris — `/tmp/treelod/renders/kerda_collapse_side0..7.png`, `kerda_collapse_top.png`
- `beaded-glasswort` (Beaded Glasswort, round/marsh): IoU 0.5725 (min 0.3947), 8196 → 3000 tris — `/tmp/treelod/renders/beaded-glasswort_collapse_side0..7.png`, `beaded-glasswort_collapse_top.png`
- `chamise` (Chamise, round/shrub): IoU 0.577 (min 0.5267), 9752 → 2999 tris — `/tmp/treelod/renders/chamise_collapse_side0..7.png`, `chamise_collapse_top.png`
- `canary-island-date-palm` (Canary Island Date Palm, round/palm): IoU 0.6052 (min 0.5768), 13296 → 2998 tris — `/tmp/treelod/renders/canary-island-date-palm_collapse_side0..7.png`, `canary-island-date-palm_collapse_top.png`
- `barons-palm` (Baron’s Palm, round/palm): IoU 0.6212 (min 0.5861), 7762 → 2998 tris — `/tmp/treelod/renders/barons-palm_collapse_side0..7.png`, `barons-palm_collapse_top.png`
- `black-box` (Black Box, round/broadleaf): IoU 0.6241 (min 0.4406), 5602 → 2998 tris — `/tmp/treelod/renders/black-box_collapse_side0..7.png`, `black-box_collapse_top.png`
- `date-palm` (Date Palm, round/palm): IoU 0.6275 (min 0.5985), 10940 → 2999 tris — `/tmp/treelod/renders/date-palm_collapse_side0..7.png`, `date-palm_collapse_top.png`
- `tibetan-cherry` (Tibetan Cherry, round/broadleaf): IoU 0.6281 (min 0.5872), 5258 → 2999 tris — `/tmp/treelod/renders/tibetan-cherry_collapse_side0..7.png`, `tibetan-cherry_collapse_top.png`
- `golden-cane-palm` (Golden Cane Palm, round/palm): IoU 0.6376 (min 0.6074), 8312 → 2998 tris — `/tmp/treelod/renders/golden-cane-palm_collapse_side0..7.png`, `golden-cane-palm_collapse_top.png`
- `blue-palo-verde` (Blue Palo Verde, round/flowering): IoU 0.6469 (min 0.6055), 9486 → 2999 tris — `/tmp/treelod/renders/blue-palo-verde_collapse_side0..7.png`, `blue-palo-verde_collapse_top.png`
- `river-red-gum` (River Red Gum, round/broadleaf): IoU 0.6578 (min 0.5377), 8516 → 2999 tris — `/tmp/treelod/renders/river-red-gum_collapse_side0..7.png`, `river-red-gum_collapse_top.png`
- `mango` (Mango, round/broadleaf): IoU 0.6582 (min 0.6255), 10808 → 2999 tris — `/tmp/treelod/renders/mango_collapse_side0..7.png`, `mango_collapse_top.png`
- `field-maple` (Field Maple, round/broadleaf): IoU 0.6638 (min 0.6354), 7710 → 2999 tris — `/tmp/treelod/renders/field-maple_collapse_side0..7.png`, `field-maple_collapse_top.png`
- `english-oak` (English Oak, round/broadleaf): IoU 0.6741 (min 0.6612), 11464 → 2999 tris — `/tmp/treelod/renders/english-oak_collapse_side0..7.png`, `english-oak_collapse_top.png`
- `silver-maple` (Silver Maple, round/broadleaf): IoU 0.6747 (min 0.6529), 6906 → 2999 tris — `/tmp/treelod/renders/silver-maple_collapse_side0..7.png`, `silver-maple_collapse_top.png`
- `pilu` (Pilu, round/shrub): IoU 0.6769 (min 0.6544), 13928 → 2999 tris — `/tmp/treelod/renders/pilu_collapse_side0..7.png`, `pilu_collapse_top.png`
- `andean-oak` (Andean Oak, round/broadleaf): IoU 0.6776 (min 0.6613), 13694 → 2999 tris — `/tmp/treelod/renders/andean-oak_collapse_side0..7.png`, `andean-oak_collapse_top.png`
- `bactris-major` (Bactris major, round/palm): IoU 0.6809 (min 0.6535), 8614 → 2998 tris — `/tmp/treelod/renders/bactris-major_collapse_side0..7.png`, `bactris-major_collapse_top.png`
- `salmon-gum` (Salmon Gum, round/broadleaf): IoU 0.6816 (min 0.5352), 6210 → 2999 tris — `/tmp/treelod/renders/salmon-gum_collapse_side0..7.png`, `salmon-gum_collapse_top.png`
- `eastern-redbud` (Eastern Redbud, round/flowering): IoU 0.6821 (min 0.6651), 11700 → 2999 tris — `/tmp/treelod/renders/eastern-redbud_collapse_side0..7.png`, `eastern-redbud_collapse_top.png`
- `western-redcedar` (Western Redcedar, conical/conifer): IoU 0.6895 (min 0.6618), 9326 → 2999 tris — `/tmp/treelod/renders/western-redcedar_collapse_side0..7.png`, `western-redcedar_collapse_top.png`
- `madagascar-almond` (Madagascar Almond, round/broadleaf): IoU 0.6897 (min 0.6673), 6722 → 2999 tris — `/tmp/treelod/renders/madagascar-almond_collapse_side0..7.png`, `madagascar-almond_collapse_top.png`
- `oak` (English Oak, round/broadleaf): IoU 0.693 (min 0.6753), 11464 → 2999 tris — `/tmp/treelod/renders/oak_collapse_side0..7.png`, `oak_collapse_top.png`
- `spanish-broom` (Spanish Broom, columnar/shrub): IoU 0.6933 (min 0.619), 7228 → 2998 tris — `/tmp/treelod/renders/spanish-broom_collapse_side0..7.png`, `spanish-broom_collapse_top.png`
- `yellow-gum` (Yellow Gum, round/broadleaf): IoU 0.6941 (min 0.5562), 7944 → 2999 tris — `/tmp/treelod/renders/yellow-gum_collapse_side0..7.png`, `yellow-gum_collapse_top.png`
- `chilean-wine-palm` (Chilean Wine Palm, round/palm): IoU 0.6949 (min 0.6775), 10232 → 2998 tris — `/tmp/treelod/renders/chilean-wine-palm_collapse_side0..7.png`, `chilean-wine-palm_collapse_top.png`
- `white-box` (White Box, round/broadleaf): IoU 0.6952 (min 0.6792), 4390 → 2999 tris — `/tmp/treelod/renders/white-box_collapse_side0..7.png`, `white-box_collapse_top.png`
- `madagascar-lace-plant` (Madagascar Lace Plant, round/aquatic): IoU 0.6958 (min 0.6627), 5984 → 2998 tris — `/tmp/treelod/renders/madagascar-lace-plant_collapse_side0..7.png`, `madagascar-lace-plant_collapse_top.png`
- `rosemary` (Rosemary, round/shrub): IoU 0.696 (min 0.6685), 7306 → 2998 tris — `/tmp/treelod/renders/rosemary_collapse_side0..7.png`, `rosemary_collapse_top.png`

## Evidence, not a decision

Measured facts for the open owner call (relax 3k / decimate / CC0-for-low) — no rule is picked here:

- Collapse-to-3k reaches the budget on 1365/1365 presets (100.0 %).
- Silhouette IoU below the method's 0.70 held-out bar: 30/1365 presets (2.2 %); worst 30 listed above.
- Shape holds: median |height Δ| and |crown radius Δ| per class above — the ±10 % card height check
  and sector-radius tolerance are not stressed by decimation itself.
- Structural card breakage is rare (broken counts per class above); the failure mode is canopy
  thinning (leaf retention, IoU), which a relaxed bar or a distance impostor would not suffer.
- Planar dissolve cannot help TreeGen cards at any angle tested (sample negative result, structural).

## Prior art (licences read from the pages' own text)

- **Garland & Heckbert, "Surface Simplification Using Quadric Error Metrics", SIGGRAPH 97** — the
  edge-collapse family Blender's Collapse mode implements. Author's own page
  `https://www.cs.cmu.edu/~garland/quadrics/quadrics.html`: citation verbatim "Surface Simplification
  Using Quadric Error Metrics / Michael Garland and Paul S. Heckbert, SIGGRAPH 97."; licence statement
  verbatim "I have released my experimental implementation of this algorithm. It is distributed as
  public domain code without support." (the reference implementation, not the paper text — the page
  carries no explicit licence for the paper). ACM DL (`dl.acm.org/doi/10.1145/258734.258845`) returned
  403 on fetch.
- **Hoppe, "Progressive Meshes", SIGGRAPH '96** — LOD by edge collapse/progressive refinement.
  `microsoft.com/en-us/research/publication/progressive-meshes/` carries verbatim: "Copyright © 1996 by
  the Association for Computing Machinery, Inc. Permission to make digital or hard copies of part or all
  of this work for personal or classroom use is granted without fee provided that copies are not made or
  distributed for profit or commercial advantage and that copies bear this notice and the full citation
  on the first page. …"
- **Blender 5.3 manual, Decimate modifier** — `docs.blender.org/manual/en/latest/modeling/modifiers/
  generate/decimate.html`, footer verbatim "© : This page is licensed under a CC-BY-SA 4.0 Int.
  License"; documents Collapse (Ratio, Symmetry, Triangulate, Vertex Group/Factor) and Planar (Angle
  Limit, Delimit, All Boundaries) parameters used here.
- **Blender manual, "About Free Software and the GPL"** — verbatim note: "The GPL only applies to the
  Blender application and **not** the artwork you create with it"; same page footer CC-BY-SA 4.0 Int.
- **TreeGen's own impostor/LOD prior art (MIT)** — kit `repo/LICENSE` verbatim "MIT License / Copyright
  (c) 2026 SamG-Coder and contributors"; `engines/README.md` verbatim "Use the separate atlas exporter
  or the target renderer's own bake for distant impostors."; `repo/src/impostor.js` implements
  ring-view (billboard/latitude/sphere) capture shaders. Studio/browser-side only — no headless bake
  exists (tree-source.md §f).


## Proposed settings-log entry (text only — not applied to the log)

```
2026-12-15 — tree-lod full-coverage research (evidence only, no rule): Blender Decimate COLLAPSE
measured on all 1362 TreeGen presets (mobile profile, catalogue heights, fixed seeds; 8 sample
presets reused). Collapse to 2,999 tris reaches the 3k budget on 1365/1365; silhouette IoU
(8 side + 1 top, fixed distance) median 0.949, worst 0.461,
30 presets below the 0.70 bar; per-class medians in the note. No structural card breakage at
scale (0 broken). Planar excluded
(structural negative result). Evidence: docs/research/tree-lod-decimate.md +
docs/research/data/tree-lod.csv. Decision left to the owner: relax the 3k bar / accept collapse
with an IoU floor / keep CC0 assets for `low`.
```
