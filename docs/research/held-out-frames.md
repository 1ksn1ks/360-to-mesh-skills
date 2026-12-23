# Held-out frames and the 30-degree proof-frame spread

Status: method chosen
Fix attempts: 0

## 1. Root cause

**What fails (read from main b9f817b).** The method asks for three things that nothing checks or produces:
- proof frames "two of them >= 30 deg apart" (`360-staged-modelling/SKILL.md:21`);
- a held-out score on frames the fit did not use (`360-outline-fit/SKILL.md:107-109`);
- "passing only the frames you looked at is a FAIL" (`360-visual-qa/SKILL.md:38`).

**Cause 1: the gate counts proof frames but never looks at where they were taken.**

```python
# .claude/skills/360-build-factory/scripts/parts_gate.py:154
        n = len(proof_frames(r.get("proof", "")))
```

Two frames shot a metre apart along the same line of sight pass. They constrain nothing along that line, so a part
can be the wrong depth or width and still fit both.

**Cause 2: the per-part check reads only the fit's own frames.**

```python
# parts_gate.py:252-254
def part_fit(rid, docs, newest_mtime=None, fresh_slack=5.0):
    """(ok, line) for one part from [(path, frames, when)]."""
    cands = [d for d in docs if any(_part_entry(v, rid) is not None for v in d[1].values())]
```

The verdict comes from the newest `metrics.json` that scores the part, which is the fit on its proof frames. A fit
that has only ever seen its proof frames passes.

**Cause 3: following section 4b's held-out command erases the proof result.**

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:873
            if a.eval_only and not a.tag:      # the verdict on params.json, read by the factory and the gate
                write_metrics(os.path.join(self.wd, "metrics.json"), res)
