---
name: 360-metric-grid
description: Project a numbered 1 m x 1 m metric wall grid onto every visible facade in the original, uncropped, solved drone photos BEFORE placing any door, window, gate, vent or other opening, and copy the Step-0 starter toolkit (frame.py, grid.py, sbs.py, views.py, pick_sides.py) into each new building. Use after the outline fit and before Stage 2 (Infill) of modelling.
---

# 360-metric-grid

Eyeballing proportions on bare walls is the #1 cause of misplaced openings. A numbered metric grid lets you read real coordinates from the photo.

## Step 0 — starter toolkit (mandatory, every building)
Copy the five helpers from [scripts/](scripts/) into the building's `scripts/` folder (the factory does this automatically). Workers must **not skip or reinvent** them.

| script | job |
|---|---|
| `frame.py` | load camera poses/intrinsics (own JSON or nerfstudio `transforms.json`), project world→pixel |
| `grid.py` | draw a numbered 1 m × 1 m grid for a wall plane onto an original photo |
| `sbs.py` | tight-framed side-by-side: photo \| model \| 50 % blend |
| `views.py` | emit camera rigs for close-ups and walk-arounds (8+ around, 2 above, 1 low; 24 × 15°) |
| `pick_sides.py` | rank which cameras see a wall best (outward side, facing it, distance, incidence) |

Requires `numpy` and `Pillow`. They are small, readable reference implementations — adapt them to your scene, don't fork a big program (prefer thin glue around existing tools).

### Curved parent (round wall, tower, dome, cone, vase, column): `curved_grid.py`
`grid.py` is for flat faces only. On a curved face run [scripts/curved_grid.py](scripts/curved_grid.py) from the skill folder:
```bash
G=.claude/skills/360-metric-grid/scripts/curved_grid.py
python3 $G --surface wiki/<id>/scripts/surf_<part>.json --frames raw/frames.json --frame <name> --step 1 --sub 0.25 \
        --out wiki/<id>/qa/grid_<part>_<name>.jpg --unrolled wiki/<id>/qa/unroll_<part>_<name>.jpg      # prints a0
python3 $G --surface wiki/<id>/scripts/surf_<part>.json --readings readings.json --out features.json     # median, 3D, normal
python3 $G --surface wiki/<id>/scripts/surf_<part>.json --a0 <a0> --at=X,S                               # one reading to 3D
```
- Surface file, numbers from the part's fitted `params.json` (never typed from a photo): `{"type":"cylinder","center":[x,y,z],"axis":[0,0,1],"radius":3.0,"z_range":[0,8]}`, `{"type":"dome","center":[x,y,z],"radius":3.0,"height":2.4}`, or `{"type":"revolve","center":[x,y,z],"profile":[[r,z],...]}`. Optional: `"arc_deg":[from,to]` for a part of the round, `"side":"inside"` for an inner face.
- `x` = metres round the surface from the angle `a0`, to the right; `s` = metres up along the surface from its bottom edge. Read the MIDDLE of each feature in 2-3 frames into `readings.json`: `[{"name":"window_1","frame":"<name>","a0":-75,"x":0.8,"s":2.1,"w":0.6,"h":1.0}, ...]`.
- On a dome or cone, shapes far from `x = 0` lean. To read a width or height, run again with `--a0` at the feature.
- First check the red rim against the photo: a wrong radius or axis makes a wrong grid. The unrolled picture is for reading only, never evidence and never a texture.

## Scene type
Exterior walls: `normal` (or `u × v`) points out of the building, toward the drone. Interior walls: set `normal` toward the room, the side the camera is on, and lower `--min-dist` (a room is not a 25 m orbit). `views.py --mode room --planes wiki/<id>/planes.json` is the inside walk-around (24 looks at the walls from the most open point of the fitted floor polygon, plus ceiling and floor; without `--planes` it is a ring around `--center`, which can leave an L-shaped room). A `mixed/needs-review` frame is not used as evidence.

## Procedure
1. **Define each wall plane** from the outline fit/RANSAC: an origin (bottom-left corner seen from outside), unit `u` (along the wall), unit `v` (up), `width`, `height`. Store as `wall_<name>.json`.
2. **Pick the best original frames** per wall: `pick_sides.py --frames frames.json --wall wall_south.json --top 3`.
3. **Project the grid** onto each: `grid.py --frames frames.json --frame <name> --wall wall_south.json --out qa/grid_south_<frame>.jpg`. Numbers along the left/bottom edges show metres from the wall origin.
4. **Read coordinates, don't guess.** If `scripts/openings.json` is already there (the factory scout wrote it), place every opening from it: `u`, `v` are the bottom-left corner in wall metres, and each `part` is one `parts_lib` function. Do not measure those again. Otherwise read `(u, v, width, height)` off the grid into `HANDOFF.md` and cross-check a second photo.
5. Model Stage 2 (Infill) from those numbers (see `360-staged-modelling`).
6. After building, render the model from the same solved cameras with `360-visual-qa/scripts/render_cams.py --frames frames.json --frame <name>` and run `sbs.py` on photo + render to confirm the model matches (see `360-visual-qa`).

## Rules
- **Source evidence = original uncropped solved photos only.** On the panorama rig path these are the 12 views per panorama that COLMAP solved; `sparse_to_frames.py` links them into `raw/frames/` (owner decision 2026-12-20). Never use a cropped or re-rendered image as evidence. Zooming/cropping is fine **only for viewing** inside a side-by-side QA image.
- Every visible facade gets a grid, not just the front. Save as `qa/grid_*.jpg` (the artifact gate requires at least one `grid` image).
- A grid on a wrong plane lies convincingly: if gridlines don't sit on the wall edges/corners in the photo, fix the plane first.
- Photos win over the brief: never add attachments or details that no photo shows.
- Doors and gates: model them **closed** in their real closed position even if the photo shows them open.
- Details are placed from `scripts/openings.json` when the facade scout has written it, otherwise from the grid in 2–3 photos, then checked visually. Do not measure openings by hand and do not add a second measuring script: `360-build-factory/scripts/facade_grid.py` is the one that turns detections into wall metres. Do not fit splats once the shell is accurate.

## Data formats (minimal)
`frames.json`
```json
{"frames":[{"name":"f0042","file":"raw/frames/f0042.jpg","width":3840,"height":2160,
  "fx":2400,"fy":2400,"cx":1920,"cy":1080,
  "c2w":[[1,0,0,10],[0,1,0,-20],[0,0,1,15],[0,0,0,1]]}]}
```
`c2w` is camera→world in OpenCV convention (x right, y down, z forward). COLMAP `images.txt` gives world→camera; invert it. nerfstudio `transforms.json` is loaded directly by `frame.py`.

`wall_south.json`
```json
{"origin":[0,0,0],"u":[1,0,0],"v":[0,0,1],"width":8.0,"height":3.2}
```
