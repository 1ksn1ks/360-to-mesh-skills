# Contact by construction

Status: implemented on branch `support-contact`
Fix attempts: 0

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first). One support rule for every building, and later for a fence, a pole, or a site wall. A part is placed from what holds it up. The gate then fails a gap, a missed photo silhouette, or a detail seen once. No code was copied from the projects below.

## 1. Root cause

The gate could mark a building done while the roof sat above the walls, the walls and posts sat above the terrain, a photo-visible roof part was missing, a window had no photo, and an open front was filled in. Those misses are four separate holes. Colour is a fifth, and this change does not close it.

### A mesh floats only when nothing near it reaches "ground", and ground is the lowest mesh

`mesh_check.py` still decides floating parts like this. The defaults are `--float-m 0.15` and `--touch-m 0.10` (`mesh_check.py` lines 38–40 and 71). `touching` is true as soon as any sampled vertex is within that tolerance:

```python
def touching(a, b, tol, cap=4000):
    if a.gap(b) > tol:
        return False
    if a.tree.overlap(b.tree):
        return True
    for p, q in ((a, b), (b, a)):
        step = max(1, len(p.verts) // cap)
        for v in p.verts[::step]:
            hit = q.tree.find_nearest(v, tol)
            if hit[0] is not None:
                return True
    return False
```

`mesh_check.py` lines 202–213. One corner within 0.10 m counts as the whole mesh touching.

`floating_parts` then treats every mesh whose lowest vertex is within 0.15 m of ground as grounded, and walks that contact graph:

```python
def floating_parts(geos, ground, float_m, touch_m):
    """names of meshes that are neither near the ground nor connected (via touching meshes) to one that is."""
    grounded = [g for g in geos if g.lo[2] <= ground + float_m]
    reached = {g.name for g in grounded}
    ...
    return [(g.name, g.lo[2] - ground) for g in rest]
```

`mesh_check.py` lines 216–232. The call is lines 433–437. Ground itself is `--ground-z`, or, when that is omitted, the lowest checked mesh point:

```python
ground = args["ground_z"] if args["ground_z"] is not None else min(g.lo[2] for g in geos)
```

`mesh_check.py` line 433. The terrain file is not in the building blend. Walls and posts that all sit the same height above the DEM therefore define the ground, and a uniform float cannot fail. A 0.15 m gap is inside the tolerance. A roof that meets a gable apex, or any wall vertex, within 0.10 m is "connected" even when the eaves are in the air.

### The eave rule measures horizontal overhang, not the vertical gap

`roof_logic.py` lines 23–25:

```text
eave      the eave overhang beyond the outermost support (wall or post reaching up to the eave) differs between
          the two sides of one ridge by more than --overhang-m (0.05 m), or one side has no overhang at all.
          Equal eave HEIGHT is not required: a barn outshot runs one side lower.
```

`check_overhang` (`roof_logic.py` lines 339–370) projects support vertices onto the horizontal eave direction. A vertex counts unless it is above `P.zmin + 0.05` or more than 6 m below the eave:

```python
zlim = P.zmin + 0.05
...
if v.z > zlim or v.z < P.zmin - 6.0:
    continue
```

`roof_logic.py` lines 348–353. A wall whose top is tens of centimetres under the eave is still "the support". The recorded number is the horizontal overhang, and the two sides only have to agree within `--overhang-m` 0.05 m (`roof_logic.py` line 61). Equal eave height is explicitly not required (line 25).

### The gable rule samples the rakes, not the long-wall plate

`check_gables` (`roof_logic.py` lines 420–487) walks the two sloped top edges of a gable face, `(endl, apex)` and `(apex, endr)` (lines 456–457), and fails a rake gap larger than `--gap-m` 0.05 m (lines 481–483) or an apex more than `--peak-m` 0.05 m off the ridge (lines 26–27, 451–453). The plate along the long wall is never a sample. A roof can meet the gable apex and still leave a gap over the walls.

### The kit could type absolute heights

Before this change the house builders took one `ground_z` and did not have to seat the wall base on the heightfield under the footprint. One number cannot follow a slope, and nothing rejected an absolute eave or ridge. The LLM could place parts in the air. That path is now derived; see Chosen method.

### Missing roof, invented window, closed opening

None of those is a contact test. Silhouette agreement, where it existed, was an outline-fit shell check, not a gate on the finished mesh against the solved cameras. Detail evidence (a part named in at least two photos) did not exist. An opening the model fills was not a failure.

