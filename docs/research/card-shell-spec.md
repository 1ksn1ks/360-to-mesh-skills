# Implementation spec: card-built shells, Open3D planes, external fallback

For Grok (implements) and Qwen on the Ubuntu PC (tests). Research and reasons are in three notes:
[plane-detection-open3d.md](plane-detection-open3d.md) (part A), [card-built-shell.md](card-built-shell.md) (part B) and [kit-null-fallback.md](kit-null-fallback.md) (part C). Line numbers are at main f064657.

## Ground rules

- Branch `card-shell-impl` from main after these docs are merged. One pull request per part, in the order A → B → C. Each must be green in CI before the next starts.
- Every PR edits its note's `Status:` line ("implemented in <commit>"). That satisfies the research-first CI gate (`.github/scripts/research_first.py`).
- **Do not edit** `kit_checkers.py`, `roof_kit.py`, `artifact_gate.py` or `mesh_check.py`; another agent works on them (branch `support-contact`). Everything below goes around them.
- Universal rules only. No building id, file name or place in code or tests.
- No GPL code in the repo. External tools are found at run time from config; the repo never downloads them.
- Append one row per PR to `docs/SETTINGS_AND_EXPERIMENTS_LOG.md`, and update the current-settings table where a default changes (`gate.card_check`, `ext_order`).

## Part A: Open3D plane finding

| File | Change |
|---|---|
| `requirements.txt` | Add `open3d>=0.18  # plane finding (structure_card, room_planes); 0.20.0 has cp310-cp314 wheels`. |
| `.claude/skills/360-outline-fit/scripts/planes_o3d.py` (new) | `require_open3d()`: import, or `SystemExit(2)` with "pip install open3d". `noise_sigma(X, k=20)`: median √λ_min of the k-NN covariance. `detect(X, mode)` → list of `{"n", "d", "idx", "sigma", "band"}`, where `idx` is an int64 index into `X`; it does note A §3 steps 1–9 exactly. Constants `ROOF = dict(voxel=0.1, r_max=1.2, min_edge=1.0, eps=1.0, up=(0,0,1))` and `ROOM = dict(voxel=0.02, r_max=0.25, min_edge=0.3, eps=None, up=None)`, each with a one-line source comment (note A, threshold table). The Open3D calls are `voxel_down_sample`, `remove_statistical_outlier(20, 2.0)`, `estimate_normals(KDTreeSearchParamHybrid(r, 30))`, `orient_normals_to_align_with_direction`, `detect_planar_patches(60, 75, 0.75, min_edge, 0, KDTreeSearchParamKNN(30))`, `OrientedBoundingBox(center, R, extent)` and `get_point_indices_within_bounding_box`, then `cluster_dbscan(eps, 3)`. |
| `360-outline-fit/scripts/structure_card.py` | Delete `cell_normals`, `with_normal`, `ransac_planes`, `grid_components`. Add `roof_planes(R, o)`: `planes_o3d.detect(R, "roof")` → drop tilt > `max_slope_deg` → `[n, d, idx, band]` → `drop_under` → `absorb_on_larger`. Line 670 becomes `planes = merge_coplanar(R, roof_planes(R, o), o)`. Every `for n, d, idx in planes` unpack takes 4 items (`label_grid`, `drop_under`, `ridge_pairs`/`ridge_ok`, `merge_coplanar`, `build_card`). `absorb_on_larger` uses `planes[j][3]` (band) where it used `o["ransac_thr"]` (`:283`). `merge_coplanar` keeps `max(band_a, band_b)`. Remove `ransac_thr`, `ransac_iter`, `normal_deg`, `normal_rms` from `DEFAULTS`; `seed` stays, unused, so `--seed` still parses. Add `card["timing_s"]`. Rewrite docstring step 4. |
| `360-interior/scripts/room_planes.py` | `ransac_planes` → `planes_from_o3d(pts)` using `planes_o3d.detect(pts, "room")`, returning the existing dicts. Import with `sys.path.insert(0, <skills>/360-outline-fit/scripts)`. `--iterations` and `--seed` are accepted and print "no effect (Open3D)". `--thresh` still sets the merge offset. Update the docstring (lines 7–8). |
| `tests/test_structure_card.py` | Add `test_noise_sweep` (note A, G2), `test_known_bad_noise_above_fixed_limit_finds_planes` (B1), `test_deterministic` (G4) and `test_missing_open3d_exits_2` (G5, via a monkeypatched import). Add the B4 assertion (overhang within 0.1 m) to `test_gable_numbers`. Do not change existing tolerances. |
| `tests/test_scene_classify.py` | `test_room_shapes`: add the synthetic room with σ = 0.02 m. The polygon must close, with area within 2 %. |
| `tests/known_bad/README.md` | Index rows for note A B1–B4. |
| Docs | `360-outline-fit/references/structure-card.md` step 3. `360-interior/SKILL.md` line 50. `360-outline-fit/SKILL.md`: list `planes_o3d.py`. New settings-log row: Open3D adopted; corrects the row 66 note "no wheel for 3.14". |