```

`--eval-only --only-frames <held-out>` (SKILL.md:107) has no `--tag`, so it overwrites the proof `metrics.json`
with the held-out frames. There is then no record of which frames were used for fitting, and proof and held-out
cannot be told apart.

**Cause 4: nothing chooses the split.** No script picks proof frames with a spread, or keeps the rest aside. A
builder choosing by eye picks the sharpest frames, and those cluster in one direction.

Measured: the code quoted above, read on b9f817b. Inferred: a fit judged only on the frames it was tuned to
overfits them. That is the case that review check 2 exists for.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file, or a paper) | What it does | What we take |
|---|---|---|---|---|
| COLMAP | github.com/colmap/colmap, `src/colmap/sfm/incremental_triangulator.h` | `LICENSE`: "licensed under the new BSD license", Copyright (c) 2016, ETH Zurich and UNC Chapel Hill; (c) 2016-2026 The COLMAP Contributors | Measures how well two views fix a point by the angle between their rays: "Minimum pairwise triangulation angle for a stable triangulation" (`min_angle = 1.5`) | The angle definition: the 3D angle between the two viewing rays at the part's centre (the triangulation angle), not an azimuth. Our 30 deg is the method's own rule, far above COLMAP's point minimum, because a part's size, not a point, must be fixed. Code copied: no |
| scikit-learn, cross-validation guide | github.com/scikit-learn/scikit-learn; scikit-learn.org/stable/modules/cross_validation.html | `COPYING`: "BSD 3-Clause License", Copyright (c) 2007-2026 The scikit-learn developers | A model scored on its training samples looks perfect ("a model that would just repeat the labels ... overfitting"). `GroupKFold` "ensures that the same group is not represented in both testing and training sets" because grouped samples are dependent | Held-out frames are scored after the fit and never used by it. Frames from one camera position (the views of one panorama) are one group: never split between proof and held-out. Code copied: no |
| Hartley & Zisserman, *Multiple View Geometry*, 2nd ed. 2004, ch. 12 (triangulation) | book | paper/book | Depth uncertainty grows as the angle between rays shrinks. The midpoint method finds the point closest to several rays | (a) Why a spread is needed at all. (b) The last-resort part centre: the least-squares point closest to the proof frames' optical axes |
| view_budget.py (this repo) | `.claude/skills/360-outline-fit/scripts/view_budget.py` | this repo | 30 deg azimuth sectors; `SAME_CENTRE_M` 1 mm = one panorama's views share a centre | The 1 mm same-centre test for groups, and the deterministic, name-ordered tie breaks |

## 3. Method

**Angle definition.** For a part centre X and camera centres C_i, C_j: the 3D angle between the unit vectors
(C_i - X) and (C_j - X).
- This is COLMAP's triangulation angle, taken at the part. It is what fixes the part's depth and size.
- It works the same for cameras around an object, above it, or inside a room, and for any part shape.
- A horizontal azimuth would call two views taken almost straight down "180 deg apart", although their rays nearly
  coincide. It would also call a low and a high view of one face "0 deg apart", although they triangulate. So
  azimuth is not used.
- Two of the proof frames must be >= 30 deg apart, the method's rule (SKILL.md:21). It matches view_budget's 30 deg
  sector, so two such views are never in one sector. Not tuned.

**Part centre**, in order:
1. `split.json` `centre` in the part's fit folder.
2. pf_fit's `frames_used.json` in that folder. pf_fit writes, per frame, `az`, `el`, `dist` of C - X, where X is
   the model's vertex mean (`pf_fit.py:223`). So X = C - dist (cos el cos az, cos el sin az, sin el), median over
   the frames.
3. The same for the row's parent, then its parent's parent.
4. The object's other fit folders: the median of their centres.
5. Last resort: the least-squares point closest to the proof frames' optical axes (midpoint method), when those
   axes are not nearly parallel (smallest singular value of the normal matrix >= 1e-3 of the largest).
6. No centre: the row fails as "spread cannot be checked". This applies only when `raw/frames.json` exists. The
   rule says "using the solved camera poses ... when frames.json is present".

**Split helper: `360-outline-fit/scripts/split_frames.py`** (stdlib, deterministic, no randomness).
- **Input:**
  - preferred: the part's `frames_used.json`, written by `pf_fit --init` on the part's model. Those frames are in
    view, unoccluded and sharp, best first, and are exactly the frames `--only-frames` can select;
  - or `--visible f1,f2` with `--center x,y,z`;
  - or `--box x0,y0,z0,x1,y1,z1`. A frame sees the box when the centre is in front and >= 75 % of the 8 corners
    project inside the image, pf_fit's own in-view rule (`ins.mean() < 0.75` drops a frame). There is no occlusion
    test in box mode.
- **Groups:** frames whose camera centres are within 1 mm (view_budget `SAME_CENTRE_M`) form one group. The rank
  of a group is its best member's rank.
- **Proof size:** n = number of groups.
  - proof groups = min(5, max(3, n // 2)), capped at n - 1 when n >= 3, and at least 2;
  - n = 2 gives 2/0, n = 3 gives 2/1, n = 4 gives 3/1, n = 6 gives 3/3, n >= 10 gives 5/rest.
  - 3 to 5 is the method's "top 3-5" (SKILL.md:37): two views triangulate, and a third checks them.
  - A held-out group is kept whenever a third view exists.
- **Choosing proof groups:**
  - first, the pair with angle >= 30 deg whose rank sum is smallest (ties: lower first rank, then name);
  - then add the group whose smallest angle to the chosen ones is largest (farthest-point sampling; ties: rank);
  - the rest are held out. Each proof group's best-ranked frame is the proof frame; its other views (same camera
    position) are `set_aside`: neither fitted nor held out, because they depend on the proof frame. Every frame
    of a held-out group is held out.
- **Status:**
  - `ok`: a >= 30 deg pair exists, and held-out frames exist when n >= 3;
  - `narrow`: every pair < 30 deg. The split is still written, with `spread_deg`, and the gate fails the row: the
    part is seen only from a narrow arc and needs review;
  - `few`: n <= 2, so no held-out frame can exist.
- **Output:** `<out-dir>/split.json`:

```json
{"schema": "frame-split/1", "part": "...", "centre": [x, y, z], "angle": "ray",
 "min_spread_deg": 30, "spread_deg": ..., "status": "ok|narrow|few", "reason": "...", "proof": [...],
 "held_out": [...], "set_aside": [...], "groups": n, "candidates": [...]}
