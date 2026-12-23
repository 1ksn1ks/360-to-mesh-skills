# Line edges and the view budget on high-view-count scenes

Copy of [TEMPLATE.md](TEMPLATE.md). Line numbers are from `9d738ec` (origin/main when this note was written).

Status: implemented in b6cd65a (CI run 235 green, fast-forwarded to main)
Fix attempts: 0

## 1. Root cause

Observed on a real panorama-rig scene: 12 rendered views per panorama, and 200–361 views that see each building. These are the operator's log readings, not a new measurement for this note:

1. `line_edges.py` ran at 100 % CPU for 36+ minutes inside `factory_runner.py` (the gate after an `AUTO REPAIR ROUND`). It also hung as the agent's own background command during `stage shell`, with both GPUs idle.
2. During `stage shell`, `pf_fit` overlays and QA wrote 47–90 frames per building (199–260 images in `qa/`). This used up the 40-minute stage allowance on nearby views that look almost the same.
3. A worker whose stage call hit the 2400 s call cap at about 49 minutes logged `stopped with the building clock; passed stages stay passed (1/3)` and stopped. At that point 10074 s of building budget were available, and less than half had been used.

### (a) `line_edges` has no bound on views and matches every pair in Python

The views it audits are the keys of `metrics.json`, or **every frame of the scene** when no metrics file is found:

```python
# .claude/skills/360-outline-fit/scripts/line_edges.py:1131-1133
names = find_metrics_names(bdir)
if not names:
    names = list(frames)
```

For each of those names, the loop reads the full image from disk **before** it knows whether the camera sees the building. It rasterises the model and appends that view's silhouette edges to one shared list. It also re-reads every metrics file on every pass:

```python
# line_edges.py:1142-1152
im = _read_image(f)
...
ras = raster_model(faces, f)
if names and find_metrics_names(bdir) is None and ras is None:
    continue
...
edges = edges + _view_edges(M, P, f, R, T)
```

On a rig scene, `frames.json` holds every rendered view: panoramas × 12. The views that survive the raster test are the 200–361 seen in the log. Then:

```python
# line_edges.py:342-357   triangulate_matches
for i in range(len(per_view)):
    for j in range(i + 1, len(per_view)):
        ...
        for s in a["segs"]:
            ...
            for k, t in enumerate(b["segs"]):
                ...
                e = (_epi_dist(s[:2], F, t[:2]) + _epi_dist(s[2:], F, t[2:]) ...
```

```python
# line_edges.py:379
if not all(_supported(A, B, other) for other in per_view):
```

The cost is N(N−1)/2 view pairs × S_a × S_b Python iterations, with 8 `_epi_dist` calls each. Every match that survives the reprojection test then runs `_supported` against all N views, and `_supported` (lines 403–411) loops over every segment of each view in Python. With N = 200–361 there are 19 900–65 000 pairs. A few hundred LSD segments per crop (lines 339–357 keep any segment of at least 18 px) put the inner loop in the 10⁹–10¹⁰ range. That is hours of pure Python, and it fits a single core at 100 % with idle GPUs. Two more terms grow with N as well:

- `_pixel_gap` (lines 223–248) loops over frames × samples × edges. `edges` grows by each view's `view_edges` (line 1152), so this term is O(N²) per candidate line.
- `raster_model` (lines 511–527) allocates and tests a full-crop mask **per triangle** (`mask = np.zeros((hh, ww))` at 519). The cost per view is triangles × crop area, not triangle area.

A zero-baseline pair makes it worse. Views rendered from one panorama share one centre (COLMAP `panorama.py`: a rig with zero baselines). For such a pair, `_fundamental` (lines 294–300) builds `E = [t]× R` with `t = 0`, so `F = 0`. Every `_epi_dist` is then 0, every segment pair "matches", and each one is triangulated and reprojected before it fails. A zero-baseline pair carries no depth at all.

