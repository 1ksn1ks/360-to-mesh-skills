# Support contact: the base is the underside, and the float test builds a list

Status: implemented on branch support-contact-fix
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

Extends [contact-by-construction.md](contact-by-construction.md). That note chose the check. This note is why the check's base sample and one test are wrong.

## 1. Root cause

Two separate failures in the support-contact CI run [49390614569](https://github.com/1ksn1ks/360-to-mesh-skills/actions/runs/49390614569) (head `4e7c46b`). The job "compile, lint, gate (no Blender)" exits 1 on the step "Support contact (seated parts, gap, silhouette, evidence)". The job log body is not readable without auth. What follows separates the crash, which is in the source, from the gap, which is computed from the fixture that test builds. Line numbers are the file at `4e7c46b`, before this fix.

### (a) A seated gable's ridge is reported as a base gap

`contact_failures` takes the base of a part as the lowest vertex in each 0.5 m plan cell:

```python
# .claude/skills/360-staged-modelling/scripts/support.py:423
def envelope(verts, mode, cell=CELL_M):
    """One vertex per plan cell: the highest (mode max) or lowest (mode min), keeping that vertex's own xy."""
```

```python
# .claude/skills/360-staged-modelling/scripts/support.py:459
for x, y, z in envelope(part["verts"], "min"):
```

`seated_gable` puts the ridge on the wall solid, at the mid-line, above the four base corners:

```python
# .claude/skills/360-staged-modelling/scripts/support.py:239
v = [(-hl, -hw, b[0]), (hl, -hw, b[1]), (hl, hw, b[2]), (-hl, hw, b[3]),
     (-hl, -hw, p), (hl, -hw, p), (hl, hw, p), (-hl, hw, p),
     (-hl, 0.0, r), (hl, 0.0, r)]
```

The fixture in `tests/test_support.py` `test_terrain_seat` (length 4 m, width 2 m, wall height 3 m, pitch 30°, centre (10, 10), yaw 0) sits on `sloped_dem`: cell centres, `dem[j, i] = 0.2 * (i + 0.5)` metres, `G = 1`. Bilinear samples at the footprint are 1.60 m at x = 8 and 2.40 m at x = 12, constant in y. `z0` is 1.60 m. The local plate is `max(bases) + wall_h - z0` = 3.80 m. The local ridge is `3.80 + tan(30°)` = 4.37735 m. The downhill ridge vertex, after `place`, is (8, 10, 5.97735).

`CELL_M` is 0.5 m. That ridge falls in plan cell `(floor(8/0.5), floor(10/0.5))` = `(16, 20)`. The base corners are at y = 9 and y = 11, cells 18 and 22 in y. No lower vertex shares the ridge cell, so `envelope(..., "min")` returns the ridge. Terrain height at (8, 10) is 1.60 m. The delta is 5.97735 − 1.60 = 4.37735 m, and the failure text formats it with `{:.2f}` as 4.38 m. The house is seated: the four base corners are the terrain samples. The 4.38 m figure is this calculation, not a log line.

The same function's roof path (`envelope(..., "max")` at line 471) is the upper envelope on purpose. [contact-by-construction.md](contact-by-construction.md) says a face centre under a ridge sits in empty air and false-fails a correct roof. That reason applies to the top. It does not make the lowest vertex the underside.

### (b) The float test adds a tuple to a list

```python
# tests/test_support.py:206
high = box(-2, 2, -1, 0.5, 3.6, 3.8)
touch = ([-2, 1, 3.4], [-2.2, 1, 3.4], [-2, 1.2, 3.4])
roof_v = list(high[0]) + touch
```

`box` returns `v` as a list of 8 tuples (`tests/test_support.py:35`). `touch` is a tuple of three points. `list + tuple` raises `TypeError: can only concatenate list (not "tuple") to list`. The process exits there. `roof_f = list(high[1]) + [(8, 9, 10)]` is already a list added to a list. The intended mesh is the high slab plus one triangle that still meets the wall.

## 2. Prior art

No code is copied. Nothing below is added as a dependency. `support.py` stays numpy-only: the unit test imports it with numpy, and the gate imports it inside Blender.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| trimesh `RayMeshIntersector.intersects_id` | https://github.com/mikedh/trimesh/blob/main/trimesh/ray/ray_triangle.py | MIT. `LICENSE.md` at https://github.com/mikedh/trimesh/blob/main/LICENSE.md is "The MIT License (MIT)", Copyright (c) 2023 Michael Dawson-Haggerty | `multiple_hits=True` (the default) returns every triangle a ray meets, with the hit location | The query: all intersections of one vertical line, then the minimum z. Code copied: no |
| Open3D `RaycastingScene.cast_rays` | https://github.com/isl-org/Open3D | MIT. `LICENSE` at https://github.com/isl-org/Open3D/blob/main/LICENSE is "The MIT License (MIT)", "Open3D: www.open3d.org", Copyright (c) 2018-2026 www.open3d.org, and ends with `SPDX-License-Identifier: MIT` | One closest hit per ray (`t_hit`). A downward ray hits the roof first. The same first hit is the underside only when the ray starts below the solid and points up | The idea that the underside is a ray hit on the faces, not the lowest vertex. Already cited for distance in contact-by-construction.md. Not imported. Code copied: no |
| libigl `igl::ray_mesh_intersect` | https://github.com/libigl/libigl/blob/main/include/igl/ray_mesh_intersect.h | MPL-2.0. `LICENSE.MPL2` at https://github.com/libigl/libigl/blob/main/LICENSE.MPL2 is the Mozilla Public License Version 2.0, including Exhibits A and B. The header carries the MPL notice | "collect all hits", returned sorted by distance along the ray | All hits, then the smallest height. Not vendored. Code copied: no |

CGAL `AABB_tree` all-intersection is the same query and is GPL. It is not used and nothing from it is copied.

## 3. Method

The base sample is the lower envelope of the mesh at each vertex's plan position. `hit_zs` / `bary_z` already return every triangle that covers an `(x, y)`. The sample z is the minimum of those heights. A vertical face has a degenerate plan projection and `bary_z` already returns `None` when the denominator is under `1e-14`. That existing test is the plan-area skip. No new epsilon.

A ridge vertex at `(±hl, 0)` lies on the boundary of a base triangle (the edge at `x = ±hl`). The ray through it meets the base and the roof slopes. The minimum is the base. The roof peak is not a base sample.

Samples are not folded into a 0.5 m cell before the terrain comparison. The known-bad float keeps one corner on the ground and the other corners 0.40 m up. The lowest z in a shared cell would hide that float. Vertices within 1 mm in plan are one sample, and the sample keeps the minimum z. 1 mm is the same plan position: it is 50 times smaller than `TOL_M` (0.05 m) and 500 times smaller than `CELL_M` (0.5 m). It is not a contact tolerance. The gable ridge is 1 m from the eaves, so this rounding is not what makes that house pass.

The roof-meeting path stays `envelope(..., "max")`. The plate and the ridge are supposed to meet the roof. A face centre under the ridge would still sit in empty air.

`TOL_M` stays 0.05 m and `CELL_M` stays 0.5 m. Both are already justified in contact-by-construction.md. This change does not retune them.

Why this and not the alternatives:

- Calling trimesh, Open3D, or libigl would add a dependency the numpy unit test and the Blender import do not have. The all-hits query is already `hit_zs`.
- Dropping vertices above the median height is a heuristic. A part can be honestly tall and still have a raised base.
- Keeping the per-cell minimum vertex, and then ignoring it when a lower face covers that xy, is the lower envelope with an extra cell fold. The cell fold is what hides a float beside a touching corner.
- A "downward normal" filter follows the winding. `_closed` and `seated_gable` wind the base so its normal points up, into the solid (positive z). A negative-z filter would keep the roof slopes and sample the ridge again.

What this will not handle:

- A dip or a bulge between vertices of one face. Samples are at vertex plan positions. The kit's faces are planar, so the underside is flat across a face.
- An open shell with no face under a high vertex. The lowest covering face may then be the roof, and that vertex is reported as a base gap.
- A base quad whose two triangles leave a bilinear terrain between the corners (the twist of a hyperbolic paraboloid). The kit seats the corners, and the check measures the faces the kit built. The slope fixture is linear in x, so the triangles match the terrain there.
- The roof check. It still uses the upper envelope per 0.5 m cell.

## 4. Tests

General rules. Both live in `tests/test_support.py`. The index is `tests/known_bad/README.md`.

Known-good (must pass):

- A gable wall solid seated on a sloped terrain, ridge included, has no terrain gap and no overlap. Every underside sample is within `TOL_M` of the terrain under it. The ridge plan position samples the base edge, not the peak.
- The same solid lifted by 0.20 m fails a terrain gap, and the reported gap is the lift. 0.20 m is the raise already required to fail a roof (four times `TOL_M`), not a number chosen so this house passes.
- The existing seated post, the example profile, the slab relations, and a 0.01 m roof clearance still pass. The roof path is unchanged.

Known-bad (must fail):

- A part whose whole base sits 0.20 m above its support fails the gap. The flat DEM has to contain the part: the 8 by 8 m helper grid starts at -20 m and ends near -12 m, so a part around the origin is "no terrain under", not a measured gap. The fixture uses the 30 by 30 m grid, the same one as the one-corner float. One corner on the ground does not clear the other corners (the existing 0.40 m case). The float test's extra roof triangle is a list, so that case runs: the slab is 0.20 m up and one triangle still meets, and the roof gap still fails.
- A base buried 0.40 m still fails an overlap. A sample outside the terrain still fails "no terrain under".

GitHub CI runs `tests/test_support.py`. No Blender run is required for this fix.

Where the heavy runs go: none for this change. `HANDOFF.md` records that.
