# Plane-rootcause-3: prior-art tools on the failing structure-card clouds

Report-only comparison (step U5 of `docs/research/card-shell-spec.md`). CI run 49539261877
failed four structure-card tests: a chimney lid and a small level patch became
`building.flat`, outshot seed 2 at 0.07 m stored gable width 7.06 m, and outshot at
0.10 m was read as a valley. This folder installs four external roof-reconstruction
tools outside the repo, exports the six failing/control clouds from the repo's own test
fixtures, runs every tool on every cloud and records what each finds. No code fix, no
threshold or rule change, no tuning.

## Environment

CPU only, no sudo, nothing system-installed: **all four tools built, no apt commands
were needed**.

- Toolchain: gcc 15.2.0, cmake 4.2.3, Boost 1.90, system CGAL 6.1.1, OpenCV 4.10.
- Pythons: system 3.14.4; a rwqa virtualenv (3.12.16, open3d 0.20.0) for the exports and
  the PolyFit front-ends; a second virtualenv (3.12.16) with the PolyFit wheel, laspy
  2.7.0 and numpy 2.5.5 for the input preparation and PolyFit runs.
- Tools live in a `tools/prior-art/` folder outside the repo (per U5), with a `work/<case>/`
  folder per case holding inputs and outputs. Nothing from these tools is copied into the
  repo; the scripts here only invoke them.

## Tools and licenses (read from each project's own LICENSE file)

| Tool | Version / source | License | What was taken |
|---|---|---|---|
| roofer | 1.0.0 release tarball (self-contained: binary + bundled GDAL/PROJ data) | GPL-3.0 | run only; no code |
| City3D | commit 4e91afb, built from source (SCIP vendored in-tree, no Gurobi) | GPL-3.0 | run only; no code |
| PolyFit | 1.6.0 cp312 wheel, module `polyfit` | GPL-3.0 | run only; no code |
| CGAL KSR | 6.2.1 source, example `ksr_parameters`, built from source | GPL-3.0-or-later OR commercial (dual) | built and run only; no code |

All four are GPL-family: nothing is vendored into this MIT-licensed repo, and every
script here is a thin caller.

## Clouds (six PLYs, each under 1 MB, plus manifest.json)

`export_clouds.py` builds them from the repo's own fixtures in `tests/test_structure_card.py`,
so each cloud is exactly the CI input (fixture code imported from the tests folder, run with
the rwqa virtualenv python):

| Case | Source fixture | Seed | Noise sigma | Points |
|---|---|---|---|---|
| chimney | `test_known_bad_chimney_is_not_a_part` | 0 | 0.02 | 20184 |
| patch | `test_small_patches_are_not_parts` | fixture rng | 0.02 | 20184 |
| outshot07 | `test_shapes_on_five_seeds`, outshot i=3 | 2 | 0.07 | 23938 |
| outshot10 | `test_noise_sweep`, outshot i=3 | fixture rng | 0.10 | 23938 |
| gable | `_kit_fixtures[0]` (clean control) | 0 | 0.02 | 20098 |
| hip | `_kit_fixtures[1]` (clean control) | 0 | 0.02 | 22067 |

`manifest.json` records source, seed, sigma, point count, byte count and sha256 per cloud.

Decisions, written once here (nobody can be asked):

- Chimney uses seed 0: the known-bad test is deterministic per seed, and seed 0 is the
  instance CI failed.
- Roofer footprints come from the fixture parameters (length, width, centre, yaw) with no
  overhang. Outshot cases get two polygons (house plus shed, the shed 8 x 3 m centred
  4.6 m from the house centre along -y), because the outshot fixture is a house with a
  shed roof.
- LAS for roofer: ground class 2 where z < 0.3 m, building class 6 above; no CRS (roofer
  defaults `--bld-class 6 --grnd-class 2`).
- KSR reads `.xyz` only (`.off`, `.pts` and `.ply` all fail to open); default parameters.
- PolyFit reads `vg`/`bvg` only (ply/las/xyz are rejected and `read_point_set` returns
  None), and it does not segment: `reconstruct()` needs pre-segmented planar groups.
  Two group configurations were therefore run: (a) an Open3D front-end (voxel 0.1 m,
  normals hybrid r 0.3 nn 30, `detect_planar_patches` 60/75/0.75, min edge 1.0, KNN 30),
  and (b) the repo's own finder planes (`structure_card` ground_level / top_points /
  roof_planes / merge_coplanar with DEFAULTS) to test whether PolyFit's refinement and
  face selection repair the repo's planes.
- City3D processes every `.ply` in its compile-time input directory; the repo's sample
  buildings were moved once to `building_instances_samples/` (moved, not deleted) so only
  the six case clouds are processed.

## Commands

```
rwqa-python   export_clouds.py                     # six PLYs + manifest.json (repo fixtures)
polyfit-python prep_inputs.py                      # per case: <case>.las, <case>.vg, <case>.xyz,
                                                   # footprints_<case>.geojson  (laspy)
rwqa-python   make_polyfit_groups.py               # Open3D groups -> <case>_groups.vg
rwqa-python   make_polyfit_groups_repo.py          # repo finder planes -> <case>_repo_groups.vg
bash          run_tools.sh                         # roofer, PolyFit raw, KSR, City3D
python3       analyze.py                           # -> <case>.json, one per case
```

