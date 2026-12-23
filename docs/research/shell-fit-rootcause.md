# Shell fit root cause: a biased, model-cut photo-side silhouette and a hand-typed start

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: implemented in ab12a07 (CI green on all 6 jobs, run 50686988174). The splat, the band and the slope cut stand. The card
parts (R3, R4, `card_model.py`, the 3D audit) left with [spec 022](022-universal-contact-region.md): `region.json` names what is missing.
Fix attempts: 0 (spec 008 added diagnostics only; this note is the first fix of the fit itself)

## 1. Root cause

### What failed (measured)

After spec 008, a 4-building factory rerun on `678bdb8` finished 3 buildings. One stopped in `stage shell` after 3/3
attempts in 19 min. All failures came from `fit`. The spec 008 diagnostics showed:

- `IoU < 0.9` in 7/7 frames (0.577 to 0.774). `edge > 4 px` in 5/7 frames (worst 38.79 px).
- Systematic directions across the failing frames: `TOO SHORT` 4/7 (median -14 px), `base ABOVE` 6/7 (-8 px),
  `TOO NARROW` 6/7 (-16 px, left + right), shifted sideways 5/7 (centroid +12 px).
- Worst frames (model vs photo-side silhouette, + = the model reaches past it):

| frame (rig view) | edge px | IoU | top | bottom | left | right | area ratio |
|---|---|---|---|---|---|---|---|
| A (view 8) | 38.79 | 0.774 | -13 | -8 | -5 | -10 | 0.774 |
| B (view 5) | 19.1 | 0.673 | +72 | -33 | -2 | -8 | 0.796 |
| C (view 5, next panorama) | 16.12 | 0.668 | +66 | -26 | -1 | -7 | 0.802 |
| D (view 5) | 8.51 | 0.678 | -4 | -4 | -1 | -2 | 0.739 |
| E (view 6) | n/a | 0.577 | -5 | -8 | -2 | -26 | 0.582 |

The area ratio (model px / photo-side px) is below 1 in every frame. The photo-side silhouette is 20–42 % larger than
the model in all of them. That includes frames whose side offsets are a few pixels (D: -4, -4, -1, -2, yet area
x0.739).

The photo-side silhouette is the point cloud splatted into the frame. On the panorama rig path that cloud is the
sparse SfM cloud: 0.35 points/m², a median of 1 point per 0.5 m cell (settings log row 117).

### R1. The photo-side silhouette is grown by a full splat radius on every side

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:243-248  (splat radius from the cloud spacing)
self.sil_r = a.point_radius
...
self.sil_r = max(a.point_radius, 0.8 * float(np.median(dnn)))
# pf_fit.py:584-588  (cloud_sil)
r = int(np.clip(round(self.sil_r * fx / max(np.median(z[ok]), 0.5)), 1, 40)) ...
ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
big = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (4 * r + 1, 4 * r + 1))   # bridge sparse-cloud gaps
mk = cv2.morphologyEx(cv2.dilate(mk, ker), cv2.MORPH_CLOSE, big)
```

`dilate(r)` followed by `close(2r)` equals `dilate(3r)` followed by `erode(2r)`. The outer boundary therefore ends
`r` pixels outside the outermost projected point. A closing alone fills gaps without moving a convex outer boundary.
That net dilation is the only reason the boundary moves.

`r` is 0.8 × the median point spacing. A sparse cloud has a spacing of 0.5–1.7 m, so at 20 m and fx ≈ 1000 px, `r`
is 20–40 px (40 px is the clip). Feature points also cluster on corners and edges, so the outermost point sits close
to the true edge. The growth is then nearly the full `r`.

A correct model then shows exactly the observed pattern: top, bottom, left and right all negative by about `r`, and
an area ratio below 1. That is `TOO SHORT` + `base ABOVE` + `TOO NARROW` in the same frames. The observed medians
(-8 px at the base, -16 px over both sides) fit an 8 px growth.

It also caps IoU. Take a perfect model with silhouette area A and perimeter P, against a reference grown by b px:
IoU ≈ A / (A + P·b). For a 240 × 160 px silhouette (A/P = 48 px), b = 8 px gives 0.857. IoU ≥ 0.9 is unreachable
whenever b > (1/0.9 - 1)·A/P ≈ 0.11·A/P. For that silhouette the limit is b > 5.3 px. The IoU gate then fails a
correct shell (measured above: area ratio below 1 in every frame; the cap is arithmetic).

### R2. The photo-side silhouette is cut to the model's own footprint (circular)

```python
# pf_fit.py:239-242
hull = convex_hull_2d(allv[:, :2])            # the MODEL's vertices
zmax = allv[:, 2].max() + 0.5                 # the MODEL's top
ins = in_convex(hull, A[:, :2], 0.3) & (A[:, 2] >= self.silz) & (A[:, 2] <= zmax) & ~self.excl
```

The reference is built only from cloud points inside the model's hull + 0.3 m and below the model's top + 0.5 m. Two
consequences:

1. A model that is too small, or missing a wing, can never look more than 0.3 m too small. The rest of the building
   is cut away from the reference. IoU and the direction lines cannot see a missing volume.
2. Everything inside that prism counts as building: vegetation against a wall, a fence, outlier points. That grows
   the reference further (R1 adds on top).

### R3. The silhouette cut-off is flat while the local ground slopes

```python
# pf_fit.py:209-211
self.silz = a.sil_z0 if a.sil_z0 is not None else getattr(M, "SIL_Z0", None)
if self.silz is None:
    self.silz = float(ground_z(self.G, self.CEN[0], self.CEN[1])) + 0.3 ...