What is not the cause: the per-call timeout and buffering. `with_line_edges` (`factory_runner.py:578-591`) calls `line_edges.apply_to_report` in the worker's own thread. `gate_check` (`:615-619`) is called after the repair round (`:1492`). Stage checks do the same (`stage_sessions.py:463-468`). Nothing there blocks on I/O. The time is spent in the loops above. Adding a timer to those callers would make the gate's verdict depend on machine speed. Bounding the work does not.

Full-resolution images are not the cause either. Each view costs one LSD run on its crop, which is linear in N. COLMAP's own extractor leaves `max_image_size` at −1 (automatic). Pixel tolerances here (4 px) are in the photo's own pixels, so a downscale would change the gate's meaning.

### (b) `pf_fit` keeps up to 90 views and sorts them by quality only

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:87
ap.add_argument("--max-frames", type=int, default=90)
```

```python
# pf_fit.py:296-299
ok.sort(key=lambda o: -o["sharp"] * o["vis"] * min(o["size"] / 900, 1))
return ok[:a.max_frames]
```

Nothing in this choice looks at direction. On a dense capture the top 90 by sharpness × visibility × size are neighbours, often several views of one panorama. `evaluate` writes one overlay JPEG per frame per tag (`pf_fit.py:651-672`, `overlay` at `:672`). An `--init` run, a fit and an `--eval-only` each write one set. Then `line_edges` writes one `critic_<frame>.jpg` per metrics frame (`line_edges.py:1201`). With 47–90 frames, that is the 199–260 images seen. `frames_used.json` is reused on the next call unless `--reselect` is passed (`pf_fit.py:734-739`), so a cached list of 90 frames keeps 90 frames.

`photo_index.py` is not on this path: it counts frames for the queue column and renders nothing. `pf_critic.py` already picks 5 worst + 3 random frames.

### (c) The 2400 s call cap is reported as the building clock and ends the building

```python
# .claude/skills/360-build-factory/scripts/factory_runner.py:1562-1575   build_in_stages.start
left = budget - (time.time() - t0)
limit = stage_sessions.stage_call_seconds(left, stage_limit)
...
rc, timed_out = run_agent(cfg, worker, prompt, lf, limit, not first[0], row, lease)
...
return "timeout" if timed_out else "ok"
```

`limit` is `min(stage_limit, left)`. `timed_out` is true in two cases: the agent used up the 2400 s call cap, or it used up the remaining building budget. `start` returns `"timeout"` in both cases. `run_building` treats any `"timeout"` as the end of the building:

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:394-397
if out in ("timeout", "llm_down"):
    st[name] = {"passed": False, "attempts": attempt, "result": out, "at": clock()}
    save_state(bdir, state)
    return {"status": out, "stage": name, "failures": failures or [], "attempts": attempt}
```

