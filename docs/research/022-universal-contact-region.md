# What holds a part, and which points are the object

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: implemented on branch `022-universal-contact-region`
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

`held by` in PARTS.md names what each part rests on or hangs from: other rows, or `ground`; `in <row>` or `in ground` when it is set
in (a chimney, a wall with its footing). `parts_gate.py` refuses an empty or unknown name, and rows that hold each other without
reaching the ground. `mesh_check.py` then measures every joint on the finished mesh, piece by piece. Shells that touch are one
piece, an inner skin belongs to the part around it, and an `organic` row (leaf cards) is one piece.

| Fault | Measure | Limit | Where the limit comes from |
|---|---|---|---|
| gap | the part of one surface that lies within the limit of the other, cut out exactly triangle by triangle; empty = gap. Every piece needs one of its holders, and every named holder must be reached | 0.02 m | PhysX's default contact distance |
| one spot | area of that contact against its area at 4 times the distance, on both surfaces. At a corner or a tip 1/16 is left, at an edge, under a ball and at the end of a rod 1/4, on a face all of it | under 1/8 | geometry: the middle of 1/16 and 1/4 (their geometric mean) |
| sunk | share of the piece's own length, along its own axes or the vertical, that no longer shows outside a holder without `in` | 1/10; the first 2 cm never count | test set: sound joints hide 0-5 %, a part pushed in by a quarter hides 25 % |
| gone | all corners and 500 points spread over the surface are inside one holder, with or without `in` | nothing shows | nobody can see such a part |
| above the ground | highest clearance under the lowest level of a piece held by the ground | 0.05 m | the base gap that `terrain_check.py` already accepts (`--gap-limit`) |
| in the ground | as "sunk", for every piece that the ground does not hold | 1/10; the first 5 cm never count | as above |

- The ground is `terrain/dem.npz`, else the object's `ground.json` plane, else `--ground-z`. Without any of them a line says that the
  height above the ground was not checked.
- "Inside" is counted with 32 rays: leaving a solid counts +1 and entering -1, and a point is inside only when every ray says so.
  Overlapping shells are then one solid, a window behind the hole of a hollow wall is not "inside" it, and the air of a room is
  not inside its walls.
- Without a PARTS.md nothing says what holds a part or whether it is set in. Then any neighbour may hold it at any depth. What
  still fails: a piece that nothing joins to the ground, a piece that is gone, and a contact at one spot.
- There is no waiver. A right object that fails is a fault of the rule.

**Three rules that failed right models while this was built** (each is now a known-good case):

- `in` allowed half of a part. A floor slab, a porch landing and two barn steps of finished models lie 55-70 % in the ground (0.66 of
  0.95 m, 0.21 of 0.32 m, 0.23 of 0.42 m, 0.30 of 0.43 m). Nobody sees the end of a part that is set in, so its depth is free.
- "Gone" looked at the corners only. A panel larger than the opening before it has all corners inside the wall, and half of it shows.
- "One spot" compared the width of the contact with the size of the part. Three crosses with a 2.3 cm foot failed, and so would a lamp
  on a 1 cm cable. By area, 26 of 26 right shapes pass and 18 of 24 tipped ones fail; by width it was 23 and 12.

**Measured on seven finished real models** (a towered building, a house, a small house, a long shed, an open shed, a shed with a barn
and a boundary wall with gates: 504 objects in 1,197 pieces, on the measured terrain):

- One failure, and it is a real defect that no check had found: a gate leaf 8 cm clear of its pillar, touching the floor at one spot.
- Planted faults: moved out by 3, 5 or 9 cm 496 of 496 found, pushed in by a quarter 15 of 15. Sound joints with the one holder that a
  script picked: 285 of 290 pass. The other five parts have more than one real holder, such as gutters on two roofs.
- Tipped on one corner of a level seat: 8, 24 and 31 of 46 found at a slope of 5, 10 and 20 %. The others stand on narrow or small
  supports, where 2 cm of tolerance reaches across.
- 1-13 s per model, 86 s for the towered building, whose 173,000 triangles are eleven times the triangle budget.

