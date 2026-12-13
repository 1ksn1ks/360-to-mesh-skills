---
name: 360-outline-fit
description: Reconstruct and fit a building's outline from drone data only (GPS-scaled COLMAP/GLOMAP + dense depth + RANSAC wall planes + LIMAP lines), using point-cloud cross-sections, a per-building local ground plane, a camera-position compass check, a neighbor check, and a parametric outline fit that must reach edge error <= 4 px AND silhouette IoU >= 0.9 per frame. Use before modelling any building or whenever a shell looks misaligned.
---

# 360-outline-fit

Goal: an accurate **shell** (walls, footprint, roof pitch) before a single detail is modelled. Tolerance target ~10–20 cm / 1–2 %.

## 0. Inputs — drone data only
- Scale and georeference come **only** from the drone's own GPS telemetry (SRT/EXIF/flight log). **Never** use city, cadastral, GIS or 3D-city data — many places have none, and the pipeline must work anywhere.
- Poses and clouds: COLMAP or GLOMAP → dense depth → point cloud. Wall planes: RANSAC. Edges: LIMAP 3D lines. Prefer these existing tools over home-made solvers; search for newer ones first and cite what you use.
- Evidence = original uncropped frames in `raw/frames/` (see `photo_index.json` in [SCHEMA.md](../../../SCHEMA.md)). Never use cropped/re-rendered images as source evidence.
- 360 (equirectangular) footage: cut perspective frames first (cube-map or pinhole views), keep the originals untouched.

## 1. Point-cloud cross-sections FIRST
Before trusting any fit, slice the cloud for the building (plan view + 2–3 elevation sections across and along the ridge) and save to `qa/section_*.jpg`. Measure and lock:
- wall positions (not eave lines), wall thickness cues
- roof pitch and ridge height
- footprint corners and any steps
This prevents walls snapping to eave lines and wrong roof angles.

## 2. Per-building local ground plane
- Every building gets its **own** ground plane. Terrain can vary > 1 m across one footprint; raw terrain meshes include buildings and sit ~0.5 m low around footprints.
- Compute ground per grid cell from the **densest** point-cloud height (histogram mode), **not** the lowest points (stray noise lies below true ground), and not from a terrain mesh.
- Set height cut-offs for silhouettes relative to this local ground.

## 3. Compass & neighbor check (before building)
- Work out which face each photo shows from its **known 3D camera position** (COLMAP/GPS) relative to the building. **Never infer orientation from sunlight or shadows.**
- Read `wiki/neighbors.md` and the queue: check for adjacent structures before mistaking a lower neighbouring roof for an extension of this building (and vice versa).

## 4. Parametric outline fit
- Model the building as a small parametric model with **bounded** parameters (footprint size, wall heights, ridge height, overhangs, tilt, offsets).
- Fit **jointly** to photo edges across all frames at once.
- **Pass threshold, per frame: edge error ≤ 4 px AND silhouette IoU ≥ 0.9.**
- **Bound-hit warning:** if any parameter (overhang, tilt, offset) sits at its bound, stop — the fitter is escaping a hard edge. Measure that value from the point cloud, **lock** it, write it to HANDOFF field 3 with the reason, and **refit**.
- **Stale cache:** whenever the outline changes or grows, **delete the cached scoring silhouette** and recompute it with the height cut-off relative to the building's local ground. Otherwise scores lie.
- Ignore shadows, stains and lighting; they never become geometry or asymmetry. If the building looks symmetric, tie symmetrical parameters together.

## 5. Critic pass (after the numbers pass)
Up to **3 critic rounds**. Each round: take the **5 worst-scoring + 3 random** frames, tile them into **2 montage images** (photo | outline overlay), look at them, and list defects. Fix, refit, repeat. Save as `qa/fit_critic_<n>.jpg` (the artifact gate accepts any name containing `critic` or `fit`). A visual defect fails the round even if the numbers pass.

## 6. Hand off
Update `HANDOFF.md`: locked parameters and why, current outline file, exact next step (`360-metric-grid`). Save sections, fit and critic images in `qa/`.

## Pitfalls
- Walls fitted to eave lines; roof pitch from a single oblique view.
- Using the lowest cloud points as ground.
- Reusing a stale silhouette after the footprint changed.
- Photos tagged to the wrong side because orientation was guessed from shadows.