CI needs no workflow change: both jobs already `pip install -r requirements.txt`. If a job runs Python 3.14 and the install fails, that is the signal; do not pin around it silently.

## Part B: shell from the card

| File | Change |
|---|---|
| `360-outline-fit/scripts/card_model.py` (new, numpy) | `kit_geometry(kind, p) -> (faces, edges)` for `gable`, `hip`, `shed` (= outshot), `flat`, with **the same vertices** as `roof_kit.gable_house`, `lean_to_house` and `flat_house`, including the flat parapet and coping defaults `from_card` uses (parapet 0.6 m). Face and edge names and groups follow `examples/.../planefit/model.py`. `params_from_card(card, ground)` → `PARAMS`: names `v{k}_yaw ox oy hu hv ze pt ov og rt`, shared `pt_g{n}` for the card's symmetry groups, bounds from `card_check.DEFAULTS` (note B §3.2; import it, do not copy numbers). `to_card(card, P)` → a card copy whose params are the fitted values. `build(P)`, `pose(P)` (identity). `load_extra(path)`: imports `model_extra.py` and raises if it defines `PARAMS`, `build`, `pose`, `PRIORS` or `ASYMMETRIC`. `mesh_model(obj_path)` → a module-like object for `pf_fit --eval-only` on any OBJ (part C). |
| `360-outline-fit/scripts/card_to_model.py` (new, CLI) | `--card --ground --out model.py` writes the generated model (template below) and `model_init.json`. Refuses a card that is not approved, and any `kit: null` part that has no external or manual source. `--check params.json`: the `card_check` tolerances on the fitted numbers (ridge height included); exit 1 sends the card to review. `--verify model.py`: the header sha256 matches the regenerated text, else exit 1. |
| `360-staged-modelling/scripts/card_build.py` (new, bpy) | `build_shell(card, params=None, terrain=None, collection=None)`: `card_model.to_card`, then `roof_kit.from_card`, then `stamp()`. `stamp(ob, **props)`. `mesh_sha(ob)`: sha256 of the base-mesh coordinates rounded to 1e-4 m, plus the face lists and `matrix_world` rounded the same way. `rebuild_compare(card, objs, params, bdir) -> [failures]`: P2–P4 of note B. `import_external(card, pid, obj_path)`: part C. Pass `terrain` only when `roof_kit.from_card` accepts it (`inspect.signature`), so this file works before and after `support-contact` merges. |
| `360-staged-modelling/scripts/card_check.py` | Add provenance P1–P5 (note B §3.5). `check_card` gets an optional `provenance` list (failures computed in `main()` with bpy through `card_build.rebuild_compare`), so the pure function stays testable without Blender. P5 uses the existing `roof_logic.Part.role`. A part may only be named in `passed objects` when both the size checks and provenance pass. Add `--no-provenance` for old buildings in `regress.py` runs only; the gate never passes it. |
| `360-outline-fit/scripts/structure_card.py` | `--approve-manual PID --by NAME`: sets `parts[i].manual = {by, at}` on a kit-null part. It is refused while that part has an external result in `wiki/<id>/ext/`. |
| `360-build-factory/scripts/stage_sessions.py` | A stage may have `"code": "card_shell"` instead of an agent. `run_building` calls `run_code(stage)` for it, with one attempt and no retries. Failure → `{"status": "held", "failures": ["card-fit: ..."]}`. The default `shell` stage becomes code: `card_to_model` → `pf_fit` (every frame must pass) → `card_to_model --check` → Blender `card_build.build_shell` → `save_new`. The checks stay `fit, mesh, card:shell, edges`. The `infill` goal adds "cut openings with Boolean DIFFERENCE on the stamped walls"; the `roof` goal becomes "caps, trim, tiles or sheets on the card's slab; never replace the slab". |
| `360-build-factory/scripts/factory_runner.py` | Hold reason `card-fit` → queue `NEEDS_REVIEW card-fit`. Pass `--card-check off` for rows whose `scene_type` is `interior`. |
| `360-build-factory/templates/factory.config.json` | `gate.card_check`: `"require"` (was `auto`), with `_card_check` text updated. |
| `tests/test_card_shell.py` (new) | No-Blender: note B G1, and B4 (`--verify`). With `--blender`: G2, G3, G4 and B1–B3, plus the stale-card unit case. Each known-bad case is named `test_known_bad_<rule>`. |
| `.github/workflows/ci.yml` | Run `python tests/test_card_shell.py` in the no-Blender job, and `python tests/test_card_shell.py --blender "$BLENDER"` in the Blender job, next to the existing `test_structure_card.py` steps. |
| `examples/synthetic_scene/run_example.py` | `--from-card`: card → `card_to_model` → `pf_fit` instead of the hand-written model (note B G5; run on Ubuntu). |
| Docs | AGENTS.md line 35 (shell is code; P1–P5; the LLM does openings, colours and details). `360-staged-modelling/SKILL.md` stages 1–3 and the "Structure card" paragraph. `360-outline-fit/SKILL.md` §1b/§4 and `references/model-format.md` (a "Generated models" section; `model_extra.py`). `360-build-factory/SKILL.md` (card_check `require`, the code shell stage). `tests/known_bad/README.md` rows. |

