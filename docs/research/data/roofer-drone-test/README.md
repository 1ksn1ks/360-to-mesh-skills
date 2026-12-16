# Roofer 1.0.0 on the drone splat cloud of the 9 baseline-scene buildings

Report-only test, branch `roofer-drone-test`. Question: can [roofer](https://github.com/3DBAG/roofer)
(GPL-3.0, LoD2 building reconstruction from an airborne point cloud + a 2D roofprint) take **our**
drone photogrammetry cloud — the 3DGS splat cloud the baseline cards used — for the 9 baseline-scene
buildings S17, S18, X03, X06, X08, X10, X11, X13, X18 (the set of
`docs/research/baseline-scene-b070e57-report.md` on branch `baseline-scene-b070e57`), and how does each
result compare with our own roof-plane finder (`structure_card.py`) on the same building?

Nothing is tuned: every tool runs with its documented defaults, one fixed setting for every building
(the single documented change is the `room_planes` plane threshold, justified below). No per-building
exception, no threshold search. The 9 buildings are a test set, never fix targets.

## Tools, versions and licences (read from each project's own LICENSE)

| Tool | Version / source | Licence | What was taken |
|---|---|---|---|
| roofer | 1.0.0 (`bb2a85a`), release tarball at `~/tools/prior-art/bin/roofer`, self-contained with bundled GDAL/PROJ data | GPL-3.0 (`LICENSE` at tag v1.0.0, github.com/3DBAG/roofer) | run only; no code copied into this MIT repo |
| PDAL | 2.10.2, micromamba env `~/tools/prior-art/pdal-env` | BSD (`LICENSE.txt`, github.com/PDAL/PDAL) | run only (pipeline stages) |
| repo scripts | this worktree: `structure_card.py`, `room_planes.py`, `frame.py` | MIT (repo) | imported as libraries (crop, ground, wall band, camera projection) |
| glue in rwqa venv | numpy 2.5.5, scipy 1.18.1, laspy 2.7.0, Pillow 13.0.0 (`~/.venvs/rwqa`) | MIT / BSD / MIT / HPND | CSV/JPG writing and LAS class counts only |

Read and cited (STEP 1): roofer `README.md`, `docs/data_requirements.md`, `docs/cli_application.md`,
`docs/reconstruct_params.md`, `LICENSE` (github.com/3DBAG/roofer, tag v1.0.0); `roofer -H` saved in full
to [roofer-help.txt](roofer-help.txt) — the record of every default; PDAL docs for
`readers.text`, `filters.outlier`, `filters.smrf`, `filters.assign`, `writers.las`
(pdal.io/en/stable/stages/...); `docs/research/data/plane-rootcause-3-prior-art/README.md`,
`prep_inputs.py`, `run_tools.sh` on `origin/plane-rootcause-3-prior-art` (how roofer 1.0.0 was run here
before: LAS classes 2/6, GeoJSON footprint, no CRS); `.claude/skills/360-outline-fit/SKILL.md`,
`references/structure-card.md`, `scripts/structure_card.py`; `.claude/skills/360-interior/scripts/room_planes.py`;
`.claude/skills/360-metric-grid/scripts/frame.py`; `SCHEMA.md`.

Roofer's documented input needs (data_requirements.md): aerial cloud, outliers removed, classified with
ground=2 and building=6, ~10 pts/m2, no large gaps, ground points around each building, a 2D roofprint
polygon in any OGR format, all inputs in one projected metric SRS (no CRS accepted, as the prior-art run
showed). Our cloud meets none of the class/density requirements — that is what this test measures.

## Installs (outside the repo)

- `~/tools/prior-art/bin/roofer` + bundled `share/gdal`, `share/proj` (exported as `GDAL_DATA`, `PROJ_DATA`).
- PDAL: `~/tools/prior-art/pdal-env` via `~/tools/prior-art/micromamba/bin/micromamba run -p ... pdal`.
- Python glue: `~/.venvs/rwqa/bin/python` (numpy, scipy, laspy, Pillow, open3d).
- Scene: `$SCENE = ~/church_test/brezovica`, read-only. Scratch: `$RDTW = ~/rdt-work` (LAS, crops, roofer
  outputs, per-building `result.json`, `run_all.log`).

## Inputs (paths and hashes)

| Input | Path | sha256 (first 16) / size + mtime |
|---|---|---|
| splat cloud (the baseline's own input; no COLMAP dense cloud exists in the scene) | `$SCENE/data/splat_full.ply` | 1779315292 bytes, 2026-12-14 11:32:01 +0100 |
| training→world align | `$SCENE/data/world_align.json` | `05d65d771140ff35` |
| cameras (nerfstudio `transforms.json`; already world-frame) | `$SCENE/data/transforms.json` | `c84ec7acca88babf` |
| original frames | `$SCENE/data/images/` (1502 JPGs, 1999x1999) | — |
| roofer binary | `~/tools/prior-art/bin/roofer` | `412a08485ffe7447` |

**Deviation, stated plainly:** the task prefers a COLMAP dense cloud under `$SCENE/raw/reconstruction/`;
the scene has no `raw/` at all and no dense cloud — only `data/splat_full.ply` (3DGS splats) plus
`data/points.ply` (sparse). The baseline cards were built from `splat_full.ply` with `world_align.json`
(`s17/scripts/extract_crop.py`, `x03/HANDOFF.md`), so this test uses the same cloud, same align matrix and
the same `crop_cloud` opacity default 0.1.

Boxes (world metres, x0,y0,x1,y1): X03–X18 from the baseline's own `structure_card --box` arguments in
each building's `HANDOFF.md`; S17 and S18 have no recorded `--box` (their baseline card stage timed out
before `structure_card` ran) and no `structure.json`, so their recorded survey boxes from
`$SCENE/survey/inventory.json` are used (`S17 87,-209,100,-201`, `S18 87,-224,96,-210`) — recorded data,
not a guess; noted here because the task's box hierarchy stops at `structure.json`.

No `photo_index.json` exists in the scene, so the two photo overlays per building are the nearest frames
whose camera sees the box centre in front of it and inside the image (rule in `run_rdt.py::pick_frames`).
The cameras in `transforms.json` are already in the world frame (its `applied_transform` + `applied_scale`
are the `world_align` formula), so `frame.py load_frames`/`project` are used unmodified; only the splat
cloud needs the align matrix.

## Pipeline (one fixed run per building, `run_rdt.py`)

1. **Crop** with `structure_card.crop_cloud` (box + fixed 5 m on every side, `min_opacity` default 0.1,
   `world_align.json`), written as a `readers.text` file (`X03.txt`, ... in `$RDTW/<id>/`).
2. **PDAL**, documented defaults: `readers.text` → `filters.outlier` (statistical; its `class` default 7
   marks outliers) → `filters.expression` `Classification != 7` (PDAL docs write expressions without
   brackets; `[Classification] != 7` is rejected by pdal 2.10.2) → `filters.smrf` (defaults; ground→2,
   non-ground→1) → `filters.assign` `Classification = 6 WHERE Classification == 1` → `writers.las`.
   Class counts printed per building; zero-ground buildings recorded, SMRF not touched per building.
3. **Footprint** from the drone's own wall planes, one rule for all: wall-band points inside the
   **unpadded** box exactly as `structure_card.volume_part` (0.4 m … `min_roof_h`−0.2 = 1.8 m above
   `structure_card.ground_level`), then `room_planes.extract` (z up) with the plane threshold set once to
   `structure_card.ransac_thr` **0.12 m** and every other default. The interior default 0.02 m is for
   tape-scaled rooms; the baseline report puts scene-cloud noise at 0.2–0.4 m, so 0.12 m is the one
   setting used for all 9. If the wall polygon does not close, the minimum-area rectangle of the same
   wall-band points (`structure_card.min_area_yaw` + `extent` at 2–98 %). No overhang buffer: roofer asks
   for a roofprint, our band is the wall footprint — the mismatch is noted, not tuned. GeoJSON with one
   Polygon and attribute `bid`, no CRS, like the prior-art run.
4. **roofer**, documented defaults, one run: `cd $RDTW/<id> && timeout 300 roofer --id-attribute bid <id>.las
   <id>_footprint.geojson roofer-out`. `--id-attribute` exists in 1.0.0 (`roofer -H`); no flag dropped.
   Exit 124 = timeout. CityJSONSeq (`*.city.jsonl`: header line with transform, one feature per line) read
   with `json`; `rf_*` attributes taken from the building object's `attributes` (`rf_success` is roofer's
   own attribute), RoofSurface rings de-scaled with the header transform for the overlays.
