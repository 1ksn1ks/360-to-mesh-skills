# Fallback for shapes the kit cannot express: external reconstructors, compared on Ubuntu

Status: method chosen, spec only (Grok implements, Qwen runs the comparison on Ubuntu). Implementation spec: [card-shell-spec.md](card-shell-spec.md), part C.
Fix attempts: 0.

Line numbers are at main f064657.

## 1. Root cause

**Seen.**
- Settings log 74: of the reference village's 9 labelled buildings, six cards came back flagged for review, so the kit could not build them unreviewed:
  - two gables whose ridge the cloud missed came back as opposed sheds;
  - three thinly covered roofs explained 44 %, 13 % and 6 % of the roof points;
  - a stepped flat block explained 33 %.
- The L-plan fixture is `kit: null` by design.
- The village church (apse, tower, sacristy) is not a kit shape at all. Built by hand, it took many sessions.

**Cause.** The card turns any shape outside five kits into `null`, and the only path after that is a person or the LLM modelling by hand:

```python
# 360-outline-fit/scripts/structure_card.py:533-547
    elif len(sloped) != len(group):
        why = "flat and sloped planes in one volume"
    elif "valley" in types:
        why = "valley: L/T plan or crossing roofs (not a kit shape)"
    ...
    else:
        why = f"{len(group)} planes with edges {types}: not a kit shape"
# 360-staged-modelling/scripts/roof_kit.py:264-265  from_card skips the part
        else:
            skipped.append(p["id"])
# roof_kit.py:18-20  "For those, an external straight-skeleton add-on (bpypolyskel ...) or hand modelling"
# 360-staged-modelling/scripts/card_check.py:90-92  a null part is a note, never checked
        if not kit:
            notes.append(f"{pid}: needs review (...), not checked")
```

[card-built-shell.md](card-built-shell.md) removes hand-built shells. Kit-null parts then need either a reconstructor that works from the cloud, or a person.

A null part also has no footprint in the card: `params` is `{}` (`structure_card.py:553-556`). So an external tool would not know where the part is.

## 2. Prior art

Every candidate is GPL-3.0, so each is a separate install, never copied into this MIT repo. Licences were read from each project's own file on 2026-12-14.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| roofer (3DBAG; Peters, Dukai, Vitalis, van Liempt, Stoter, *Automated 3D reconstruction of LoD2 and LoD1 models for all 10 million buildings of the Netherlands*, PE&RS 88(3), 2022) | https://github.com/3DBAG/roofer (release v1.0.0) | GPL-3.0 (`LICENSE`) | `roofer cloud.las footprints.gpkg outdir` writes LoD1.2, 1.3 and 2.2 buildings as CityJSONSeq. Footprint + point cloud. Binary releases and an install script; C++ with Python bindings. | Candidate R. Production-proven at scale. Takes a footprint, which we have from the card region. |
| City3D (Huang, Stoter, Peters, Nan, *City3D: Large-scale building reconstruction from airborne LiDAR point clouds*, Remote Sensing 14(9):2254, 2022) | https://github.com/tudelft3d/City3D | GPL-3.0 (`LICENSE`; README: "version 3 of the License or (at your option) any later") | PolyFit for buildings. Vertical walls are inferred from the roof, so sparse walls are fine. `CLI_Example_1`: cloud + footprint (OBJ or GeoJSON). `CLI_Example_2`: cloud only, footprint generated. Needs CGAL ≥ 5.4 and OpenCV; solver SCIP (bundled). | Candidate C. Gurobi is optional and needs a licence ("free for academic use") → out by our rule; SCIP only. |
| PolyFit (Nan & Wonka, *PolyFit: Polygonal surface reconstruction from point clouds*, ICCV 2017) | https://github.com/LiangliangNan/PolyFit (release v1.6.0) | GPL-3.0 (`LICENSE`) | Picks faces from the pairwise intersections of given planes with an integer program. It needs segmented planes as input. Python bindings come as wheels from the GitHub release. Solvers HiGHS and SCIP, no licence needed. | Candidate P, fed with the planes from [plane-detection-open3d.md](plane-detection-open3d.md). **Do not `pip install polyfit` from PyPI**: that is an unrelated MIT package. Gurobi is not used. |
| CGAL Kinetic Surface Reconstruction (Bauchet & Lafarge, *Kinetic Shape Reconstruction*, ACM TOG 39(5), 2020) | https://github.com/CGAL/cgal (`Kinetic_surface_reconstruction/`, release v6.2.1) | `SPDX-License-Identifier: GPL-3.0-or-later OR LicenseRef-Commercial` (header of `Kinetic_surface_reconstruction_3.h`); `Installation/LICENSE`: GPL or LGPL per file | Kinetic space partition plus min-cut, robust to missing data. The `ksr_parameters` example is a CLI (`-data -dist -angle -minp -regparallel -regcoplanar -regorthogonal -regsymmetric -lambda -ground`). The `ksr_building` example runs λ ∈ {0.5, 0.7, 0.8, 0.9}. Needs CGAL ≥ 6.0, so Ubuntu's `libcgal-dev` 5.6 is too old: use the release tarball. | Candidate K, with CGAL's own four λ values as four variants. |
| bpypolyskel | https://github.com/prochitecture/bpypolyskel | GPL-3.0 (`LICENSE`) | Straight-skeleton hipped roof over any simple footprint polygon, one pitch, inside Blender. Already named in `roof_kit.py:18-20`. | Candidate S, for L/T/U plans with one pitch (the common kit-null case). Hipped ends only. |
| SCIP; HiGHS | https://github.com/scipopt/scip ; https://github.com/ERGO-Code/HiGHS | SCIP: Apache-2.0 (`LICENSE`); HiGHS: MIT (`LICENSE.txt`) | The free solvers inside City3D and PolyFit. | Confirms that C and P run without any paid solver. |
| cjio; laspy | https://github.com/cityjson/cjio ; https://github.com/laspy/laspy | cjio: MIT (`LICENSE`); laspy: BSD-2-Clause (`LICENSE.txt`) | CityJSON → OBJ export; writing LAS files. | Input and output adapters for roofer. Optional dependencies, installed only where roofer is. |