Generated `model.py` template (the only content `card_to_model.py` writes):

```python
"""GENERATED by card_to_model.py from <rel path>/structure.json - do not edit (card_to_model.py --verify).
card sha256 <hex>   ground <rel path>/ground.json   generator <git blob of card_model.py>
Masks for trees, ivy or neighbours go in model_extra.py next to this file (see model-format.md)."""
import os, sys
sys.path.insert(0, <abs path of 360-outline-fit/scripts>)
from card_model import build, pose, part_of, load_init, load_extra   # noqa: E402,F401
_HERE = os.path.dirname(os.path.abspath(__file__))
PARAMS, GROUP_W, NO_SCORE_GROUPS, SIL_Z0 = load_init(os.path.join(_HERE, "model_init.json"))
globals().update(load_extra(os.path.join(_HERE, "model_extra.py")))
```

## Part C: kit-null fallback and the comparison

| File | Change |
|---|---|
| `360-outline-fit/scripts/structure_card.py` | `region` on kit-null parts (note C §3.1): `hull_xy`, `planes`, `z`, `simple`. |
| `360-outline-fit/scripts/ext_recon.py` (new, CPU) | Note C §3.2. `--list-tools` prints each configured tool with its version or `not-installed` (exit 0). Writes the inputs with `laspy` (roofer) and plain PLY/OBJ writers. The tool command comes from config, and the tool is checked with `version_cmd`. Records `{tool, version, cmd, sha256, seconds, status}` with status `ok` / `not-installed` / `timeout` / `error` / `not-closed`. Converts CityJSON to OBJ with `cjio`, imported only when roofer is used. City3D: copy the PLY into `<city3d>/data/building_instances/`, run `CLI_Example_2`, collect `<pid>_ReconstructedModel.obj`, one job at a time (a lock file under the City3D folder). `laspy` and `cjio` are optional: imported inside the roofer branch, with an exit message if missing. |
| `360-staged-modelling/scripts/card_build.py` | `import_external`: weld 1 mm, closed 2-manifold or reject, bisect at the lowest roof-face z into `_walls` and `_roof` (both capped), stamp `card_role=external, card_part, ext_tool, ext_sha, mesh_sha`. Skeleton (S) is built here too, through `bpypolyskel` when the path in config imports. |
| `360-build-factory/templates/factory.config.json` | `"ext_reconstructors"`: one block per tool, `{cmd, version_cmd, licence: "GPL-3.0, installed separately", timeout_s: 600}`, with placeholders `{cloud} {footprint} {out} {lambda}` and tool paths from environment variables (`ROOFER`, `CITY3D_DIR`, `KSR_BIN`, `BPYPOLYSKEL_DIR`). `"ext_order": []` until the comparison sets it. |
| `360-build-factory/scripts/stage_sessions.py` | In the code shell stage: for each kit-null part without `manual`, try `ext_order` in turn. The first `ok` result is imported. If there is none, hold the building with `card-null`. |
| `360-scene-merge/scripts/compare_shells.py` (new) | Note C §3.5. `--scene --cloud --align --frames --blender --methods M0,M1,R,C,P,K0.5,K0.7,K0.8,K0.9,S --labels card_labels.json --out compare.json --md compare.md [--dry-run]`. It reuses `pf_fit.py --eval-only`, `splat_check.py`, `mesh_check`/`roof_logic` (and `support.check_mesh` when importable) and `line_edges.py` as subprocesses, never re-implemented. It prints D1–D3 at the end with the proposed `ext_order`. |
| `tests/test_ext_recon.py` (new) | Note C G1, G2, G4, B1 (no Blender). G3 goes in `test_card_shell.py --blender`. Add to `ci.yml`. |
| Docs | `360-outline-fit/references/structure-card.md` (`region`, `manual`). `360-build-factory/SKILL.md` (the `ext_reconstructors` / `ext_order` config). Note C gets a "Results" section with `compare.md` once Qwen has run it. |