### Wrong wall colour still passes, and this change leaves it that way

`colour_check.py` lines 9–10:

```text
* FAIL       measured with >= --min-n frames, frame spread MAD <= --max-mad, and dE > --max-de
* unconfirmed  too few frames or MAD above --max-mad (shadow and sun mixed): listed, never a FAIL, never a PASS
```

Defaults are `--max-de 13` and `--max-mad 12` (lines 6, 31–32). The branch at lines 72–73 marks the material unconfirmed and does not append a failure when `mad_srgb` is above 12. A wrong wall colour on a high-MAD material still passes the gate. Thresholds are unchanged.

## 2. Prior art

Licences below were read from each project's own `LICENSE` file. Nothing from these trees was copied into this repo.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
| --- | --- | --- | --- | --- |
| CadQuery | https://github.com/CadQuery/cadquery | Apache-2.0. `LICENSE` opens "Apache Public License, v 2.0" and contains the full Apache License 2.0. Appendix: Copyright CadQuery Development Team. https://github.com/CadQuery/cadquery/blob/master/LICENSE | A later feature is located on a face of the solid that already exists, not at an absolute coordinate. | The rule: position is derived from the support. No code copied. |
| Infinigen | https://github.com/princeton-vl/infinigen | BSD 3-Clause. `LICENSE` is titled "BSD 3-Clause License", copyright 2023, Princeton University. https://github.com/princeton-vl/infinigen/blob/main/LICENSE | A pillar's Z is the storey level times the wall height. | Height is a datum, not a free absolute per part. No code copied. Outdoor DEM sampling is ours. |
| COLMAP | https://github.com/colmap/colmap | New BSD, three clauses. `LICENSE`: copyright 2016 ETH Zurich and UNC Chapel Hill, and 2016–2026 The COLMAP Contributors. https://github.com/colmap/colmap/blob/main/LICENSE | A 3D point comes from more than one view. The default drops two-view tracks. | Evidence in two photos is the geometric minimum. We do not copy the stricter default. No code copied. |
| Open3D | https://github.com/isl-org/Open3D | MIT. `LICENSE`: "The MIT License (MIT)", copyright 2018–2026 www.open3d.org, `SPDX-License-Identifier: MIT`. https://github.com/isl-org/Open3D/blob/main/LICENSE | Unsigned distance from a point to the closest point on a triangle. | The near-test uses the triangle, not the vertices. Implemented in numpy. No code copied. |

### 1. CadQuery — a feature is located on the face that holds it

- Project: https://github.com/CadQuery/cadquery
- Licence file read: https://github.com/CadQuery/cadquery/blob/master/LICENSE
- Licence: Apache License, Version 2.0. The file opens with "This library is free software; you can redistribute it and/or modify it under the terms of the Apache Public License, v 2.0" and then the full Apache 2.0 terms. The appendix names the copyright holder as the CadQuery Development Team.
- What we took from the idea: CadQuery's own docs say a workplane is a plane "from which other features can be located" and that "the most common way to create a workplane is to select a face on the solid that you intend to modify" (https://cadquery.readthedocs.io/en/latest/workplane.html). Their examples note that workplanes free the model from tracking absolute positions of later features (https://github.com/CadQuery/cadquery/blob/master/doc/examples.rst, "Creating Workplanes on Faces").
- What we did not take: no CadQuery, OpenCASCADE, or workplane API. Our free numbers are footprint, wall height, pitch, and overhang. The support is the terrain sample and the wall plate, not a selected B-rep face.

### 2. Infinigen — storey height is a datum, and the part's Z follows it

- Project: https://github.com/princeton-vl/infinigen
- Licence file read: https://github.com/princeton-vl/infinigen/blob/main/LICENSE
- Licence: BSD 3-Clause. The file is titled "BSD 3-Clause License", copyright 2023, Princeton University, with the three standard conditions and the "AS IS" disclaimer. `src/infinigen/core/constraints/example_solver/room/decorate.py` repeats that it is under "the BSD 3-Clause license found in the LICENSE file in the root directory".
- What we took from the idea: a pillar is not given its own absolute height. `room_pillars` writes

```python
obj.location[-1] = (
    room_level(wall.name) * constants.wall_height
    + constants.wall_thickness / 2
)
```