**Why not:** Blender's `BVHTree.overlap` reports only triangles that cross, and `find_nearest` needs sample points: neither gives the
size of a contact, and 0.02 m needs dense samples (over 90 s per model). FCL, trimesh and manifold3d are not in Blender's Python and
want closed, clean meshes. Solid angles call a window behind the hole of a hollow wall "inside" (25 false alarms on one good
model). A plain depth limit refuses good models, which push parts into each other by up to 0.5 m.

### B. Region: `sil_ref.py`, from photo boxes and the solved cameras

Stage 0 writes `wiki/<id>/region.json` from the photos, before any model exists:

```json
{"object": [{"<photo>": [30, 40, 45, 95], "<photo>": [...], "<photo>": [...], "<photo>": [...]}],
 "not":    [{"<photo>": [...], "<photo>": [...], "<photo>": [...], "<photo>": [...]}]}
```

Boxes are left, top, right, bottom in % of the photo, as in `photo_index.json`. One set of boxes is one place seen in at least four
photos. A ring or an L gets one set per straight side. `not` holds neighbours that stand in the same boxes: a tree, the building
behind.

1. A point belongs to a set when it is inside every box of the set. Boxes are grown by 5 % per side. A side on the photo's edge is
   open, because the object may go on outside the photo.
2. The object is all its sets together, minus everything lower than 0.3 m above the ground.
3. A set is refused with the name of the photo to redraw when one box holds less than half of what the other boxes agree on, when a
   photo is unknown, when there are fewer than four, or when no two views are 30 degrees apart.
4. Coverage runs in the region's own photos. A point is covered when it lies within 0.5 m of the model or inside the model's outline
   in every one of them. Uncovered points closer than 0.5 m, or than twice the median distance to the 4th neighbour in a thinner
   cloud, are one group. The largest group fails from 4 % of the object's points and 5 points on. The message gives its place,
   size, photo and box: model it, or name it under `not`.
5. A `not` set leaves out only points that the model does not cover, and the line says how many. One that holds more than half of the
   covered points is refused: it is drawn around the object, not beside it (neighbours held 0.03-0.36 of them, grass drawn as one
   box all round 0.94).

`mesh_check.py` fails on it. `pf_fit.py` prints the line as a hint and keeps its own outline for the IoU: boxes can lose up to a tenth
of the object's points, which would lower the score of a right model.

| Number | Value | Where it comes from |
|---|---|---|
| margin per box side | 5 % | experts agree to about 3 % per side |
| photos per set | 4 | three fix a place; the fourth lets each box be tested against three others |
| agreement | 1/2 | right boxes with 5 % drawing error 0.74 or more, a box on the next object 0.34 or less |
| points in a group | 5 | DBSCAN's default (`min_samples`) |
| two views apart | 30 degrees | the rule for proof frames |
| ground cut, near distance, share, fewest points | 0.3 m, 0.5 m, 4 %, 30 | unchanged (`sil_ref.CUT_H`, `support.NEAR_M`, `COVER_FRAC`, `MIN_COVER_POINTS`) |

**Measured** (six finished models as the truth in the second capture, thinned to 220,000 points; 4 photos, boxes with a random error of
5 % per side, 4 draws each, 1 for the towered building). Share of the largest uncovered group, and how often it fails:

| Object | right model, nothing named | right model, neighbours named | 15 % of the length missing | 25 % | 40 % | 25 % of the height |
|---|---|---|---|---|---|---|
| small house | 0.05-0.17 | 0.020-0.033 | 3 of 4 | 4 of 4 | 4 of 4 | 1 of 4 |
| house | 0.007-0.05 | 0.007-0.013 | 4 of 4 | 4 of 4 | 4 of 4 | 3 of 4 |
| long shed in tall grass | 0.07-0.13 | 0.011-0.021 | 2 of 4 | 4 of 4 | 4 of 4 | 2 of 4 |
| open shed | 0.018-0.024 | the same | 0 of 4 | 4 of 4 | 4 of 4 | 2 of 4 |
| shed with a barn | 0.010-0.019 | the same | 0 of 4 | 3 of 4 | 4 of 4 | 0 of 4 |
| towered building | 0.15 | 0.028 | 0 of 1 | 1 of 1 | 1 of 1 | 0 of 1 |