Also read: the PyPI package named `roofer` (0.0.2, franckinux) is unrelated. Use 3DBAG's release.

No code was copied.

## 3. Method

1. **Give a null part a footprint.** `structure_card.py` adds `region` to every `kit: null` part:
   - `hull_xy`: the outline of the union of its planes' occupied 0.5 m cells, traced with `cv2.findContours` and simplified with `cv2.approxPolyDP` at ε = one cell;
   - `planes`: its plane ids;
   - `z`: its z range.

   OpenCV is already a dependency. A region whose outline is not one simple polygon (a hole, or two pieces) gets `region.simple = false`, and only City3D's footprint-free mode or a person can take it.
2. **One adapter per tool.** New `360-outline-fit/scripts/ext_recon.py` (CPU, no bpy):
   - Command: `ext_recon.py --card structure.json --cloud CLOUD [--align A] --part PID --tool roofer|city3d|polyfit|ksr[:lambda]|skeleton --out wiki/<id>/ext/`.
   - It crops the part's points (`structure_card.crop_cloud` on the region polygon + 1 m pad) and writes the tool's input format: LAS + GeoJSON footprint for roofer, PLY + OBJ footprint for City3D, PLY with normals + planes for PolyFit and KSR.
   - It runs the tool from the command template in `factory.config.json` → `ext_reconstructors`, with a timeout (default 600 s).
   - It writes `<pid>.<tool>.obj` and `<pid>.<tool>.json`: `{tool, version, cmd, sha256, seconds, status}`.
   - A tool counts as installed when its `version_cmd` exits 0. Nothing is vendored or downloaded by the repo.
   - Skeleton (S) runs inside Blender with the region polygon and the card's mean pitch of the part's planes.
3. **Import.** In `card_build.py` (Blender), `import_external(card, pid, obj_path)`:
   - Weld vertices within 1 mm, then require a closed 2-manifold. A mesh that is not closed and manifold is rejected; it is never repaired by hand.
   - Bisect at the lowest roof-face height into `<id>_<pid>_walls` and `<id>_<pid>_roof`, both closed (cap the cut).
   - Stamp both: `card_role=external`, `card_part`, `ext_tool`, `ext_sha` (sha256 of the OBJ file), `mesh_sha`.
   - Provenance P1–P5 of [card-built-shell.md](card-built-shell.md) apply. For P3, "rebuild" means re-import and re-bisect the same file.
