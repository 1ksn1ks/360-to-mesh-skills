---
name: 360-staged-modelling
description: Build a building live in Blender (MCP or script) in the exact 6-stage order Shell, Infill, Roof, Ends and attached structures, Attachments, Walk-around, with game-ready geometry rules (<=15k tris, nm 0 closed solids, shared parts_lib, safe versioned saves). Use after the outline fit and metric grid, whenever you model or repair geometry.
---

# 360-staged-modelling

Prerequisites: a fitted shell ([`360-outline-fit`](../360-outline-fit/SKILL.md) for an exterior, [`360-interior`](../360-interior/SKILL.md) for a room) and wall-grid coordinates for openings ([`360-metric-grid`](../360-metric-grid/SKILL.md)). **The photos win over the brief** — never model what no photo shows. An empty `scene_type` is an exterior shell. Interior stage 1 is the inward room (floor, walls, ceiling), stage 3 is the ceiling unless the building is mixed and also has an exterior roof, and doors stay closed with swing recorded as metadata. Identical siblings still come from one `parts_lib` function. Shadows are never geometry. Materials stay measured PBR, never photo-projected.

## Universal method (every kind of object)

This method works for any object: buildings, towers, domes, gates, fences, bridges, monuments, statues, vehicles,
furniture, rooms, plants. The six stages below keep their order, but read their names generally:
1 Shell = main volumes · 2 Infill = openings and recesses · 3 Roof = covers and caps (roof, dome, lid, canopy, seat) ·
4 Ends = secondary volumes (wings, annexes, bases, legs, plinths) · 5 Attachments = small attached and thin parts
(pipes, rails, handles, lamps, ornaments) · 6 Walk-around.

### A. Inventory first: `wiki/<id>/PARTS.md` (before any geometry)
Write one row per part. Build nothing that has no row. A row with fewer than 2 proof frames is not built.

| id | noun (what a stranger calls it) | parent | family | count | symmetry | held by | proof frames (>= 2, two of them >= 30 deg apart) | size source | status |
|---|---|---|---|---|---|---|---|---|---|

- Describe the object in words first: outer shape -> main volumes -> secondary volumes -> covers -> openings ->
  attached parts -> thin parts -> repeated details -> organic parts. Every later number must map to a row.
- `family` is exactly one of: prism, extrusion, revolve (N or round), sweep, loft, array(<base family>), thin,
  organic. Pick it with this test, in at least 2 frames from different directions:
  straight edges and fixed angles -> prism; one outline pushed along a direction -> extrusion; outline unchanged
  around an axis -> revolve; constant section along a curved path -> sweep; section changes smoothly between known
  sections -> loft; same part at a regular spacing or angle -> array; under ~3 px wide in most frames -> thin;
  none of these -> organic.
- `count` is counted by eye in the 2 clearest frames and then LOCKED. Write the two frame ids.
- `held by` names the rows that carry the part, or `ground`: `post`, `hinge, post`, `walls and roof`. Write `in <row>`
  (`in ground`, `in roof`) when the part is set in: a chimney through a roof, a step in the soil, a pane behind an
  opening. The gate measures it on the finished model: every separate piece sits on one of its holders, every holder is
  reached, and following the holders ends at the ground. An `organic` row counts as one piece.
- `size source` is exactly one of: `fit` (pf_fit), `cloud` (sections, ground only) or `ratio` (share of a measured
  parent face, read from the metric grid in 2-3 frames, median). You NEVER type a size from looking at a photo.
- Movable parts (doors, gates, lids, shutters) are modelled closed. Shadows, stains and paint are never geometry.
- Not seen in any frame = not built. The photos win over the brief.
- Proof frames: 3-5 frames from pf_fit's selection for that part (sharp, unoccluded, close), picked by
  `360-outline-fit/scripts/split_frames.py`: two of them >= 30 deg apart, measured as the 3D angle between their
  viewing rays at the part centre (not the compass direction: two views from above can differ by 180 deg in
  compass and still look along nearly the same ray). Every other frame that sees the part is held out for the score.
  With `raw/frames.json` present the gate checks the angle from the solved cameras.

### B. One part per session
1. Read `HANDOFF.md` and `PARTS.md`. Take the first row whose status is not PASS, in this order: main volumes,
   secondary volumes, covers, openings, attached, thin, repeated, organic. A child is never built before its parent.
2. Before fitting, look at the part's cross-section in its closest proof frames. If its size runs to a bound in
   every fit, it is absent or a different family: change the row, do not force the number.
