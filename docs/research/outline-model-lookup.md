# The re-audit finds the outline-fit model where the pipeline writes it

Status: method chosen
Fix attempts: 0

## 1. Root cause

The re-audit skipped 66 of 69 buildings as "no outline-fit model" (baseline run of 2026-12-14,
table `fix_list_baseline.md` next to the scene's factory logs; inputs described in section 4).
The models exist — `pf_fit.py` writes them to its own
default output directory, and the re-audit looks somewhere else:

```python
# .claude/skills/360-outline-fit/scripts/line_edges.py:965
def find_model(bdir):
    scripts = os.path.join(bdir, "scripts")
    prefer = os.path.join(scripts, "planefit", "model.py")
    if os.path.isfile(prefer):
        return prefer
    found = []
    if os.path.isdir(scripts):
        for root, _dirs, files in os.walk(scripts):
            if "model.py" in files:
                found.append(os.path.join(root, "model.py"))
    return sorted(found)[0] if found else None
```

`find_model` only searches `<building>/scripts/`. The pipeline's own writer does not put the model
there by default:

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:5-6 (usage)
    pf_fit.py --model wiki/b01/scripts/planefit/model.py --frames raw/frames.json --points raw/reconstruction/points.ply
              --out-dir work/planefit/b01 [--overlay-dir wiki/b01/qa] [--ground ground.json]
```

Measured on the reference scene: 66 buildings have `model.py` only in
`<scene>/work/planefit/<ID>/model.py`; 3 have it in the building folder; 5 have none anywhere.
The same asymmetry exists one level down: `find_params` (line 987) and `find_metrics_names`
(line 1019) already look in `root/work/planefit/<bid>/`, but they match `<bid>` case-sensitively
while the scene keeps lowercase building folders (`e02b`) and upper-case planefit folders
(`E02b`), so the params/metrics lookup misses too. Inferred: fixing only `find_model` would leave
the audit without params for those buildings.

## 2. Prior art

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| pf_fit.py (this repo) | [scripts/pf_fit.py](../../.claude/skills/360-outline-fit/scripts/pf_fit.py) | MIT (`LICENSE`, "MIT License Copyright (c) 2026 360-to-mesh-skills contributors") | The writer: `--out-dir work/planefit/<ID>` holds params.json, metrics.json, model.py. | The rule that a reader resolves an artifact at the writer's own default location, not at a second guess. No code copied. |
| COLMAP | https://github.com/colmap/colmap | BSD-3-Clause (`LICENSE`, "The COLMAP library is licensed under the new BSD license") | Fixed workspace layout (`sparse/`, `dense/`, `images/` under one workspace root); every tool resolves paths against it. | One documented resolution order per artifact, shared by all readers. No code copied. |
| OpenMVG | https://github.com/openMVG/openMVG | MPL-2.0 (`LICENSE`, "Mozilla Public License Version 2.0") | Project-directory convention: `project.json` plus fixed subfolders every tool reads. | Case-insensitive folder matching where the folder name comes from two writers with different casing. No code copied. |
| nerfstudio | https://github.com/nerfstudio-project/nerfstudio | Apache-2.0 (`LICENSE`, "Apache License Version 2.0, January 2004") | One config-driven `out_dir` that writers and readers share. | No per-building path lists: the search is derived from the scene layout, never hardcoded. No code copied. |

## 3. Method

- `find_model` gets one documented search order: (1) `<building>/scripts/planefit/model.py` — the
  skill's own layout, unchanged; (2) `<scene_root>/work/planefit/<ID>/model.py` — where `pf_fit.py`
  writes by default, `<ID>` matched case-insensitively against the building folder name;
  (3) any `model.py` under `<building>/scripts` — the existing walk, unchanged.
- `find_params` and `find_metrics_names` resolve the planefit folder through the same
  case-insensitive match. `find_frames` is deliberately not extended: `work/planefit/<ID>/frames.json`
  is pf_fit's frame-selection list (frame/size/vis/sharp/az/el/dist), not a camera frame file;
  accepting it would crash `load_frames` and demote buildings to judge_fail. Buildings without
  solved cameras stay "no solved cameras" infra, which is honest.
- Why this beats the alternatives: a per-building path list (rejected — the task forbids it and it
  rots); searching `work/` recursively for any model.py (rejected — it would pick another building's
  fit when folder casing differs); changing `find_frames` (rejected — wrong file format, see above).
- Thresholds: none. This is a path-resolution fix; the order comes from the writer's own default
  (prior art 1) and the existing skill layout.
- What it will not handle: buildings whose model exists nowhere (5 in the reference scene) stay
  "no outline-fit model"; scenes where the planefit folder name shares neither case nor stem with
  the building folder need a rename, not a code path.

## 4. Tests

Written as general rules, never as one building, file or machine.

Known-good (must pass):
- a model in `<building>/scripts/planefit/` is still found first when both locations exist;
- a model only under `<building>/scripts/` (any depth) is still found;
- params/metrics next to a found model are still used.

Known-bad (real failures, must fail):
- a building whose model exists only in `<scene>/work/planefit/<ID>/` with different casing must be
  found, not skipped as "no outline-fit model" (the 66-row baseline failure);
- a lowercase building folder with an upper-case planefit folder must resolve params.json there.

Heavy run (not in CI): the check-only re-audit over the reference scene, compared against
`fix_list_baseline.md` (66 "no outline-fit model" rows must become real verdicts or honest
"no solved cameras" infra rows).