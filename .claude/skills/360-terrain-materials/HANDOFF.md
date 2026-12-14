# 360-terrain-materials HANDOFF (working notes; updated after every step)

## Status
Steps 1-3 DONE 2026-12-14 (classify, measure, library + self-test). Branch `terrain-materials`.
Real-scene run on ~/church_test/brezovica DONE 2026-12-14; the lighting-driven split fix (shade-lift
before k-means + chroma naming before brightness, log #68) applied and re-run the same day (below).
Log #69 (same day): the measure step's near-grey convergence was wrong-pixel sampling - roofs, walls,
canopies and vehicles inherit their cell's label and were averaged into every class; fixed with one
scene-wide ground gate (`--dem` DTM band + `--bases` base boxes) and re-run (below).
Log #70 (same day): the zone map covered only ~19 % of the terrain mesh (scattered dots, black gaps);
added a scene-wide coverage fill (`--dem`: every uncovered mesh cell gets the nearest labelled cell's
class, fill-added cells marked `inferred` and never sampled by measure) plus a false-colour
`zones_top_debug.png` next to the material render; re-run (below).
Log #71 (same day): the #70 fill's nearest-neighbour map was jagged Voronoi shards (831 components,
smallest 1 cell) and the lit top render overexposed the measured colours (soil #996952 -> pale peach);
added one scene-wide smooth zone map (`zmap`: vote fill + 3x3 majority + min-area ring pass over the
mesh) as the render grid and made `zones_top.png` flat emission of the measured sRGB; re-run (below).
Next: hand materials.json to the terrain branch's `terrain_mesh.py`.

## terrain-zones branch (Claude, 2026-12-14) - new method, steps 0-11 (owner answers in the plan)
Worktree xD/360-terrain-wt, branch `terrain-zones` (terrain-materials stays the Qwen agent's branch).
- Step 0 DONE: `terrain` merged in (log rows 66b/67b).
- Step 2 DONE `scripts/terrain_obs.py`: photo evidence grid (analysis only, never on the mesh) at DTM/4
  (0.254 m), DSM occlusion, all 1502 frames: 38 % of the mesh observed (cloud: 14 %), 54 % of ground cells,
  split-half dE76 median 3.77 / p90 11.1. Gains opt-in (`--gains`) - they hurt (log #72).
- Step 3 DONE `scripts/terrain_sun.py`: sun fit az 196 el 21 (corr 0.36-0.51, stable), shadow ratio from
  eroded interiors R/G/B ~3.2-3.7 / 2.5-2.7 / 1.9-2.1 (red largest, as physics says), gray-edge white
  balance (golden-hour illuminant). Telemetry path written, untested (no SRT on this machine).
- Steps 4-6 WRITTEN, NOT CALIBRATED `scripts/terrain_zones.py`: GMM+BIC, rules naming, push-pull fill,
  contrast-aware Potts mean-field, min-area, holdout check. NEXT: run --inspect on the final obs.npz,
  set DEFAULT_RULES on the white-balanced centres (trial: neutral grey road L58 a-1 b2 was unclassified),
  then the full run and its checks.
- Final grid (no gains) inspect, 8 clusters: L34 a-2 b9 tex-1.2 (22 %, named gravel - wrong?), L39 a-8 b19
  tex-6.91 grass, L70 a4 b22 paving, L63 a-2 b-2 concrete, L53 a0 b3 tex-1.8 UNCLASSIFIED (road grey),
  L38 a-3 b1 tex-6.91 asphalt, L40 a-11 b25 grass, L62 a-11 b40 grass. BUG: tex still at the floor (-6.91)
  for two clusters - find why keep_tex is 0/NaN there before setting rules. Sun: az 196 el 21, ratio
  3.23/2.51/1.91, illuminant 1.22/0.94/0.79.
- Step 7 WRITTEN, UNTESTED `scripts/terrain_paths.py` (thinning, spur prune, gap bridges, dirt_path).
- Step 9 part: `terrain_materials_measure.py --obs --sun` mode (lit interior records, WB, variation),
  untested; cloud mode now ranks frames by px x |cos| as documented.
- TODO: 8 (CDT mesh + vertex weights in Blender 5.3 headless), 9 calibrated rig + grey card + render-match,
  10 runner/report, 11 self-test extension, SKILL.md update.
- Scene outputs: C:/scans/.../brezovica/terrain_zones/ (dem, bases, obs, sun; regenerate with the commands
  in the log).

## Files (all new; nothing of the terrain branch touched)
- `scripts/terrain_materials_classify.py` — coloured cloud (+ optional `360-terrain` ground.npz) ->
  zones.npz/zones.json: per-cell median RGB, texture, plane normal; shade-lift (one-sided, masked
  bright-reference percentile, auto radius 1/40 of the grid's long side, pct 95, gain cap 2.5) before
  seeded k-means; centroid naming with chroma classes (soil, paving) before the brightness one
  (asphalt); 3x3 majority filter; unclassified stays unclassified; stats on the original colours.
  With `--dem` a coverage fill (log #70) gives every covered mesh cell with no class the nearest labelled
  cell's class; fill-added cells are marked `inferred` in zones.npz/zones.json and never sampled by measure.
  With `--dem` the classifier also writes `zmap` (log #71), the smooth render grid: measured cells fixed,
  distance x DTM-height weighted vote fill (`--fill-radius` auto 1/32 of the grid, `--fill-sigma-z` 1.0 m),
  3x3 majority, then a min-area ring pass (`--min-zone-area` auto 2/10000 of the mesh cells); measurement
  keeps sampling `labels`, so the map never feeds a measured colour.
- `scripts/terrain_materials_measure.py` — zones + cloud + frames.json -> materials.json: the 5-photo
  rule per class (sample_materials conventions), nearest-hit occlusion, cloud-median fallback flagged.
  Ground gate (log #69, one rule scene-wide): `--dem` (terrain dem.npz) samples only points within
  `--band` (0.6 m) of the DTM; `--bases` (terrain bases.json) drops points inside a building base box,
  because there the DTM carries the roof height. Without both flags the gate is off. Inferred cells (the
  classifier's fill, log #70) are never sampled, so the fill cannot shift a measured colour.
- `scripts/terrain_materials_lib.py` — Blender (bridge `BL_PORT=9877`): `tm_<class>` materials via
  `color_mgmt.apply_measured_color` + Noise->Bump, optional grass cross-cards (4 tris each), optional
  sun+sky swatch preview (Standard view transform); saves via `save_new.save(dir, "terrain_materials")`.
- `scripts/terrain_materials_selftest.py` — synthetic patch, no Blender: known-good passes, injected
  wrong colours fail (recall collapse), grey patch refuses to guess.
- `scripts/terrain_materials_render.py` — Blender: zone mesh (quad per classified cell from `zmap`,
  falling back to `labels`, `tm_<class>` per face, heights from `--dem`) + two eye-level renders under
  sun+sky (Standard view) + two top-down maps: `zones_top.png` as flat emission of each class's measured
  sRGB (reproduces the measured colour exactly; a lit top view overexposes it) and the false-colour
  `zones_top_debug.png` next to it (log #70/#71).
- `references/sources.md` — research citations with licences (AmbientCG/Poly Haven CC0 verified live;
  Semantic3D CC BY-NC-SA verified; nothing copied).

## Real-scene run (~/church_test/brezovica, 2026-12-14)
- Inputs: `data/points.ply` (coloured world cloud) + `terrain/ground.npz` (terrain stage) +
  `data/transforms.json` (194 frames on disk). Outputs in `terrain_materials/`.
- The pre-fix run (log #67: soil 18% / grass 20% / asphalt 63%, one converged cream render) is kept
  in `terrain_materials/before/`. Post-fix classes (#68): soil 4975 cells (62%, cloud [110,97,59]),
  grass 1090 (14%, [92,91,41]), gravel 1131 (14%, [81,78,75]), asphalt 830 (10%, [53,56,47]);
  32800 classified cells of 234398, 0 unclassified.
- Shadowed warm ground -> soil 68% (1783 of 2607 warm-dark cells; pre-fix 100 soil / 798 grass /
  1709 asphalt). Smooth neutral dark -> asphalt (572 of 1428 neutral-dark cells), rough neutral ->
  gravel (699): the paved road and the dirt paths get classes of their own.
- Photo measurement still converges near greys: soil #8f8476 (MAD 24.3 warned), asphalt #8a7c83,
  grass #917d5a, gravel #696d6f — the 5-photo rule still mixes lit and shadow inside a frame.
- Renders: `renders/zones_top.png` shows distinct class colours (the pre-fix render was one cream);
  `zones_eye_a/b.png` sparse quads at 1.7 m — weak by nature, the zone map covers ~14% of the extent.
- Fix applied en route: per-class stats now use cells with ground data only (the 3x3 majority filter
  spreads labels into no-data cells; the median over those was [0,0,0]).

### #69 ground-gate re-run (2026-12-14)
- Diagnosis: 84-99 % of the pixels each class sampled were NOT ground - roofs, walls, canopies and
  vehicles carry their cell's label (the majority filter spreads labels into no-data cells) and win the
  nearest-hit test. Per-pixel photo-vs-cloud correlation ~0 with no gain from any projection offset:
  wrong pixels, not misalignment; the lit/shade mix inside a frame is the secondary MAD source.
- Gate: `--dem terrain/dem.npz --bases terrain/bases.json` (611544 of 1375736 cloud points are ground).
- Measured sRGB before -> after (MAD before -> after): soil #8f8476 -> #996952 (24.3 -> 8.9),
  asphalt #8a7c83 -> #5b514b (10.2 -> 4.0), grass #917d5a -> #907d5b (10.7 -> 10.1),
  gravel #696d6f -> #9f6f60 (9.8 -> 14.7, warned). The four classes are distinct hues now, not one grey.
- #68 outputs kept in `terrain_materials/materials_v68.json` and `terrain_materials/renders/v68/`.

### #70 coverage-fill re-run (2026-12-14)
- Coverage before -> after: 32800 labelled cells (14.0 % of the 234398-cell grid, 19.2 % of the
  170966-cell mesh) -> 170976 labelled = 32800 measured + 138176 inferred = 100 % of the mesh.
- Cells per class after (total / measured / inferred): soil 86279 / 18896 / 67383; asphalt 32823 / 4152 /
  28671; grass 22429 / 4731 / 17698; gravel 29445 / 5021 / 24424.
- Measured sRGB unchanged from #69 (soil #996952 MAD 8.9, asphalt #5b514b 4.0, grass #907d5b 10.1,
  gravel #9f6f60 14.7 warned): the fill's cells are excluded from measure's sampling, so the fill cannot
  shift a measured colour. A first attempt that excluded every no-ground-data cell (including the
  majority-filter's spread cells) regressed soil MAD to 12.4 / gravel to 20.4; restricting the exclusion
  to the cells the fill added restored the #69 colours.
- Renders through bridge 9877 with `--dem`: `zones_top.png` (material) + `zones_top_debug.png` (strong
  false colour per class) + eye_a/b; the whole mesh is mapped, black only outside the DTM.
- #69 outputs kept in `terrain_materials/v69/`.

### #71 smooth zone map + colour-exact top render (2026-12-14)
- Diagnosis: the #70 nearest-neighbour fill draws jagged Voronoi shards - 831 components over the four
  classes, smallest 1 cell, salt-and-pepper in zones_top_debug - because the measured grid itself is
  speckled (43 % of the 32790 measured cells sit in components under 36 cells). And the lit top render
  overexposes: soil #996952 rendered [255,188,145] (clipped), asphalt [177,154,137] vs [91,81,75].
- One scene-wide rule replaces the render grid: `zmap` = measured cells fixed + distance x DTM-height
  weighted vote fill (radius auto 16 cells = 1/32 of the grid's long side, sigma = radius/3, height
  sigma 1.0 m) + 3x3 majority over all labelled cells + min-area ring pass (min auto 34 cells =
  2/10000 of the mesh; a component under it takes the majority label of the 2-cell ring around it,
  <= 3 passes). Measurement still samples `labels` (32800 measured + 138176 inferred, unchanged), so
  materials.json comes out byte-identical to #69/#70.
- After: 128 zones (soil 28, asphalt 42, grass 25, gravel 33), smallest 34 cells, no component under
  the minimum; zones contiguous, no shards. `zones_top.png` is now flat emission of the measured sRGB:
  rendered == measured exactly on all four classes (delta 0; soil [153,105,82] = #996952, asphalt
  [91,81,75] = #5b514b, grass [144,125,91] = #907d5b, gravel [159,111,96] = #9f6f60).
- #70 outputs kept in `terrain_materials/v70/` (zones.npz/zones.json/materials.json + renders).

## Verified runs (2026-12-14)
- Self-test: 21/21 PASS after the #69 gate as well (the gate is off without `--dem`, so the synthetic
  cases exercise the unchanged path).
- #69: self-test 21/21 PASS; measure re-run with `--dem` + `--bases` (numbers above); zones_top/eye_a/
  eye_b re-rendered through bridge 9877 with the gated materials (`--dem terrain/dem.npz`).
- #70: self-test 21/21 PASS (no `--dem`, fill off); classify+measure+render re-run with the coverage fill
  and `--dem` (numbers above); zones_top_debug.png written next to the material render.
- #71: self-test 21/21 PASS; classify+measure+render re-run with the smooth zone map and `--dem`
  (numbers above); measured sRGB byte-identical to #70; rendered top colours delta 0 vs measured.
- Self-test: 21/21 PASS with the shade-lift on (recall 1.00 every class; colours within 14/255 of
  truth; swapped grass/asphalt recall collapses to 0.00 and is caught; grey patch exits "every
  cluster stayed unclassified").
- Real-scene re-run (#68): classify + measure on the village scene, zones_top/eye_a/eye_b rendered
  through bridge 9877 with the measured materials.
- Bridge 9877: reset -> plane -> library: 5 materials, 200 cards = 800 tris on a 10x10 m plane,
  `terrain_materials_v1.blend` via save_new, preview sheet with correct swatch colours + bump.
  Preview sky at Background strength 0.2 (Nishita at 1.0 washes swatches out under Standard).

## Decisions
- Files live under `.claude/skills/360-terrain-materials/` (repo convention; the brief's `skills/` and
  `tools/` paths do not exist in this repo — every script sits in its skill's `scripts/`).
- Grass in Lab is `a* < 0` (first naming draft had the sign wrong and named grass "soil").
- `360-terrain`'s planned `terrain_color.py` (one ground colour) is superseded by step 2 here.

## Open
- Naming thresholds are synthetic-calibrated defaults; calibrate on the real scene's zones (`--rules`).
- Zone coverage is filled scene-wide (#70): on the measurement grid `labels` a filled cell is `inferred`
  and carries its nearest measured cell's class, and measure never samples it. The render grid `zmap`
  (#71) is smoother: its filled cells come from the vote, and its zones have a minimum area - but a
  filled cell's material still inherits its neighbourhood's, not its own, and where the measured
  evidence is sparse the map's zone shapes are the vote's, not a measurement.
- Soil/paving/concrete can merge in deep shadow — honest compromise, shown in the preview.
- The lighting split (#67) is fixed globally (#68: one-sided shade-lift before k-means + chroma
  naming before brightness). Remaining honest limits: ground farther than the gain cap (2.5x) from
  any lit cell stays dark and reads asphalt; warm shadowed ground with a* <= -6 and ExG >= 0.04 still
  reads grass (554 of 2607 warm-dark cells). The measure step's near-grey convergence is fixed (#69
  ground gate); remaining honest limits: winter scenes measure dead grass, so grass reads tan where
  the lawn is brown; the lit/shade mix inside a frame keeps a MAD warning on gravel; roofs that sit
  outside a base box, or DTM cells whose densest height is a roof, can still leak into a class.