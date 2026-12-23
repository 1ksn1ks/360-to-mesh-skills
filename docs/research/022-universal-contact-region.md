# What holds a part, and which points are the object

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: method chosen
Fix attempts: 0 (the older contact rules are a different method: [repo-cleanup.md](repo-cleanup.md), section 5)

Line numbers are at `fa4d876`. Paths are inside `.claude/skills/`. Both checks work for any object. Neither knows what a wall
or a roof is.

## 1. Root cause

### A. Nothing checks how a part is held

`360-staged-modelling/scripts/mesh_check.py`:

```python
75   "float_m": 0.15, "touch_m": 0.10,
216  hit = q.tree.find_nearest(v, tol)                     # one vertex within 0.10 m ...
218      return True                                       # ... and the two parts "touch"
229  grounded = [g for g in geos if g.lo[2] <= ground + float_m]
462  ground = args["ground_z"] if args["ground_z"] is not None else min(g.lo[2] for g in geos)
```

- Lines 216-218: a gap of 9 cm is contact, and so is one corner. Nothing measures how far a part sinks in.
- Line 462: without `--ground-z`, which the gate never passes, the ground is the model's own lowest point. An object that hangs
  above the terrain or stands deep in it looks the same as one that stands on it.
- `360-build-factory/scripts/parts_gate.py:63` reads the `held by` column of PARTS.md, and no line uses it again. A lamp that the
  table hangs on a post may touch the fence instead.

### B. Nothing says which points are the object

`360-staged-modelling/scripts/support.py` and `360-outline-fit/scripts/sil_ref.py`, `pf_fit.py`:

- `sil_ref.card_prisms` (used by `support.card_region`, line 622, and `pf_fit.py:247`) takes the object's points from the volumes of
  `structure.json`. That card knows vertical walls and roof planes, so a gate, a statue or a vehicle has no region.
- `support._crop_box` (line 481) and `pf_fit.py:301-303` fall back to the model's own box or outline. The model then decides which
  points it is judged by: a missing wing is outside its own outline and never counted.
- `support._pick_frames` (line 520) takes the first 8 photos of `raw/frames.json`, whether or not they show the object. In a large
  capture the coverage check can pass on photos of something else.

**Measured: distance alone does not separate objects (T4).** Real capture, sparse cloud (220,615 points, 4,392 cameras), points
within 25 m of the object and 0.5-40 m above the ground, joined when closer than `r`:

| Object | r = 0.5 m | r = 1.0 m | r = 1.5 m | r = 2.0 m |
|---|---|---|---|---|
| towered building, about 18 x 30 x 32 m (27,522 points) | splits: 13,838 + 4,418 + 1,200 + ... | splits: 15,810 + 4,533 + 1,596 + ... | 23,240 in one piece of 41 x 38 x 16 m: neighbours and trees joined | 26,910 in one piece of 43 x 45 x 30 m |
| simple building (6,747 points) | splits: 2,193 + 387 + 285 + ... | splits: 2,946 + 790 + 275 + ... | still splits: 3,415 + 1,126 + ... | not run |

- A seed at the centre of the object, 3 m above the ground, lands on a component of 1 to 4 points: the inside is hollow except
  for strays.
- Repeated on a second capture (1,375,736 points, 1,502 cameras; six finished models as the truth). At full density `r` = 1.0 m
  already joins neighbours: 98-100 % of the object found, but only 3-26 % of the piece is the object. Thinned to 220,000 points,
  1.0 m splits the objects and 1.5 m joins them to neighbours. The right radius depends on the density, and an object
  splits before it lets go of its neighbours. No radius works.
- The rough plan box of the inventory loses up to 38 % of an object's points.

### C. The cage around both

`structure_card.py`, `card_outline.py`, `card_model.py`, `card_check.py`, `kit_checkers.py`, `roof_logic.py` and `exempt.py` turn the cloud
into roofed boxes, build them, and check them against each other. `roof_logic.py:47-58` finds its parts by name (`roof`, `wall`,
`gable`, `gutter`). The stage loop starts with the card and waits for a person to approve it. An object without a roof plane gets
an empty card, and with it neither a region nor a check.