4. **Which tool runs** is the config list `ext_order`, written once from the comparison below, never per building. The first installed tool in the list whose output is closed is used. An empty list, or no installed tool, means the part stays `needs-review` and the factory holds the building, as today.
5. **Comparison run (Ubuntu, once, before `ext_order` is set).** New `360-scene-merge/scripts/compare_shells.py`.
   - **Buildings:** every building of the reference test set with a card (pending cards allowed for the run), split by card into *kit* (all parts have a kit) and *null* (at least one null part), plus the church.
   - **Methods** (all on the same crop):
     - M0: the building's current newest `.blend` (the LLM-built baseline);
     - M1: the new kit path ([card-built-shell.md](card-built-shell.md), shell only, no details);
     - R: roofer LoD2.2;
     - C: City3D;
     - P: PolyFit;
     - K0.5, K0.7, K0.8, K0.9: KSR at CGAL's four λ;
     - S: skeleton, null parts only.

     External tools run on whole buildings, kit buildings included, so the kit is tested against them too.
   - **Scores** per (building, method), all with existing tools:
     - **fit:** `pf_fit.py --eval-only` through a mesh adapter model (`card_model.mesh_model(obj)`: faces from the mesh; edges = boundary edges and creases over 25°, grouped by direction; one pinned dummy parameter). Frames passing (edge ≤ 4 px and IoU ≥ 0.9), median edge px, median IoU.
     - **splat:** `splat_check.py sample` then `check`: median distance, offset, flagged parts.
     - **wall check:** `support.check_mesh` (gap/overlap and photo-silhouette coverage) once `support-contact` is merged; until then `mesh_check` closed, nm and `roof_logic` FAIL counts.
     - **edge overlays:** `line_edges.py` unexplained-line count, and the critic sheet saved for a person to look at.
     - **cost:** seconds and triangles.
   - **Usable** (fixed before the run): every fit frame passes (the AGENTS.md outline bar), `splat_check` does not flag the building, and the mesh is closed with nm 0.
   - **Decisions,** written before the run:
     - D1. `ext_order` = the external methods ranked by the number of *null* buildings where they are usable; ties by median edge px, then seconds. A method usable on no null building is left out. The KSR λ with the most usable buildings is the only KSR entry, so λ is chosen on the test set by the rule, not tuned per building.
     - D2. On *kit* buildings, M1 must be usable on at least as many buildings as any external method. If an external method wins there, that is a finding for a new research note, never an automatic switch.
     - D3. M1 must be usable on at least as many buildings as M0. The new path must not lose buildings.
   - **Output:** `compare.json` and `compare.md` (one row per building, one column block per method), committed to the research note's results section by whoever runs it.

**Why this beats the alternatives:**
- **Hand modelling.** Change B removes it for shells, and it was the source of the failures.
- **Growing the kit (L/T/U shapes in `roof_kit`).** That is more home-made code for what roofer, City3D and the straight skeleton already do. AGENTS.md says to prefer thin glue around existing tools.
- **Picking one tool now, without data.** The reviews disagree on which is best for noisy drone clouds. The run settles it on our own buildings.

**Thresholds:**
- **Usable:** the existing outline bar (edge ≤ 4 px, IoU ≥ 0.9, every frame; AGENTS.md) and `splat_check`'s own limits (settings log 59/79). No new number.
- **1 mm weld:** the same float32 reasoning as the provenance check.
- **600 s timeout:** a guard, not a score. A timeout is recorded as `status=timeout` and counts as not usable.
- **25° crease for the mesh adapter:** the critic's own rule (`model-format.md`, "every crease steeper than about 25°").
- **ε = one cell (0.5 m) for the region outline:** the card's grid resolution. A finer outline would only trace grid steps.

**What it will not handle:**
- **No overhangs or details.** LoD2 output has no eave overhangs, so `roof_logic`'s eave rule may fail every external roof. The comparison reports this per tool. If it is universal, a follow-up note decides on a rule (for example, `logic_exempt` "eave" stamped on all external roofs with that reason). It is never decided per building.
- **Coordinates.** roofer expects projected metric coordinates. The local metric frame is passed with no CRS, or with the same placeholder CRS on both inputs. If roofer refuses this, the comparison records `status=error` and the next note handles it.
- **City3D's CLIs** read a data folder compiled into the binary (`CLI_Example_2/main.cpp:37`). The adapter copies the part's PLY into that folder and runs one City3D job at a time. It is not parallel-safe.
- **Skeleton** gives hipped ends only. A gabled L-plan comes out hipped and should fail the fit at the gable ends; that is the intended signal.
- **Region not a simple polygon:** City3D's footprint-free mode or a person.
- **Interiors:** not covered.

## 4. Tests

Written as general rules.

**Known-good (must pass):**
- G1. Every `kit: null` part of a fixture card (the L-plan, the opposed-shed pair) has a `region.hull_xy` that is a simple polygon containing ≥ 95 % of the part's roof points in plan. CI, no Blender.
- G2. With no tool installed (CI), `ext_recon.py` exits 0 with `status=not-installed` for every tool. The factory then holds the building as needs-review, exactly as today.
- G3. A closed OBJ (a unit cube house, generated in the test) imported by `import_external` gives two closed objects that pass provenance. Blender.
- G4. `compare_shells.py --dry-run` on the synthetic scene writes `compare.md` with every method column and `not-installed` where a tool is missing. CI.

**Known-bad (real failures, must fail):**
- B1. "A kit-null part never passes silently" (log 74: six of nine cards were flagged). A card with a null part and no `external`/`manual` objects fails provenance at P1. The old `card_check` only noted it.
- B2. "An external mesh that is not closed is rejected, not repaired." A generated open box fails `import_external`. This is a unit case, not a known-bad row: there is no real failure yet.

B1 goes in [tests/known_bad/README.md](../../tests/known_bad/README.md).

**Heavy runs** (`HANDOFF.md` "Run on Ubuntu", also in [card-shell-spec.md](card-shell-spec.md)): U5 installs the tools outside the repo. U6 runs the comparison. Pass rule: D1–D3 evaluated and written down, every (building, method) cell filled or marked with its status, `ext_order` set from D1.