# pf_fit.py:219 computes the height above the sloped ground per point ...
hgt = A[:, 2] - (ground_z(self.G, A[:, 0], A[:, 1]) if self.G is not None else self.zmin0)
# ... but pf_fit.py:241 cuts the silhouette at the flat z instead: (A[:, 2] >= self.silz)
# pf_fit.py:590-611 clips the model faces at the same flat z (clip_z, model_sil)
```

`ground.json` is a sloped plane. `AGENTS.md` notes that terrain can vary by more than 1 m across one footprint. With
a flat cut at centre ground + 0.3 m, the uphill ground strip inside the 0.3 m ring rises above the cut. It joins the
reference below the model's walls ("base ABOVE"). The downhill wall bases drop below the cut and leave both
silhouettes. The example model (and every model copied from it) sets `SIL_Z0 = ZG + 0.3`, which makes the cut flat
even when the ground plane is not.

### R4. The fit starts from hand-typed numbers, while the shell is built from the card

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:49
{"name": "shell", "goal": "Outline fit from the approved card (model.py with the card's volumes, pf_fit.py, ...
```

No tool turns the card into `model.py`. The builder session types `PARAMS` (initial values and bounds) and writes
`build()` itself (`360-outline-fit/SKILL.md` §4, `references/model-format.md`). Meanwhile the Blender shell comes from
the card (`roof_kit.from_card`, `roof_kit.py:293`).

So the fitted outline and the built shell can disagree in number and in volume count. `pf_fit` refines only locally:

- The search radii are 24 → 4 px (`pf_fit.py:804`).
- The residual is photo edges only (`residual_fn`, `pf_fit.py:491-530`). IoU is scored, never optimised
  (`pf_fit.py:652-659`).

A start more than about 24 px off in some views locks those edges onto the wrong photo lines. The joint least squares
then settles between camera groups. That is how one group reads `top +72 / bottom -33` while another reads
`top -13 / right -26` in the same fit.

### R5. Pixel directions are projections of a 3D error, so they change sign with the viewpoint

```python
# .claude/skills/360-outline-fit/scripts/fit_diag.py:154-179  (direction lines from per-frame pixel offsets)
```

A 3D error looks different from different cameras:

- A ridge set too high shows as "top +" from a close, low camera. From a far, high camera the top is the far eave,
  so the same error is hidden there.
- A footprint 1 m short on one side shows as "right -" from one side and "left -" from the other.

Spec 008's summary votes on pixel signs across frames, so contradicting views cancel and the repair session gets no
usable direction. A direction a session can act on is a 3D one: where the building's own points lie outside the
model, in world metres.

### Measured vs inferred

Measured: the numbers above, the code lines, and the IoU cap arithmetic.