## Run on Ubuntu

Paste as is. Set the variables at the top. Logs go to `/tmp/cs_*.txt`. Each step ends with its pass rule.

```bash
# ---- 0. setup (once per part)
export REPO="${REPO:-$HOME/360-to-mesh-skills}" SCENE="${SCENE:?reference scene folder}" \
       CLOUD="${CLOUD:?dense cloud or splat .ply}" ALIGN="${ALIGN:-}" BLENDER="${BLENDER:-$(command -v blender)}" \
       MODEL="${MODEL:?merged village .glb}" FRAMES="${FRAMES:?frames.json of the scene}"
cd "$REPO" && git fetch origin && git checkout card-shell-impl && git pull --ff-only
PY=$(command -v python3.12 || command -v python3)          # PolyFit wheels stop at cp313
$PY -m venv ~/venvs/cardshell && . ~/venvs/cardshell/bin/activate && pip install -U pip && pip install -r requirements.txt
python -c "import open3d as o3d; print('open3d', o3d.__version__)"   # pass: 0.18 or newer

# ---- U1 (part A): plane finding, unit + noise sweep + known-bad
OMP_NUM_THREADS=1 python tests/test_structure_card.py 2>&1 | tee /tmp/cs_u1_card.txt
python tests/test_scene_classify.py 2>&1 | tee /tmp/cs_u1_room.txt
# pass: both exit 0; test_known_bad_noise_above_fixed_limit_finds_planes and test_noise_sweep are listed as passed

# ---- U2 (part A): old vs new cards on the labelled buildings (old = main before part A)
git worktree add -f /tmp/card_old f064657 2>/dev/null || true
for v in old new; do
  R=$([ $v = old ] && echo /tmp/card_old || echo "$REPO")
  ( cd "$R" && python .claude/skills/360-scene-merge/scripts/regress.py --model "$MODEL" --cloud "$CLOUD" \
      ${ALIGN:+--align "$ALIGN"} --blender "$BLENDER" --cards-dir /tmp/cs_u2_$v --out /tmp/cs_u2_$v.json --md /tmp/cs_u2_$v.md )
done
python - "$SCENE/card_labels.json" <<'EOF' | tee /tmp/cs_u2_diff.txt
import json, sys, glob, os
from collections import Counter
lab = json.load(open(sys.argv[1])) if os.path.exists(sys.argv[1]) else {}
def kits(d):
    out = {}
    for f in glob.glob(d + "/*.json"):
        c = json.load(open(f)); out[c["id"]] = (sorted(p["kit"] or "null" for p in c["parts"]), len(c["needs_review"]), c.get("timing_s"))
    return out
old, new = kits("/tmp/cs_u2_old"), kits("/tmp/cs_u2_new")
right = {"old": 0, "new": 0}; wrong_new = []
for i in sorted(set(old) | set(new)):
    o, n, want = old.get(i), new.get(i), sorted(lab.get(i, []))
    for k, v in (("old", o), ("new", n)):
        if want and v and v[0] == want: right[k] += 1
    if want and n and Counter(k for k in n[0] if k != "null") - Counter(want): wrong_new.append(i)   # a kit the label lacks
    print(i, "old", o, "new", n, "label", want or "-")
print("right kits", right, "wrong kits (new)", wrong_new)
print("PASS" if not wrong_new and right["new"] >= right["old"] else "FAIL")
EOF
# pass: last line PASS (no wrong kit; right kits not fewer than before); compare median timing_s old vs new by eye.
# card_labels.json = {id: [kit, ...]} written by a person from the photos BEFORE this run; without it only the diff prints.

# ---- U3 (part B): Blender tests
python tests/test_card_shell.py --blender "$BLENDER" 2>&1 | tee /tmp/cs_u3.txt
python tests/test_structure_card.py --blender "$BLENDER" 2>&1 | tee -a /tmp/cs_u3.txt
# pass: both exit 0; every test_known_bad_* listed as passed

# ---- U4 (part B): synthetic scene from the card
python examples/synthetic_scene/run_example.py --blender "$BLENDER" --from-card 2>&1 | tee /tmp/cs_u4.txt
# pass: exit 0, every frame PASS (edge <= 4 px and IoU >= 0.9), as with the hand-written example model

# ---- U5 (part C): install the external tools OUTSIDE the repo (GPL, separate installs)
mkdir -p ~/opt && cd ~/opt
curl -fsSL https://raw.githubusercontent.com/3DBAG/roofer/refs/heads/main/distribution/install.sh | ROOFER_VERSION=1.0.0 sh
export ROOFER=$HOME/.local/bin/roofer && "$ROOFER" --version
pip install laspy cjio
sudo apt-get install -y build-essential cmake libcgal-dev libopencv-dev libboost-all-dev libeigen3-dev libgmp-dev libmpfr-dev
git clone --depth 1 https://github.com/tudelft3d/City3D ~/opt/City3D
cmake -S ~/opt/City3D -B ~/opt/City3D/build -DCMAKE_BUILD_TYPE=Release && cmake --build ~/opt/City3D/build -j"$(nproc)"
export CITY3D_DIR=~/opt/City3D                     # no Gurobi installed: City3D uses SCIP
V=$(python -c "import sys; print(f'cp{sys.version_info[0]}{sys.version_info[1]}')")
pip install "https://github.com/LiangliangNan/PolyFit/releases/download/v1.6.0/polyfit-1.6.0-$V-$V-linux_x86_64.whl"
python -c "import PyPolyFit" && echo polyfit ok    # NOT 'pip install polyfit' (an unrelated PyPI package)
curl -LO https://github.com/CGAL/cgal/releases/download/v6.2.1/CGAL-6.2.1.tar.xz && tar xf CGAL-6.2.1.tar.xz
cmake -S CGAL-6.2.1/examples/Kinetic_surface_reconstruction -B ksr-build -DCMAKE_BUILD_TYPE=Release -DCGAL_DIR=$HOME/opt/CGAL-6.2.1
cmake --build ksr-build --target ksr_parameters -j"$(nproc)" && export KSR_BIN=~/opt/ksr-build/ksr_parameters
git clone --depth 1 https://github.com/prochitecture/bpypolyskel ~/opt/bpypolyskel && export BPYPOLYSKEL_DIR=~/opt/bpypolyskel
cd "$REPO" && python .claude/skills/360-outline-fit/scripts/ext_recon.py --list-tools | tee /tmp/cs_u5.txt
# pass: every tool reports a version; any that fails to build is recorded as not-installed in the comparison, not fixed by hand

# ---- U6 (part C): the comparison
python .claude/skills/360-scene-merge/scripts/compare_shells.py --scene "$SCENE" --cloud "$CLOUD" ${ALIGN:+--align "$ALIGN"} \
   --frames "$FRAMES" --blender "$BLENDER" --labels "$SCENE/card_labels.json" \
   --methods M0,M1,R,C,P,K0.5,K0.7,K0.8,K0.9,S --out /tmp/cs_compare.json --md /tmp/cs_compare.md 2>&1 | tee /tmp/cs_u6.txt
tail -20 /tmp/cs_u6.txt
# pass: every (building, method) cell is filled or carries a status; D1, D2, D3 are printed with their verdicts;
# copy compare.md + the D1 ext_order into kit-null-fallback.md "Results" and the settings log, then set ext_order.
```