5. **Our finder**: (a) the baseline card `$SCENE/<id>/structure.json`, read-only; (b) this repo's
   `structure_card.py` with its defaults on the same cloud, box and align (pad 1.0 default), timeout 600,
   output only to `$RDTW/<id>/finder_structure.json`.
6. **Overlays** (QA only, ≤1600 px, <400 KB, `img/`): `<id>_top.jpg` = top view of the cropped cloud
   coloured by height above ground, roofer roof faces red, wall footprint cyan (red drawn over cyan where
   the two coincide), our finder's parts yellow; `<id>_photo_1/2.jpg` = two original frames with roofer's
   roof edges projected through `frame.py project`. Nothing warped or textured with photos.
7. Notes per building from looking at the overlays (below).

Commands as run: `source ~/jobs/state/rdt_env.sh && ~/.venvs/rwqa/bin/python run_rdt.py` (all 9),
log in `$RDTW/run_all.log`.

## Per-building results

`points` = cropped cloud; `ground`/`building` = LAS class counts after the PDAL chain; `rmse` =
`rf_rmse_lod22` in metres; finder = this repo's `structure_card.py` defaults. Full machine-readable
table: [results.csv](results.csv).

| id | footprint_source | points | ground | building | roofer | s | planes | roof type | rmse m | finder planes | finder kits | notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S17 | rectangle | 3427 | 79 | 3309 | success | 0.1 | 10 | slanted | 1.15 | 0 | — | [top](img/S17_top.jpg) [p1](img/S17_photo_1.jpg) [p2](img/S17_photo_2.jpg); roof partition drawn over the footprint; no baseline card (card stage timed out) |
| S18 | rectangle | 3190 | 103 | 3042 | success | 0.1 | 7 | slanted | 2.36 | 0 | — | [top](img/S18_top.jpg) [p1](img/S18_photo_1.jpg) [p2](img/S18_photo_2.jpg); no baseline card |
| X03 | rectangle | 4143 | 0 | 4134 | success | 0.1 | 6 | slanted | 10.31 | 0 | — | [top](img/X03_top.jpg) [p1](img/X03_photo_1.jpg) [p2](img/X03_photo_2.jpg); zero ground → `h_ground` −60.95 (fallback); baseline card 2 shed parts, review pending |
| X06 | rectangle | 1343 | 0 | 1331 | success | 0.1 | 3 | slanted | 10.46 | 0 | — | [top](img/X06_top.jpg) [p1](img/X06_photo_1.jpg) [p2](img/X06_photo_2.jpg); zero ground → `h_ground` −76.3; nodata 0.54; photo edges sit off the photographed roof |
| X08 | rectangle | 1340 | 0 | 1332 | success | 0.1 | 6 | slanted | 5.79 | 0 | — | [top](img/X08_top.jpg) [p1](img/X08_photo_1.jpg) [p2](img/X08_photo_2.jpg); zero ground → `h_ground` −44.5; internal ridge line in top view |
| X10 | rectangle | 1500 | 0 | 1491 | success | 0.1 | 4 | slanted | 4.06 | 0 | — | [top](img/X10_top.jpg) [p1](img/X10_photo_1.jpg) [p2](img/X10_photo_2.jpg); zero ground → `h_ground` −31.8 |
| X11 | rectangle | 1143 | 0 | 1128 | success | 0.1 | 7 | slanted | 2.69 | 0 | — | [top](img/X11_top.jpg) [p1](img/X11_photo_1.jpg) [p2](img/X11_photo_2.jpg); zero ground → `h_ground` −29.4; baseline card flat |
| X13 | rectangle | 295 | 0 | 293 | success(skip) | 0.1 | 0 | no planes | — | 0 | — | [top](img/X13_top.jpg) [p1](img/X13_photo_1.jpg) [p2](img/X13_photo_2.jpg); `pointcloud_unusable`, extrusion `skip`, no model → nothing to project on the photos |
| X18 | rectangle | 4334 | 126 | 4167 | success | 0.1 | 9 | slanted | 3.15 | 0 | — | [top](img/X18_top.jpg) [p1](img/X18_photo_1.jpg) [p2](img/X18_photo_2.jpg); ground found but `h_ground` −6.25 still below the baseline −2.51 |