Inferred:
- That R1 accounts for the uniform ~8 px growth on this building.
- That the view-5 pair is a 3D model error amplified by a close camera (R4/R5), not a camera error.

Both are checked on the real building by the Ubuntu block (`HANDOFF.md`):
- a `--sil-legacy` re-score against the new silhouette;
- the 3D audit;
- `grow_px` per frame;
- the ground rise across the footprint.

## 2. Prior art

Licences read from each project's own LICENSE file on 2026-12-20.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| OpenCV `morphologyEx(MORPH_CLOSE)`, `minAreaRect` | https://github.com/opencv/opencv | Apache License 2.0 | Closing = dilation then erosion with one kernel: fills gaps narrower than the kernel and returns a convex outline to where it was | Bridge sparse-point gaps with a closing, not a net dilation. We already depend on it. Code copied: no |
| scikit-image `binary_closing`, `binary_fill_holes` | https://github.com/scikit-image/scikit-image | BSD-3-Clause | Same operators, documented as extensive and idempotent | Same rule, second reference. Code copied: no |
| SciPy `ndimage` (distance transform, maximum filter), `optimize.least_squares` | https://github.com/scipy/scipy | BSD 3-Clause | Distance to a mask; robust bounded least squares | The 3D audit's footprint distance, and the fit we already run. Code copied: no |
| Open3D `get_minimal_oriented_bounding_box`, `segment_plane` | https://github.com/isl-org/Open3D | MIT | Oriented box and RANSAC planes from a point cloud | Confirms the 3D route: a box or prism is fitted to the building's points in 3D, which `structure_card.py` already does (RANSAC planes, footprint). Not added as a dependency. Code copied: no |
| pyRANSAC-3D `Cuboid` | https://github.com/leomariga/pyRANSAC-3D | Apache License 2.0 | RANSAC cuboid from 3 plane hypotheses | Same: the volume's numbers come from a 3D fit to the points, not from a guess. Code copied: no |
| PyTorch3D (soft silhouette renderer) | https://github.com/facebookresearch/pytorch3d | BSD License (3-clause) | Differentiable silhouette rendering, so mesh pose and shape can be optimised by IoU loss | Considered and not used (see Method): it would optimise against the same cloud-derived masks, and it needs torch. Idea only |
| NVIDIA Kaolin | https://github.com/NVIDIAGameWorks/kaolin | Apache License 2.0 | Differentiable rendering, the same role | Same verdict as PyTorch3D. Idea only |
| nvdiffrast | https://github.com/NVlabs/nvdiffrast | Nvidia Source Code License (non-commercial use only, §3.3) | Differentiable rasteriser | Excluded: non-commercial only |
| CGAL Shape Detection / PolyFit | https://github.com/CGAL/cgal, https://github.com/LiangliangNan/PolyFit | GPL-3.0+ / LGPL-3.0+ (CGAL `Installation/LICENSE`), GPL-3.0 (PolyFit) | Efficient RANSAC primitives; polygonal building surfaces from planes | Idea only (copyleft, separate install at most): the building is planes plus a volume choice from the cloud, the card's own method |
| Laurentini, *The visual hull concept for silhouette-based image understanding*, IEEE PAMI 16(2) 1994 | https://doi.org/10.1109/34.273735 | paper | A shape is bounded by the intersection of its silhouette cones; masks must come from the images | Rule: a silhouette optimiser is only as good as masks that are independent of the model. Ours come from the cloud, so optimising them = fitting the cloud in 3D. Idea only |
| Everingham, Van Gool, Williams, Winn, Zisserman, *The PASCAL Visual Object Classes (VOC) Challenge*, IJCV 88(2) 2010 | https://doi.org/10.1007/s11263-009-0275-4 | paper | Segmentation ground truth carries a 5 px "void" border at object outlines, excluded from the IoU, because the outline itself is uncertain there | Rule: score IoU outside the reference's own outline-uncertainty band. Its width here is half the projected point spacing, not 5 px. Idea only |
| Zwicker, Pfister, van Baar, Gross, *Surface Splatting*, SIGGRAPH 2001 | https://doi.org/10.1145/383259.383300 | paper | A point stands for a disc of the local sample spacing | Number: a sample's footprint reaches half the spacing beyond it, so the boundary grows by half the spacing, not 0.8 × spacing plus a closing. Idea only |

