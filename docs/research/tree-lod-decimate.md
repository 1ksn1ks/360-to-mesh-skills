# Tree LOD decimate study: can Blender's Decimate reach the 3k `low` budget from TreeGen mobile?

Date: 2026-12-14. Branch: `tree-lod`. Research only — no pipeline code changed, no rule picked.
Question (from [tree-source.md](tree-source.md) open item 1 and method §2.4): the `low` tier allows ≤ 3k
triangles per tree; TreeGen's `mobile` profile measures 5–12k for typical trees. Can Blender's Decimate
modifier get a mobile tree to ≤ 3k without ruining it?

Environment: Ubuntu, Blender 5.3.1 (hash 6dba84d904e6), Node v22.22.1. **Blender background mode only**
(`blender -b --factory-startup`), Cycles **CPU** for renders — no bridge (9876/9877/47831), no browser,
no GPU, no ports opened. The generator and add-on CLI are file-in/file-out; the add-on's Studio URL is
never contacted on the CLI path.

Kit copy: `/tmp/treegen` copied to `/tmp/treelod`; `sha256sum -c SHA256SUMS` verified the two zips this
pipeline uses — `TreeGen-Blender.zip` OK, `TreeGen-Engines.zip` OK (the other release zips were not
present in the copy and are not needed headless).

## Method

**Presets** (`/tmp/treelod/work/presets.json`) — a spread over the repo's three profile classes and both
foliage kinds, picked from names present in the kit's `species.json`; kinds/tags cross-checked against
the MIT repo catalogue (`repo/src/catalog.js`):

| id | species | profile class | kind | recipe height (m) | seed |
|---|---|---|---|---|---|
| oak | English Oak | round | broadleaf | 7.2 | 17 |
| beech | European Beech | round | broadleaf | 12.0 | 17 |
| ginkgo | Ginkgo | round | broadleaf | 10.0 | 17 |
| lombardy | Lombardy | columnar | broadleaf | 14.0 | 17 |
| scots-pine | Scots Pine | conical | conifer | 9.5 | 23 |
| blue-spruce | Blue Spruce | conical | conifer | 8.0 | 23 |
| redwood | Coast Redwood | conical | conifer | 18.0 | 23 |
| italian-cypress | Italian Cypress | columnar | conifer | 10.0 | 23 |

Recipe per tree: `{"species": …, "height": …, "seed": …, "lod": {"profile": "mobile"}}` (defaults for
`spread`/`start`/colours; seeds fixed for reproducibility).

**Exact commands** (from `/tmp/treelod/work/run_all.py`, per tree):

```bash
node /tmp/treelod/blender/dist/blender/generator.cjs <id>.ptt <id>-recipe.json
blender -b --factory-startup --python-exit-code 1 \
  --python /tmp/treelod/blender/plugins/blender/treegen.py -- <id>.ptt <id>.blend
# decimate variants (work/decimate.py):
blender -b --factory-startup <id>.blend --python work/decimate.py -- <id>_dec_collapse.blend collapse
blender -b --factory-startup <id>.blend --python work/decimate.py -- <id>_dec_planar-mix.blend planar-mix 10
# stats (work/stats.py) and 9-view renders (work/render_views.py) per blend, then:
python3 work/iou.py /tmp/treelod/work presets.json /tmp/treelod/results.csv
```

**Decimate variants** (Blender 5.3 Decimate modifier, applied in background):

- `collapse` — COLLAPSE mode, one ratio `3000 / total_tris` applied to every mesh object (bark and
  leaves share the ratio, so foliage keeps its share of the budget). This is the variant that can reach
  the budget.
- `planar-mix` — Planar (DISSOLVE, angle limit 10°) on leaf objects, then COLLAPSE on bark with
  `ratio = (3000 − leaf_after) / bark_tris` clamped to [0.01, 1]. Tested as "planar where it helps".

**Measurements** (per blend, `work/stats.py`): triangles per object and total; height = max z over all
vertices; crown radius = max horizontal distance from the Z axis; leaf-card health = count and fraction
of faces with area < 1e-6 m² (degenerate/sliver), leaf bbox x-span change, leaf triangle retention.

**Silhouette IoU**: each blend rendered with Cycles CPU, 512×512, transparent film, 4 samples; 8 side
views at azimuths k×45° at crown mid-height plus 1 top view, all at one fixed distance per tree
(`D = frame_r / tan(atan(18/50))`, 50 mm lens, `frame_r = max(H, 2R)/2 × 1.25`), identical camera math
for original and variant. Masks = alpha > 127; IoU = |∩| / |∪| per view; mean and min over the 9 views.

## Results

Full table: `/tmp/treelod/results.csv` (16 rows = 8 trees × 2 variants). Collapse rows (the only rows
that reach the budget):

