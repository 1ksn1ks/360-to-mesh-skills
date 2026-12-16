---
name: 360-interior
description: Build an interior from the original photos when scene_type is interior or mixed. Scale from a recorded tape or known-size object, fit an inward room shell (floor, walls, ceiling) from the point cloud, join rooms through doorways, and run the interior checklist beside the usual two-question QA. Use instead of the GPS outline fit for indoor frames.
---

# 360-interior

Exterior buildings still use [`360-outline-fit`](../360-outline-fit/SKILL.md) (drone GPS, outer walls, roof). This skill is the other branch. A `mixed` building does both and joins them here.

**Inspect the input first.** Before any alignment, inspect the frames and set the camera setup from them (image size, FOV or focal and its source, equirectangular or cut views, rig or single view per position, file-name order, EXIF present or not), recorded in `raw/input_profile.json`. Never run COLMAP or GLOMAP on their defaults. Views are a rig only when several were taken at the same position. See [docs/research/input-camera-setup.md](../../../docs/research/input-camera-setup.md).

Tools and why they were not vendored: [`360-scene-classify/references/sources.md`](../360-scene-classify/references/sources.md).

## 1. Scale — a recorded distance, not GPS
COLMAP without GPS is only up to a similarity. Record the reference in `wiki/<id>/scale.json` before any metric grid:

```json
{"method": "door_height", "nominal_m": 2.03, "measured_units": 1.41,
 "source": "tape on the door frame", "assumed": false}
```

`method` is `door_height`, `tape` or `known_object`. `nominal_m` is the real metres. `measured_units` is that same distance in the unscaled cloud (or give the two picked cloud points as `a_units` / `b_units`). `"assumed": true` (a stock door height nobody measured) is refused.

Record **two or more** independent distances, in different directions if you can (a door height and a wall length):

```json
{"refs": [{"method": "tape", "nominal_m": 3.42, "measured_units": 2.38, "source": "tape along the north wall"},
          {"method": "door_height", "nominal_m": 2.03, "a_units": [0.1, 0.2, 0.0], "b_units": [0.1, 0.2, 1.41], "source": "tape on the door frame"}],
 "max_spread": 0.03}
```

The factor is the median. References that disagree by more than `max_spread` exit 1 (a point picked on the wrong edge, or a reconstruction that bends). One reference works but has no cross-check.

```bash
python3 .claude/skills/360-interior/scripts/scale_ref.py \
    --ref wiki/r01/scale.json --points raw/reconstruction/room.npz \
    --out-points wiki/r01/room_metric.npz \
    --frames raw/frames.json --out-frames wiki/r01/frames_metric.json
```

The factor multiplies points and camera translations about the origin. Rotations stay. Output under `raw/` is refused. Lock the factor and the source sentence in HANDOFF field 3. Do not use city, cadastral or GIS lengths. Do not take scale from GPS on an interior-only building; on a `mixed` building the exterior shell keeps its GPS scale and this factor must agree with it or the row is `NEEDS_REVIEW`: measure the reference in the GPS-scaled cloud and run `scale_ref.py --expect-factor 1` (exit 1 beyond `--tol`, 3 %).

## 2. Inward room shell
Point cloud, then planes. Floor, ceiling and walls. Normals point **into** the room (floor up, ceiling down, walls inward). Not an exterior roof, and not the outer face of a wall.

```bash
python3 .claude/skills/360-interior/scripts/room_planes.py \
    --points wiki/r01/room_metric.npz --frames wiki/r01/frames_metric.json \
    --up z --out wiki/r01/planes.json
```

This is a numpy RANSAC with the same job as Open3D `PointCloud.segment_plane`. Use Open3D when it is installed; still flip normals inward and still check the floor polygon.

- **Level first.** Without GPS the model has no gravity, and floor / wall / ceiling are told apart by the normal's z. Level the sparse model with `colmap model_orientation_aligner` before fitting planes, or pass `--up cameras` (mean up of upright frames) or `--up X,Y,Z`. A large tilted plane is reported as "not levelled". Outputs are in the levelled frame (`R_level` in planes.json); build in that frame.
- **Give the cameras** (`--frames`, the scaled frames from step 1). Walls face the camera centres, which are inside the room. Without them the wall faces the side its floor points are on.
- **Any room shape seen from inside.** Walls are cut into segments, ordered around the room and intersected. L- and U-shaped rooms close. Each corner must lie within `--corner-tol` (0.5 m) of both walls' ends; two parallel neighbours mean a wall was not found.
- **Ceiling height** is reported (`ceiling_height_m`, use it for the checklist) and must be within 1.8–8 m: outside that, scale was not applied or a table or shelf was taken for the floor or ceiling.
- `--thresh` is metres after scaling. Dense depth on plain walls is noisy; near-coplanar slabs of one wall are merged, but raise `--thresh` to 0.03–0.05 before accepting fragments.

A missing floor or ceiling, a polygon that does not close, or a tilted plane is `needs_review` (exit 1). Do not invent the missing plane.

