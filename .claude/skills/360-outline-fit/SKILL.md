---
name: 360-outline-fit
description: Reconstruct and fit a building's outline from drone data only (GPS-scaled sparse COLMAP/GLOMAP cloud + RANSAC wall planes + LIMAP lines), using point-cloud cross-sections, a per-building local ground plane, a camera-position compass check, a neighbor check, and a parametric outline fit that must reach edge error <= 4 px AND silhouette IoU >= 0.9 per frame. Use before modelling any building or whenever a shell looks misaligned.
---

# 360-outline-fit

Goal: an accurate **shell** (walls, footprint, roof pitch) before a single detail is modelled. Tolerance target ~10–20 cm / 1–2 %.

## Scene type
Read the queue `scene_type` (empty = exterior) and `wiki/frame_scene.json`.

- **exterior** — this skill. Scale and position from the drone's GPS only.
- **interior** — stop. Follow `360-interior` (recorded reference, inward floor/wall/ceiling). Do not fit an outer roof to room photos.
- **mixed** — this skill on frames tagged exterior only. Interior frames and doorways go to `360-interior`. A `mixed/needs-review` frame is not relabelled to force a fit.

## Scripts (site-agnostic: every path is an argument)
| script | does | needs |
|---|---|---|
| [`ground.py`](scripts/ground.py) | local ground plane from the **densest** height per cell (robust plane) → `ground.json` | numpy |
| [`bld_sections.py`](scripts/bld_sections.py) | top / across / along sections of one building in its own axis frame, 1 m grid | numpy, Pillow |
| [`pf_fit.py`](scripts/pf_fit.py) | joint fit of a parametric model to photo edges of all frames; per-frame edge px + IoU, overlays, BOUND warnings, optional `--push-blender` | numpy, scipy, opencv |
| [`pf_critic.py`](scripts/pf_critic.py) | critic sheet: photo \| model overlay, worst + random frames | numpy, opencv |
| [`thin_width.py`](scripts/thin_width.py) | metric width of a thin part from photo profiles, with `pin_width` (section 4b) | numpy, scipy, opencv |
| [`curves.py`](scripts/curves.py) | circles, arches and outlines of turned shapes for a model's curved edges (section 4b) | numpy |
| [`structure_card.py`](scripts/structure_card.py) | `structure.json`: volumes, roof type per volume, ridge direction, eave/ridge heights, attached parts, from roof planes of the sparse cloud (cropped, chunked); `--approve` after the human review | numpy, scipy |
| [`photo_index.py`](scripts/photo_index.py) | `raw/photo_index.json` (which frame shows which part, % box) + the photo count for the queue | numpy |

Model format: [references/model-format.md](references/model-format.md). Cameras use the toolkit `frames.json` (or nerfstudio `transforms.json`); clouds can be `.ply`, `.npz`, `.npy` or `.xyz`. `pip install -r requirements.txt` (repo root). [examples/synthetic_scene](../../../examples/synthetic_scene) runs all of them, from a measured start to a PASS within 1 cm of the truth (workbench photos; ~9 cm with the Cycles photos in CI).

```bash
O=.claude/skills/360-outline-fit/scripts
python3 $O/ground.py --points raw/reconstruction/points.ply --center 10,5 --exclude 5,1.5,15,8.5 --out wiki/b01/scripts/planefit/ground.json
python3 $O/bld_sections.py --points raw/reconstruction/points.ply --center 10,5 --yaw 0 --ground wiki/b01/scripts/planefit/ground.json --out wiki/b01/qa/section_b01.jpg
python3 $O/pf_fit.py --model wiki/b01/scripts/planefit/model.py --frames raw/frames.json --points raw/reconstruction/points.ply \
        --ground wiki/b01/scripts/planefit/ground.json --out-dir work/planefit/b01 --overlay-dir wiki/b01/qa      # exit 0 = all frames PASS
python3 $O/pf_critic.py --model wiki/b01/scripts/planefit/model.py --params work/planefit/b01/params.json --frames raw/frames.json \
        --worst work/planefit/b01/metrics.json --out wiki/b01/qa/fit_critic_1.jpg
python3 $O/photo_index.py --frames raw/frames.json --model wiki/b01/scripts/planefit/model.py --params work/planefit/b01/params.json \
        --points raw/reconstruction/points.ply --prefix b01/ --merge --out raw/photo_index.json
```

