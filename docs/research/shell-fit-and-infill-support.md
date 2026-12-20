# Shell fit diagnostics and infill support waivers

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: implemented in 828a86f (CI green on all 6 jobs, run 50671818477)
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

Stress test on `main` at `8bcc935`: 2 of 4 buildings passed all 7 stages. The other 2 stopped at a stage gate
after 3 of 3 attempts, in two different ways. Both are universal. Neither is caused by one building.

## 1. Root cause

### A. `stage shell`: `fit` fails on 7/7 frames while `mesh` and `card:shell` pass

What was seen: attempt 1 hit the 2400 s call cap. Attempt 2 left no `metrics.json`. Attempt 3 failed `fit` on every
frame. `mesh` and `card:shell` passed every time.

**A1. The three checks score different objects, so they can disagree.** `fit` reads pf_fit's verdict on the
parametric outline model (`model.py` + `params.json`). `mesh` and `card:shell` open the Blender `.blend`, which
holds the shell `roof_kit.from_card` built from `structure.json`:

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:472-473 (make_checker)
        if kind == "fit":
            return fit_result(bdir, since)        # pf_fit metrics.json: the outline model, not the .blend
```

A shell that matches the card is no evidence that the outline model matches the photos. All three passing is
the only consistent state. Measured: the stage line shows the two Blender checks passing next to a `fit` that fails
on every frame. Inferred: the outline model was not refitted after the card changed, or its pose or size is off.

**A2. The failure line has no numbers.** The repair session is told which frames failed, not by how much or in
which direction:

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:161-167
def _score_frames(path, frames):
    ...
        return False, f"fit: {len(bad)}/{len(frames)} frames FAIL in {Path(path).name}: " + ", ".join(bad[:8])
```

pf_fit already computes `edge_med`, `iou` and per-part medians for each frame (`pf_fit.py:651-665`). It does not
record which limit failed, or how the model silhouette differs from the photo-side silhouette (cloud splat or
`--sil-dir` mask). So "too tall", "shifted" and "the mask is wrong" all read the same:

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:665
            r["pass"] = bool(r["edge_med"] is not None and r["edge_med"] <= a.edge_ok and iou >= a.iou_ok)
```

The run summary in `fit.log`, which the next stage session opens first, also prints only `edge` and `IoU`
(`pf_fit.py:695-711`). The next attempt repeats blind.

**A3. A bad mask looks like a bad model.** When no cloud point falls inside the model's footprint hull (a model in
another frame, or a wrong box), `self.SIL` is empty, the photo-side silhouette is all zero and IoU is 0 on every
frame:

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:570-572 (cloud_sil)
        mk = np.zeros((H, W), np.uint8)
        if not len(self.SIL):
            return mk > 0
```

The only trace is "silhouette points 0" in the log. The stage line still says "7/7 frames FAIL".

**A4. Re-scoring with `--eval-only` writes no verdict the factory reads.** `--eval-only` (score `params.json`, no
fit, the quick re-check after a parameter edit) writes only `metrics_eval.json`:

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:778-781
        if a.init or a.eval_only:
            tag = a.tag or ("init" if a.init else "eval")
            res = self.evaluate(x0, tag)
            npass = self.summary(res, tag)
            write_metrics(os.path.join(self.wd, f"metrics_{tag}.json"), res)
```

The factory reads `metrics.json` only:

```python
# .claude/skills/360-build-factory/scripts/stage_sessions.py:139-141
    found = list(bdir.rglob("metrics.json"))
    scene = bdir.parent.parent
    found += list((scene / "work" / "planefit" / bdir.name).glob("metrics.json"))