`build_in_stages` then marks the row `IN PROGRESS` with attempts 1/3 and logs the building-clock sentence (`factory_runner.py:1595-1597`). The worker hands the row back, and the remaining 10074 − 2940 s of the building are not used in this claim. The stage's checks are also never run on what the agent left behind. An agent that finished its work and then hung on a background command, which is exactly case (a), is not checked.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| LIMAP | https://github.com/cvg/limap, `cfgs/structure_triangulation/default.yaml` | BSD 3-Clause. `LICENSE`: "BSD 3-Clause License", "Copyright (c) Shaohui Liu" | Line triangulation matches each image against a bounded neighbour set (`n_neighbors: 20`). A 3D line needs `n_visible_views: 4`. `max_image_dim: null`: images are not downscaled by default | Line matching is done against a bounded set of views, never all pairs. The budget must leave each view at least 20 neighbours and each facade at least 4 views (section 3 checks both). No downscale. Code copied: no |
| COLMAP | https://github.com/colmap/colmap (`src/colmap/mvs/model.cc` `GetMaxOverlappingImages`; `python/pycolmap/panorama.py`) | New BSD, three clauses. `LICENSE`: "The COLMAP library is licensed under the new BSD license", "Copyright (c) 2016, ETH Zurich and UNC Chapel Hill", "Copyright (c) 2016-2026, The COLMAP Contributors" | `GetMaxOverlappingImages(num_images, min_triangulation_angle)` keeps a fixed number of source images per image and drops pairs without enough triangulation angle. `panorama.py` renders 3 pitches × 4 yaws (`num_steps_yaw=4`, `pitches_deg=(-35.0, 0.0, 35.0)`) from one centre | A fixed per-scene view count. A pair with no baseline is not a triangulation pair. Views of one panorama share a centre, so position, not image name, says when two views are the same place. Code copied: no |
| Open3D | https://github.com/isl-org/Open3D (`cpp/open3d/geometry/PointCloud.h` `FarthestPointDownSample`) | MIT. `LICENSE`: "The MIT License (MIT)", "Copyright (c) 2018-2026 www.open3d.org" | "The sample is performed by selecting the farthest point from previous selected points iteratively, starting from `start_index`." A deterministic greedy cover | A deterministic greedy selection that spreads the picks before it adds a second pick in the same place. We spread over azimuth sectors, then prefer a new camera position. Code copied: no |
| OpenCV | https://github.com/opencv/opencv | Apache-2.0. `LICENSE`: "Apache License", "Version 2.0, January 2004" | `LineSegmentDetector` (already used), `fillConvexPoly`, `triangulatePoints` | Unchanged detector. The rasteriser fills each triangle only inside that triangle's bounding box. Code copied: no |
| Apache Airflow (already cited in [stage-budget-hygiene](stage-budget-hygiene.md)) | https://github.com/apache/airflow | Apache-2.0 | `execution_timeout` is per task. A retry of a task that timed out is a new try of that task, not the end of the DAG run | A stage call that hits its own cap is a failed try of that stage while the building budget lasts. Code copied: no |

## 3. Method

**One view budget, shared.** A new `360-outline-fit/scripts/view_budget.py` provides `select(items, budget)`. Each item has a name, an azimuth (camera centre around the building centre), a score and a camera centre.

- When there are `budget` items or fewer, all of them are returned unchanged and in the same order. Small scenes see no change.
- Otherwise, items fall into azimuth sectors of 30°. Sectors are visited in a fixed order (sector 0 = azimuth 0–30°, counter-clockwise). Each pass takes the highest-scoring remaining item of each sector. Within a sector it first prefers an item whose centre is not already chosen. Passes repeat until the budget is full. Ties break by name. The result keeps the caller's order. No randomness.

**Numbers, and where they come from.**

- Sector width 30° = 2 × 15°. `line_edges` already treats two directions within 15° as the same (`PARALLEL_DEG = 15.0` at line 43; `_dir_ok` cos ≥ 0.965 at line 336). So every azimuth lies within 15° of a sector centre: a view that is not chosen is "the same direction" as a chosen one by the module's own rule. 360 / 30 = 12 sectors.
- 2 views per sector: two views are the geometric minimum to triangulate a line (`triangulate_matches`) and to see a step from two sides. The two-photo rule for details has the same minimum ([022-universal-contact-region.md](022-universal-contact-region.md), section 3 C).
- **Budget = 12 × 2 = 24.**
- Cross-checks against LIMAP's defaults:
  - A plane facade is visible over at most a 180° arc of azimuth, which is 6 sectors × 2 = 12 views. That is at least `n_visible_views` 4.
  - With 24 views each view has 23 possible partners. That is at least `n_neighbors` 20.
- Same position: centres closer than 1 mm. Rig views of one panorama share an exact centre (zero baseline), so any tolerance above floating-point noise separates them. 1 mm is two orders below the 10 cm build tolerance.
- A pair whose baseline is under the same 1 mm is skipped in `triangulate_matches`. Its `F` is zero and it carries no depth.

**`pf_fit.py`.** `--max-frames` default 24 (the budget). When more frames pass the existing filters, `select` picks them with score = the old sort key (sharp × vis × min(size/900, 1)) and `az` = the azimuth it already records. A cached `frames_used.json` longer than `--max-frames` goes through the same selection, so an old 90-frame cache does not survive. An explicit `--max-frames` still wins.

