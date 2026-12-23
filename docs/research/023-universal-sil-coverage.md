# Is the model as large as its photos show, and is every part in it?

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: implemented on branch `023-universal-sil-coverage`; the tests run on Ubuntu before the merge
Fix attempts: 0

Line numbers are at `94eb2a3`. Paths are inside `.claude/skills/`. No test and no measurement was run for this note. Measured
numbers were saved during spec 022 (six finished models of a real capture, sparse cloud, boxes with random errors); calculated
ones say so. The method works for any object and reads no part name.

## 1. Root cause

### A. A model of the wrong size passes

`360-outline-fit/scripts/sil_ref.py`, `Region.coverage`:

```python
304  away, seen = np.nonzero(~near(P, T, NEAR_M))[0], []       # within 0.5 m of the model counts as covered ...
310      seen.append((photo, f, m[~near(..., _in_photo(f, T), r)]))      # ... and so does its outline grown by 0.5 m
326  if share < COVER_FRAC or len(group) < 5:                  # what is left must be 4 % of the points
```

- The rule counts points, and a sparse cloud has only 200 to 1,250 of them on an object. When 15 % of the length is missing, 0.5 m of it
  is forgiven and the rest often holds fewer than ten points. Grass and neighbours leave up to 3.3 % round a right model, so a lower
  limit is no way out. Measured: 15 % of the length missing found 9 of 21 times, a quarter of the height 8 of 21.
- It looks one way only. A model that is too large covers every point.
- Lines 256-259 read how large the object is in each photo, and use it only to choose points.

`360-outline-fit/scripts/pf_fit.py`, the outline of the fit:

```python
280  ins = cut_ok & in_convex(hull, A[:, :2], sil_ref.MARGIN) & (A[:, 2] <= zmax)     # cut to the model's own outline ...
801  r["pass"] = bool(... and iou >= a.iou_ok)                                        # ... which then judges the model
```

- The photo side is filled in from the cloud points inside the model's own outline. A model without its wing is compared with a cloud
  without that wing.
- The number says nothing on a sparse cloud. Median IoU per object, limit 0.9:

| Object | right model | a quarter of the length missing |
|---|---|---|
| towered building | 0.68 | 0.63 |
| shed with a barn | 0.59 | 0.64 |
| long shed | 0.72 | 0.63 |
| open shed | 0.61 | 0.62 |
| small house | 0.67 | 0.66 |
| house | 0.65 | 0.64 |

### B. Evidence is looked up by name

`360-staged-modelling/scripts/support.py`:

```python
 41  if re.search(r"window|shutter|skylight|dormer", n, re.I):      # detail_kind
186  def _index_matches(name, key):                                  # the part's name in the photo index
247  if len(hits) < 2:
263  if filled >= 2:                                                 # boxes of type "opening"
```

- `b01_window_1` needs two photos, `b01_glass_1` none. A gate leaf counts as a door, a mirror of a vehicle as nothing.
- The rule for any part is already there: `parts_gate.registry` (line 235) asks two proof frames of every PARTS.md row, and
  `proof_spread` (line 572) two solved cameras 30 degrees apart.
- Line 263 has no input. Nothing in the repository writes `opening_dets.json` or `opening_index.json` since `facade_scout` went.

### C. A `not` box excuses a missing part

```python
317  left_out = is_open & other.any(1)                               # sil_ref.py
332  "... Model it, or name it under \"not\" in region.json{}"
```

A `not` box over a missing wing takes its points out, and the check passes with a number at the end of a line. The failure text even
offers this way out.

### D. Hidden parts and depth in the ground: no clean limit

- A part before or behind a larger one is inside the outline in every photo. The stricter rule "a point that sticks out of the model in
  3D must be modelled" fails right models. Measured: they leave 1.4-10.3 % of the points more than 0.3 m above their roofs and
  3.4-19.5 % outside their plan. A missing chimney is 1-3 %.
- Depth of a part with `in`: slabs, landings and steps of right models lie 55-70 % in the ground (note 022). A limit above that finds
  nothing.

No rule is added for either. A hidden or sunk part that is an end or the top of the object changes its size, and section 3 A measures that.

## 2. Prior art

Licences read from each project's own page or licence file on 2026-12-23. No code was copied.