## 2. Prior art

Licences read from each project's own licence file on 2026-12-23. No code was copied.

| Source | Link | Licence | What it does | What we take |
|---|---|---|---|---|
| PhysX | [`PxShape.h`](https://github.com/NVIDIA-Omniverse/PhysX/blob/main/physx/include/PxShape.h) | BSD-3-Clause | Contacts are made below a contact distance. Default: 0.02 x the length unit | the number: 2 cm on a metre scale |
| IfcClash (IfcOpenShell) | [`ifcclash.py`](https://github.com/IfcOpenShell/IfcOpenShell/blob/v0.8.0/src/ifcclash/ifcclash/ifcclash.py) | LGPL-3.0 | Checks between building parts in three modes: intersection with a tolerance, collision, clearance | the idea: name the two parts, then judge gap and overlap with one tolerance |
| Open3D | [`compute_occupancy`](https://github.com/isl-org/Open3D/blob/main/cpp/pybind/t/geometry/raycasting_scene.cpp) | MIT | Inside test by counting ray hits. Its text requires watertight meshes that do not overlap | the ray test, extended to overlapping and open meshes |
| trimesh | [`ray_util.py`](https://github.com/mikedh/trimesh/blob/main/trimesh/ray/ray_util.py) | MIT | Inside test with one ray and odd/even hits | the counter-example: two overlapping shells give an even count |
| libigl | [`winding_number.h`](https://github.com/libigl/libigl/blob/main/include/igl/winding_number.h), Jacobson et al. 2013 | MPL-2.0 | Inside test for any triangle set by signed solid angles | the signed count. Tried first; see "Why not" |
| Point Cloud Library | [`min_cut_segmentation.h`](https://github.com/PointCloudLibrary/pcl/blob/master/segmentation/include/pcl/segmentation/min_cut_segmentation.h), Golovinskiy and Funkhouser 2009 | BSD-3-Clause | Cuts an object out of a cloud, from foreground points that a person gives | the counter-example: the seed is the problem (T4) |
| scikit-learn DBSCAN | [`_dbscan.py`](https://github.com/scikit-learn/scikit-learn/blob/main/sklearn/cluster/_dbscan.py) | BSD-3-Clause | Clusters by distance. `eps` is "the most important parameter to choose appropriately for your data set" | the link length follows the density of the points |
| Frustum PointNets | [repository](https://github.com/charlesq34/frustum-pointnets) | Apache-2.0 | A box in a photo cuts the matching cone out of the cloud, before any 3D step | boxes in photos choose the points |
| Rubino, Crocco, Del Bue 2018 | [3D localisation from detections](https://arxiv.org/abs/1502.04754) | paper | Object position from boxes in calibrated photos. Closed form from three views on | several boxes fix a place in 3D |
| Papadopoulos et al. 2017 | [Extreme clicking](https://arxiv.org/abs/1708.02750) | paper | Boxes that experts drew twice agree to 88 % (IoU), about 3 % of the box per side | the margin added to a box |

## 3. Method

### A. Contact: `mesh_check.py`, pure numpy, for every kind of object

`held by` in PARTS.md names what each part rests on or hangs from: part ids, or `ground`; `in <id>` or `in ground` when it is set
into it (a post, a wall with its footing). `parts_gate.py` refuses an empty or unknown name and a chain that never reaches the
ground. `mesh_check.py` then measures every named joint on the finished mesh:

| Fault | Measure | Limit | Where the limit comes from |
|---|---|---|---|
| gap | the part of one surface that lies within the limit of the other, cut out exactly triangle by triangle; empty = gap | 0.02 m | PhysX's default contact distance |
| one point | width of that contact. A corner's contact is 4 times as wide at 4 times the distance, a ball's 2 times, a flat face's 1 time | under 1/3 of the width at 4 times the distance, and under 1/3 of the thinner part | geometry: between a corner (1/4) and a ball (1/2) |
| sunk | share of the part's own length, along its own axes or the vertical, that no longer shows outside its holder | 1/10, with `in` 1/2; the first 2 cm never count | test set: sound joints hide 0-5 %, a part pushed in by a quarter hides 25 %. Half: less shows than is gone |
| hanging or loose piece | every connected piece of every mesh must reach the ground through joints. In an `organic` row, loose pieces such as leaf cards are only noted | 0.02 m | as the gap |
| above the ground | highest clearance under the lowest level of a part held by the ground | 0.05 m | the base gap that `terrain_check.py` already accepts (`--gap-limit`) |
| in the ground | as "sunk", with the terrain as the holder, for **every** part. Only `in ground` allows 1/2 | 1/10; the first 5 cm never count | as above |

- The ground is `terrain/dem.npz`, else the object's `ground.json` plane, else `--ground-z`. Without any of them a line says that the
  height above the ground was not checked.
- "Inside" is counted with 32 rays: leaving a solid counts +1 and entering -1, and a point is inside only when every ray says so.
  Overlapping shells are then one solid, a window behind the hole of a hollow wall is not "inside" it, and the air of a room is
  not inside its walls.
- Without a PARTS.md any neighbour may hold a part, with the same limits.

**Measured on six finished real models** (a boundary wall with gates, a house, a small house, a long shed, an open shed, a shed
with a barn; 295 parts, 1,518 joints between neighbours, 1-14 s per model with every pair tested):

- 291 parts have a sound joint. Three stand free on the ground. One is a real defect that no check had found: a gate leaf 8 cm clear
  of its pillar, touching the floor at one spot 0.18 m wide.
- The piece test finds an eave gutter 2-3 cm off its roof slab. Of the other 3,120 pieces only two leaf cards neither join
  the rest nor stand on the ground.
- Faults planted in four of them: moved 3, 5 and 9 cm out 107 of 107, left on one corner 4 of 4, pushed in by a quarter 13 of
  13 found. Sound joints passed: 94 of 94.
- Finished walls stand up to 26 % of their height in the ground. That is why `in ground` exists.

**Why not:** Blender's `BVHTree.overlap` reports only triangles that cross, and `find_nearest` needs sample points: neither gives the
width of a contact, and 0.02 m needs dense samples (over 90 s per model against 1-14 s). FCL, trimesh and manifold3d are not in
Blender's Python and want closed, clean meshes. Solid angles call a window behind the hole of a hollow wall "inside" (25
false alarms on one good model). A plain depth limit refuses good models, which push parts into each other by up to 0.5 m.

### B. Region: `sil_ref.py`, from photo boxes and the solved cameras

Stage 0 writes `wiki/<id>/region.json` from the photos, before any model exists:

```json
{"object": [{"<photo>": [30, 40, 45, 95], "<photo>": [...], "<photo>": [...], "<photo>": [...]}],
 "not":    [{"<photo>": [...], "<photo>": [...], "<photo>": [...], "<photo>": [...]}]}
```

Boxes are left, top, right, bottom in % of the photo, as in `photo_index.json`. One set of boxes is one place seen in at least four
photos. A ring or an L gets one set per straight side. `not` holds neighbours that stand in the same boxes: a tree, the building
behind.

1. A point belongs to a set when it is inside every box of the set. Boxes are grown by 5 % per side.
2. The object is all its sets together, minus the `not` sets, minus everything lower than 0.3 m above the sloped ground.
3. A set is refused with the name of the photo to redraw when one box holds less than half of what the other boxes agree on, when a
   photo is unknown, when there are fewer than four, or when no two views are 30 degrees apart.
4. Coverage runs in the region's own photos. A point is covered when it lies within 0.5 m of the model or inside the model's outline
   in every one of them. Uncovered points are joined at twice the median distance to the 4th neighbour. The largest group
   fails from 4 % of the object's points on. The message gives its place, size, photo and box: model it, or name it under `not`.

`pf_fit.py` takes its photo-side points from the region where the model stands, and reports the uncovered group beside the fit.

| Number | Value | Where it comes from |
|---|---|---|
| margin per box side | 5 % | experts agree to about 3 % per side |
| photos per set | 4 | three fix a place; the fourth lets each box be tested against three others |
| agreement | 1/2 | right boxes with 5 % drawing error 0.74 or more, a box on the next object 0.34 or less |
| two views apart | 30 degrees | the rule for proof frames |
| ground cut, near distance, share | 0.3 m, 0.5 m, 4 % | unchanged (`sil_ref.CUT_H`, `support.NEAR_M`, `COVER_FRAC`) |

**Measured** (second capture, 4 photos, boxes with a random error of 5 % per side): the region holds 93-98 % of the object. Largest
uncovered group, as a share of the object's points (thinned cloud, the open shed at full density; four random draws):

| Object | correct model | 25 % of the length missing |
|---|---|---|
| towered building | 0.02-0.06 | 0.09-0.11 |
| shed with a barn | 0.01 | 0.01-0.06 |
| long shed, tall grass inside the boxes | 0.06-0.11 | 0.40-0.52 |
| open shed | 0.00-0.01 | 0.07 |
| small house, a neighbour inside the boxes | 0.06-0.18 | 0.16-0.33 |
| house | 0.01-0.05 | 0.27-0.31 |

Every group above 4 % on a correct model is a real thing in the boxes that nobody named: grass, a tree, the next house. `not` is for
them.

**Why not:** a filled outline from sparse points reaches only 0.60-0.76 IoU on correct models, so it cannot be the judge (spec 023).
Min-cut and DBSCAN fail on the seed and the radius (section 1). Image segmentation models add weights and a licence to check for
something that four boxes already give.

### What it will not handle

- A region of a ring drawn as one set: 9 % of its points are the ring. One set per side.
- A missing 15 % of the length, or of the height, often stays under 4 %. A missing part in front of a larger one, such as a
  chimney before its roof in every photo, is inside the outline.
- An object lower than 0.3 m has no points above the cut: "not run", never a pass.
- `in ground` allows half of a part. A whole object that is too deep then shows on its doors, gates and wheels, which are not held by
  the ground, and in the fit against the photos.
- A thing that truly hangs free, such as a balloon, has no row that can pass.
- The contact limits are exact on the mesh. They say nothing about whether the part is in the right place.

## 4. Tests

Every check runs on an object that is no building and on a building.

Known-good (must pass):
- A gate (posts, leaf, hinges), a vehicle on its wheels, a statue on a plinth, a bench: every joint. A house: walls, roof, door,
  chimney, and a wall built 0.4 m into the ground with `in ground`.
- The same objects on level ground, on a slope with the base at its lowest point, and without a ground file (a "not checked" line).
- A window behind the hole of a hollow wall; furniture in a closed room; a part made of overlapping shells.
- A region from noisy boxes: at least 90 % of the object's points; its named neighbour is out; a correct model is covered.

Known-bad (must fail; new rows in `tests/known_bad/README.md`):
- A gap of 0.03, 0.05 and 0.09 m. A part that touches the wrong neighbour. One loose post inside a joined fence.
- A gate leaf, a roof slab or a statue left on one corner.
- A statue sunk to the knees in its plinth, a chimney in its roof, wheels in the ground, a door 0.5 m under the ground.
- A whole object 0.3 m above the terrain, level or on a slope.
- `held by` that is empty, unknown, or a circle.
- One box on the next object, three photos only, four photos from one side.
- Half of the object missing in the model. The same when the first eight photos of the capture do not show it.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu": the full suite with the `--blender` tests. Pass rule: every suite ends with its
own pass line, and no step names a removed file.