```

So an attempt that re-scores this way gets "fit: no metrics written this attempt", the attempt-2 symptom. The second
glob also matches the folder name exactly, so `work/planefit/B01` is not found for `wiki/b01` on a case-sensitive
file system. The stage prompt's hint (`CHECK_HINTS["fit"]`) ends in `...` and does not say where `--out-dir` must
point. Measured: attempt 2 wrote no metrics. Inferred: an eval-only run, or an out-dir the factory does not read.

**A5. The 2400 s cap on attempt 1.** The stage call cap is `repair_timeout_sec` (2400 s, `factory_runner.py:1551`).
The measured shell stage maximum is 43.3 min = 2598 s (`stage_sessions.py`, `STAGE_MAX_TENTHS`, from
[stage-budget-hygiene.md](stage-budget-hygiene.md)). That number includes one failed attempt. The shell stage does
four jobs in one call: write `model.py`, run a 7-round fit, run up to 3 critic refits, and build the Blender shell.
A blind repair redoes all four. The cap is a setting and is not changed here (one measured run is not enough). A1–A4
make attempt 2 targeted instead of a full redo, which is what the cap cost.

### B. `stage infill`: `mesh` fails 3/3 with `EXEMPT support ...` lines

Seen: attempts 1–2 printed `FAIL mesh — EXEMPT support <id>_walls: "pocket heads sit below the plate and read as gaps
to the roof underside ..." (skipped)`. Attempt 3 printed the same for `<id>_door_frame, <id>_door_panel: "opening
photo-supported in exactly one pose-aligned frame ..." (skipped)`.

**B1. The gate does not reject the waivers. It applies them, then shows them in front of the real failure.**

```python
# .claude/skills/360-build-factory/scripts/artifact_gate.py:321-323 (run_mesh_check)
    lines = [ln for ln in out if ln.startswith(("mesh_check", "FAIL")) and not ln.startswith(PASSED_PREFIX)]
    exempt = [ln for ln in out if ln.startswith("EXEMPT ")]
    return r.returncode == 0, " | ".join(exempt + lines[-12:]) or f"exit {r.returncode}", passed
```

The stage log cuts each failure line at 300 characters (`stage_sessions.py:433`). A waiver reason of about 200
characters pushes the real `FAIL` text out of the log, and to the end of the repair prompt. The worker reads
"FAIL mesh — EXEMPT support …" as "my waiver was rejected", rewrites the reason, and fails again. `(skipped)` means
the part was skipped, not the waiver.

**B2. The waiver on the walls caused the failure.** A `support:` waiver removes the part from every support test,
including the cover silhouette, not only from the contact test:

```python
# .claude/skills/360-staged-modelling/scripts/support.py:988-996 (check_mesh)
    for part in parts or []:
        reason = exempt_reason(part.get("props"))
        if reason:
            exempted.append({"name": part["name"], "reason": reason})
            continue                      # out of `use` and `near`: no contact, no cover, no evidence
        near.append(part)
```

With the walls gone, the wall points in the photos are not covered by the model silhouette, and `cover_failures`
fails "photo structure not covered". On a detail (door frame, door panel), the same `continue` skips the two-photo
evidence rule (`evidence_failures`). Attempt 3's reason ("photo-supported in exactly one frame") is a request to skip
that rule. The rule is not meant to be waivable: photos win over the brief. Inferred: attempt 3's hidden failure came
from the same B1/B2 mix, since the gate output was cut before the `FAIL` lines.

`support` is not in `exempt.py`'s `RULES` (`exempt.py:27`), so these waivers were typed by hand as `logic_exempt`
properties. No tool states what they cover.

**B3. A pocket head below the wall top reads as a roof gap: the false positive the worker was waiving.** The roof
contact test takes the top of a bearing part as the highest vertex in each 0.5 m plan cell:

```python
# .claude/skills/360-staged-modelling/scripts/support.py:423-432, used at :499
def envelope(verts, mode, cell=CELL_M):
    """One vertex per plan cell: the highest (mode max) or lowest (mode min), keeping that vertex's own xy."""
    ...
            for x, y, z in envelope(part["verts"], "max"):
```

A wall's top face is often a single quad with vertices only at its ends. A recessed opening pocket or a through
opening adds vertices at its head height, in plan cells where the top face has no vertex. In those cells, the
"highest vertex" is the pocket head, 0.8–1.2 m below the plate. Under the roof, `bearing_error` reports a gap of
plate − head. The worker's text says exactly this ("pocket heads sit below the plate and read as gaps to the roof
underside"). The underside already uses the surface, not the vertex (`bottom_samples`: lowest triangle hit at each
vertex xy, fixed in [support-contact-fix.md](support-contact-fix.md)). The top was never made symmetric.