| Source | Link | Licence | What it does | What we take |
|---|---|---|---|---|
| Mousavian et al., CVPR 2017 | [arXiv 1612.00496](https://arxiv.org/abs/1612.00496), section 3; [3D-BoundingBox](https://github.com/skhadem/3D-BoundingBox) | paper; code MIT | A 3D box fits a 2D box when each side of the 2D box is touched by a projected corner: one equation per side | the equations, with the model's own outermost point instead of a box corner |
| QuadricSLAM | [arXiv 1804.04011](https://arxiv.org/abs/1804.04011) | paper | Object size from box sides in many views; a side cut off by the photo says nothing | all photos in one least squares; open sides are left out |
| Rubino, Crocco, Del Bue 2018 | [arXiv 1502.04754](https://arxiv.org/abs/1502.04754) | paper | Position and size of an object from boxes in three views or more | four boxes are enough for a size |
| Papadopoulos et al. 2017 | [Extreme clicking](https://arxiv.org/abs/1708.02750), 5.1 | paper | Two expert box sets agree to 88 % IoU | how exact a drawn side is |
| Laurentini 1994 | [DOI 10.1109/34.273735](https://doi.org/10.1109/34.273735) | paper | Outlines show only what lies on the visual hull | the limit of every outline check (section 1 D) |
| Romanoni, Matteucci 2015 | [arXiv 1507.05489](https://arxiv.org/abs/1507.05489) | paper | Marks the space that camera rays cross as empty | seen; see "Why not" |
| COLMAP, Delaunay meshing | [source](https://github.com/colmap/colmap/tree/main/src/colmap/mvs), [licence](https://colmap.github.io/license.html) | BSD | Rays from cameras to points, then a cut into inside and outside | seen; see "Why not" |
| Open3D | [LICENSE](https://github.com/isl-org/Open3D/blob/main/LICENSE) | MIT | Ray casting and distances on meshes | not needed: numpy does the few distances, inside Blender too |
| Tanks and Temples | [repository](https://github.com/isl-org/TanksAndTemples) | MIT | Scores a reconstruction by precision and recall | look both ways: missing and too much |

## 3. Method

One entry, `Region.against(points, triangles, ground)` in `sil_ref.py`, gives two lines: size and coverage. `mesh_check.py` fails on them,
`pf_fit.py` prints them as a hint. numpy only, so it runs inside Blender.

### A. Size: the model ends where its boxes end

1. The model has five ends: the two ends of its length and of its width (along the smallest rectangle around its plan), and its top.
2. In each photo the outermost point of the model on the left, on the right and at the top must lie on that side of the object's box.
   The point moves with the ends (Mousavian's equation), so every side gives one linear equation for the five shifts.
3. Least squares over all photos gives how far each end is off, in metres, and its standard error.
4. An end fails when it is off by more than the limit, and still by more than half of it after any one photo is taken out. One badly
   drawn box therefore never decides.
5. Not used: the lower side of a box (grass, kerbs and cars hide it, and the contact check looks at the ground), sides on the photo's
   edge or where the model runs out of the photo, and photos without a box of every object set or with a part of the model behind
   the camera.
6. Judged with and without what lies lower than 0.3 m, and one of the two must fit: the boxes may leave out a step or a terrace that
   the model has.
7. An end whose limit is more than half of the object's extent there `is not measured`. Fewer than two usable photos, or no measured
   end: `size not run`, never a pass. An end that a single photo puts elsewhere passes, and the line names the photo.

| Number | Value | Where it comes from |
|---|---|---|
| accuracy of a drawn side | 3 % of the box, at least 1 % of the photo | 88 % IoU between experts is about 3 % per side; boxes are written in whole per cent |
| limit per end | 10 % of the model's extent there | the tenth that the contact check allows; twice the margin of a box, and below the 15 % that must be found |
| limit where the photos say less | 3 standard errors | the usual three-sigma rule: 3 of 1,000 right ends |
| two photos agree | the sign, and half of the limit, without any one photo | a single box can be wrong |

Calculated, not measured (drawn sides 3 % off, normal distribution):

| Object and photos | Standard error | Found |
|---|---|---|
| 12 x 8 x 5 m, four photos straight onto its sides, 20 m away, 10 m up | length 0.26 m, top 0.15 m | 15 % too short 99 %, 15 % too long 95 %, 15 % too low 98 %, 25 % too low 100 % |
| the same, four photos over its corners | length 0.45 m | 15 % too short 5 of 6, 20 % 99 % |
| 3 m high, 14 m wide, 30 m away, 15 m up | top 0.18 m | 25 % too low 9 of 10 |

A right model fails in fewer than 1 of 100 cases. If boxes are 5 % off instead of 3 %, it fails in about 1 of 20, mostly by height.

### B. Coverage: unchanged, and `not` boxes are looked at

The rule of note 022 stays (0.5 m, outline in every photo of the set, 4 %, 5 points). New:

- A `not` box cannot excuse a missing end or top any more: the size check uses no points.
- The largest group that a `not` box takes out, when it is large enough to fail, is named like a failure (size, place, photo, box), as
  a warning in the gate's report: a neighbour or a missing part, somebody has to look.

### C. Names: `support.py` goes

Two proof frames per PARTS.md row, 30 degrees apart, are the rule for any part. The gate options `--evidence` and `gate.support_evidence`
go; the old key is ignored.

### D. The fit: no judge made from the cloud

- `pf_fit.py` compares outlines only with true masks (`--sil-dir`), limit 0.9 as before, cut at the ground plane. Without masks a frame
  passes on its edges (4 px), and the whole model must beat its displaced copies as before.
- `--sil-z0`, `--sil-legacy` and `--point-radius` go with the outline made from points, and so do its two known-bad cases (it grew on
  a thin cloud, and its flat cut kept the uphill ground on a slope): nothing fills an outline from points any more.
- Kept from the two older notes, which are deleted (in git at `94eb2a3`): `fit_diag.py` calls a direction systematic when more than half
  of the failing frames are off by more than the edge limit with one sign; the 3D lines come before pixel directions;
  `--eval-only` without `--tag` writes `metrics.json`; the folder of the fit is found in any letter case, and a missing verdict names
  the places searched; the gate's line names failures before notes, because a stage log is cut at 300 characters.

**Why not:**

- An outline filled from sparse points: section 1 A. Growing or closing it only moves the number.
- Rays from cameras to points (COLMAP, Romanoni): they need to know which camera saw which point. `points.ply` does not say.
- Outline against box photo by photo: the image does not tell which end is wrong, and a slanted view hides the error.
- 5 % for a drawn side, the margin of a box: the low, wide object of the last row is then found 7 of 10 times instead of 9 (calculated).
- The error scaled by how badly the boxes fit: one wrong box would blind the check for the whole object.
- A limit in metres: it cannot serve a bench and a tower.

### What it will not handle

- How exactly agents draw boxes is not measured. A box drawn wrong in two photos in the same way, or redrawn to fit the model, is not
  noticed here.
- An end that something hides in all photos: the side is written as 0 or 100, and the line says that this end is not measured.
- Sets drawn in different photos, and views from inside a room: `size not run`.
- A flat slab as large as the boxes hides a body on it that is too short. The coverage check may still find the missing part.
- A part inside the outline that no `not` box and no end concerns, below 4 % of the points: PARTS.md and the reviewer.
- An open front that the model closes. No input for it exists.

## 4. Tests

`tests/test_contact_region.py`: a vehicle, a gate, fences and houses. Every new rule runs on an object that is no building and on a
building.

Known-good (must pass):
- The right model with boxes up to 3 % off, in four and in eight photos.
- The right model with one box that is too wide by a third, and by 60 %: the line names the photo.
- A flat terrace that the model has and the boxes leave out, and one that both have.
- A right model beside a neighbour under `not`: the line names what was left out.

Known-bad (must fail; rows in `tests/known_bad/README.md`):
- 15 % of the length missing, 15 % too long, a quarter of the height missing: vehicle, gate and house.
- A missing side that a `not` box takes out of the points: coverage passes and names it, size fails.
- A finished .blend without its top part, in Blender.

Not a pass: sets in different photos (`size not run`), a side hidden in all photos (that end `is not measured`).

`tests/test_fit_diag.py`: a frame without a mask is judged by its edges, and with one by both.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu": the full suite with the `--blender` tests, and the size line on the finished
real models. Pass rule: every suite ends with its own pass line, no step names a removed file, and no right model fails on size.
