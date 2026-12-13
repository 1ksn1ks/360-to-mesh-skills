---
name: 360-interior
description: Build an interior from the original photos when scene_type is interior or mixed. Scale from a recorded tape or known-size object, fit an inward room shell (floor, walls, ceiling) from the dense cloud, join rooms through doorways, and run the interior checklist beside the usual two-question QA. Use instead of the GPS outline fit for indoor frames.
---

# 360-interior

Exterior buildings still use [`360-outline-fit`](../360-outline-fit/SKILL.md) (drone GPS, outer walls, roof). This skill is the other branch. A `mixed` building does both and joins them here.

Tools and why they were not vendored: [`360-scene-classify/references/sources.md`](../360-scene-classify/references/sources.md).

## 1. Scale — a recorded distance, not GPS
COLMAP without GPS is only up to a similarity. Record the reference in `wiki/<id>/scale.json` before any metric grid:

```json
{"method": "door_height", "nominal_m": 2.03, "measured_units": 1.41,
 "source": "tape on the door frame", "assumed": false}
```

`method` is `door_height`, `tape` or `known_object`. `nominal_m` is the real metres. `measured_units` is that same distance in the unscaled cloud. `"assumed": true` (a stock door height nobody measured) is refused.

```bash
python3 .claude/skills/360-interior/scripts/scale_ref.py \
    --ref wiki/r01/scale.json --points raw/reconstruction/room.npz \
    --out-points wiki/r01/room_metric.npz \
    --frames raw/frames.json --out-frames wiki/r01/frames_metric.json
```

The factor multiplies points and camera translations about the origin. Rotations stay. Output under `raw/` is refused. Lock the factor and the source sentence in HANDOFF field 3. Do not use city, cadastral or GIS lengths. Do not take scale from GPS on an interior-only building; on a `mixed` building the exterior shell keeps its GPS scale and this factor must agree with it or the row is `NEEDS_REVIEW`.

## 2. Inward room shell
Dense depth, then planes. Floor, ceiling and walls. Normals point **into** the room (floor up, ceiling down, walls inward). Not an exterior roof, and not the outer face of a wall.

```bash
python3 .claude/skills/360-interior/scripts/room_planes.py \
    --points wiki/r01/room_metric.npz --out wiki/r01/planes.json
```

This is a numpy RANSAC with the same job as Open3D `PointCloud.segment_plane`. Use Open3D when it is installed; still flip normals inward and still check the floor polygon. A missing floor or ceiling, or a polygon that does not close, is `needs_review` — do not invent the missing plane.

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
| Walk-around | [`views.py --mode room`](../360-metric-grid/scripts/views.py): 24 eye-level looks from inside toward the walls, plus ceiling and floor. |

Triangle budget, `nm 0`, empty Blender scene, `<id>_<part>` names: unchanged. Materials are measured PBR only. Never photo-project or bake the photos onto the mesh.

Metric grid: the wall `normal` points toward the cameras (into the room). `pick_sides.py --min-dist` can be under a metre; a room is not a 25 m orbit. Grid the original uncropped frames before placing openings.

## 5. QA — the two questions, plus this list
[`360-visual-qa`](../360-visual-qa/SKILL.md) still applies: right place and size versus the photo, and would a stranger recognise it in a straight-on eye-level close-up. A defect from one angle fails the building. Shadows, stains and lighting are never geometry.

Also record `wiki/<id>/interior_qa.json` and run:

```bash
python3 .claude/skills/360-interior/scripts/interior_qa.py --check wiki/r01/interior_qa.json
```

The record must say: doors modelled closed; swing recorded; ceiling height in metres and matching `scale.json`; every room listed in `rooms_connected`; shell thickness consistent with the exterior where both exist; `shadows_as_geometry` false; `photo_projected_textures` false; `walk_views` ≥ 24; eye-level close-ups done; colour is the median of at least 5 photos; `lighting` is `interior` (practicals and light through openings — the indoor equivalent of sun + sky, not a flat studio).

The script checks the record. It does not look at the pictures. You still look.

## 6. Hand off
HANDOFF field 3 locks the scale reference, ceiling height, shell thickness and doorway swings, each with why. Field 4 names any `mixed/needs-review` frame instead of guessing it. Then the usual gate (`artifact_gate.py`). An interior building is not DONE because the room is a box; the gate and the checklist both have to pass.
