# Thin-part width, curved metric grid, curved edges in pf_fit

Status: implemented (spec 021)
Fix attempts: 0

## 1. Root cause

Three gaps in the geometry tools, read and measured on main aade6bd.

**Gap 1: pf_fit fits a thin width freely, and the width is wrong.** `360-staged-modelling/SKILL.md` ("Shape kinds",
Thin) says to measure the width from photo profiles, but no script does it and nothing stops a free fit.

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:406, 482, 492
            g = cv2.GaussianBlur(cv2.cvtColor(im[v0:v1, u0:u1], cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.0)
        s = np.arange(-R, R + 0.01, 0.5)
        score = np.where(pk, e * np.exp(-0.5 * (s[None] / (R / 2.0)) ** 2), 0)
```

Each side of a bar searches its own normal for the best gradient peak within R px (final round: 4 px). When the bar
is narrower than the search, both of its edges and any neighbouring edge lie in the same window.

Measured (synthetic vertical bar 0.25 m in front of a wall with a tone step, 6 cameras at 10 m, f = 560 px, start
radius 1.5 x the truth, radii 20,12,7,5,4):

| true radius | px radius | fitted / true |
|---|---|---|
| 0.02 m | 1.12 | 1.09 (axis 8 mm and 21 mm off) |
| 0.04 m | 2.24 | **0.70** (axis 10 mm and 29 mm off) |
| 0.08 m | 4.48 | 1.00 (axis 0.5 mm and 3 mm off) |

**Gap 2: the metric grid is a plane.**

```python
# .claude/skills/360-metric-grid/scripts/grid.py:40
        px, z = project(f, [o + u * a + v * b])
```

Every grid point is `origin + a u + b v`. On a round wall, a dome or a vase no such plane touches the surface except
along one line, so readings are wrong away from it. Nothing maps a reading on a curved parent to 3D.

**Gap 3: pf_fit can only match straight edges.** A model edge is two points, and the matches of one edge must lie on
one straight photo line:

```python
# pf_fit.py:441-442 (samples) and 529-532 (match)
            if Lp < 6:
                continue
                inl = np.abs((p - p[ia]) @ (np.array([-dv[1], dv[0]]) / Ln)) < 1.5
            if best_in is None or best_in.sum() < max(3, 0.4 * len(kk)):
```

So a curve written as chords loses either way: short chords are dropped (< 6 px), and longer ones are too short to
hold 3 agreeing samples. Measured on a rim circle, radius 7.5 % too small, 8 cameras, search radius 10 px:

| chords | median chord px | dropped (< 6 px) | visible samples | matched |
|---|---|---|---|---|
| 12 | 26.7 | 0 % | 572 | 280 |
| 24 | 13.5 | 17 % | 520 | 232 |
| 48 | 6.8 | 42 % | 448 | **0** |
| 96 | 3.4 | 100 % | 0 | **0** |

12 chords do match, but a 12-gon is not the circle (its sagitta is 3.4 % of the radius). The score has the same
sampling, so a curve is also left out of `parts[...]`. The score itself needs no change: it is per sample, against
the nearest Canny edge of the sample's own orientation.

## 2. Prior art

LICENSE files were fetched raw on 2026-12-23. Code copied from any of them: no.

| Source | Link | Licence (from its LICENSE file, or a paper) | What it does | What we take |
|---|---|---|---|---|
| C. Steger, *An Unbiased Detector of Curvilinear Structures* (PAMI 1998; report FGBV-96-03) | https://mv.in.tum.de/_media/members/steger/publications/1996/fgbv-96-03-steger.pdf | paper | Line position and width in a Gaussian-blurred image: the two detected edges are pushed outward, never closer than sigma to the line centre, and the bias is predictable | Do not read the width off gradient peaks: fit the blurred two-edge profile. The 2 sigma resolution limit |
| scikit-image `profile_line` | https://github.com/scikit-image/scikit-image (`LICENSE.txt`) | "License: BSD-3-Clause" | Intensity profile across a segment, averaged over `linewidth` parallel lines | Averaging neighbouring profiles along the part before measuring |
| M3T / 3DObjectTracking (DLR) | https://github.com/DLR-RM/3DObjectTracking (`LICENSE`) | "MIT License Copyright (c) 2023 Manuel Stoiber, German Aerospace Center (DLR)" | Tracks any-shaped 3D objects by searching along the normals of the projected contour | Correspondences along contour normals work for curved outlines, one residual per sample |
| OpenCV `rapid` (contrib) and OpenCV | https://github.com/opencv/opencv_contrib, https://github.com/opencv/opencv (`LICENSE`) | "Apache License Version 2.0"; the `opencv-python` wheels: "MIT License" | RAPID (Harris and Stennett 1990): control points on the model contour, 1D search along the normal, re-solve | The same scheme pf_fit already uses for straight edges; Canny and drawing. Already a dependency |
| A. Blake, M. Isard, *Active Contours* (Springer 1998), ch. 4 | book | book | A contour's motion between model and image lies in a low-dimensional shape space; the planar affine space (6 numbers) covers a rigid outline seen by a camera, observed through its normal displacements | The agreement test for curves: the normal offsets of one curve follow one affine motion |
| M.-Y. Liu et al., *Fast Directional Chamfer Matching* (CVPR 2010) | paper | paper | Distance to the nearest edge of similar orientation | Confirms the existing score (oriented distance transform). Not used for the fit: see section 3 |
| SciPy | https://github.com/scipy/scipy (`LICENSE.txt`) | BSD-3 text, "Copyright (c) 2001-2002 Enthought, Inc. 2003, SciPy Developers" | `least_squares`, `gaussian_filter1d` | The profile fit. Already a dependency |
| J. P. Snyder, *Map Projections: A Working Manual* (USGS Professional Paper 1395, 1987), ch. 30 | report | US government work | Sinusoidal projection: lengths along every parallel are true, meridian spacing is true, area is true | The chart of the curved grid |
| CloudCompare (Unroll), ViSP (moving edges) | https://github.com/CloudCompare/CloudCompare, https://github.com/lagadic/visp | GPL text in both licence files | Unroll a cloud on a cylinder or cone; track contours | Nothing: copyleft, and the first unrolls clouds, not photos |

## 3. Method

### 3.1 `360-outline-fit/scripts/thin_width.py`

Input: `raw/frames.json`, a 3D axis segment, optionally a trial radius and the point cloud for occlusion.
1. Per frame (at most the view budget, 24), project the axis and cut it into stations 8 px long. The profile of a
   station is the mean of its 8 parallel profiles, sampled every 0.5 px across the axis.
2. Detect gradient peaks (pf_fit's own blur, 1 px, and its floor of 4 grey levels/px). The two opposing edges are the
   pair with opposite signs, strong and centred near the axis.
3. Fit the blurred bar: left level, right level, bar level (with a slope when the bar is wide enough to show shading),
   two edge positions and one blur sigma. The width is the distance between the edges, corrected for the blur by
   construction. A width under 2 sigma is unresolved and refused (Steger).
4. A frame counts when at least half its stations (and 3) give a bar, those bars lie on one line within 1.5 px, and
   that line is within 8 deg of the projected axis.
5. Pixel to metre by projecting a short step at the axis depth, exact for a round section
   (`r = D sin(atan(h / D))`). A box section is divided by the silhouette width of a unit box from that direction.
6. The bar must be the same 3D object in every frame: one shift of the axis must explain every frame's sideways offset
   within 4 px. Frames that disagree are rejected. That is what catches a wrong axis next to other edges.
7. Width = median over the clean frames (at least 3).

`pin_width` is true when the median pixel radius is under 2.5, and whenever no width was measured.
pf_fit enforces it: a model lists `THIN_WIDTHS = {"r": ("pipe.thin.json", "radius")}`. A pinned parameter is set to the
measurement and its bounds close to +-0.5 %, whatever the model file says; a file without a valid measurement is
refused.

### 3.2 `360-metric-grid/scripts/curved_grid.py`

One surface type inside: an axis and a profile r(z) as straight pieces (frusta). `cylinder`, `dome` (elliptic cap) and
`revolve` (any profile) are written into it. Any axis direction, outside or inside, whole or partial (`arc_deg`).
- Chart: x = arc length along the parallel from a chosen centre angle, s = arc length along the meridian. This is the
  sinusoidal projection: both numbers are true metres at every height, and a cylinder unrolls to a plain rectangle.
- Ray against frustum is a quadratic, solved exactly. It gives pixel to surface, and visibility: a chart point is
  shown only when it is the first hit of its own ray.
- Outputs: numbered grid on the original photo, unrolled picture with metre ticks, `--at x,s` and `--pixel u,v` to 3D
  position and normal, and `--readings` (the same feature read in 2-3 frames) to a median with its spread.
- numpy and Pillow only, as `grid.py`: cv2 is not needed at all.

### 3.3 Curves in `pf_fit.py`

- **Format:** an edge may be `(name, group, points)`, a polyline, next to the old `(name, group, A, B)`. `load_model`
  splits it into `name~000`, `name~001`, ... so every other script keeps reading straight pieces. `curves.py` writes
  common curves: circle or arc, arch, and the outline of any surface of revolution from a camera
  (`n . (C - X) = 0` solved per height).
- **Sampling** runs along the whole projected polyline every 4 px (2 px for the score), so piece length no longer
  matters. Each sample keeps its piece and its own normal.
- **Matching** is the same normal search with one polarity per curve. The straight-line test is replaced, for curves
  only, by one affine motion: offset = n . (t + M p), RANSAC on shift, turn and scale, then the affine fit on the agreeing
  samples, 1.5 px as for lines. On a straight edge this reduces to the old rule, one straight line.
- **Why not chamfer in the fit:** its residual goes to the nearest edge, so it does not reject clutter and has a
  small capture range. pf_fit would need a second residual type next to the point-to-line one. The oriented distance
  transform stays what it is: the score.
- Straight edges run through the old code unchanged.

### Thresholds

| Number | Source |
|---|---|
| 2.5 px radius | The method's rule (RECIPE section 6). Checked against theory: for a bar of width w and total blur sigma, the peaks sit at x with ln((x + w/2) / (x - w/2)) = x w / sigma^2. At w = 5 px the peak bias is 0.3 % for sigma 1.4 and 2 % for sigma 1.67; at w = 3.6 px it is 7 %; at w = 2 sigma it is 20 %. The measured table in section 1 agrees |
| 2 sigma | Steger: two edges of a bar are never detected closer than sigma each to its centre |
| 4 grey levels/px, 1 px blur, 1.5 px, 40 % (curves), 24 views | pf_fit's own values |
| 4 px on the common 3D shift | pf_fit's edge limit: a solved camera may be that far off |
| 8 deg | the width error of a slanted cut is 1 - cos(8 deg) = 1 % |
| 3 stations, half of the stations | the fewest that can outvote one; majority |
| 3 clean frames | a median of 2 cannot reject an outlier |
| 5 % spread between frames, but not finer than 0.5 px | the accuracy asked of the width, and one profile sample. A square bar measured as round varies as cos + sin: its robust spread over all directions is 10.4 % of the median, so a wrong section type shows. The first draft used 10 %, which is no margin at all against 10.4 %, and the known-bad square bar passed at 9.7 %. A bar under about 5 px cannot be told square from round this way |
| 10 samples per curve | pf_fit `PART_MIN_SAMPLES`; more than the 6 affine numbers |
| 0.10 m off-surface | the lower end of the repo's 10-20 cm tolerance |

None was tuned to pass a test.

### What it will not handle
- A bar with the same background step on both sides (light, mid, dark) has no opposing edges: that frame is refused.
- Organic outlines and sweeps along a free 3D curve have no measured width here (one straight axis per call).
- The outline of a profile with a crease: call the helper once per smooth piece.
- A very short arc fixes an affine motion badly. The fit still uses only the normal residuals, and the bounds hold.
- An unrolled grid on a wrong axis or radius lies convincingly, as a flat grid does: check it on the rim first.

## 4. Tests

Synthetic photos from an analytic ray caster (`tests/curved_testlib.py`), independent of the tools.

Known-good (must pass):
- A thin round bar's metric width within 5 % (above the 2 sigma limit), at several blurs and with one occluded frame; a
  tilted and a horizontal bar; a square bar with `--section box`.
- `pin_width` true under 2.5 px radius and false above; pf_fit keeps a pinned radius and moves only the axis.
- Markers on a cylinder and a dome read from the unrolled grid return to their 3D positions within 3 cm; pixel to
  surface to pixel closes; a horizontal axis works.
- A perturbed arch, cylinder with a dome, and wheel converge in pf_fit: <= 4 px in proof and held-out frames, and the
  parameters return to the truth.
- Straight-only models give the same matches as before.

Known-bad (must fail):
- A blank picture, an axis in empty space, an axis crossing the bar, and a square bar measured as round.
- A pinned width with no valid measurement, or an old `params.json` that disagrees with it.
- Zero or negative radius, an empty range, a point off the surface, a ray that misses, a reading beyond the arc, a
  feature read in one frame only.
- A wrong radius and a wrong shape (a flatter cap, a flatter arch) stay > 4 px in pf_fit. With a free centre a
  too-large circle slides until it touches the true one on one side, and single frames then read under 4 px (measured:
  2 of 8). Only the every-frame rule of section 4b and the held-out frames catch it; a median over frames would not.

Heavy runs: `HANDOFF.md`, "Run on Ubuntu".