3. Write the part's parametric model and fit it (`360-outline-fit` "Per-part fit"). Anchor the part to its parent's
   fitted numbers (its base on the parent's top, its back on the parent's face), never to a typed height.
4. Build it in Blender only through a `scripts/parts_lib.py` function that takes the fitted `params.json` values.
   Siblings and repeats call the same function. Name the object `<id>_<part>`.
5. Run the QA of `360-visual-qa` for this part. Fix only this part. At most 3 fix rounds; then write the failure
   to HANDOFF, set the row to `NEEDS_REVIEW`, and move to the next row.
6. Save a new version through `save_new.py`. Update the row's status and HANDOFF. End the session.

### C. Shape kinds
- Prism / extrusion: corners are plane intersections, never free points. Mirror pairs share one parameter.
- Revolve: fit the axis, then the radius profile r(z) from outlines in frames all around the axis
  (`view_edges` in the model). A curved photo edge is ONE edge given as a polyline, from
  `360-outline-fit/scripts/curves.py` (`circle`, `arch`, `revolve_outline`); section 4b of `360-outline-fit` has the
  code. Never cut it into separate straight edges.
- Thin: measure the width with `360-outline-fit/scripts/thin_width.py --frames raw/frames.json --p0=x,y,z --p1=x,y,z
  --part <part> --out wiki/<id>/scripts/planefit/<part>.thin.json`, name the file in the model's `THIN_WIDTHS`, then
  fit only the axis. Never fit a width under ~2.5 px radius: pf_fit holds it when `pin_width` is true. Exit 1 = no
  width, never a guess. Pin both ends to the parts it joins.