Roofer extras: `pt_density` 6.9–18.3 pts/m2 (roofer documents ~10 as good), `nodata_frac` 0.18–0.67,
`rf_force_lod11` false everywhere, every run 0.1 s wall (reconstructor pool, 23 threads).

## Findings

1. **Roofer runs mechanically on all 9 but its models are not usable at this repo's tolerance.** Every
   run exits 0 and writes a CityJSONSeq feature (X13 excepted: `pointcloud_unusable`, no geometry), but
   `rf_rmse_lod22` is 1.15–10.46 m against the repo's 10–20 cm / 1–2 % target — two to three orders of
   magnitude off.
2. **The failure chain is the input, not the run.** The splat cloud carries no LAS classes, so the
   documented-default SMRF finds ground in only 3 of 9 crops (S17, S18, X18: 79/103/126 pts); the other
   6 get zero ground points and roofer's terrain fallback puts `h_ground` at −29 … −76 m, shifting every
   model vertically and blowing up the rmse. Density is below roofer's documented ~10 pts/m2 in 6 of 9.
   Per `data_requirements.md` (aerial lidar-like cloud, ground+building classes, ~10 pts/m2, ground
   around each building), our cloud misses every requirement; roofer's own quality attributes
   (`nodata_frac`, `pt_density`, `pointcloud_unusable`) say the same.
