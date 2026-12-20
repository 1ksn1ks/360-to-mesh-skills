# Audit: blender-anything (phone video to Blender)

Status: review only. Verdict: **skip**. No pipeline code. No `specs/005-blender-anything-adopt/`.
Fix attempts: 0.

Source: https://github.com/TiElixir/blender-anything, commit `8469b2a9404c86e91ce37c18ca13325ec6aaa247` (2026-12-18).

Licence, read from its `LICENSE` file: MIT. The copyright line is "Copyright (c) 2026 BLENDER-ANYTHING contributors". MIT allows copying. Nothing in this note is copied. Our repo is also MIT (`LICENSE` at the repo root). A later copy of any of their files would have to keep that copyright line and the permission notice.

Files read (their tree, under `skills/blender-anything/`):

- `SKILL.md`, `references/light-and-materials.md`, `requirements.txt` (`numpy>=1.24`, `scipy>=1.10`, `pillow>=10`)
- `scripts/flatten.py`, `compare.py`, `fit_look.py`, `measure.py`, `scan.py`
- `scripts/solve_scene.py` (`project`, `ray` only: these two are what `flatten.py` and `measure.py` import)
- `scripts/blender/render_views.py`, `scripts/blender/snapshot.py`
- `scripts/blender/kit.py` (`add_cameras`, `add_haze`, `scale_haze`, `use_gpu`: `render_views.py` imports the last two)
- `.github/workflows/test.yml`

Blender was not started. This machine does not run Blender for this repo. Compatibility below is what their files say, and what the Python text uses.

## Licence and Blender 5

| Question | What was read | Result |
|---|---|---|
| Licence | `LICENSE`, 22 lines, MIT grant, notice must travel with copies | MIT. Free to read and, if we ever copied, free to ship with the notice. We do not copy. |
| Their claim | `SKILL.md` line 14: "Blender 5 (tested on 5.3; older versions are untested)." | Their statement. We did not repeat the test. |
| Blender 4 | `references/light-and-materials.md` line 56: tested on Blender 5.3 only. `add_haze()` assigns `scene.compositing_node_group`, "which Blender 4 does not have." | The haze path is a Blender 5 compositor API. Our CI pin is Blender 4.2.0 (`.github/workflows/ci.yml` `BLENDER_VERSION: "4.2.0"`). That path cannot run on the pin. |
| Their CI | `.github/workflows/test.yml`: Ubuntu, Python 3.10 and 3.13, ffmpeg, `python -m unittest discover tests`. No Blender install, no `blender` command. | The Blender 5 badge is not a CI result. `tests/` covers the solver, frames, the scan helpers and the examples. It does not import `bpy`. |
| Who imports `bpy` | `render_views.py` and `snapshot.py` only, among the seven. `render_views.py` line 11 imports `kit.scale_haze` and `kit.use_gpu`. | `flatten.py`, `compare.py`, `fit_look.py`, `measure.py` and `scan.py` are ordinary Python. They do not need Blender 5. They also do not, by themselves, render in Blender. |

`render_views.py` lines 15–25 set `scene.cycles.samples`, clear animation data and timeline-marker cameras, and for `--raw` set `view_settings.exposure = 0`, write an EXR, then `image.pixels.foreach_get`. Those calls are old. The script is still not usable on our pin, because every non-raw render calls `scale_haze` (`render_views.py` line 25), and `scale_haze` reads `scene.compositing_node_group` (`kit.py` lines 346–349). `use_gpu` (`kit.py` lines 29–37) indexes `preferences.addons['cycles']`. Their CI never executes either call.

`snapshot.py` lines 12–25 read mesh coordinates, camera lens, light energy, material node defaults, and `view_settings.view_transform` / `look`. It does not touch `compositing_node_group`. Whether that file runs on 4.2.0 and on 5.3 is untested here and untested in their CI.

## 1. Root cause

Nothing in our gate is failing for lack of these scripts. The question is whether any of them is better glue for work this repo already does: the live Blender bridge, visual QA sheets, straight-on facade views, colour and exposure, and measurement in the metric COLMAP frame.

Our frame is fixed:

```python
# .claude/skills/360-metric-grid/scripts/frame.py:57-66
def project(f, pts):
    """World points (N,3) -> (N,2) pixels and (N,) depth. Pinhole, no distortion."""
    w2c = np.linalg.inv(f["c2w"])
    cam = (w2c[:3, :3] @ pts.T).T + w2c[:3, 3]
    u = f["fx"] * cam[:, 0] / zs + f["cx"]
    v = f["fy"] * cam[:, 1] / zs + f["cy"]
```

`frames.json` carries a per-frame OpenCV `c2w` and separate `fx`, `fy`, `cx`, `cy`. `render_cams.py` lines 13–14 refuse lens distortion in the render: undistort first, or the edges disagree. Scale for an exterior is the drone GPS similarity (`georef_sparse.py`), already in that same frame.

Their projection is a different camera:

```python
# solve_scene.py:25-27
def project(f, k1, size, pos, R, X):
    # principal point is the image centre; one focal; one radial k1
    return np.array([size[0] / 2, size[1] / 2]) + f * uv * (1 + k1 * (uv ** 2).sum(-1, keepdims=True))
```

`measure.py` line 23 loads `solution.json` (`f`, `k1`, `image_size`, `cameras[pos, R]`, `surfaces`). `flatten.py` line 26 builds a `Scene` from that file. There is no `c2w`, no `fx`/`fy` split, and no GPS scale. Scale in their skill is a known object in the video (`SKILL.md` lines 54 and 83). A scan with no stated size is given a pretend width of 8 m (`scan.py` line 271: `8.0 / extent`).

Colour and exposure are also already decided here, in the other direction from their fit:

```python
# .claude/skills/360-staged-modelling/scripts/color_mgmt.py:85-101
def apply_qa_view(scene):
    """QA stills: view transform Standard, look None, exposure 0, gamma 1."""
    vs.view_transform = "Standard"
    vs.exposure = 0.0
    vs.gamma = 1.0
```

`render_cams.py` line 199 calls `apply_qa_view` for every still. The judge prompt tells the model to ignore exposure (`visual_judge.py` line 67). `docs/research/unrender-review.md` already records that we do not match photo exposure. Their `fit_look.py` exists to do that match.

So the mismatch is measured in the files. It is not a guess about their sample clips.

## 2. Prior art

At least three sources. Each licence is from that project's own `LICENSE` file. No code copied.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| blender-anything | https://github.com/TiElixir/blender-anything commit `8469b2a` | MIT. "Copyright (c) 2026 BLENDER-ANYTHING contributors" | Phone-video skill: hand marks, one focal plus `k1`, known-object scale, Blender cameras, per-frame exposure and lens haze, side-by-side sheets, a scan laid onto that solve | Nothing. The seven scripts are compared below. Code copied: no |
| fSpy | https://github.com/stuffmatic/fSpy `LICENSE` is the GNU GPL version 3 text | GPL-3.0 | Still-image camera match from vanishing points, for import into Blender as a camera plus a background photo | The job (one solved camera, photo behind it) is already `render_cams.py` `setup_photo_camera` on a COLMAP `c2w`. A vanishing-point solve of one still has no GPS scale and no rig. GPL-3.0 is a free licence; we do not vendor it into this tree. Code copied: no |
| NVIDIA FLIP | https://github.com/NVlabs/flip `LICENSE` | BSD-3-Clause. "Copyright (c) 2020-2025, NVIDIA CORPORATION & AFFILIATES" | Perceptual difference between two images, the usual metric when a render is compared with a reference picture | Our gates are edge error in pixels, silhouette IoU, and per-material CIEDE2000 (`colour_check.py`). A whole-frame image score is dominated by sky, ground and vegetation, which `visual_judge.py` line 67 tells the reader to ignore. Code copied: no |
| Blender Photogrammetry Importer | https://github.com/SBCV/Blender-Addon-Photogrammetry-Importer `LICENSE` | MIT. "Copyright (c) 2018 Sebastian Bullinger" | Blender add-on that imports COLMAP, GLOMAP, Meshroom and other reconstructions, and can run a neural novel-view step | Importing COLMAP cameras is what `render_cams.py` lines 79–103 already do from `frames.json`, without an add-on. Their README (not the licence) says the current release targets Blender 5.0.2 and newer, which is not our 4.2.0 CI pin. Novel views are out of scope. Code copied: no |