Save a cross-section `qa/section_*.jpg` the same way the exterior branch does. The pass on any photo overlay is still edge error ≤ 4 px and silhouette IoU ≥ 0.9 (`360-outline-fit`), using the interior frames only.

## 3. One building, several rooms
Doorways (the `mixed` frames, and the opening in the wall plane) connect rooms. One building id, not one file per room.

```bash
python3 .claude/skills/360-interior/scripts/join_rooms.py --spec wiki/r01/rooms.json --out wiki/r01/joined.json
```

- Every room except a single-room building is reached through a doorway.
- Each doorway has width, height, `swing` (`in` or `out`), `hinge` (`left` or `right`) and `"closed": true`.
- The mesh is the **closed** door. Swing and hinge are metadata, even when the photo shows the door open.
- `role: "shell"` walls (the ones that are also the building's outside wall) must match `exterior_wall_thickness_m` within `--tol` (0.05 m) when that number exists. Partitions are thinner and are not compared. A `mixed` building with no exterior thickness recorded fails the join.

## 4. Model — the same six stages, different shell
Follow [`360-staged-modelling`](../360-staged-modelling/SKILL.md). The stage names do not change:

| stage | interior |
|---|---|
| Shell | inward walls, floor, ceiling from the locked planes. Floor inset ~2 cm. |
| Infill | openings from the metric grid. Doors and gates **closed**. |
| Roof | the ceiling (and the exterior roof only on a mixed building's outdoor frames). |
| Ends | the doorway connections from `joined.json`, not a neighbour pulled in from `neighbors.md`. |
| Attachments | shared `parts_lib` (identical windows, trims, lamps of one type). |
| Walk-around | [`views.py --mode room --planes wiki/<id>/planes.json`](../360-metric-grid/scripts/views.py): 24 eye-level looks from the most open point of the floor polygon toward the walls, plus ceiling and floor. One rig per room. |

Triangle budget, `nm 0`, empty Blender scene, `<id>_<part>` names: unchanged. Materials are measured PBR only. Never photo-project or bake the photos onto the mesh.

Metric grid: the wall `normal` points toward the cameras (into the room). `pick_sides.py --min-dist` can be under a metre; a room is not a 25 m orbit. Grid the original uncropped frames before placing openings.

## 5. QA — the two questions, plus this list
[`360-visual-qa`](../360-visual-qa/SKILL.md) still applies: right place and size versus the photo, and would a stranger recognise it in a straight-on eye-level close-up. A defect from one angle fails the building. Shadows, stains and lighting are never geometry.

Also record `wiki/<id>/interior_qa.json` and run:

```bash
python3 .claude/skills/360-interior/scripts/interior_qa.py --check wiki/r01/interior_qa.json
```

The record must say: doors modelled closed; swing recorded; ceiling height in metres (`ceiling_height_m` from planes.json) and matching `scale.json`; every room listed in `rooms_connected`; shell thickness consistent with the exterior where both exist; `shadows_as_geometry` false; `photo_projected_textures` false; `walk_views` ≥ 24; eye-level close-ups done; colour is the median of at least 5 photos; `lighting` is `interior` (practicals and light through openings — the indoor equivalent of sun + sky, not a flat studio).

The script checks the record. It does not look at the pictures. You still look.

## Real indoor footage: what goes wrong first
The synthetic room does not test these. Check them before blaming the fit.

| problem | what to do |
|---|---|
| Frames are blurry (drone or walking motion) | `classify_scene.py` records `sharpness` and flags `blurry` against the batch median, and `dark` frames. Drop them before SfM and never use them for colours or grids. Fly or walk slower; lock exposure; turn the room lights on. |
| Plain walls: SfM matches nothing, dense depth has holes | Undistort 360 frames into overlapping pinhole views as a rig (COLMAP `panorama_sfm.py`, `doc/rigs.rst`). If the model still breaks into pieces, try a dense matcher (MASt3R-SfM) for poses. For dense depth on plain walls, a planar-prior MVS (ACMP / ACMMP) fills where PatchMatch leaves holes. |
| Rooms reconstruct as separate models | Capture slow passes through every doorway that see both rooms. Separate models with no shared images cannot be merged safely; re-capture the doorway, do not hand-align. |
| No gravity | `colmap model_orientation_aligner`, or `room_planes.py --up cameras`. |
| Scale is wrong or drifts | Two or more tape distances in `scale.json`, far apart in the house. A monocular metric-depth model (Depth Pro, Metric3D v2, MoGe-2) is a rough sanity check of the factor (a gross error, such as a wrong edge or a factor of 2); it is never the scale source. |
| A one-panorama room | HorizonNet / LGT-Net layout (see sources) is a cross-check of the floor polygon, not a replacement. |

Sources and licences: [`360-scene-classify/references/sources.md`](../360-scene-classify/references/sources.md).

## 6. Hand off
HANDOFF field 3 locks the scale reference, ceiling height, shell thickness and doorway swings, each with why. Field 4 names any `mixed/needs-review` frame instead of guessing it. Then the usual gate (`artifact_gate.py`). An interior building is not DONE because the room is a box; the gate and the checklist both have to pass.