**B4. A recessed frame or panel versus a floating one.** `mesh_check.floating_parts` (`mesh_check.py:216-232`) is
already a contact graph rooted at the parts that reach the ground. It grows through any contact within `--touch-m`
(0.10 m), checked with BVH overlap and nearest-vertex distance, whichever side the contact is on. A frame seated
sideways into a pocket reveal joins through the wall. A panel 0.3 m out from the wall does not, and fails. The
method is right. What was missing is a test that holds both cases without Blender, and a rule that says which
waivers are allowed.

## 2. Prior art

Licences read from each project's own LICENSE file on 2026-12-20.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| OpenCV `boundingRect`, `moments` | https://github.com/opencv/opencv | Apache License 2.0 | Bounding box and centroid of a binary mask | Idea: describe a silhouette disagreement as side offsets and a centroid shift, not one IoU number. Code copied: no (numpy only) |
| scikit-image `regionprops` | https://github.com/scikit-image/scikit-image | BSD-3-Clause | Area, centroid, bbox per mask region | Same fields (area, bbox, centroid) and the pixel convention (row = y down). Code copied: no |
| trimesh proximity / collision manager | https://github.com/mikedh/trimesh | MIT | Point-to-mesh distance; which meshes touch within a distance | Contact is a distance between surfaces within a tolerance, whichever side the contact is on. This is the rule `mesh_check` already uses through Blender's BVH. Code copied: no |
| Open3D `RaycastingScene` | https://github.com/isl-org/Open3D | MIT | Cast rays at a triangle mesh and return hit depths | A surface height at (x, y) is a vertical ray hit on the triangles, not the highest vertex nearby. That is how B3's top sample is taken. Code copied: no |
| NetworkX connected components / BFS | https://github.com/networkx/networkx | BSD-3-Clause | Reachability in a graph | Supported = reachable from a ground-rooted node in the contact graph, as in `floating_parts`. Code copied: no |
| val3dity (3D city model validation) | https://github.com/tudelft3d/val3dity | GNU GPL v3 | Validates solids and composite solids (ISO 19107); every error has a fixed code and a location | A validator reports the failing rule and its location first, and never lets a note hide an error. Idea only; no code, no install |
| Whiting, Ochsendorf, Durand, *Procedural Modeling of Structurally-Sound Masonry Buildings*, SIGGRAPH Asia 2009 | https://doi.org/10.1145/1618452.1618458 | paper (no code used) | A building's blocks are supported through contact interfaces: under, beside and above | Support runs through any contact face, lateral included. A part only needs a path of contacts to the ground, not its own ground contact. Idea only |

## 3. Method

**A. Fit diagnostics (new `360-outline-fit/scripts/fit_diag.py`, numpy only).**
- For each frame, pf_fit records `sil`: model and photo-side silhouette areas, their ratio, the four bbox side
  offsets in px (positive = the model reaches past the photo silhouette on that side), the centroid shift, and
  flags for an empty or border-clipped photo silhouette. It also records `limits` [edge_ok, iou_ok] and a short
  `why` list (`edge 7.3 > 4 px`, `IoU 0.62 < 0.9`).
- `fit_diag.summary` turns failing frames into the stage failure line and the `fit.log` tail:
  - counts by limit (edge, IoU)
  - one cause class per frame:
    - `mask`: the photo-side silhouette is empty or clipped by the frame border
    - `mask?`: edges pass but IoU fails, so the model's lines sit on photo lines and the silhouettes still disagree
    - `edge`: IoU passes but edges fail
    - `both`
  - a systematic direction when one side's offset has the same sign beyond the limit in more than half the failing
    frames: too tall/short, base low/high, too wide/narrow, shifted
  - the parts whose median edge error is over the limit in more than half the failing frames
  - the worst frames with their numbers
- The line ends with one fixed sentence: fit scores `model.py` + `params.json`, not the Blender shell.
- `--eval-only` without `--tag` also writes `metrics.json`. It is the verdict on the current `params.json`.
  `--init` is not, so it keeps writing `metrics_init.json` only.
- The factory also finds `work/planefit/<id>` regardless of letter case. When no fresh verdict exists, the line says
  where it looked. The prompt hint names those places.