3. **Our finder with defaults finds nothing either** — 0 planes in all 9, same failure the baseline
   recorded for X03 ("0.5 m cells hold 1-2 splats, so no cell normal votes"). The baseline cards needed
   per-building overrides (cell 2.0, ransac 0.30, normal-rms 0.45) and still explain only 0–46 % of the
   roof points, all held `review: pending`. So on this cloud neither finder commits: the comparison is
   "both fail differently", roofer failing on ground/density, ours on cell density.
4. **The wall-plane footprint rule fell back to the rectangle in all 9**: `room_planes.extract` found
   zero walls on every wall band (28–365 points, smeared splats), so the polygon never closed and the
   minimum-area rectangle of the same band was used (`footprint_source = rectangle` everywhere). The
   exterior wall band seen from outside is not a room; the interior extractor's `min_inliers` 80 and the
   0.12 m threshold find no plane in it. Recorded, not tuned.
5. **The projection path is validated**: where roofer produced geometry, the projected roof edges land
   on the photographed roof in most frames (S17, X03, X18 clearly; X06 partly), confirming the world-frame
   cameras and the CityJSONSeq de-scaling. X13 has nothing to project.
6. **Roofprint mismatch noted, not tuned**: our footprint is the wall rectangle (no eave overhang), while
   roofer documents a roofprint; the overlays show the roof partition sitting inside/on the footprint.

## Can roofer take our photogrammetry cloud?

**No, not as-is; partly as a mechanical run.** Evidence: it parses, crops and partitions the splat cloud
in 0.1 s per building and writes valid CityJSONSeq (8 of 9 with geometry), but 6 of 9 crops yield zero
ground points under the documented-default SMRF, densities are below the documented ~10 pts/m2, and the
resulting rmse (1.15–10.46 m) is far outside the repo tolerance; X13 is refused outright
(`pointcloud_unusable`). A faithful LoD2.2 from this cloud would need the input roofer documents
(classified ground/building, lidar-like density and consistency) — which the scene does not have.

## Open items / unverified

- No COLMAP dense cloud exists in the scene; the splat cloud is the baseline's input (deviation above).
- S17/S18 boxes come from `survey/inventory.json`, not a baseline `--box` (their card stage timed out).
- `photo_index.json` absent; frames chosen by the camera-geometry rule in `pick_frames`.
- Roofer wall time 0.1 s per building is what the tool reports (`rf_t_run` 4 ms); not independently verified.
- X13 has no rmse (no geometry); its "success" status is roofer's exit code 0 with `extrusion_mode = skip`.
- Top overlays are faint: the splat cloud is too sparse for a dense height-coloured plan view; outlines
  carry the information.
- Nothing was tuned: no per-building setting, no threshold search; the only deviation from tool defaults
  is `room_planes` thresh 0.12 m (justified above) and the PDAL expression bracket syntax.
- LAS, crops and roofer outputs stay in `$RDTW`; only README, `run_rdt.py`, `results.csv`,
  `roofer-help.txt` and `img/` are committed.

## Summary

| id | status | s | roofer planes | our finder planes | one-line note |
|---|---|---|---|---|---|
| S17 | success | 0.1 | 10 | 0 | best rmse 1.15 m; no baseline card |
| S18 | success | 0.1 | 7 | 0 | rmse 2.36 m; no baseline card |
| X03 | success | 0.1 | 6 | 0 | zero ground, h_ground −60.95, rmse 10.31 |
| X06 | success | 0.1 | 3 | 0 | zero ground, h_ground −76.3, rmse 10.46 |
| X08 | success | 0.1 | 6 | 0 | zero ground, h_ground −44.5, rmse 5.79 |
| X10 | success | 0.1 | 4 | 0 | zero ground, h_ground −31.8, rmse 4.06 |
| X11 | success | 0.1 | 7 | 0 | zero ground, h_ground −29.4, rmse 2.69 |
| X13 | success(skip) | 0.1 | 0 | 0 | pointcloud_unusable, no model |
| X18 | success | 0.1 | 9 | 0 | ground found, h_ground −6.25, rmse 3.15 |

Branch `roofer-drone-test`, pushed commit 93ca7d9 (README hash update in the follow-up commit).