**`line_edges.py`.**

- Views come from metrics, else from frames. Before reading any image, frames that cannot see the model are dropped by a conservative projection test: no face fully in front whose 2D box meets the image. This test never drops a frame that `raster_model` would keep.
- Then `select(..., 24)` runs on azimuth around the model's box centre, with score = projected box diagonal in pixels. Only the chosen views are read and audited.
- The report records `views_total` and `views_budget`, so a capped audit is visible.
- Metrics are read once.
- Matching is vectorised (numpy matrices of epipolar distances per pair), with the same greedy order, tolerances and tie rule as before. `_supported` and `_pixel_gap` are vectorised over segments and edges, with the edge projection done once per frame. `raster_model` fills each triangle only inside its bounding box.
- None of these change a threshold. Worst-case work is now bounded by 276 pairs × S² array cells, not N².

**Stage clock.**

- `stage_sessions.call_outcome(timed_out, limit, stage_limit)` returns:
  - `"ok"` when the call did not time out.
  - `"timeout"` when it timed out with `limit` below the stage cap: the building budget ran out.
  - `"stage_cap"` when it timed out at the stage cap itself.
- `run_building` treats `"stage_cap"` as a finished attempt. It runs the stage's checks on what the agent left. A pass is a pass. A fail becomes a repair attempt, with the failures and the line `stage call cap <n> s reached`, and counts toward `max_attempts`, the same as a failed check.
- The next attempt asks `stage_call_seconds` again. When less than 522 s of the building is left, that attempt returns `"timeout"`. Only then is the row handed back, with the existing log line, which is now true.
- The 2400 s cap, 10074 s budget, 522 s floor and `max_attempts` are unchanged.

**Why this and not the alternatives.**

- A wall-clock timer around `line_edges` would still use the full timeout every time. It would also give a different verdict on a slower machine.
- Keeping all views and only vectorising is still O(N²) pairs.
- A fixed stride over sorted names depends on file naming.
- Random sampling is not reproducible.
- Downscaling the images changes the 4 px tolerance.
- For the clock, raising the stage cap would only move the problem. Treating the cap as a building timeout is the bug.

**Limits.**

- Azimuth only, with no elevation bands. A building seen from one side gets its 24 views from that side.
- A legacy metrics file with more than 24 frames is audited on 24 views. The other frames have no overlay this run, and `views_total` says so.
- A stage that hits the cap on every attempt still spends `max_attempts` × 2400 s and then goes to review as a failed stage.
- The real-data speed-up is not measured here. It is in the Ubuntu block of `HANDOFF.md`.

## 4. Tests

Known-good (must pass):

- `select` with 24 or fewer items returns them unchanged, in order.
- 300 items spread around the building return exactly 24, the same 24 on every call, covering every non-empty sector. No two picks share a centre while another centre is free in that sector.
- `pf_fit.select_frames` on a small candidate list returns the same frames as before.
- The existing `tests/test_line_edges.py` cases (two-height fail, shadow, tiles and gutter pass, missing overlay) still pass. Their verdicts do not change.
- A stage call that hits the 2400 s cap with building time left runs the checks. If they pass, the stage is passed and the next stage starts in the same claim.
- A stage call cut by the building budget is still `"timeout"` and resumes on the next claim.

Known-bad (real failures, must fail; each is indexed in `tests/known_bad/README.md`):

- 300 views around one building, with images, through `line_edges.audit_building` must not take more than a few seconds and must not audit more than 24 views. The old code audited all of them and matched every pair.
- A zero-baseline pair (two views from one centre) must not be triangulated.
- A cached `frames_used.json` with 90 frames must not keep 90 frames.
- A stage call cut at the 2400 s cap with building time left must not end the building as `timeout`.

Where the heavy runs go: none on this PC. GitHub CI runs `tests/test_view_budget.py`, `tests/test_line_edges.py` and `tests/test_stage_budget.py`. The real-scene check is the paste-only Ubuntu block in `HANDOFF.md`.