**B. Support waivers and the top sample (`support.py`, `artifact_gate.py`, `mesh_check.py`, `exempt.py`).**
- `top_samples` replaces `envelope(..., "max")` in the roof contact test: at each vertex xy, the highest triangle hit
  of the part's own surface. It mirrors `bottom_samples`. A pocket head or opening vertex under the top face samples
  the top face. A wall whose top really is below the roof still fails.
- A `support:` waiver skips only that part's contact test (terrain and roof meeting). The part stays in the cover
  silhouette, the near set, and the evidence rule.
- A `support:` waiver is invalid, and fails with its reason, on any part that has no contact test: a detail (window,
  door, opening) or anything that is neither a bearing part nor a roof. The two-photo evidence rule cannot be waived.
  The fix is a second photo (`photo_index.py`) or removing the part.
- The gate's mesh line lists `FAIL` lines first, then the applied waivers. The waivers keep their `EXEMPT ` prefix,
  so the warning list is unchanged. mesh_check prints `(applied: contact test skipped)` instead of `(skipped)`.
  `support` joins `exempt.py`'s `RULES`, so the waiver is set with a reason through the tool, like the others.
- `floating_parts` takes its contact test as a parameter (default: the BVH test). A numpy test can then hold the
  recessed-frame (pass) and offset-panel (fail) cases in CI without Blender.

**Thresholds (none new, none tuned).**
- Side offset: the existing edge limit, 4 px (`--edge-ok`, AGENTS.md outline-fit rule).
- Systematic: a strict majority of the failing frames, the smallest share that is more than chance. Counts are
  always printed.
- Contact: `TOL_M` 0.05 m and `--touch-m` 0.10 m, unchanged.

**Why not the alternatives.**
- Relaxing IoU, or dropping `fit` from the shell stage, would hide real misfits.
- Making `card:shell` also compare the outline model would duplicate pf_fit.
- Treating every waiver as a failure would also block the legitimate contact waivers the photos justify (a wall on
  a plinth the DEM misses).
- A per-cell surface max on a dense grid would cost more than the per-vertex samples, and give the same answer on
  planar faces.

**Limits.**
- The diagnostics describe image-space differences. They do not convert them to metres or to a parameter. The
  worker still edits `model.py`.
- `mask?` is a hint to look at the magenta contour first, not a verdict.
- The cap in A5 is not changed.
- A wall top made of many small faces at different heights is sampled at its vertices, as before.

## 4. Tests

Known-good (must pass):
- A wall with a recessed opening pocket (head 1.0 m below the plate), a roof seated on the plate: no support failure.
- The same with a through door opening: no support failure.
- A window frame seated sideways into a pocket reveal, starting 0.8 m above the ground, is connected to the ground
  through the wall (not floating).
- A wall with a support waiver keeps its photo cover: no "photo structure not covered" from the waiver.
- Every frame of a passing fit: the stage line says PASS, and summary lines are empty.
- `--eval-only` writes `metrics.json` with a fresh stamp, so the stage reads this attempt's verdict.

Known-bad (real failures, must fail; listed in `tests/known_bad/README.md`):
- A gate mesh line with a waiver and a real FAIL names the FAIL first (B1).
- A support waiver on a detail (door frame or panel) fails as an invalid waiver. It does not skip the two-photo rule
  (B2).
- A wall whose top is 0.30 m below the roof underside still fails the gap after the top-sample change (B3 must not
  hide a real gap).
- A window frame 0.30 m out from the wall face, and a panel 0.20 m behind the pocket back, are floating (B4).
- A fit where the model is 40 px too tall in every frame: the stage line names "too tall" with the count and median
  (A2).
- A fit where the photo-side silhouette is empty in every frame: the line names the mask, not the model (A3).
- Edges pass and IoU fails in most frames: the line says to check the silhouette before changing the model (A2).
- A fresh attempt whose only output is `metrics_eval.json` from an old pf_fit: the line says where the factory
  looked (A4).
- `work/planefit/B01` is read for `wiki/b01` (A4).

Heavy run on Ubuntu (HANDOFF.md, "Run on Ubuntu"): the CI suites plus the Blender example. The pass rule is every
suite exits 0 and the gate passes on the committed example.
