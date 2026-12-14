# Measuring low walls, signs, bollards, benches and kerb ramps

Status: implemented with the measuring code
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

The street-objects note (commit `2ac65e1`, branch `site-objects`, that branch's settings-log entry 82) records the gap. Main's settings-log entry 82 is a different row (research-first) and is not this note. The owner method file is not in the repo. Line numbers below were read from `origin/site-objects` at `2ac65e1` and from that method file.

## 1. Root cause

Steps 3–4 never measure a low wall, a sign, a bollard, a bench or a kerb ramp. `site/site_card.py` builds a card by walking `KIT_ORDER` and calling one fitter per name. The tuple is only the ten kits that already have fitters:

```python
# site/site_card.py:771-772 at 2ac65e1
KIT_ORDER = ("site.road", "site.path", "site.curb", "site.area", "site.tree",
             "site.hedge", "site.bush", "site.fence", "site.pole", "site.marking")
```

`build_card` (line 817) has a branch for each of those names and no other. A search of `def fit_` in that file finds `fit_road` (277), `fit_curb` (388), `fit_area` (492), `fit_tree` (519), `fit_hedge_bush` (580), `fit_fence` (620), `fit_pole` (656) and `fit_marking` (751). There is no `fit_wall`, `fit_sign`, `fit_bollard`, `fit_bench` or `fit_ramp`. `site/site_lift.py` votes a class onto dense-cloud points. It does not triangulate a sign face or sweep a wall or a kerb.

This was read from the file, not inferred from a failed run. The street-objects note, section e item 1, already names the same hole. `site/` is not on main. The measuring code added from this note is a new module, `site/street_measure.py`, so it does not rewrite the ten existing fitters.

## 2. Prior art

No code is copied. Libraries are installed separately and called.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| Open3D `segment_plane`, `remove_statistical_outlier` | https://github.com/isl-org/Open3D | MIT. `LICENSE` is the MIT licence, copyright 2018–2026 www.open3d.org, `SPDX-License-Identifier: MIT` | RANSAC plane (`[a,b,c,d]` for `ax+by+cz+d=0`) and statistical outlier removal | The calls. Code copied: no |
| Grounding DINO | https://github.com/IDEA-Research/GroundingDINO | Apache-2.0. `LICENSE` is Apache-2.0; the appendix copyright is "2023 - present, IDEA Research." | Text prompt to boxes on a full frame | The installed package. Weights stay outside the repo (Hugging Face `grounding-dino-base` is apache-2.0 and not gated). Not the Grounding DINO 1.5 API. Code copied: no |
| SAM 2.1 | https://github.com/facebookresearch/sam2 | Apache-2.0. `LICENSE` is Apache-2.0. The README says the checkpoints, the demo and the training code are Apache 2.0. Inter and Noto Color Emoji in the demo are SIL OFL 1.1 and are not used | A box on the original frame to a mask | `SAM2ImagePredictor` from the installed package. Checkpoints stay outside the repo. SAM 3 is not used. Code copied: no |
| Hartley and Sturm, *Triangulation*, Computer Vision and Image Understanding 68(2), 1997 | https://doi.org/10.1006/cviu.1997.0547 | paper | N-view rays. The linear method minimises the sum of squared distances to the rays (their midpoint method). Their optimal solver is a two-view polynomial | The linear normal equations only, because OpenCV `triangulatePoints` is two-view. The polynomial is not copied. Code copied: no |
| Rusu, Marton, Blodow, Dolha and Beetz, Robotics and Autonomous Systems 56(11), 2008; Open3D outlier tutorial | https://www.open3d.org/docs/latest/tutorial/geometry/pointcloud_outlier_removal.html | paper; Open3D MIT as above | Drop a point whose mean distance to its neighbours is more than `std_ratio` standard deviations above the cloud mean | `nb_neighbors=20`, `std_ratio=2.0`, the values in that tutorial. Code copied: no |
| Fischler and Bolles, CACM 24(6), 1981 | https://doi.org/10.1145/358669.358692 | paper | A plane is fixed by 3 points | `ransac_n=3`. `num_iterations=1000` is the Open3D `segment_plane` default, not a new budget |
| pyRANSAC-3D | https://github.com/leomariga/pyRANSAC-3D | Apache-2.0. `LICENSE` appendix copyright "2020 Leonardo Mariga" | Cylinder and circle RANSAC | Not used. The method's pole section names it. A second fixed-band RANSAC is the failure mode `docs/research/plane-detection-open3d.md` already rejected. After outlier removal the radius is the median distance to the PCA axis |
| Open3D `detect_planar_patches` (Araújo and Oliveira, Pattern Recognition 100:107115, 2020) | Open3D issues 6550 and 7003 | MIT, same LICENSE | Robust plane patches | Not used here. Issue 6550: a perfectly flat synthetic face returns a bad patch until noise is added. Issue 7003: simple boxes still come back empty or wrong. The roof note keeps this detector for roofs. Street measures cannot depend on it |

Wikimedia Commons is not a library and no file is vendored. A face is accepted only when the caller passes a catalogue entry whose own licence string is public domain or CC0. CC-BY, CC-BY-SA, NC and an empty string are rejected. Commons policy is that the file's own page states the licence. This module does not fetch that page.

## 3. Method

One module, `site/street_measure.py`. It does not import the detectors unless `perceive_frame` is called. Geometry tests never call it.

**Detect.** `perceive_frame` loads Grounding DINO and SAM 2.1 from the environment (`GROUNDING_DINO_CONFIG`, `GROUNDING_DINO_CHECKPOINT`, `SAM2_CONFIG`, `SAM2_CHECKPOINT`). A missing install or a missing path raises `RuntimeError`. Nothing is downloaded. The prompt is the five names, in the Grounding DINO form `low wall . traffic sign . bollard . bench . kerb ramp .`. The frame is the original image. There is no crop and no re-render. `predict` has no default thresholds; the project's image demo and `predict_with_caption` use box 0.35 and text 0.25. Those are the values passed. Boxes go to `SAM2ImagePredictor.predict` on that same image.

**Triangulate.** For one object point seen as rays `(origin, direction)`, solve `sum (I - dd^T) X = sum (I - dd^T) o` (Hartley and Sturm's linear method). Three or more frames are the sign rule; the solver itself accepts two or more rays.

**Planes and outliers.** Open3D statistical outlier removal (20, 2.0) is detection only. Plane equations come from `segment_plane` with `distance_threshold=0.05`, `ransac_n=3`, `num_iterations=1000`. The loop stops when a plane has fewer than 25 inliers or 12 planes have been kept. Inliers used for size and height are the full-cloud points within 0.05 m of that plane, so a boundary point the outlier filter ate is still measured, and a point farther than the support tolerance is not.

**The five kits.** Each returns schema `structure-card/1`, domain `site`.

- `site.wall`. Vertical faces are planes steeper than 70° from horizontal (`structure_card.py` `max_slope_deg`). Two faces pair when they are within 20° of anti-parallel (the complement of that 70° cut). Thickness is the distance between the two face centroids along the normal. One face leaves thickness null and `needs_review` `one face`. No class-default thickness is invented. The centreline is sampled every 0.5 m (method 2.2). Height is the median section height. Outside 0.4–2.5 m (method 2.7) the card is `needs_review` `height`. Coping is null unless a non-facade plane at the top is wider than the measured thickness. Yaw is the run direction, or that direction plus 180°.
- `site.sign`. The face is the largest plane. Face width and face height are the in-plane extents, height along the more vertical tangent. Yaw is the horizontal normal, or plus 180°. A catalogue face is attached only when `face_licence_ok` says so. No substitute artwork is drawn.
- `site.bollard`. PCA axis (flipped so it points upward), then median radial distance on the full cloud. Position is the base. Tilt is the axis against vertical. Yaw is null: a cylinder has none.
- `site.bench`. The seat is the non-facade plane (slope from horizontal at most 70°) with the most inliers. Seat height is that plane's height above the support. Footprint and yaw come from the seat points in the horizontal. Feet are the low points of the same cloud.
- `site.ramp`. Along the long axis, a cross-section every 0.5 m, using points within half that spacing and within 1.0 m of the axis (method 2.2; the site-objects fitter's `CURB_BAND = 1.5` at `site_card.py:79` is a later fixture calibration and is not used). A station whose max-minus-min height is in 0.06–0.30 m is a kerb. A station below 0.06 m is a drop. A ramp exists only when a drop lies within 3 m (method 2.2 bridge) of a kerb station. A constant kerb, or a flat cloud with no kerb station, is not a ramp.

**Evidence, unchanged numbers.**

| Check | Value | Source |
|---|---|---|
| Sign, bollard, bench frames | >= 3 | Method 2.9, the marking floor the street-objects note applies to these three |
| Those three: camera positions | >= 2 positions more than 5 m apart | Method 2.9 |
| Those three, and a wall: vote share | >= 0.60 | Method 2.9 and step 2. A missing share fails. It is never guessed |
| Wall frames | >= 3 | Step 2's lift floor. The 5 m rule is not in the wall section |
| Ramp frames | >= 2 | `site_card.py:474` (`len(mask_frames) >= 2`), the kerb photo count |
| Support gap | positive difference > 0.05 m | Method step 6. Only `part_base_z - support_z`. A neighbour, a horizontal separation and an overlap are not this check |
| Plane band | 0.05 m | The same support tolerance. A point farther than the gap we call contact is not on the face |
| Wall slope | 70° | `structure_card.py` `max_slope_deg` |
| Kerb step | 0.06–0.30 m | Method 2.2 |
| Section spacing, search band, bridge | 0.5 m, 1.0 m, 3 m | Method 2.2 |
| Wall height | 0.4–2.5 m | Method 2.7 |
| Plane inliers, plane cap | 25, 12 | `site_card.py:86` `POLE_HEAD_MIN_POINTS`; `structure_card.py` `max_planes` |
| Outlier filter | 20 neighbours, 2.0 | Open3D tutorial, Rusu et al. 2008 |
| Box / text thresholds | 0.35 / 0.25 | Grounding DINO README demo and `predict_with_caption` defaults |

The 1° plumb check in method 2.7 is a build check for `site_logic`. This step records tilt and yaw. It does not fail a measured face for missing that 1°.

**What this will not handle.**

- A face whose points sit more than 0.05 m off the plane (the method's splat centres are about 0.16 m off the surface). Too few inliers becomes `needs_review`, not a guessed thickness.
- `detect_planar_patches`, for the reason in the table.
- SAM 3, city data, OSM, and any fetched or vendored sign file.
- A wall with one visible face (thickness stays null).
- A coping that is only the top edge of the faces.
- Building-queue walls (height outside 0.4–2.5 m is review, not a street kit).
- The mesh sweep (`site_kit`) and the ten fitters already on `site-objects`.
- Wires, overlaps, and a gap to a neighbouring object.

## 4. Tests

General rules. Generated points and cameras. No place, no scan, no artwork file.

Known-good (must pass):

- A low wall with two faces returns a swept centreline, thickness equal to the plane spacing, height inside 0.4–2.5 m, yaw equal to the run or the run plus 180°, base within 0.05 m of the support, residual under 0.05 m.
- A kerb that holds 0.06–0.30 m and then drops below 0.06 m within 3 m returns ramp sections and a swept profile, when at least 2 frames are supplied.
- A vertical cylinder returns position, height, radius and a tilt near 0 when the three-frame floor holds.
- A bench whose feet reach the support returns seat height, footprint, yaw and a gap of 0.
- A sign with at least 3 frames, two camera positions more than 5 m apart, share at least 0.60 and a CC0 catalogue entry returns face width, face height and that file id.
- Three cameras' rays to one known point land within 0.05 m.
- `perceive_frame` with the packages or the weight paths missing raises `RuntimeError`.

Known-bad (must not come back as a clean measure):

- A sign with 2 frames is `needs_review` `frames`.
- A sign with frames and cameras but no share is `needs_review` `share`.
- Three frames whose cameras all lie within 2 m are `needs_review` `positions`.
- A CC-BY-SA catalogue entry is `needs_review` `licence`.
- A bollard or a bench with no frames is `needs_review` `frames`.
- A constant kerb, and a flat cloud at 0.02 m with no kerb station, are not a ramp.
- A wall whose lowest point is 0.20 m above its support is `needs_review` `gap`.
- A wall 4 m high is `needs_review` `height`.
- A wall with one face is `needs_review` `one face` and thickness is null.
- A bollard and a bench whose bases are 0.20 m apart horizontally, both seated on the support, do not fail the gap check.

Each known-bad row is indexed in `tests/known_bad/README.md`. The unit test is `python tests/test_street_measure.py` and must print `ALL PASSED`.

Heavy runs (the detector and any real cloud) go in `HANDOFF.md` under "Run on Ubuntu". GitHub CI installs Open3D and runs the unit test. This machine does not.

CI run 49406266079 failed at `import open3d` with `libEGL.so.1` missing. That is the wheel, not the measure. Open3D's Ubuntu 24.04 docker file installs `libegl1` and `libgl1`. open3d 0.20 also dlopens `libusb-1.0`. The CI step installs those three packages before the import. No measurement threshold changed.
