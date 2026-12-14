---
name: 360-scene-merge
description: Stage 7 - merge every DONE, gate-passing building of a drone-to-mesh scene into one combined village .blend and .glb (helpers hidden and not exported, cameras dropped, identical materials shared, material drift and building-building intersections reported), after harmonising colours with the 5-photo median material sampler. Use when the queue has gate-passed buildings and a combined scene, a village export or a cross-building colour check is needed.
---

# 360-scene-merge (Stage 7: the combined scene)

Runs after the factory (and `--pass2`) has gate-passed the buildings. It never models anything; it combines. Interior buildings merge the same way as exterior ones: same collections, same material sampler, no photo-projected textures. Their position is the metric frame from `scale.json` (or the shared GPS frame on a mixed building), not a second geodetic guess.

## 1. Harmonise colours first
Same-named materials must mean the same colour across the village. For each building (or a merged file with
`--collection B05`), measure every material with the shared sampler from `360-visual-qa`:
```bash
python3 ../360-visual-qa/scripts/sample_materials.py --frames raw/frames.json --blend wiki/b05/b05_v6.blend \
        --blender /path/to/blender --points raw/reconstruction/points.ply --md --json wiki/b05/qa/materials_b05.json \
        --overlay-dir wiki/b05/qa
```
- Each colour = the **median of whole-area averages over the 5 best-placed close original photos**: self-occlusion by
  the model, cloud occluders (`--points`) and clipped pixels are masked out; close, square-on frames rank first.
- Check `qa/matsample_<material>.jpg`: it shows exactly which pixels were averaged in each chosen frame. A warning
  (fewer than 5 frames, or a large frame-to-frame spread) means look before you trust the number.
- Put the result in `wiki/materials.md` (the `--md` rows match its table); owner-confirmed colours still win. Set
  the Blender Base Color from the **linear** values, never from the sRGB hex.
- Before anything is modelled, sample named wall/roof polygons with `--regions regions.json`.

## 2. Merge
```bash
python3 scripts/merge_scene.py --scene my_scene --blender /path/to/blender --glb
```
- Takes queue rows whose status starts with `DONE` (`--status`, `--only b01,b05`), re-runs `artifact_gate.py` on
  each and leaves out (and names) any that no longer pass. Exit 1 if anything was left out, unless `--partial-ok`.
- Layout: the queue is `<scene>/wiki/index.md` and buildings are `<scene>/wiki/<id>/` by default. A scene that keeps
  them elsewhere (e.g. `QUEUE.md` and `<id>/` straight under the scene root) passes `--queue <scene>/QUEUE.md
  --buildings-dir <scene>`; no symlinks needed. Folder names may be lower- or upper-case.
- Per building it uses the highest `<id>_vN.blend` on disk, or the `.blend` named in `HANDOFF.md` field 1 when that
  is at least as new. Workers often save a newer version and forget field 1, so a lagging `HANDOFF.md` is printed
  as a `WARNING` (and listed under `warnings` in the report): fix field 1. `--prefer-handoff` makes field 1 win.
- From that file it takes the scene named after the building (`B04`, `b04_main`), else its only scene, else the one
  scene whose meshes carry the building's id. A file with several scenes and no clear one, or whose scene holds a
  mesh named after another building of the merge (`b02_wall`, `b04_b02_wall`), is left out and named in the report:
  a shared Blender session saved another building's scene into it. Copy exactly the `.blend` files a report lists
  under `buildings[].blend` when you move a merge elsewhere; other copies may hold older versions.
- Renderable geometry goes into collection `<ID>`; `hide_render` helpers/cutters, empties, render-hidden or excluded
  collections, the per-file site ground (`--site-collections Site,Terrain,Ground`) and temporary QA meshes
  (object or collection names such as `_qa_ground` or `wall_qa_probe`; `--helper-pattern`, default `(^|_)qa(_|$)`)
  go into `<ID>_helpers` (hidden, never exported or tested for intersections, so boolean cutters keep working and
  QA slabs leave no ground plates). Cameras and lights are dropped; one QA sun (az 248, el 16) is added. Object
  names get the building id as prefix.
- Every material's viewport colour (`diffuse_color`, metallic, roughness) is copied from its Principled BSDF when
  those inputs are not linked, so Solid shading shows the real colours as well as Material Preview.