## 3. Method

### Does a deterministic multi-view silhouette fitter solve this?

Only as a 3D fit. The photo-side silhouette here is the cloud projected into each frame (or a `--sil-dir` mask the
builder draws). Maximising multi-view IoU against cloud-projected masks therefore fits the model to the cloud through
a lossy, biased projection. Fitting the volume to the cloud directly in 3D gives the same answer exactly and
independently of the view, and it is already done:

- `structure_card.py` fits RANSAC roof planes and the footprint per volume.
- The approved card is locked.

A differentiable or SciPy IoU optimiser (PyTorch3D, Kaolin, Nelder–Mead on IoU) adds a torch dependency and a
non-smooth objective. It would also inherit R1–R3. A true visual hull needs masks independent of the cloud and the
model (Laurentini), and segmentation is outside this repo's defaults.

So the deterministic fitter is: start the outline from the card's own 3D numbers, check the outline against the
card's points in 3D, and keep the photo-edge least squares for the last pixels. The fixes, all universal:

1. **Unbiased photo-side silhouette (R1).**
   - Mark the projected points and close with the same reach as before (radius 3r, the old `dilate(r)` + `close(2r)`
     reach, so the same gaps are bridged).
   - Then grow by half the sample spacing in pixels (Zwicker et al.: a sample covers half the spacing around it).
   - That puts the outline in the middle of where the true edge can be. The true edge lies between the outermost
     sample and one spacing beyond it, so the outline is known to ± half a spacing.
   - IoU is scored outside a band of ± half the spacing in pixels around that outline (`band_iou`). This is the
     standard "void" border of segmentation ground truth (PASCAL VOC excludes a 5 px band at object outlines from
     scoring). Its width here comes from the cloud's own spacing projected into the frame, not from a fixed number.
   - A correct model edge anywhere inside the band is not counted wrong. A model off by more than the band still
     is: the "too short" known-bad below still fails.
   - With a dense cloud the band shrinks to 0–1 px and the score is the plain IoU.
   - `--sil-dir` masks (drawn on the photo) get no band.
   - Recorded per frame: `sil.grow_px`, `sil.bridge_px`, `sil.band_px` and `sil.iou_plain`.
   - The 0.9 limit is unchanged.
   - `--sil-legacy --tag X` re-scores with the pre-009 silhouette, as a diagnostic only; it never writes
     `metrics.json`.
2. **Slope-following cut-off (R3).**
   - With `ground.json` and no explicit flat cut, both silhouettes are cut at 0.3 m above the local ground plane:
     each cloud point by its own height, each model face clipped by that plane (a plane, so the clip stays exact).
   - An explicit `SIL_Z0` or `--sil-z0` stays a flat world height. When the ground plane rises more than the 0.3 m
     cut height across the footprint, `pf_fit` warns and the summary says so.
   - 0.3 m is the existing cut height. Beyond it, ground points pass a flat cut.
3. **Model-independent reference (R2).**
   - When the building's `structure.json` is found (`--card`, `CARD` in the model, or the building folder), the
     silhouette points come from the card's volumes: each part's rectangle grown by its overhangs + 0.3 m, from the
     cut to the part's top + 0.5 m. The margins are the existing hull grow and top margin.
   - A card with a part without kit numbers (needs review) falls back to the old model hull and says why.
4. **3D audit, in world metres (R5).**
   - The card-selected building points are compared with the model's plan footprint and top surface. Faces are
     sampled into a 0.1 m height grid; the footprint distance comes from a SciPy distance transform.
   - It reports: the share of points outside the footprint by more than 0.3 m, how far, and the world offset of their
     centre; and the share above the model's top by more than 0.3 m.
   - 0.3 m is the selection margin above, and 2.5 × the card's 0.12 m RANSAC inlier distance, so plane noise is not
     counted. The audit is information; it is not a new gate.
   - `fit_diag.summary` prints it first, ahead of the pixel directions, which are projections of it.
