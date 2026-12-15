# Support contact: the upright camera is a 4×4

Status: root cause rewritten from the Ubuntu log at `7098299`. Attempt 3 writes that camera into the top three rows.
Fix attempts: 2 failed (`ae986dd` run [49599471297](https://github.com/1ksn1ks/360-to-mesh-skills/actions/runs/49599471297), `7098299` run [49601094812](https://github.com/1ksn1ks/360-to-mesh-skills/actions/runs/49601094812)). Section 1 is rewritten from the log before attempt 3.

Extends [contact-by-construction.md](contact-by-construction.md). That note chose the check. The underside sample and the list triangle are already on this branch (row 102). Their checks pass in the log below. This section is the exit that log still shows.

## 1. Root cause

Measured. Ubuntu ran `tests/test_support.py` at commit `7098299` with CPython 3.12.16 and the same requirements, ruff and open3d as the CI checks job. The transcript is `docs/research/data/support-contact-fix-log/output.txt` on `origin/support-contact-fix-log`. Every printed check passes, through `test_cover_and_near`. The process then exits 1. The traceback, with that file's line numbers:

- line 402 calls `test_evidence()`
- line 316 is `frame = upright("shot_a")`
- line 86 is `c2w[:, 0] = (1.0, 0.0, 0.0)`
- `ValueError: could not broadcast input array from shape (3,) into shape (4,)`

`upright` starts from a 4×4 and assigns a 3-vector to a whole column:

```python
# tests/test_support.py:84-89 at 7098299
def upright(name):
    c2w = np.eye(4)
    c2w[:, 0] = (1.0, 0.0, 0.0)
    c2w[:, 1] = (0.0, 0.0, -1.0)
    c2w[:, 2] = (0.0, 1.0, 0.0)
    c2w[:, 3] = (0.0, -10.0, 1.5)
```

`np.eye(4)` has shape `(4, 4)`. A column `c2w[:, 0]` has shape `(4,)`. The sequence has shape `(3,)`. NumPy does not broadcast those shapes, so the assignment raises. Lines 87–89 are the same write. The traceback stops on line 86, so those three lines are not reached.

The other camera helper in the same file already fills the top three rows. `np.eye(4)` leaves the last row as `0 0 0 1`:

```python
# tests/test_support.py:76-79 at 7098299
def topdown():
    c2w = np.eye(4)
    c2w[:3, 2] = (0.0, 0.0, -1.0)
    c2w[:3, 3] = (0.0, 0.0, 40.0)
```

`support.project` reads that layout (`support.py:593`): `w2c[:3, :3]` and `w2c[:3, 3]`. The pose belongs in the top three rows. The last row of this rigid camera-to-world stays `0 0 0 1`.

Widening the DEM in attempt 2 left this ValueError in place. `7098299` changes `test_base_clear_of_its_support` from `flat_dem(0.0)` to `flat_dem(0.0, 30)`, and one sentence in section 4. In this transcript that gap check passes (`a base 0.20 m above its support fails`). The process still dies at line 86. The traceback names no `support.py` line. `TOL_M` stays 0.05 m and `CELL_M` stays 0.5 m.

The rest of `upright` and `test_evidence` were read for the same 3-into-4 write. `percent_box` indexes the two pixel columns of the projected points. `test_evidence` does not assign a camera matrix. `topdown` already uses `[:3, ]`. The four lines in `upright` are the 3-into-4 writes.

Past line 86, which the log never reached: `test_evidence` stores the percent box in the name `box` (line 320) and later calls the mesh helper `box(...)` (line 343). The assignment makes `box` local for the whole function, so line 343 would call a list. That is a name collision in the same function. It is not a 3-into-4 write, and it is not a line in the log. The percent box takes another name so the helper call stays a call.

## 2. Prior art

No code is copied. Nothing below is added as a dependency. `support.py` stays numpy-only: the unit test imports it with numpy, and the gate imports it inside Blender.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| trimesh `RayMeshIntersector.intersects_id` | https://github.com/mikedh/trimesh/blob/main/trimesh/ray/ray_triangle.py | MIT. `LICENSE.md` at https://github.com/mikedh/trimesh/blob/main/LICENSE.md is "The MIT License (MIT)", Copyright (c) 2023 Michael Dawson-Haggerty | `multiple_hits=True` (the default) returns every triangle a ray meets, with the hit location | The query: all intersections of one vertical line, then the minimum z. Code copied: no |
| Open3D `RaycastingScene.cast_rays` | https://github.com/isl-org/Open3D | MIT. `LICENSE` at https://github.com/isl-org/Open3D/blob/main/LICENSE is "The MIT License (MIT)", "Open3D: www.open3d.org", Copyright (c) 2018-2026 www.open3d.org, and ends with `SPDX-License-Identifier: MIT` | One closest hit per ray (`t_hit`). A downward ray hits the roof first. The same first hit is the underside only when the ray starts below the solid and points up | The idea that the underside is a ray hit on the faces, not the lowest vertex. Already cited for distance in contact-by-construction.md. Not imported. Code copied: no |
| libigl `igl::ray_mesh_intersect` | https://github.com/libigl/libigl/blob/main/include/igl/ray_mesh_intersect.h | MPL-2.0. `LICENSE.MPL2` at https://github.com/libigl/libigl/blob/main/LICENSE.MPL2 is the Mozilla Public License Version 2.0, including Exhibits A and B. The header carries the MPL notice | "collect all hits", returned sorted by distance along the ray | All hits, then the smallest height. Not vendored. Code copied: no |

CGAL `AABB_tree` all-intersection is the same query and is GPL. It is not used and nothing from it is copied.

Attempt 3 does not use those libraries. The slice is the one `topdown` already writes in this file, and `support.project` already reads the top three rows. NumPy raises the ValueError in the log when a length-3 sequence is assigned to a length-4 column. No code is copied for this attempt.

## 3. Method

The base sample is the lower envelope of the mesh at each vertex's plan position. `hit_zs` / `bary_z` already return every triangle that covers an `(x, y)`. The sample z is the minimum of those heights. A vertical face has a degenerate plan projection and `bary_z` already returns `None` when the denominator is under `1e-14`. That existing test is the plan-area skip. No new epsilon.

A ridge vertex at `(±hl, 0)` lies on the boundary of a base triangle (the edge at `x = ±hl`). The ray through it meets the base and the roof slopes. The minimum is the base. The roof peak is not a base sample.

Samples are not folded into a 0.5 m cell before the terrain comparison. The known-bad float keeps one corner on the ground and the other corners 0.40 m up. The lowest z in a shared cell would hide that float. Vertices within 1 mm in plan are one sample, and the sample keeps the minimum z. 1 mm is the same plan position: it is 50 times smaller than `TOL_M` (0.05 m) and 500 times smaller than `CELL_M` (0.5 m). It is not a contact tolerance. The gable ridge is 1 m from the eaves, so this rounding is not what makes that house pass.

The roof-meeting path stays `envelope(..., "max")`. The plate and the ridge are supposed to meet the roof. A face centre under the ridge would still sit in empty air.

`TOL_M` stays 0.05 m and `CELL_M` stays 0.5 m. Both are already justified in contact-by-construction.md. This change does not retune them.

### Attempt 3: the camera rows

`upright` writes each 3-vector with `c2w[:3, column] = ...`, the slice `topdown` already uses. `np.eye(4)` supplies the last row `0 0 0 1`, and those four entries are left as they are. That is the rigid 4×4 `support.project` inverts and then reads as `[:3, :3]` and `[:3, 3]`. The three-vector numbers stay the numbers already in the helper. No library is added.

The percent box in `test_evidence` is stored under another name, so the mesh helper `box` stays callable. The log does not contain that name collision. It died at line 86.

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
- `test_evidence` runs. Each upright camera is a 4×4: the pose is the top three rows, and the last row stays `0 0 0 1`. The file gets past the column assignment at line 86 of `7098299`.

Known-bad (must fail):

- A part whose whole base sits 0.20 m above its support fails the gap. The flat DEM has to contain the part: the 8 by 8 m helper grid starts at -20 m and ends near -12 m, so a part around the origin is "no terrain under", not a measured gap. The fixture uses the 30 by 30 m grid, the same one as the one-corner float. One corner on the ground does not clear the other corners (the existing 0.40 m case). The float test's extra roof triangle is a list, so that case runs: the slab is 0.20 m up and one triangle still meets, and the roof gap still fails. Attempt 2 made this grid change. The Ubuntu log at `7098299` already passes the check, and the process still exits on the camera column in section 1.
- A base buried 0.40 m still fails an overlap. A sample outside the terrain still fails "no terrain under".

GitHub CI runs `tests/test_support.py`. No Blender run is required for this fix.

Where the heavy runs go: none for this change. `HANDOFF.md` records that.