```

  The helper also prints the two pf_fit lines: the fit with `--only-frames <proof>`, and the held-out score with
  `--eval-only --tag heldout --only-frames <held_out>`. That writes `metrics_heldout.json` and leaves the proof
  `metrics.json` alone. No pf_fit change is needed, and section 4b's text is corrected to use `--tag heldout`.

**Gate (`parts_gate.py`).**
- **Spread:** for every PARTS.md row, when `raw/frames.json` exists (scene roots, as `mesh_check_files`):
  - every proof frame must be in frames.json;
  - the largest pairwise ray angle at the row's centre must be >= 30 deg.
- **Held-out, for every `fit` row that is PASS or has objects** (it runs inside `part_fit`, so the stage `fit`
  check runs it too). The folder is the one holding the fit `metrics.json` that gave the verdict.
  - Held-out set: `split.json` `held_out`, else that folder's `frames_used.json` frames minus the frames the fit
    scored. If neither file exists, the set is unknown and the row fails.
  - Disjoint: a frame in both the fit's scored frames (or PARTS.md proof, or `split.json` proof) and the held-out
    set fails. So does a held-out frame whose camera centre is within 1 mm of a proof frame's (same position:
    GroupKFold's rule).
  - Missing: a non-empty held-out set and no `metrics_heldout.json` fails ("scored only on its proof frames").
  - Every held-out frame must be scored: `parts[<part>]` with median <= 4 px and >= 10 samples. A held-out frame
    that is missing from the file, or has no part entry, fails as "< 10 samples".
  - Stale: a `metrics_heldout.json` stamp older than that folder's `params.json` mtime, or the newest `.blend`
    (both minus `fresh_slack`), fails.
  - An empty held-out set passes only when `split.json` says `few` and `frames_used.json` lists no frame outside
    the proof. Otherwise "other views see the part" and the row fails.
- **Thresholds:**

| Number | Source |
|---|---|
| 30 deg | the method's rule; = the view_budget sector |
| 4 px, 10 samples | pf_fit and section 4b, as spec 018 |
| 3-5 proof frames | the method's text |
| 1 mm | view_budget `SAME_CENTRE_M` |
| 75 % in view | pf_fit's in-view rule |
| 1e-3 conditioning | numerical, only to refuse parallel axes |

  None was tuned. `edge_gate_mode` stays `warn`.

**Limits:**
- Box-mode visibility has no occlusion test, so use `frames_used.json`.
- The optical-axis centre is a last resort and can be off for a part far from the image centre. It is used only
  when no fit-derived centre exists anywhere in the object.
- Held-out frames that pf_fit's selection did not keep cannot be scored. The helper takes its candidates from that
  same selection for this reason.

## 4. Tests

`tests/test_held_out_frames.py`, pure Python. Cameras are synthetic: a ring and an upper ring around a part centre,
with one panorama of several views at one centre.

Known-good (must pass):
- The helper on 12 views around the part: proof has 5 frames, two of them >= 30 deg apart; held-out is the rest;
  the two sets are disjoint; the same input gives the same JSON twice; same-centre views stay in one set.
- The gate: proof and held-out disjoint, spread >= 30 deg, `metrics.json` (proof) and `metrics_heldout.json`
  (held-out), both <= 4 px and fresh: the row passes, and the stage `fit_check` passes.
- `few` (2 candidate groups, no other view): the row passes without a held-out file.
- Box mode finds the frames whose image holds the box.

Known-bad (must fail):
- All proof frames within < 30 deg (the helper says `narrow`; the gate fails the row's spread).
- Proof and held-out frames overlap, by name or by camera centre.
- Held-out evaluation missing while held-out frames exist.
- A held-out frame > 4 px (and one with < 10 samples, and one not scored).
- A stale held-out result: older than `params.json`, or than the newest `.blend`.
- `split.json` says no held-out frames, but `frames_used.json` lists other frames that see the part.
- A proof frame that is not in `raw/frames.json`.