5. **`card_model.py`: `model.py` from the approved card (R4).**
   - One volume per kit part (gable, hip, shed/outshot, flat), with the same geometry as `roof_kit.from_card`:
     plate, overhangs, slab, the flat roof's default parapet, and the outshot as a mono-pitch at its measured place.
   - Initial values are the card's numbers. Bounds are the card's measurement resolution (`structure_card.DEFAULTS`):
     - centre: ±1 cell (0.5 m);
     - length and width: ±2 cells;
     - yaw: ± atan(2 cells / length);
     - plate: ±(inlier distance + cell × tan pitch);
     - pitch: ± atan(2 × inlier distance / run);
     - overhangs: ±1 cell, never below 0;
     - slab and the kit's constants: pinned.
   - Volumes in one card `symmetry` group share one pitch parameter.
   - A `BOUND` hit then means the photos disagree with the card beyond its own resolution: the card goes back to
     review (`AGENTS.md`: a wrong card is never edited to fit).
   - A card part with `kit: null` is refused (exit 2), because a person models that part.
   - `pf_fit` logs a hint when a card exists but the model was not written from it. The stage-shell goal and the fit
     hint name `card_model.py`.

What it will not handle:

- A wrong approved card. The audit and `BOUND` show the disagreement; review fixes it.
- Terrain more complex than a plane.
- Masks for buildings whose cloud has no points on a whole face. The audit reports that; the builder gives
  `--sil-dir` masks.
- The 2400 s stage cap. Out of scope, as in note 008.

Not changed: the 4 px / 0.9 limits, the edge score, the frame selection, the occlusion z-buffer, and the edge least
squares.

Found while reading, not fixed here: `roof_kit.from_card` builds a flat roof with `flat_house`'s default 0.25 m slab
and 0.6 m parapet. `structure_card.py` derives `wall_h` assuming a 0.15 m slab and no parapet. `card_model.py` mirrors
what `from_card` builds, so `fit` now reports that disagreement on a flat roof instead of hiding it.

## 4. Tests

Known-good (must pass):

- **Splat:** points sampled on a box at spacing s, seen by a pinhole camera, both with samples on the edges and with
  samples half a spacing in. A correct model scores band IoU ≥ 0.9. A model with walls 1 m short still scores
  < 0.9 (the band does not hide a real error).
- **Slope:** a box on a sloped ground plane with a ground point sheet around it. With the slope cut, no ground point
  enters the silhouette points, and a model wall face is clipped along the plane.
- **Card selection:** card prisms select a wing outside the model's hull, and leave out a neighbour outside every
  card part.
- **Audit:** a model that matches the cloud has (almost) no points outside or above it.
- **`card_model.py`:** for a gable + outshot + flat + hip card:
  - the model loads;
  - `model_lint` is clean;
  - X0 equals the card numbers, inside the bounds;
  - ridge, eave and flat-top heights equal `roof_kit`'s formulas;
  - the symmetry group shares one pitch.
- **Example (`run_example.py`):** `pf_fit` still converges to the truth with every frame passing on the new
  silhouette. A card holding the example's true numbers, turned into `model.py` by `card_model.py` and scored by
  `pf_fit --init`, passes every frame.

Known-bad (real failures; each one also goes in `tests/known_bad/README.md`):

- **Splat growth:** a correct model against the pre-009 splat (`--sil-legacy` path) of a sparse cloud. All four
  sides are negative by about r, and IoU is below 0.9, while the new silhouette passes.
- **Flat cut on sloped ground:** the uphill ground ring enters the silhouette points (counted), and the warning names
  the rise.
- **Missing wing:** a model one volume short. With the model-hull reference the missing wing is invisible (no points
  selected); with the card it is selected, and the audit reports the outside share with a world offset on the
  wing's side.
- **Contradicting pixel directions:** frames from opposite sides with opposite pixel signs. The summary still states
  one 3D direction from the audit.
- **`card_model.py`:** a card part with `kit: null` is refused (exit 2) with its reason.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu". Pass rule: CI green. On the real building:
- `--sil-legacy` vs new IoU per frame;
- `grow_px`;
- ground rise;
- the 3D audit line;
- then a refit from `card_model.py`.