So a right model passes 21 of 21 times once its neighbours are named, and each group before that was a real thing in the boxes: grass,
a tree, the next house. A quarter of the length missing is found 20 of 21 times, 40 % 21 of 21 (one as a refused box). A region
holds 91-100 % of the object's points (one draw 76 %). Under 1 s per check, 4 s for the towered building.

**Why not:** a filled outline from sparse points reaches only 0.60-0.76 IoU on correct models, so it cannot be the judge (spec 023).
Min-cut and DBSCAN fail on the seed and the radius (section 1). Image segmentation models add weights and a licence to check for
something that four boxes already give.

### C. Evidence: the rule that stays in `support.py`

A window, a door or an opening needs evidence in two photos: two views are the least that fix a point. COLMAP is stricter and drops
tracks with two views ([`incremental_triangulator.h`](https://github.com/colmap/colmap/blob/main/src/colmap/sfm/incremental_triangulator.h), `ignore_two_view_tracks`, BSD-3-Clause). A box of type `opening` of
at least 16 px that the model fills to 85 % in two photos is an open front that the model closes. Not changed here. Moved from
`contact-by-construction.md`, which is in git at `fa4d876` like every other deleted file (`git show fa4d876:<path>`).

### What nothing looks for any more

With the roof rules and the card go: planes that share one ridge and one pitch, level ridges, caps and sills, plumb walls, equal eaves,
gables under their ridge, mirrored pairs, roofs that run far past the walls, an annex inside the main volume, short downpipes, a
gutter on the wrong edge, and a .blend that differs from its card. A wrong shape of a fitted part still fails in `fit_distance.py`.
For the rest there are the critic sheet and the reviewer.

### What it will not handle

- A slight tilt on a narrow support, and a part set in by about the tolerance on one corner (1.5 cm): they count as seated.
- How deep a part with `in` goes, and a part whose row says `in` although the photos show it standing on top.
- Without PARTS.md: a part that sinks in, and one that hangs over on one side.
- 15 % of the length missing, or a quarter of the height, often stays under 4 %. A missing part before or behind a larger one, such as
  a chimney in front of its roof in every photo, is inside the outline.
- An object lower than 0.3 m has no points above the cut: "not run", never a pass.
- A `not` box can excuse a part that is missing. The line says how many points it left out.
- A thing that truly hangs free, such as a balloon, has no row that can pass.
- The contact limits are exact on the mesh. They say nothing about whether the part is in the right place.

## 4. Tests

`tests/test_contact_region.py`. Every check runs on objects that are no building and on a building.

Known-good (must pass):
- A gate (posts, sill, leaf, hinges), a vehicle on its wheels, a statue on a plinth with ivy, a bench, a room with a table and a lamp on
  a thin cable, and a house (walls with a footing, roof, door, chimney, cross, step, a pane larger than its opening).
- The same objects on level ground, on a slope as a plane and as a grid, and without a ground file; with and without PARTS.md.
- An L-shaped fence and an L-shaped house, from noisy boxes: at least 90 % of the object's points, and no uncovered group once the tree
  in the corner is named.
- Real .blend files in Blender: a gate and a house pass the whole artifact check.

Known-bad (must fail; rows in `tests/known_bad/README.md`):
- A gap of 0.03, 0.05 and 0.09 m. The wrong holder, one of two named holders, one loose piece of a part.
- A statue or a roof tipped on one corner, a seat on one corner of its leg.
- A statue sunk to the knees in its plinth, a chimney in its roof without `in`, wheels and a door in the ground, a hinge inside its post, a
  sill below the ground.
- A whole object above the terrain, level or on a slope, or wholly under it.
- `held by` that is empty, unknown, its own row or a circle. An object without a row. A holder without an object.
- One box on the next object, three photos only, photos from one side, an unknown photo, a `not` box around the object.
- One side of the L missing in the model, with photos of something else first in the capture. A tree in the boxes that nobody named.
- Real .blend files: a lifted lintel with the leaf missing, a sunk door with the roof missing.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu": the full suite with the `--blender` tests. Pass rule: every suite ends with its
own pass line, and no step names a removed file.