`run_tools.sh` also runs PolyFit once per case on the raw cloud (no groups) and once per
group configuration; `analyze.py` folds every output into `<case>.json` under
`tools.roofer`, `tools.polyfit_wheel`, `tools.city3d`, `tools.ksr`. Mesh reports use
face-plane clustering: normal within 7 deg, plane offset within 0.15 m, cluster area at
least 0.4 m^2, plus two probes — `lid_cluster` (a small near-horizontal cluster over the
1.2 x 1.2 m patch area, chimney/patch cases) and `shed_cluster` (a sloped cluster below
3.8 m over the shed zone, outshot cases).

## Comparison

| Case | roofer 1.0.0 | City3D | KSR (CGAL 6.2.1) | PolyFit 1.6.0 wheel |
|---|---|---|---|---|
| chimney (CI: lid -> `building.flat`) | 1 building; `roof_type` unknown, `lod11_fallback`, rmse 1.52; lid never a separate object | 57 faces; two 35.1 deg roof clusters; no lid cluster | 7 shapes; 35 deg roof + walls; no lid cluster at any lambda | 12 faces (Open3D groups); no lid cluster; raw input: "planar segments do not exist" |
| patch (CI: patch -> `building.flat`) | slanted, 2 planes, rmse 0.73; patch never a separate object | 51 faces; 35 deg roof; no lid cluster | 7 shapes; no lid cluster | 10 faces; keeps a 0.5 deg, 1.9 m^2 horizontal face at the patch — the only tool that does |
| outshot07 (CI: gable width 7.06 m) | 2 buildings: main slanted 2 planes rmse 0.93; shed unknown `lod11_fallback` rmse 0.95 | 128 faces; 40.0/39.6 deg main + 14.8 deg shed cluster inside one model | FAIL: 1 shape, 0 polygons, no polylist (exit 1) | 29 faces; shed cluster present; raw: no segmentation |
| outshot10 (CI: read as valley) | 2 buildings: main slanted 2 planes rmse 0.98; shed slanted 1 plane rmse 0.62 | 252 faces; 38.4/40.1 deg main + 28.1 deg shed cluster | FAIL: 1 shape, 0 polygons (exit 1) | null mesh ("Mesh is null", save=False) |
| gable (clean control) | slanted 2 planes, ridge 5.10, rmse 0.69 | 42 faces; two 35.0 deg clusters (97.4 + 33.3 m^2) | lambda 0.3: 11 faces; two 35.0 deg clusters | 4 faces; Open3D front-end misses the roof patches |
| hip (clean control) | slanted 4 planes, ridge 5.00, rmse 0.58 | 103 faces; four clusters 30.0-30.2 deg | lambda 0.3: 8 faces; 29.9/30.1 deg (four planes merged into two clusters) | 6 faces; front-end misses the roof patches |

Per-case detail, including every lambda, cluster and probe: `<case>.json`.

## Findings

1. No tool reproduces the repo's failure mode (lid or patch becoming `building.flat`)
   verbatim. All four are footprint- or segmentation-driven, not label-driven, so the
   repo defect stays in the finder itself, not in these tools' outputs.
2. roofer never splits a chimney or a patch into separate objects — one footprint, one
   building — but it does flag the chimney roof as unknown with `lod11_fallback`
   (rmse 1.52). Outshot sheds become separate buildings only because the footprint has
   two polygons.
3. KSR fails completely on both outshot clouds (1 shape, 0 polygons, exit 1) and never
   separates the lid or patch at any lambda. On clean cases it finds the roof planes
   (gable two 35 deg; hip four planes merged into two clusters).
4. The PolyFit 1.6.0 wheel is unusable standalone: raw clouds are rejected (no
   segmentation, vg only), the repo's own planes give "variable set is empty;
   optimization failed: result has no face" on every case, and the outshot10 Open3D
   groups give a null mesh. With the Open3D front-end it is the only tool that keeps the
   small patch as its own plane, and it reconstructs the chimney/patch roof at the true
   34.9 deg pitch — but its front-end results on the clean gable/hip are coarse.
5. City3D is geometrically strongest on the clean cases (gable two 35.0 deg clusters,
   hip four ~30 deg clusters) and reconstructs the outshot shed as a sloped cluster
   inside one model, but its SCIP reconstruction is slow (six buildings took tens of
   minutes).
6. Tools that did not build: none. City3D's SCIP is vendored, and the system CGAL 6.1.1,
   Boost 1.90 and OpenCV 4.10 were already present, so no system package was needed and
   no apt command is recorded.

## Files

- `export_clouds.py`, `prep_inputs.py`, `make_polyfit_groups.py`,
  `make_polyfit_groups_repo.py`, `run_tools.sh`, `analyze.py` — the pipeline above.
- `manifest.json` and the six `<case>.ply` clouds (each under 1 MB).
- `<case>.json` — per-case, per-tool results.