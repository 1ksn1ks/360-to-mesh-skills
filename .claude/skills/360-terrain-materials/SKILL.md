# 360-terrain-materials — universal ground materials from the drone's own data

Ground zones around the buildings get their own measured PBR materials, from the scene's own coloured
cloud and its own original photos. Nothing site-specific, nothing learned, no city/GIS data.
Companion to `360-terrain` (ground points, DTM, terrain mesh): that branch owns the mesh, this one owns
the materials it wears. The two meet at `materials.json` (class -> params) and the material library.

## Pipeline (scripts/, numpy + scipy + Pillow; Blender only in the library step)

1. **Classify** `terrain_materials_classify.py --cloud COLOURED --out zones.npz [--json zones.json]
   [--ground terrain/ground.npz --band 0.6]`
   Ground points first (within `--band` of the DTM's densest height when `--ground` is given, else the
   densest-height rule of `360-terrain/scripts/terrain_ground.py`). Per cell: median RGB, colour spread
   (texture), plane normal. Seeded k-means on `[L*, a*, b*, log1p(tex)]`, centroid naming (green ->
   grass, dark -> asphalt, warm+rough -> soil, warm -> paving, bright+smooth -> concrete, rough ->
   gravel), `--min-share` clusters stay **unclassified**, then a 3x3 majority filter.
   Out: `zones.npz` (label grid, normals) + `zones.json` (classes, per-class cloud-median sRGB).
2. **Measure** `terrain_materials_measure.py --zones zones.npz --cloud COLOURED --frames frames.json
   [--dem terrain/dem.npz --bases terrain/bases.json]
   --out materials.json [--n 5 --min-px 200 --max-mad 12 --roughness ... --metallic ...]`
   The materials.md rule per class: project the class's ground points into every frame, a pixel belongs
   to a point when the point is the nearest cloud hit there (occlusion by leaves/cars), whole-area
   average in linear light, clipped pixels dropped, score = pixels x mean |cos|, median over the **5**
   best frames, MAD warning. No frames, or a class no frame shows: the cloud median, `source: cloud`,
   warned. Never one photo, never a colour assumed from the class name.
   Ground gate, one rule for the whole scene: with `--dem`/`--bases` only points on the terrain DTM
   surface (within `--band`, default 0.6 m) and outside the building base boxes are sampled - roofs,
   walls, vehicles and canopies inherit their cell's label but are not ground, and averaging them pulls
   every class towards the scene's mixed bright surfaces.
3. **Library** (Blender through this worker's bridge, `BL_PORT=9877`; `blender_client.py --reset` first)
   `blender_client.py terrain_materials_lib.py --port $BL_PORT -- materials.json --out-dir DIR
   [--preview sheet.png] [--cards-on OBJ --card-density 4] [--report R.json]`
   One `tm_<class>` material per class: measured sRGB through `color_mgmt.apply_measured_color`,
   class roughness/metallic (generic dielectric defaults, metallic 0), procedural Noise -> Bump so
   flat ground is not plasticky. **No image texture is ever created, projected or baked.**
   `--preview` renders one swatch per material under Sun + Nishita sky, Standard view transform
   (`color_mgmt.apply_qa_view`) — the sun+sky judgement. `--cards-on` scatters grass cross-cards
   (4 triangles each) over a mesh: the game-ready grass budget; the count is printed.
   Save goes through `save_new.save(dir, "terrain_materials")` — new version, never an overwrite.
4. **Self-test** `terrain_materials_selftest.py` — synthetic patch with known classes: known-good must
   pass (recall >= 0.8, colours within `--tol`), injected wrong colours must fail (recall collapse on
   the swapped regions), a uniform-grey patch must refuse to guess. Run it before trusting the skill
   on a scene; it needs no Blender and no scene data.

## Rules

- Colour = median of whole-area averages over the 5 best-aligned close **original** photos; the cloud
  median is a flagged fallback, never the first choice and never a guess from the class name.
- Procedural/PBR only (measured colour, roughness, metallic, bump). Photo-projected or baked textures
  are banned repo-wide; this skill never creates an image texture.
- Unclassified cells stay unclassified (`needs-review` convention); small clusters are not named.
- Roughness/metallic defaults are generic (see `references/sources.md` for the CC0 reference ranges);
  override per scene with `--roughness`/`--metallic` and re-judge in the preview.
- Triangle budget: the terrain mesh stays at the queue's `detail` level; grass cards add 4 triangles
  each and only where the owner wants close-up grass (`--card-density`).
- This skill never edits `360-terrain` files, `repair_loop`, `visual_judge`, `factory_runner`,
  `mesh_check`, `roof_kit`, `roof_logic`, `artifact_gate` or AGENTS.md.

## Hand-off to the terrain branch

`materials.json` is the interface: `terrain_mesh.py` assigns `tm_<class>` per zone (its label grid is
the same cell grid as `zones.npz`) and the library `.blend` carries the materials. `360-terrain`'s
planned `terrain_color.py` (single ground colour) is superseded by step 2 here — multi-class, same rule.

## Failure modes seen so far

- No usable frames -> every class `source: cloud` with a warning: fix the frames, do not ship cloud
  colours as photo-measured.
- MAD above `--max-mad` -> shadows or white balance: inspect the `frames[]` list in `materials.json`.
- Soil vs paving vs concrete in deep shadow collapse together: they stay in one cluster; that is honest,
  not a bug — the preview shows the compromise.