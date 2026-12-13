# Synthetic example scene

A tiny, fully known scene for trying the skills and for CI. The house **b01** is 8 × 5 m, eave 3.0 m, ridge 4.6 m, 0.30 m overhang, with a door and three windows. It stands at world (10, 5) on flat ground at z = 0.

```
scene/
├── raw/
│   ├── frames/f0001-3.jpg        3 "drone" photos; f0002 and f0003 have an off-centre principal point
│   ├── frames.json               toolkit camera format (fx, fy, cx, cy, width, height, c2w OpenCV)
│   ├── reconstruction/points.npz surface point cloud (xyz, 1 cm noise), standing in for COLMAP/MVS output
│   ├── truth.json                ground truth: footprint, heights, every b01 vertex
│   └── photo_index.json          which frame shows which part (photo_index.py)
└── wiki/                         index.md (queue), log.md, materials.md, neighbors.md
    └── b01/                      b01_v1 (shell), v2 (infill), v3 (roof) .blend, HANDOFF.md
        ├── scripts/planefit/     model.py (hand-written parametric outline), ground.json (ground.py)
        ├── scripts/walls/        wall planes for grid.py / pick_sides.py
        └── qa/                   section_b01, grid_*, fit_* + fit_critic_1, sbs_*, walk_sheet, closeup_* (gate PASS)
```

## Run
```bash
pip install -r ../../requirements.txt
python3 run_example.py                                    # no Blender: ground, sections, pick_sides, grid, pf_fit,
                                                          # pf_critic, photo_index, wiki pages, wiki_lint, gate --strict
python3 run_example.py --blender /path/to/blender         # + regenerate the scene (make_scene.py), exact-camera
                                                          # renders, sbs, render-accuracy test, walk + close-ups,
                                                          # gate --mesh-check
python3 run_example.py --blender blender --engine cycles --samples 8   # machines without a GPU (CI)
python3 run_example.py --negative                         # broken copies of b01 must FAIL the gate
```
Render scratch goes to `scene/work/`, which git ignores.

## What it proves
- **Exact cameras:** `render_cams.py` renders from the photo cameras. The alpha box of each render agrees with `frame.py`'s pinhole projection of the true vertices to within 0.5 px, including the off-centre principal points. The test fails above 1.5 px.
- **Ground:** `ground.py` (densest height per 2 m cell, robust plane) finds z = 0.000. It also exposed a scene bug: the closed ground slab's underside at -0.2 m was being sampled, which split the densest bin. Now only the upward faces are sampled.
- **Outline fit:** `pf_fit.py` starts from section-level errors (1°, 10–15 cm). With the committed workbench photos it ends within 1 cm / 0.04° of the truth: edge ≤ 1 px, IoU ≥ 0.96 on all 3 frames. CI regenerates the photos with Cycles (sun shadows, noise) and lands within ~9 cm / 0.5° (edge ≤ 2 px, IoU ≥ 0.95). The test requires the skill's 10 cm / 0.6°. The eave overhang is pinned at 0.30 m from `section_b01.jpg`, which is the skill's bound/loophole rule in action. The roof top and fascia share one tone, so the photos barely show the eave line, and a free fit drifted the overhang to 0.45 m.
- **Gate:** the complete set passes. A zero-byte `.blend`, text renamed to `.jpg`, a missing walk sheet, QA older than the newest `.blend`, or a missing HANDOFF each fail it. While this example was being built, the gate also rejected two windows that rendered byte-identical close-ups.

## Notes
- The point cloud samples every face, including the hidden top of the closed wall box. That is why the "across" panel of `section_b01.jpg` shows a line at the eave height inside the house. Real MVS clouds have no such hidden faces.
- `make_scene.py` runs inside Blender (4.2 LTS and 5.x). It uses the same `render_cams.setup_photo_camera` as the QA renders, so photos and model renders share one camera model.