fSpy is the camera-matched comparison tool. FLIP is the render visual-diff tool. The importer is the COLMAP-in-Blender tool. Orthographic facade rendering is already in this repo as a metric overlay, not as a resampled photo: `grid.py` draws a numbered 1 m grid on the original frame (`grid.py` lines 1–9 and 24–61). `terrain_render.py` lines 221–232 are an orthographic camera, and they look down at terrain, not at a wall.

## 3. Method

**Skip.** Keep `render_cams.py`, `sbs.py`, `views.py`, `grid.py`, `color_mgmt.py`, `sample_materials.py`, `colour_check.py`, `facade_grid.py`, `structure_card.py`, `street_measure.py`, and the bridge. Do not add a dependency on blender-anything, and do not wrap any of the seven scripts.

Why this beats adopting them:

- None of the seven is a drop-in on `frames.json`. `flatten.py` and `measure.py` import `solve_scene`. `render_views.py` imports `kit`. `fit_look.py` reads the `.npy` files that only `render_views.py --raw` writes. Wrapping one file means taking their solver or their camera objects.
- Their camera (one `f`, principal point at the centre, radial `k1`) disagrees with the pinhole we render (`fx`, `fy`, `cx`, `cy`, undistorted). A wrapped `measure.py` would report metres in a frame our GPS alignment does not use.
- Their colour path fits exposure and haze, then tells the agent to multiply albedo by a hue ratio (`compare.py` lines 24–29, `light-and-materials.md` lines 27–33). Our QA locks exposure at 0 and checks Base Color with CIEDE2000. Taking their ratio would paint lighting into the material.
- `flatten.py --colour` resamples video pixels onto a wall plane. `light-and-materials.md` line 38 says projecting those pixels onto something flat is acceptable. This repo bans photo-projected and baked textures (`color_mgmt.py` lines 13–14, AGENTS.md). The 1 m grid already measures the wall on the original photo.
- `scan.py` lines 282–285 level the cloud on a floor and rotate the largest wall square to the axes, then `umeyama` (lines 344–347) lays that cloud on their solve. Our cloud is already in the GPS frame. A second similarity, and a rotate-to-axes step, would leave that frame.
- `snapshot.py` diffs two `.blend` dumps so an agent can copy hand edits forward (`SKILL.md` lines 147–148). Our bridge refuses a save that is not this building (`session_guard.py` lines 1–16). The bridge snapshot (`blender_bridge_startup.py` lines 75–93) is the set of `.blend` paths already in the claim folder, so a refused save can be deleted. It is not a mesh hash. Carrying hand edits forward fights the rebuild-from-code rule already written in `docs/research/unrender-review.md` and `docs/research/card-built-shell.md`.
- `render_views.py` cannot run on the CI Blender (4.2.0) because of `compositing_node_group`. Our heavy Blender checks stay on Ubuntu. Adding a second renderer that needs Blender 5.3, Cycles, and a GPU (`kit.use_gpu`) makes CI slower and splits the camera convention.

No new threshold. Their numbers stay theirs: haze threshold 6 and clamp 600 (`fit_look.py` line 16), blur widths as a share of image height (line 20), the 5 degree "WEAK DEPTH" print (`measure.py` lines 13–14 and 36), the 4 px reweight inside `tri` (line 34), flatten's 200 px/m and 0.5 m ticks (`flatten.py` lines 26 and 41–42). The 4 px figure is a robust weight on hand marks. It is not our outline edge gate, and it is not reused.

What we will not take, even as a later spec, from this audit:

- Per-frame exposure, lens haze, or albedo multiplied to match a render.
- Photo pixels resampled into an orthographic texture or a colour source.
- A scan scale invented when no size is given (`scan.py` line 271), a floor-plan image, or a commercial photogrammetry application's camera CSV (`scan.py` `rs_rotation`, lines 337–341).
- Guessed geometry for surfaces the footage does not show. Their skill labels those guesses. We leave them as needs-review.
- A neural novel view (the importer's extra feature).
- An LLM judge. Their compare step is a sheet a person looks at. Our judge stays as it is.

### Script by script

Paths under their `skills/blender-anything/`. "Wrap" means call the file as it stands.

| Script | What it does (their lines) | Our file and lines | Adopt or wrap? |
|---|---|---|---|
| `flatten.py` (46 lines) | Orthographic sample of `f_NNN.jpg` onto a solved surface. Default is a local-contrast grey image so joints are visible (lines 39–40). `--colour` keeps RGB (line 39 is skipped). Ticks every 0.5 m (lines 41–42). `--mark` prints a pixel for a surface coordinate (line 28). Needs `solution.json` via `measure.Scene` (line 26). | `grid.py` lines 24–61 project a 1 m grid onto the original photo with `frame.project`. The photo file is never resampled (`grid.py` lines 10–11). `views.py` `closeup` (lines 150–159) is a perspective camera at eye height 1.6 m, 50 mm, along the wall normal, rendered by `render_cams.py` `setup_rig_camera` (lines 106–122, `cd.type = "PERSP"`). | No. It does not read `frames.json`. The colour mode is a photo mosaic of the wall. The grey mode is a measuring aid for a scale that came from a tile, which is not our GPS scale. |
| `compare.py` (29 lines) | `sheet`: video left, render right, named `f_NNN.jpg` and `r_NNN.png`, resized with Lanczos (lines 17–21). `colour`: linear sRGB means of hand boxes, then `(video/g) / (render/g)` and a brightness ratio (lines 23–29). The printed advice is to multiply albedo by that hue. | `sbs.py` lines 36–65: photo, model on grey, and a 50 % blend, cropped to the subject. `contact_sheet.py` lines 1–8 tile walk and close-up renders. `colour_check.py` lines 55–80: CIEDE2000 between the measured sRGB and the shader, fail above 13 when the median is confident. | No. The sheet is a thinner `sbs.py` (two panels, no tight crop, fixed file names). The colour mode fights `colour_check.py`: it would change Base Color to hide a lighting difference. |
| `fit_look.py` (42 lines) | Median log2 mid-tone ratio per frame, then a non-negative least-squares haze of blurred highlights (lines 16–41). Writes `exposure` in stops and four haze kernels. Input is `r_*.npy` from `render_views.py --raw`. | `color_mgmt.apply_qa_view` forces exposure 0 (lines 85–101). `render_cams.py` line 199 applies it and restores the previous view after the still (lines 198–212). | No. This is the exposure match we already refused. It also cannot run until their raw renderer has run. |
| `measure.py` (72 lines) | Rays through hand marks. `tri` is reweighted ray intersection (lines 30–36). `on` / `at_height` intersect a solved plane (lines 38–46). `radius` assumes a vertical axis (lines 66–69). `sun` is elevation and azimuth from a tip and a shadow (lines 71–72). `scan` walks an `aligned.npz` cloud along the ray (lines 56–64). | `facade_grid.py` lines 62–76: pixel ray from `c2w`, `fx`, `fy`, `cx`, `cy`, hit on the wall plane, metres along `u` and `v`. `street_measure.py` lines 1–6: drone points and those rays, Open3D planes. `structure_card.py` lines 15–19: planes from the cloud that is already in the metric frame. | No. Every query needs their `Scene`. A ray angle under 5 degrees is printed "WEAK DEPTH" (line 36). Our depth for a wall comes from the sparse cloud and from many COLMAP views, and the gate is the pixel edge error on the photo. |
| `scan.py` | `prepare` voxels a PLY, OBJ or LAS, fits planes (`fit_plane` lines 132–136, `planes` lines 139–155), names floor / wall / ceiling, then levels and squares the cloud (lines 282–285). `align` matches walls and runs Umeyama (lines 344–347). One mode reads a commercial app's camera CSV (lines 337–341). | `structure_card.py` already fits planes on the GPS-scaled cloud and does not rotate the building square to the axes. `georef_sparse.py` is the only similarity into the metric frame. | No. A second alignment, an 8 m pretend size (line 271), and a commercial camera export do not fit the drone-only rule. |
| `render_views.py` (26 lines) | Renders objects whose custom properties are `frame`, `res_x`, `res_y`, `exposure` (lines 17–25). Those objects are created by `kit.add_cameras` (lines 309–318): vertical sensor 24 mm, `lens = f / height * 24`, exposure keyframed onto `view_settings`. Cycles samples, GPU via `use_gpu`. `--raw` writes linear `.npy` for `fit_look.py`. Does not save the `.blend` (docstring line 6). | `render_cams.py` lines 79–103: one temporary camera, horizontal sensor 36 mm, `lens = fx * 36 / width`, principal point as shift, OpenCV axes flipped with `diag(1, -1, -1)`, exposure left at 0 by `apply_qa_view`. Default engine is workbench (lines 19 and 157–160), so a QA still does not need a GPU. The bridge runs the same file (`blender_client.py` sends the script; docstring line 6). | No. The file is not standalone: line 11 imports `kit`. Its cameras are not `frames.json` cameras. Turning on their exposure would undo `apply_qa_view`. |
| `snapshot.py` (38 lines) | `snap()` hashes mesh coordinates rounded to 4 decimals (line 20), plus materials, visibility, modifiers, resolution, Cycles samples, view transform, look, camera name, frame range (lines 23–25). `diff` prints added, removed and changed names (lines 28–33). Read-only. | `session_guard.py` lines 1–16 block a save whose file or object names belong to another building. `blender_bridge_startup.py` lines 75–113 record blend paths and delete a foreign write. `mesh_check.py` checks the mesh against the building rules. None of these hash coordinates to replay a hand edit. | No. A coordinate hash is a reasonable idea for a rebuild-and-compare gate, and `card-built-shell.md` already specifies that gate for the shell (1 mm, from our own mesh). Their script does not know claims, versions, or `frames.json`, and its purpose in their skill is to keep hand edits. |

`kit.py` is outside the seven and is pulled in by `render_views.py`. It also builds image textures (`kit.py` `mat`, around line 63) and cloth, fur and cushions. Those are out of scope for this pipeline, and the texture path is the photo-projection ban again.

## 4. Tests

No new test. No known-bad fixture. The skip is the decision, and a test that imports their scripts would be the adoption this note refuses.

Existing checks that already cover the jobs their scripts overlap:

- Camera match: `render_cams.setup_photo_camera` keeps `fx`, `fy`, `cx`, `cy` and the OpenCV-to-Blender axis flip (`render_cams.py` lines 79–103). A render for `sbs.py` stays at scale 1 (docstring lines 12–13).
- Straight-on facades: `views.py --mode closeup` (lines 150–159) and the gate's close-up requirement (`artifact_gate.py` around line 475). The 1 m wall grid is `grid.py`.
- Colour: `colour_check.py` fails a confident material above dE 13 (`colour_check.py` lines 31 and 75–78). Exposure on a QA still is 0 (`color_mgmt.py` lines 100–101). `tests/test_gate_owned.py` asserts `exposure == 0.0` and `gamma == 1.0`.
- Measure: `facade_grid` ray-to-wall metres, `structure_card` planes, `street_measure` on drone points. Thresholds stay the ones already cited in those notes.

If a later note proposes taking any of the seven, it has to fail these cases before it can pass:

- A QA render whose `view_settings.exposure` is not 0.
- A material whose Base Color was multiplied by a video/render hue ratio.
- A wall image written by resampling a photo onto the plane.
- A measurement that reads `solution.json` (`f`, `k1`, centre principal point) instead of `frames.json`.
- A scan transform that rotates the largest wall onto an axis or applies a similarity other than the GPS `model_aligner` result.

Heavy runs: none. Do not run these scripts in Blender on Windows. There is no "Run on Ubuntu" block, because there is nothing to execute.

## Verdict

Skip. Do not open `specs/005-blender-anything-adopt/`. The MIT licence would allow a copy, and their Blender 5.3 claim is real as a statement, but the seven scripts are glued to a hand-marked phone solve, a single focal, known-object scale, and a fitted phone look. Our glue is already the metric COLMAP camera, the GPS frame, exposure 0, and CIEDE2000 on the measured colour. Replacing any piece would make that glue worse.