- Array: lock the count, build ONE base part, fit only total size and position, and add the end edge (the last
  member's foot or edge) so a one-step shift costs something.
- Openings and recesses: a real cut with real depth, placed from the metric grid on the parent. On a
  curved parent use `360-metric-grid/scripts/curved_grid.py` (`--surface`, `--frame`, then `--readings` from 2-3
  frames): it gives the 3D position and the direction the opening faces.
- Organic: overall size and position fitted to the outline and the cloud box; inner form from a standard generator
  for that class (tree generator, surface-grown ivy, leaf cards), never blobs or squashed spheres. A figure or
  statue is a fitted block-out with relief detail; if blind naming (360-visual-qa check 3, `blind_naming.py`) fails
  twice in a row on an `organic` row, set it to NEEDS_REVIEW (the gate fails the row while it is PASS).

### D. HANDOFF.md between sessions (short)
current version | current PARTS.md row | its fitted params file and frames used | QA verdict per finished row
(PASS or the defect) | open fails with frame ids | exact next row. Nothing else carries over.

## Build live, one piece at a time
**Start every building from an empty, unsaved scene**: `blender_client.py --reset` (the factory does it before each
building), then open only this building's own `.blend`. A session reused from the previous building leaks its meshes
into the next file. Name every object `<id>_<part>` (`b04_wall_n`); a mesh named after another building fails
`mesh_check.py` (scene bleed).
Work in the open Blender scene (via Blender MCP or a scripted session). Add **one piece**, take a small viewport screenshot, check it, continue.
No MCP in your agent? Start Blender with [scripts/blender_bridge_startup.py](scripts/blender_bridge_startup.py) (GUI or headless, one port per worker) and run scripts in it with [scripts/blender_client.py](scripts/blender_client.py) (`blender_client.py stage1_shell.py -- --args`). The same client also talks to the blender-mcp add-on. Setup, ports and security: [references/blender-bridge.md](references/blender-bridge.md). Each stage is a script in `scripts/` so the model can be rebuilt from scratch in order (record the order in HANDOFF field 2).

## The 6 stages (strict order)
1. **Shell** — walls on the local ground plane from the locked outline parameters. A building of several volumes (a taller block beside a lower one, a roof step, parapets) is several volumes. One bounding box is a fail.
2. **Infill** — recessed doors, windows, frames, sills, lintels, boards, vents, gates. Coordinates from the wall grid. **Doors and gates are CLOSED**, in their real closed position, even if the photo shows them open (a security gate covers its door, not hangs 1 m beside it).
3. **Roof** — proper overhangs, ridge/hip caps, sheet ribs or tiles, gable trim. Symmetrical roofs are built by one function.
4. **Ends & attached structures** — lean-tos, extensions, porches, fences, steps. Check `neighbors.md` so a neighbour isn't merged in by mistake.
5. **Attachments** — gutters, downpipes, hoods, railings, curbs, ridge crosses, via **shared `parts_lib`** functions.
6. **Walk-around & final QA** — see [`360-visual-qa`](../360-visual-qa/SKILL.md).

After each stage: render, compare to photos (`sbs.py`), save a new version, update HANDOFF.

## Symmetry and shared parts
- Repeated parts of one type (downpipes, hoods, roofs, ridge crosses, windows of one kind) come from **one** `parts_lib.py` function; tie symmetric overhangs/ridges in code so siblings cannot drift. One instance differing from its siblings = defect.
- Volume and cover come from the same numbers in `params.json`: one wall top, one pitch, one overhang for both sides,
  never retyped. A real asymmetry needs a photo reason in the model's `ASYMMETRIC` (360-outline-fit).
- What stands on the ground starts on the terrain under it: `pflib.Terrain("terrain/dem.npz")(x, y)`, or the object's
  `ground.json` instead of the `.npz`. Never type a height.
- Builder logic: water must run off every part, a gate must hinge to something, small roofs are tiled like their siblings. Ask "would anyone build it like this?" The gate measures what holds a part, not this: look.
- Ignore shadows, stains and lighting — they never become geometry or asymmetry.
- Never paste hard-coded OS paths into scripts; take paths as CLI arguments.

```python
# parts_lib.py — pattern
def downpipe(x, y, z_top, z_bottom, radius=0.045): ...   # every downpipe on the site calls this
def hood(x, y, z, width, depth, tile_mat): ...            # every small roof is tiled the same way
```

Before writing a new repeated part, look for one in the building's `scripts/parts_lib.py` and in finished siblings, and adapt the closest (measured proportions, roughness, metallic, median colour — never a photo texture).

Record the numbers you measured in `scripts/part_params.json`.

## Game-ready geometry (hard limits)
| rule | limit |
|---|---|
| Triangles per building | **≤ 15,000** (`gate.max_tris`; foliage stays leaf cards/clusters) |
| Solid structural meshes | **non-manifold edges = 0 (`nm 0`)** and closed solid |
| Exception | intentional **open card/plane** geometry (foliage/leaf cards, decals, single-plane tiles, thin boards): boundary edges allowed, but **zero stray or duplicate edges** |
| Coplanar overlap | inset floors **~2 cm** to avoid Z-fighting |
| Walls under slopes | trim wall tops under the roof slope — nothing taller than the eave pokes through |
| Posts | cut post tops cleanly at the roof underside |
| Cutters/helpers | `hide_render = True` on every cutter/helper (hidden objects do **not** stay hidden when .blend files are merged) |
| Materials | never leave clay grey; colours per `360-visual-qa`; viewport colour synced from the shader (below) |
| Textures | image files packed or inside the scene folder; a missing external image fails `mesh_check.py` |

Check with [scripts/mesh_check.py](scripts/mesh_check.py):
```bash
blender -b wiki/b01/b01_v3.blend --python .claude/skills/360-staged-modelling/scripts/mesh_check.py -- --max-tris 15000 [--collection B01] [--json out.json]
```
It counts meshes **after modifiers** (booleans, arrays, mirrors count as rendered) and, with `--collection`, checks only that building's collection (and its children) in a merged scene. Helpers are skipped: `hide_render` objects, render-hidden or excluded collections and temporary QA meshes (`_qa_ground`, `*_qa_*`). It also fails, loosely enough that a FAIL is a real error:
- **scene bleed** (`--building-id b04 --other-ids b01,b02,...`): a mesh named after another building;
- **outliers** (`--outlier-m 15`): a mesh lying entirely that far from the building's median mesh centre;
- **what holds each part** (`--parts wiki/<id>/PARTS.md --ground terrain/dem.npz`, both set by the gate): a gap over 2 cm
  to its holder (5 cm to the ground), contact at one corner only, more than a tenth of its length hidden in a holder it is
  not `in`, nothing of it to be seen, a named holder that it does not touch. Without PARTS.md every piece must be joined to
  one that stands on the ground. For any object ([docs/research/022-universal-contact-region.md](../../../docs/research/022-universal-contact-region.md));
- **photo coverage** (`--support --frames --points --region`, on in the gate): a group of the object's cloud points
  (`region.json`, 360-outline-fit section 1b) that the model does not cover. `coverage not run` names the missing input;
- **evidence** (`--evidence`, factory `gate.support_evidence`, on in the template; [scripts/support.py](scripts/support.py)):
  a window, door or opening with evidence in fewer than two photos. Evidence is the part's entry
  for two frames in `raw/photo_index.json`: write it with `360-outline-fit/scripts/photo_index.py --parts parts.json
  --prefix <id>/ --merge`, from the corners you read off the grid. A door is modelled closed;
- **the .blend is not the fitted model** (`--fit work/planefit/<id>`, on in the gate, [scripts/fit_distance.py](scripts/fit_distance.py)):
  every fitted edge that the photos place must be an edge of the .blend, within 2 % of the longest side (at most 0.20 m). The
  message says what is wrong: `no surface there` or `no face like <face>` (moved, too short or missing), `<face> goes on past
  it` (too long). Build from `params.json`, or fit again after a change. A side that no photo shows is not compared. With
  `--early` (a later stage still adds geometry) this and the photo cover are `NOTE` lines. A `NOTE ... not run` line names a
  check without its input: it is not a pass;
- **missing textures**: an external image that is neither packed nor on disk;
- **a second scene with meshes** in the file, or a name like `b04_b02_wall` (another building's part behind this prefix).
- **Inside-out faces**: mesh_check fails a closed mesh with faces pointing inward (`inside_out`, with the object name and
  count, compared with Blender's own Recalculate Outside). `save_new.save` turns every closed mesh outward before it
  saves (`normals.recalc_outward`), so a version saved through it never has them.
`--no-logic` skips the contact and photo checks. `artifact_gate.py --mesh-check` runs all of it for you and fills in
the other building ids from the queue.

## Materials: measured sRGB, stored linear
Photo medians are sRGB. Principled Base Color is scene-linear, and Blender 4.x's default AgX view transform washes
a linear colour that was really an sRGB number. One module does both conversions
([scripts/color_mgmt.py](scripts/color_mgmt.py)); QA renders in `render_cams.py` set view transform `Standard`.
Do not set a view transform per building, and do not project or bake a photo onto the mesh.
```python
import color_mgmt
color_mgmt.apply_measured_color(mat, (0.73, 0.22, 0.16), roughness=0.85)   # sRGB median from the photos
color_mgmt.assign_linear(mat, (0.49, 0.04, 0.02), roughness=0.85)          # sample_materials.py "linear" field
```
Both write Base Color and `diffuse_color` (Solid mode reads the viewport colour, not the shader). Put the call in
`parts_lib.py` and do not set a Base Color anywhere else.

## Safe versioned saves
- Before saving, the open file and the object names must belong to **this** building. `save_new.py` refuses the save otherwise, including when the file is still unsaved and the scene holds another building's meshes (`b02_wall` while saving `b01`). The factory claims the worker's Blender after each reset; the bridge aborts a save of the wrong scene.
- Never overwrite: save through [scripts/save_new.py](scripts/save_new.py), which writes `<id>_v<N+1>.blend`. Keep **at least 3 versions** (the artifact gate requires ≥ 3 `.blend`).
- In Blender: `import save_new; save_new.save("wiki/b01", "b01", expect_objects=["Shell"])`. Standalone: `python3 save_new.py --dir wiki/b01 --prefix b01` prints the next path.
- During a factory repair, do not edit objects listed under `locked` in `repair_state.json`. Those parts passed an earlier gate. An attempt that changes one is reverted. Unlock with `factory_runner.py --unlock <building dir> --part <object>`.

## A close-up building
The stages and rules stay the same. Add detail inside them, only where the photos show it. The higher budget is in the
config of that run ([360-build-factory](../360-build-factory/SKILL.md), Run, step 5).
- **2 Infill**: real wall-depth reveals (embrasures) at every door and window; profiled sills and lintels; frames
  with mullions and glazing bars; door panels, handles and hinges; shutters and louvres as real parts.
- **3 Roof**: tile courses and ridge/hip tiles as geometry (rows, not single tiles, unless the budget allows);
  fascia and soffit boards, rafter tails, verge trim.
- **4 Ends**: cornices, string courses, quoins and plinth profiles; chimney caps and flashing.
- **5 Attachments**: gutter profiles with brackets, downpipes with brackets and shoes, railings with real balusters
  (all still from `parts_lib`, so siblings match).
- **6 Walk-around**: an eye-level close-up of every part from <= 3 m, and each stage saved as its own version.

## Done when
All 6 stages exist, `mesh_check.py` passes, QA images saved, HANDOFF has its 5 fields, and `artifact_gate.py` exits 0.