## 0. Inputs — drone data only
- Scale and georeference come **only** from the drone's own GPS telemetry (SRT/EXIF/flight log). **Never** use city, cadastral, GIS or 3D-city data — many places have none, and the pipeline must work anywhere.
- **Inspect the input first.** Before any alignment, inspect the frames and set the camera setup from them (image size, cut FOV or focal and its source, equirectangular or cut views, rig or single view per position, file-name order, EXIF present or not), recorded in `raw/input_profile.json`. Never run COLMAP or GLOMAP on their defaults, and after alignment check that one physical camera did not get many focal lengths. See [docs/research/input-camera-setup.md](../../../docs/research/input-camera-setup.md).
- **GPS scale and position (default: 360 panorama rig).** Cut the equirectangular video at a known rate (`ffmpeg -i <video> -vf fps=1 -frame_pts 1 <frames>/%06d.jpg`, and record the rate), align with COLMAP's `python/examples/panorama_sfm.py` (12 virtual views per panorama as a rig), then run `scripts/georef_sparse.py --model <run>/sparse --srt <video.SRT> --video <video> --frames-from <run>/database.db --out <dir>`. It reads the drone's telemetry and takes one reference per panorama (the rig's reference view). The rate comes from `--fps` or from the frame count and the video length. `--sync auto` (the default) then finds the time offset and the rate factor against the track. That covers frames spread over the whole video as well as one every D/n, and a constant offset ([docs/research/georef-sync.md](../../../docs/research/georef-sync.md)). It refuses when the minimum sits on the search window's edge or the alignment is not determined. It runs `colmap model_aligner` (robust, 3.0 m) and applies the result with `model_transformer`, also to `sparse_equirectangular/<n>`. It uses the largest model and reports the others, and exits 1 unless the bounds in [docs/research/georef-pano.md](../../../docs/research/georef-pano.md) and [docs/research/georef-sparse.md](../../../docs/research/georef-sparse.md) pass. Use its `sparse/` (metres, x east, y north, z up; origin in `enu_origin.json`). Single cut frames (one image per position) are the alternative: the same script picks `--mode single` by itself.
- **Into the scene.** Run `scripts/sparse_to_frames.py --georef <dir> --images <run>/images --scene <scene>` once the georeference passes. It writes `raw/frames.json`, `raw/frames/` and `raw/reconstruction/points.ply`, which every skill reads.
  - Rig poses come from `frames.txt`/`rigs.txt` and are checked against `images.txt`.
  - Each of the 12 views gets its own name (`<pano>_c<kk>`), so photo lookups keyed by file name never merge two views.
  - Views are hard-linked, never re-rendered.
  - Refused: a failed or missing georeference, `EQUIRECTANGULAR` or fisheye cameras, distortion above 1 px, a missing view, a wrong image size, and an existing `raw/frames.json`.
  - Single cut frames go through the same command.
  - Details: [docs/research/pano-downstream.md](../../../docs/research/pano-downstream.md).
- Poses and cloud: COLMAP or GLOMAP alignment → GPS-scaled sparse point cloud (no dense step). Wall planes: RANSAC. Edges: LIMAP 3D lines. Prefer these existing tools over home-made solvers; search for newer ones first and cite what you use.
- Evidence = original uncropped frames in `raw/frames/` (see `photo_index.json` in [SCHEMA.md](../../../SCHEMA.md); write it with `photo_index.py` once a first outline exists, and use its photo count in the queue). On the panorama rig path, the 12 solved views per panorama (`<pano>_c<kk>`, written by `sparse_to_frames.py`) are original frames (owner decision 2026-12-20). Never use cropped/re-rendered images as source evidence.
- 360 (equirectangular) footage: cut perspective frames first (cube-map or pinhole views), keep the originals untouched.

## 1. Point-cloud cross-sections FIRST
Before trusting any fit, slice the cloud for the building (plan view + 2–3 elevation sections across and along the ridge) and save to `qa/section_*.jpg`. Measure and lock:
- wall positions (not eave lines), wall thickness cues
- roof pitch and ridge height
- footprint corners and any steps
This prevents walls snapping to eave lines and wrong roof angles. Tool: `bld_sections.py` (pass `--ground` so colours are height above the local ground). These readings become the model's initial values and bounds.

## 1b. Structure card BEFORE model.py
Write `wiki/<id>/structure.json` with `structure_card.py` (schema: [references/structure-card.md](references/structure-card.md)) before any `model.py`. It fits roof planes in the object's box, builds the roof graph (ridge, hip, valley, step) and names one kit per volume (flat, shed, gable, hip, outshot, pyramid, cone, dome) with kit numbers only: an apex roof is a pyramid or an N-gon (whole or partial, as an apse) cone, a round cap on a shaft is a cone or a dome. A volume no kit can build (L/T plans, valleys, irregular polygons) has `kit: null`, a reason and its plan outline. Read the card's `needs_review` list, check the volumes against the sections and photos, then `--approve` it; with `structure.review_pause` on (default) the factory holds the building until then. The approved card is locked: the shell and roof are built from it (`roof_kit.from_card`) and `card_check.py` fails a model that does not match it.

## 2. Per-building local ground plane
- Every building gets its **own** ground plane. Terrain can vary > 1 m across one footprint; raw terrain meshes include buildings and sit ~0.5 m low around footprints.
- Compute ground per grid cell from the **densest** point-cloud height (histogram mode), **not** the lowest points (stray noise lies below true ground), and not from a terrain mesh.
- Set height cut-offs for silhouettes relative to this local ground.
- Tool: `ground.py` (per-cell histogram mode refined by the median, then a robust plane; `--exclude` the footprint box so roof cells never vote).

## 3. Compass & neighbor check (before building)
- Work out which face each photo shows from its **known 3D camera position** (COLMAP/GPS) relative to the building. **Never infer orientation from sunlight or shadows.**
- Read `wiki/neighbors.md` and the queue: check for adjacent structures before mistaking a lower neighbouring roof for an extension of this building (and vice versa).

## 4. Parametric outline fit
- **Write `model.py` from the approved card, never by hand:**
  - Run `scripts/card_model.py --card wiki/<id>/structure.json --out wiki/<id>/scripts/planefit/model.py`. It writes one volume per kit part with the same geometry `roof_kit.from_card` builds. The initial values are the card's numbers; the bounds are the card's measurement resolution (centre ±1 cell, sizes ±2 cells, plate, pitch and overhangs from the 0.12 m inlier distance).
  - A `BOUND` hit then means the photos disagree with the card: send the card back to review.
  - A card part with `kit: null` is refused. Model that part by hand after review.
  - [docs/research/shell-fit-rootcause.md](../../../docs/research/shell-fit-rootcause.md)
- **Photo-side silhouette (spec 009).** `pf_fit.py` takes the building's points from the card's volumes, not from the model's own hull. That way a missing wing still counts against the model.
  - The points are cut 0.3 m above the sloped `ground.json` plane. A flat `SIL_Z0` is a flat cut, with a warning on sloped ground.
  - The splat grows by half a point spacing, not a full splat radius.
  - Each record's `cloud` audit (and the `3D:` line in `why:`) gives, in world metres, the share of the building's points outside or above the model and where they lie. Read it before the pixel directions: those are projections of it and change sign between views.
  - `--sil-legacy --tag X --eval-only` re-scores with the pre-009 silhouette, for comparison only.
- Model the building as a small parametric model with **bounded** parameters (footprint size, wall heights, ridge height, overhangs, offsets). No tilt, roll or lean: walls are plumb and ridges level (ground slope is `ground.json`). A symmetric roof has ONE pitch and ONE overhang parameter for both sides. `pf_fit.py` refuses a model with a free tilt or a side pair fitted apart (`ov_S`/`ov_N`) unless the model declares `ASYMMETRIC = {name: photo reason}`.
- Fit **jointly** to photo edges across all frames at once.
- **View budget.** At most 24 frames: 12 azimuth sectors of 30° × 2 views, best first, new camera positions first (`view_budget.py`, `pf_fit.py --max-frames`, default 24). A building seen by 24 frames or fewer uses all of them, as before. A cached `frames_used.json` that is longer is cut to the budget. `line_edges.py` audits the same budget and records `views_total` ([docs/research/line-edges-view-budget.md](../../../docs/research/line-edges-view-budget.md)).
- **Pass threshold, per frame: edge error ≤ 4 px AND silhouette IoU ≥ 0.9.**
- **Whole model: the photo lines must prefer this position.** On tiles, planks or leaves some photo edge is always within 4 px, so a
  small distance alone proves nothing. `pf_fit.py` also scores copies of the model moved 8–24 px aside along its own edge
  directions (`displaced.py`; table `_displaced` in `metrics.json`). The whole model passes at p ≤ 0.05, else exit 1. A part that
  does not is named in the log: look at it in the overlay. A `metrics.json` without the table is "not run", never PASS: score again
  with `--eval-only` ([docs/research/honest-checks.md](../../../docs/research/honest-checks.md)).
- Tool: `pf_fit.py` (format: references/model-format.md). It prints `BOUND` for parameters that end on a bound. Overlays: green ≤ 2 px, yellow ≤ 4, red > 4; yellow outline = model silhouette, magenta = cloud silhouette. Without a usable cloud, give your own masks with `--sil-dir`.
- **Read the `why:` lines before a refit.** `fit.log` and the stage failure line say which limit failed per frame, the model-vs-photo silhouette offsets (top/bottom/left/right px, + = the model reaches past it) and a direction when it is systematic (too tall, too wide, shifted). An empty photo-side silhouette, or edges that pass while IoU fails, point at the mask, not the model. Fit scores `model.py` + `params.json`, not the Blender shell. After a parameter edit, `--eval-only` (no `--tag`) re-scores into `metrics.json`. Write `--out-dir` to `work/planefit/<id>` or inside the building folder: the factory reads only those ([docs/research/shell-fit-and-infill-support.md](../../../docs/research/shell-fit-and-infill-support.md)).
- **Bound-hit warning:** if any parameter (overhang, offset) sits at its bound, stop — the fitter is escaping a hard edge. Measure that value from the point cloud, **lock** it, write it to HANDOFF field 3 with the reason, and **refit**.
- **Stale cache:** whenever the outline changes or grows, **delete the cached scoring silhouette** and recompute it with the height cut-off relative to the building's local ground. Otherwise scores lie.
- Ignore shadows, stains and lighting; they never become geometry or asymmetry. Symmetric parameters are always tied; an asymmetry needs a photo reason in `ASYMMETRIC`.
- A simple volume uses the standard names (`yaw ox oy hu hv ze zr ov og rt`, references/model-format.md), so Stage 1 builds its shell straight from `params.json` with `roof_kit.from_planefit` and never retypes a number.

## 4b. Per-part fit (every part whose size source is `fit`)
- Write `wiki/<id>/scripts/planefit/<part>.py` in the model format, with `part_of(name)` returning the PARTS.md id.
  Initial values come from the cloud sections or the metric grid; bounds are what those readings allow. Every edge
  exists for every parameter value: clamp, never drop (an edge that can vanish lets the fitter delete evidence).
- Parent parameters are pinned (lo/hi within 2 %) to the parent's fitted values.
- Pick the frames: `pf_fit.py ... --out-dir work/planefit/<id>/<part> --init` writes `frames_used.json` (the frames
  that see the part), then
  `split_frames.py --frames raw/frames.json --frames-used work/planefit/<id>/<part>/frames_used.json --part <part>`
  writes `split.json`: 3-5 `proof` frames, two of them >= 30 deg apart (the 3D angle between their viewing rays at
  the part centre), and every other frame as `held_out`. Views of one camera position stay on one side. `narrow` =
  no two positions are 30 deg apart: the part needs more views or review, never a pass. `few` = only 1-2 positions
  see the part, so no held-out frame exists. The proof frames go into the PARTS.md row.
- Fit only this part, on the proof frames:
  `pf_fit.py --model <part>.py --frames raw/frames.json --points raw/reconstruction/points.ply --ground ground.json
   --out-dir work/planefit/<id>/<part> --only-frames <proof frames> --parts <part> --active <part params>
   --radii 20,12,7,5,4 --push-blender`
- Then score on frames the fit did NOT use (held-out), with the tag, so `metrics.json` keeps the proof result:
  `pf_fit.py ... --out-dir work/planefit/<id>/<part> --eval-only --tag heldout --only-frames <held_out frames>`
  writes `metrics_heldout.json`. Re-score both after every refit and every `.blend` save.
- Pass, per part: `parts[<part>]` median <= 4 px with >= 10 samples in every proof frame (`metrics.json`) AND in
  every held-out frame (`metrics_heldout.json`). The gate (`parts_gate.py`) fails a row whose proof frames are
  within 30 deg, proof and held-out frames that overlap (by name or camera position), a missing, failing or stale
  held-out score, and an empty held-out set while other frames see the part. `NOTE position not shown by the photo lines` =
  the part is within 4 px, but so are its moved copies: check it by eye. Without a whole-model fit the parts together must
  show the position; one part of many passes by luck.
- `BOUND` on a size = the part is absent or has another family: go back to PARTS.md. `BOUND` on a position = measure
  it in the section, pin it, write why in HANDOFF, refit.
- Never edit a threshold, a pinned parent value or another part's model to make this part pass.

### Thin part (pipe, post, rail, leg, mast): measure the width first
Under about 2.5 px radius a fitted width is wrong (measured: 30 % too thin at 2.2 px). Measure it, then fit the axis:
```bash
python3 .claude/skills/360-outline-fit/scripts/thin_width.py --frames raw/frames.json --p0=X,Y,Z --p1=X,Y,Z --part <part> \
        --points raw/reconstruction/points.ply --out wiki/<id>/scripts/planefit/<part>.thin.json      # exit 0 = measured
```
- `--p0`, `--p1` = the two ends of the centre line, world metres (from the cloud sections or the parent's fit). Write
  `--p0=-1,2,0` with `=`. A square or flat bar needs `--section box --side-dir=x,y,z --aspect <other side / this side>`.
- Then put this line into `<part>.py`: `THIN_WIDTHS = {"r": ("<part>.thin.json", "radius")}` (`"width"` for a full
  width). pf_fit takes the measured value; with `pin_width` true it holds it and fits only the axis.
- Exit 1 = no trustworthy width. Read the reason per frame: fix the axis, the section type or the frames. Never type a
  width. `axis_shift_m` says how far the real bar is from your line.

### Curved edge (rim, arch, dome, wheel, vase outline)
- An edge may be a polyline: `(name, group, N x 3 points)` instead of `(name, group, A, B)`. Never write a curve as
  separate straight edges: short ones are dropped.
- Use `curves.py` in `<part>.py`, with the same number of points for every parameter value:
```python
from curves import arch, circle, dome_profile, revolve_faces, revolve_outline
VIEW_PREFIXES = ("cap_outline",)                       # edges that depend on the camera
def build(P):                                          # rims and arches are fixed edges
    F = revolve_faces("cap", dome_profile(P["r"], P["h"], P["z0"]))
    return F, [("cap_rim", "eave", circle((0, 0, P["z0"]), P["r"]))]
def view_edges(P, C, f):                               # the outline of a round shape: one call per smooth piece
    return [("cap_outline" + t, "ridge", p) for t, p in revolve_outline(dome_profile(P["r"], P["h"], P["z0"]), C)]
```
- Fit and score with the same `pf_fit.py` commands as above. The pass rule is the same: every proof frame and every
  held-out frame <= 4 px. One good frame proves nothing: a circle that is too large can touch the true one on one side.

## 5. Critic pass (after the numbers pass)
Up to **3 critic rounds**. Each round: take the **5 worst-scoring + 3 random** frames, tile them into **2 montage images** (photo | outline overlay), look at them, and list defects. Fix, refit, repeat. Save as `qa/fit_critic_<n>.jpg` (the artifact gate accepts any name containing `critic` or `fit`). Tool: `pf_critic.py --worst metrics.json --n-worst 5 --n-random 3`. A visual defect fails the round even if the numbers pass.

Every photo-matched view draws an edge overlay on the right panel: the filled silhouette stays, **red** is model edges (boundary and creases, hidden lines removed), **cyan** is photo lines, **magenta** is unexplained. The log line for each view says whether the overlay was drawn and the three counts. Photo lines are LIMAP 3D tracks seen in at least two views when `raw/reconstruction/limap_lines.json` (or `.txt`) exists; otherwise straight photo lines (OpenCV's LineSegmentDetector at 0.10 m per pixel, broken pieces joined) that at least 4 camera positions show at the same place in 3D. They are looked for in and around the model, so a missing wing, tower or storey shows up; a neighbour that stands apart does not count. Lines on the ground (paths, the object's own shadow), on a model face (tile courses, siding, a shadow on a wall) or within 0.3 m of a parallel edge (a gutter) are not magenta. A line counts only when it is at least `max(1 m, 10% of the longest side)` and at least `max(0.3 m, 2·GSD)` from the model, and not a 4 px misalignment. **`line check not tested`** = the photos show too few lines (under 45 % of the model's own edges, or fewer than 4 camera positions): a missing part could stay unseen. That is not a pass; look at the critic sheets yourself. No camera, no photo or no overlay image is a hard fail: `no edge overlay`. `edge_gate_mode` `warn` (the factory default) records magenta lines; `block` fails the gate. A building made of several volumes is modelled as several volumes.

## 6. Hand off
Update `HANDOFF.md`: locked parameters and why, current outline file, exact next step (`360-metric-grid`). Save sections, fit and critic images in `qa/`.

## Pitfalls
- Walls fitted to eave lines; roof pitch from a single oblique view.
- Using the lowest cloud points as ground.
- Reusing a stale silhouette after the footprint changed.
- Photos tagged to the wrong side because orientation was guessed from shadows.
