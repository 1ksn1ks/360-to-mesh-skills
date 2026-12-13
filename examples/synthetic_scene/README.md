# Synthetic example scene

A tiny, fully known scene for trying the skills and for CI. The house **b01** is 8 × 5 m, eave 3.0 m, ridge 4.6 m, 0.30 m overhang, with a door and three windows. It stands at world (10, 5) on flat ground at z = 0.

```
scene/
├── raw/
│   ├── frames/f0001-3.jpg        3 "drone" photos; f0002 and f0003 have an off-centre principal point
│   ├── frames.json               toolkit camera format (fx, fy, cx, cy, width, height, c2w OpenCV)
│   ├── reconstruction/points.npz surface point cloud (xyz, 1 cm noise), standing in for COLMAP/MVS output
│   └── truth.json                ground truth: footprint, heights, every b01 vertex
└── wiki/                         index.md (queue), log.md, materials.md, neighbors.md
    └── b01/                      b01_v1 (shell), v2 (infill), v3 (roof) .blend, HANDOFF.md, scripts/walls/*.json
        └── qa/                   section_*, grid_*, fit_*, sbs_*, walk_sheet, closeup_* (16 images, gate PASS)
```

## Run
```bash
python3 run_example.py                                    # numpy + Pillow: sections, pick_sides, grid, fit overlays,
                                                          # wiki pages, wiki_lint, artifact_gate --strict
python3 run_example.py --blender /path/to/blender         # + regenerate the scene (make_scene.py), exact-camera
                                                          # renders, sbs, render-accuracy test, walk + close-ups,
                                                          # gate --mesh-check
python3 run_example.py --blender blender --engine cycles --samples 8   # machines without a GPU (CI)
python3 run_example.py --negative                         # broken copies of b01 must FAIL the gate
```
Render scratch goes to `scene/work/`, which git ignores.

## What it proves
- **Exact cameras:** `render_cams.py` renders from the photo cameras. The alpha box of each render agrees with `frame.py`'s pinhole projection of the true vertices to within 0.5 px, including the off-centre principal points. The test fails above 1.5 px.
- **Ground:** the densest z bin of the point cloud gives the local ground (z = 0.000 here).
- **Gate:** the complete set passes. A zero-byte `.blend`, text renamed to `.jpg`, a missing walk sheet, QA older than the newest `.blend`, or a missing HANDOFF each fail it. While this example was being built, the gate also rejected two windows that rendered byte-identical close-ups.

## Notes
- `fit_*` images overlay the reference outline. A real scene gets them from the outline-fit tools (parametric fit + critic).
- The point cloud samples every face, including the hidden top of the closed wall box. That is why `section_cross_x.jpg` shows a line at the eave height inside the house. Real MVS clouds have no such hidden faces.
- `make_scene.py` runs inside Blender (4.2 LTS and 5.x). It uses the same `render_cams.setup_photo_camera` as the QA renders, so photos and model renders share one camera model.