in `src/infinigen/core/constraints/example_solver/room/decorate.py` (`room_pillars`). Stair landings use the same datum, `j * constants.wall_height + constants.wall_thickness / 2` (`room_stairs`).
- What we did not take: Infinigen does not bilinear-sample a survey DEM under a wall footprint, and it does not fail a vertical gap. Indoor pillars sit on a flat storey. We do the outdoor case ourselves. Infinigen also swings some doors open (`populate_doors`, `all_open`); this rule does not.

### 3. COLMAP — a point is real only when more than one photo sees it

- Project: https://github.com/colmap/colmap
- Licence file read: https://github.com/colmap/colmap/blob/main/LICENSE
- Licence: the file says "The COLMAP library is licensed under the new BSD license" and then the three-clause BSD text. Copyright 2016, ETH Zurich and UNC Chapel Hill, and copyright 2016–2026, The COLMAP Contributors. Dependencies are separately licensed; we do not build COLMAP.
- What we took from the idea: triangulation needs the same point in more than one view. `IncrementalTriangulator::Options` in `src/colmap/sfm/incremental_triangulator.h` (tag 3.13.0) defaults `ignore_two_view_tracks` to true, and the FAQ says "By default, COLMAP ignores two-view feature tracks in triangulation" (https://github.com/colmap/colmap/blob/main/doc/faq.rst). Solved-camera frames in this repo are the OpenCV `c2w` convention COLMAP writes.
- What we did not take: no COLMAP code, no feature matching, no bundle adjustment. Our evidence bar is two photos, which is the geometric minimum. COLMAP's default is stricter (it drops two-view tracks). We do not copy `ignore_two_view_tracks = true`. A part the scout never labelled is invisible to this check either way.

### 4. Open3D — unexplained structure is distance to a triangle, not to a vertex

- Project: https://github.com/isl-org/Open3D
- Licence file read: https://github.com/isl-org/Open3D/blob/main/LICENSE
- Licence: MIT. The file is "The MIT License (MIT)", "Open3D: www.open3d.org", copyright 2018–2026 www.open3d.org, and ends with `SPDX-License-Identifier: MIT`.
- What we took from the idea: `RaycastingScene.compute_distance` is the unsigned distance from a query point to the closest point on the triangle surface (https://www.open3d.org/docs/tutorial/geometry/distance_queries.html). A point in the middle of a quad can be far from every vertex and still on the face. The near-test has to use the triangle.
- What we did not take: Open3D and Embree are not imported. `support.py` computes the point-to-triangle distance with numpy so the gate stays free of that stack. Ground triangles are included in that near-test and excluded from the silhouette raster, which Open3D's single scene distance does not split for us.

## 3. Method

Why this beats the alternatives. A post-hoc "anything touching anything that touches the ground" graph cannot see a uniform float, because the floating walls are the ground. A horizontal overhang check cannot see a vertical gap. A visual-hull library was not added: the silhouette test is a mask of the solved cameras against the finished mesh, and Open3D is cited only for the distance query we reimplemented. Construction removes the absolute height the model was free to type; the 0.05 m gate is the backstop for a mesh the kit did not build.

## Chosen method

`support.py` is the shared rule. `roof_kit.py` and `wall_kit.py` call it. The gate calls `check_mesh` as a backstop.

Free numbers, chosen by the model: footprint (centre, yaw, length, width), wall height, pitch, overhang. With a terrain file loaded, absolute height keys are rejected (`z`, `ground_z`, `eave_z`, `ridge_z`, `plate_z`, `ze`, `zr`, `world_z`, `location_z`, `base_z`, `top_z`). With no terrain file, `ground_z` stays only as the flat-site datum.

Derived:

- Wall base and post bottom: bilinear sample of `terrain/dem.npz` (cell centres `x0+(i+0.5)*G`, `y0+(j+0.5)*G`; any NaN corner or an outside point is no height). If that is empty, the single `bases.json` box that contains the point and matches the building id. No height, when a terrain source was passed, fails "no terrain under".
- Plate: `max(terrain samples) + wall_h`, level. Uphill wall is `wall_h`; downhill wall is taller.
- Roof underside at the wall line equals the plate. Eave underside is `plate - overhang * tan(pitch)`. Ridge underside is `plate + half_span * tan(pitch)`.
- Post top is the derived plate, or an explicit top when the caller is seating a post whose top is already derived. A top below the terrain is an error at construction time.
- Same functions seat a fence or a pole. Those are ground contact only.

Backstop, same tolerance for every part:

- Gap (part above its support) or overlap (part sunk into it) larger than 0.05 m fails. The worst gap and the worst overlap of a pair are reported. Samples are the upper envelope of the support (highest vertex per 0.5 m plan cell, at that vertex's own xy), not the interior of a wall box.
- A sample is supported when any roof of the same family meets it. Family is the annex token in the name (`annex|wing|extension|lean|porch|garage|shed|carport|canopy`, the same expression as `roof_logic.py` line 53); everything else is the main family. An annex with no roof of its own is not checked against the main roof.
- A post of a family that has a roof must meet that roof. A fence, a pole, or a yard wall does not.
- Photo structure: reconstruction points above the base by more than 0.5 m, inside the footprint crop, and farther than 0.5 m from any triangle (including the ground mesh) are unexplained. The silhouette raster uses the building meshes only, so a ground plane cannot hide a missing roof. The model mask is dilated by 0.5 m at the median depth. A miss fails only when the unexplained fraction is at least 4 % and the reduced mask (long side 160 px) holds at least 8 pixels.
- Evidence, when the gate turns it on: a window, door, or other detail needs a compatible detection, or a photo-index part key, in at least two photos. Scout type `opening` (not `door`) whose box is at least 85 % covered by the silhouette in at least two frames, and whose box is at least 16 px, fails as a closed open front. Doors and gates stay closed in the model.

`logic_exempt` key `support` skips that object and is printed. The old floating check and the old eave and gable checks stay. They still do not measure this gap. Direct `mesh_check` calls do not turn `--support` on; the gate path does. `--evidence` is on for a factory gate and off for the example CLI.

### What this will not handle

- Colour. MAD above 12 stays unconfirmed and never fails (`colour_check.py` lines 9–10, 32, 72–73). CIEDE2000 13 applies only to a confident measurement.
- A door or a gate that the photo shows open. Only scout type `opening` is a closed-front failure. A door detection overlapping a door box does not fail.
- A main roof asked to carry an annex that has no roof of its own, or any cross-family near-miss. The annex overlap rule in `roof_logic.py` still covers walls driven through walls.
- A site with no DEM and no bases file. Base contact is a NOTE, not a failure, so a synthetic file with no terrain still passes.
- A detail the scout never labelled and that `photo_index.json` does not name. Gutters, fascia, ridge, trim, downpipes, vents, and chimneys are construction, not evidence-gated, unless `part_role` is `detail`.
- Structure hidden in every solved camera, or a cloud too thin to leave 30 filtered points (that case is a NOTE).
- An object that is not a roof-bearing part and that the roof does not cover. Uncovered non-posts are skipped. A missing wing is caught only when the photo cloud occupies it.

## 4. Tests

General rules. The generated cases live in `tests/test_support.py` (no Blender). The index of the real failure modes is `tests/known_bad/README.md`. Heavy runs (the unit test, ruff, and a factory rebuild) are in `HANDOFF.md` under "Run on Ubuntu".

## Known-good and known-bad

These are general rules, exercised in `tests/test_support.py`. They are not a waiver for one building.

Known-good, must pass:

- Underside at the wall line equals the plate. A 0.01 m raise of a roof that already meets is inside 0.05 m and passes. The hygiene roof slab whose bottom sits 1 cm above the rake (`tests/test_build_hygiene.py` line 356) stays inside the tolerance.
- Terrain whose samples span at most 0.05 m uses one flat prism at the low sample. Plate and roof share that height, so they still meet. The high corner may bury the base by at most the tolerance.
- An annex wall under a main roof, with no annex roof, is not a support gap.
- A fence or a pole sits on the terrain and does not have to meet a roof that misses it.
- `logic_exempt` containing `support:` skips that object.
- Points on a ground mesh, including points outside the walls, are explained. They are not "photo structure not covered". A fringe within 0.5 m of a triangle passes.
- A window with evidence in two photos passes. A photo-index key whose tail matches the object name counts.
- Scout type `door`, even when the silhouette covers the box, does not fail as a closed front.
- No terrain file: base contact does not fail.
- Evidence flag off: a detail with no openings file is silent.

Known-bad, must fail:

- A roof raised 0.20 m off the plate fails a gap. A slab sunk through the support fails an overlap. A slab whose entire roof is below the support fails a gap (the support is above the part).
- Walls or a post raised 0.40 m fail a base gap even when one bottom corner touches the ground. The same mesh with the roof mostly 0.20 m up, and one triangle touching, still fails the roof gap.
- A base buried past 0.05 m fails an overlap. A sample outside the DEM fails "no terrain under".
- A post top below the terrain is rejected at construction. A post of a family that has a roof, and that the roof misses, fails "roof does not cover".
- A cloud the silhouette misses fails "photo structure not covered" when both the fraction and the reduced-pixel count trip.
- One photo of a window fails. Evidence on, and no openings file, fails closed ("0 photo(s)").
- Scout type `opening` filled to at least 85 % in at least two frames, with a box of at least 16 px, fails "open front filled".

## Where every number comes from

| Number | Value | Source |
| --- | --- | --- |
| Old float tolerance | 0.15 m | `mesh_check.py` docstring lines 38–39 and the parse default `float_m` 0.15 at line 71. Left unchanged. |
| Old touch tolerance | 0.10 m | `mesh_check.py` docstring line 39 and `touch_m` 0.10 at line 71. One vertex inside it grounds the mesh (`touching`, lines 207–212). Left unchanged. |
| Eave height not required | — | `roof_logic.py` line 25. The check records horizontal overhang only (lines 365–370). |
| Support vertex still counts 6 m below the eave | 6.0 m | `roof_logic.py` line 353, `v.z < P.zmin - 6.0`. |
| Support vertex ignored once it is above the eave band | 0.05 m | `roof_logic.py` line 348, `zlim = P.zmin + 0.05`. This is not a vertical-gap limit. |
| Eave overhang difference | 0.05 m | `roof_logic.py` line 61, `overhang_m`. Horizontal, both sides of one ridge. |
| Minimum overhang that counts as "has an overhang" | 0.02 m | `roof_logic.py` line 367, `min(res) < 0.02`. |
| Gable apex and rake gap | 0.05 m | `roof_logic.py` lines 26–27 and 61, `peak_m` and `gap_m`. Samples are the rake edges only (lines 456–457). |
| Colour dE and MAD | 13 and 12 | `colour_check.py` lines 6, 9–10, 31–32. A MAD above 12 is unconfirmed and not a failure (lines 72–73). Settings log entry 73. Unchanged. |
| Support gap / overlap `TOL_M` | 0.05 m | Set in this change (`support.py`). It is smaller than the old 0.15 m float and the old 0.10 m touch, so a visible gap the old check hid now fails. It is larger than the 1 cm the hygiene slab sits above the rake (`tests/test_build_hygiene.py` line 356: "bottom 1 cm above the wall rake"), so that existing fixture still passes when the support check runs. It matches the 0.05 m already used for gable gap and annex overlap (`roof_logic.py` line 61). |
| Plan-cell step `CELL_M` | 0.5 m | Set in this change. One sample per half-metre of plan, taken at a real vertex of the upper envelope. A face centre under a ridge would sit in empty air and false-fail a correct roof. |
| Near distance `NEAR_M` | 0.5 m | Set in this change, the same length as the plan cell. A reconstruction point within 0.5 m of any triangle, including the ground mesh, is explained. The same 0.5 m is the height band above the base: points at ground height are not asked to explain a wall. Open3D's `compute_distance` is the query shape; the number is ours. |
| Cover fraction `COVER_FRAC` | 0.04 | Set in this change. A few stray points must not fail the gate. The miss also has to trip the pixel count. |
| Cover pixels `COVER_MIN_PX` at `MASK_LONG` | 8 px on a 160 px long side | Set in this change. Eight reduced pixels is a small blob, not a one-pixel nick. Both this and the 4 % fraction are required. |
| Point cap `POINT_CAP` | 6000 | Set in this change so the gate stays cheap. The synthetic cloud is 12000 building points plus 4000 ground points; the stride keeps the tested set under the cap. |
| Frame caps | 8, and 12 when an opening frame is added | Set in this change (`FRAME_CAP`, `FRAME_CAP_OPEN`). The first frames are used, then opening frames are added so an open-front photo outside the first eight is still seen, and the total stays at 12. |
| Thin-cloud note `MIN_COVER_POINTS` | 30 | Set in this change. Fewer than 30 filtered points is a NOTE, not a failure. |
| Open-front fill `OPEN_FILL` | 0.85 | Set in this change. The model covers at least 85 % of an `opening` box. |
| Open-front box `OPEN_MIN_PX` | 16 px | Set in this change. A detection smaller than 16 px does not fail. |
| Detail evidence | 2 photos | Required for this change: a detail with evidence in fewer than two photos fails. Two is the geometric minimum for a multi-view point. COLMAP's own default drops two-view tracks (`ignore_two_view_tracks = true` in `incremental_triangulator.h`); that stricter default is not used here. |