| tree | class | mobile tris | → tris | IoU mean | IoU min | IoU top | height Δ | crown-r Δ | leaf tris retained | leaf cards broken |
|---|---|---|---|---|---|---|---|---|---|---|
| oak | round/broadleaf | 11,464 | 2,999 | **0.693** | 0.675 | 0.675 | 0.0 % | −0.9 % | 0.262 | no |
| beech | round/broadleaf | 9,346 | 2,999 | 0.784 | 0.762 | 0.798 | −0.9 % | −1.2 % | 0.321 | no |
| ginkgo | round/broadleaf | 8,404 | 2,999 | 0.870 | 0.862 | 0.871 | 0.0 % | 0.0 % | 0.357 | no |
| lombardy | columnar/broadleaf | 5,886 | 2,999 | 0.916 | 0.909 | 0.919 | 0.0 % | 0.0 % | 0.510 | no |
| scots-pine | conical/conifer | 7,244 | 2,999 | **0.948** | 0.922 | 0.922 | 0.0 % | 0.0 % | 0.414 | no |
| blue-spruce | conical/conifer | 8,800 | 2,999 | 0.886 | 0.873 | 0.940 | −1.3 % | 0.0 % | 0.341 | no |
| redwood | conical/conifer | 8,322 | 2,999 | 0.893 | 0.881 | 0.937 | −1.4 % | 0.0 % | 0.360 | no |
| italian-cypress | columnar/conifer | 16,602 | 2,999 | 0.898 | 0.875 | 0.875 | 0.0 % | 0.0 % | 0.181 | no |

Per class, collapse: **round broadleaf is the weak class** (IoU mean 0.693–0.870, worst oak), columnar
broadleaf and the conifers sit at 0.886–0.948. Shape holds everywhere: height change ≤ 1.4 %, crown
radius change ≤ 1.2 %, so the ±10 % card height check and the sector-radius tolerance are not stressed
by decimation itself.

**Leaf cards do not structurally break**: degenerate-face fraction is 0.000 in every decimated blend and
leaf bbox change ≤ 4.4 % (cypress), so collapse produces clean triangles, not slivers. What is lost is
**density**: leaf triangles retain only 18–51 %, and the side-by-side renders show the canopy thinning to
a skeleton (worst on oak, where individual cards drop out and gaps open). The `leaf_broken` column in the
CSV uses the structural rule (degenerate fraction ≥ 0.20 or bbox/crown shrink > 15 %); density loss is
carried by IoU and retention instead.

**Planar is useless on TreeGen foliage** (the "planar where it helps" test): at 10°/25°/50° the leaf
count is unchanged (9,718 → 9,718 on oak) because each leaf card is its own island with no coplanar
neighbour to dissolve; at 90° the whole canopy dissolves to **0 triangles**. `planar-mix` therefore never
reaches the budget (bark crushed to its 0.01 clamp, total 4,203–13,251) and its high IoU (0.93–0.996)
only reflects the untouched leaves. Collapse is the only mode that reaches 3k.

**Worst cases** (side-by-side sheets, original left / decimated right, 9 views each):

- oak collapse (worst, IoU 0.693): `/tmp/treelod/work/renders/sheets/oak_collapse_side0..7.png`,
  `oak_collapse_top.png`
- beech collapse (0.784): `/tmp/treelod/work/renders/sheets/beech_collapse_*.png`
- scots-pine collapse (best, 0.948): `/tmp/treelod/work/renders/sheets/scots-pine_collapse_*.png`
- italian-cypress collapse (largest reduction, 16,602 → 2,999): `/tmp/treelod/work/renders/sheets/italian-cypress_collapse_*.png`
- planar-mix reference (why it misses budget): `/tmp/treelod/work/renders/sheets/italian-cypress_planar-mix_*.png`

All raw 9-view renders: `/tmp/treelod/work/renders/<tree>_<variant>_<view>.png` (216 files).

Notes against tree-source.md: mobile is not always 5–12k — Italian Cypress mobile measures 16,602, so
the budget gap is wider than the doc's range for dense columnar conifers.

## Evidence, not a decision

Measured facts for the open owner call (relax 3k / decimate / CC0-for-low):

- Collapse-to-3k reaches the budget on all 8 presets and preserves height and crown radius within 1.4 %.
- It costs silhouette fidelity that scales with card density: round broadleaf 0.69–0.87 IoU, others
  0.88–0.95. Against the method's held-out silhouette bar (IoU ≥ 0.70 at step 5), oak-collapse (0.693)
  and beech-collapse (0.784) sit at or below the bar; the rest pass it on these 9 views.
- No structural card breakage; the failure mode is canopy thinning, which a distance impostor or a
  relaxed bar would not suffer.
- Planar dissolve cannot help TreeGen cards at any angle tested.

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
2026-12-14 — tree-lod research (evidence only, no rule): Blender Decimate COLLAPSE measured as the
route to the 3k `low` budget from TreeGen mobile. 8 presets across round/columnar/conical ×
broadleaf/conifer, mobile profile, fixed seeds: collapse to 2,999 tris on all 8; silhouette IoU (8 side
+ 1 top view, fixed distance) mean 0.69–0.95, worst oak 0.693 / beech 0.784, best Scots pine 0.948;
height Δ ≤ 1.4 %, crown radius Δ ≤ 1.2 %; no structural leaf-card breakage (0 degenerate faces, bbox Δ
≤ 4.4 %) but leaf retention 18–51 % (canopy thins, visible in renders). Planar dissolve useless on
isolated leaf cards (≤ 50°: 0 % reduction; 90°: canopy → 0 tris), so planar-mix never reaches budget.
Evidence: docs/research/tree-lod-decimate.md + /tmp/treelod/results.csv. Decision left to the owner:
relax the 3k bar / accept collapse with an IoU floor / keep CC0 assets for `low`.
```