- Identical same-named materials are merged into one. Same name with different values on the geometry of two
  buildings is **material drift**: it is reported per building pair; fix it in `wiki/materials.md` and the
  buildings, then merge again. Materials used only by `<ID>_helpers` objects never count as drift.
- External image textures that are neither packed nor on disk are printed as warnings and listed under
  `missing_images` in the report (building, image, path); relative paths are re-based so found images still
  resolve from the village file. Pack or copy the missing files so the village file still resolves them.
- Intersections **between** buildings (BVH overlap; touching coplanar walls count because they z-fight) fail the
  merge unless `--allow-intersections`. `--max-tris-total N` caps the whole village.
- Writes `export/village_vN.blend` (never overwrites; `--out-dir`, `--name`), `village_vN.glb` with `--glb` (Y up,
  modifiers applied, building geometry only) and `village_vN.json` (buildings, sources and how each was picked,
  triangles, bounding boxes, intersections, drift, missing images, warnings, left-out list).

## 3. Check the result
- Open the village `.blend`, look from eye level along every street and from above: buildings sit on the same
  ground level, neighbours line up (`wiki/neighbors.md`), no gaps or overlaps at shared walls.
- Run `360-staged-modelling/scripts/mesh_check.py` with `--collection <ID>` on any building that looks wrong.
- **Splat check** ([scripts/splat_check.py](scripts/splat_check.py)): does every mesh sit where the splat says? Sample in
  Blender, then check in plain Python:
  ```bash
  blender -b --python scripts/splat_check.py -- sample --blends "wiki/*/*_v*.blend" --out samples.npz   # or: -b village.blend ... sample
  python3 scripts/splat_check.py check --samples samples.npz --cloud raw/reconstruction/splat.ply \
          --align raw/reconstruction/world_align.json --out factory_logs/splat_check.json --md wiki/splat_check.md
  ```
  Flags: a gross misfit (median > 1 m), a consistent offset > 0.4 m when at least 20% of the samples carry that translation (the closest-point vector is closer to it than to a sliding residual), a part of >= 10 m2 with median > 1.5 m (stretched
  or misplaced, e.g. a roof that runs on to the next building), a box mostly holding other geometry (< 20 % of its splat
  points near the mesh), and a building blend whose active scene holds no `<id>_*` mesh. Keep `--min-opacity` low (0.1).
  With the report at `factory_logs/splat_check.json`, the runner's re-audit restore holds flagged rows back as
  `NEEDS_REVIEW splat-check`, and `--pass2` resends them with the flags. It checks placement and size; a missing roof
  step is the edge-line gate's job. Pass `--align` when the splat is still in the reconstruction's training frame.
  A far part fails only when the cloud has evidence for it: at least `--min-seen` (18 %) of its samples have cloud on
  their normal line (0.3 m radius, 3 m reach), where a misplaced surface's real cloud lies. A surface the capture never
  saw is listed under `unconfirmed`, not failed and not silently passed (the sampler writes the normals it needs).
- **Regression** ([scripts/regress.py](scripts/regress.py)): every building of the merged model under the current rules
  in one table: form rules (roof_logic + inside_out, exemptions honoured), a structure card from the cloud inside each
  building's own box with card_check against it (a flagged card is listed as unconfirmed, it does not judge), the
  splat_check report and the agreement between them. `--labels` counts known-good passing and known-bad failing;
  `--cards-dir` writes each card (pending review) for a rebuild; the last line is `FAILING: id,id,...`.
- **Check disagreement** ([scripts/check_agreement.py](scripts/check_agreement.py)): `--rules rules.json --splat
  splat_check.json [--labels labels.json]` lists every building where the form rules and splat_check disagree and exits
  1 when there is one. With test-set labels, a check that fails a known-good building is named as WRONG (fix that check;
  the case is its test), and a known-bad one caught by one check names the check that caught it.
- Read the merge report's `intersections` and per-building `bbox`: a house whose box spans tens of metres, or
  thousands of triangle pairs intersecting a neighbour, is a stretched part, not a merge artefact.
- Log the merge (version, building count, warnings) in `wiki/log.md`.

Surroundings (terrain, roads, fences, vegetation) are a separate job. Building materials stay clean procedural
PBR: a measured median colour, metallic, and roughness. Final texturing happens later in Unreal Engine or a
similar engine. Projecting the drone photos onto the mesh is out of scope.
