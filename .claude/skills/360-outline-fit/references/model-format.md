# Parametric outline model format (pf_fit.py, pf_critic.py, photo_index.py)

**From a card, write the model with `scripts/card_model.py`; do not type it.**
- `card_model.py --card wiki/<id>/structure.json --out wiki/<id>/scripts/planefit/model.py` writes this format from the approved structure card. It uses `card_outline.py`, which builds the same volumes as `roof_kit.from_card`.
- Initial values are the card's numbers and bounds are the card's resolution.
- The generated model sets:
  - `CARD`, so pf_fit selects the silhouette points by the card's volumes;
  - `FROM_CARD = True`;
  - no `SIL_Z0`, so the cut follows `ground.json`.
- `card_model.py` builds every card kit, the pyramid, cone and dome kits included (`kit_shapes.py`, the same solids as `roof_kit`). Their free parameters are centre, yaw (not for a whole round volume), radius or length/width, wall and `roof_h` or `cap_h`; `sides`, `arc_deg` and `bulge` stay fixed. A model from the card (`FROM_CARD`) also fails a frame when one card volume misses the 4 px edge limit on its own edges (`volumes_bad`).
- Hand-write a model only for a part the card cannot build (`kit: null`, after review). See [docs/research/shell-fit-rootcause.md](../../../../docs/research/shell-fit-rootcause.md).

A model is one Python file per building, for example `wiki/b01/scripts/planefit/model.py`. It describes the shell with a few **bounded** parameters. The fitter only moves parameters inside their bounds. A complete example is in [examples/synthetic_scene/scene/wiki/b01/scripts/planefit/model.py](../../../../examples/synthetic_scene/scene/wiki/b01/scripts/planefit/model.py).

## Required
```python
PARAMS = [  # (name, init, lo, hi) - init from bld_sections.py readings, bounds = what is physically plausible
    ("yaw", 1.0, -8.0, 8.0), ("ox", 10.15, 9.0, 11.0), ("oy", 4.88, 4.0, 6.0),
    ("hu", 3.9, 3.0, 5.0), ("hv", 2.6, 2.0, 3.2), ("ze", 2.9, 2.2, 3.6), ("zr", 4.72, 4.0, 5.5),
    ("ov", 0.30, 0.29, 0.31),   # PINNED (lo/hi 1-2 % apart) - say why: "section shows eave tips at v +-2.8"
]

def pose(P):            # local -> world: X_world = X_local @ R.T + T
    return R, T         # R 3x3 (usually a yaw about z), T (3,)

def build(P):           # faces + edges in LOCAL coordinates (metres)
    return F, E         # F = [(face_name, Nx3 array of a planar polygon)]
                        # E = [(edge_name, group, A (3,), B (3,))]   straight 3D segments the photos should show
                        #  or  (edge_name, group, N x 3 points)       one curved edge (see Curved edges)
```
(Or give `NAMES`, `X0`, `LO`, `HI` arrays and `todict(x)` instead of `PARAMS`.)

- **Faces** are used for self-occlusion (an edge hidden behind the model's own roof is not matched), the model silhouette (IoU), the critic sheet and photo_index. Use closed shells: walls, gables, roof top + underside + fascia + verge ends.
- **Edges** are matched to photo gradients and scored. Name them uniquely and give each a **group**: `eave`, `verge`, `ridge`, `hip`, `valley`, `wall_corner`, `roof_wall`, `ground`, `window`, `chimney`, ... Groups weight the fit and summarise the scores. The critic also draws every boundary edge and every crease steeper than about 25° (hidden lines removed), whether or not it is listed here.

## Optional
| name | default | meaning |
|---|---|---|
| `part_of(name)` | text before the first `_` | part of a face/edge (`roof`, `walls`, `porch`...): per-part scores, critic colours, photo_index parts, Blender objects |
| `GROUP_W` | `{}` (all 1.0) | per-group weight in the fit; 0 = never matched (e.g. `ground`: the wall base is usually in shadow or grass) |
| `NO_SCORE_GROUPS` | `{"ground"}` | groups left out of the edge score. Add `roof_wall` (a wall top under a roof): the photos show the roof there, not the wall |
| `EVIDENCE_ONLY` | `()` | edge-name prefixes scored only where the photo really shows a straight line along them (e.g. gable/roof junctions) |
| `PRIORS` | `[]` | `[(fn(P) -> value, target, sigma)]` soft constraints, e.g. `(lambda P: P["zr"] - P["ze"], 1.6, 0.1)` |
| `SIL_Z0` | 0.3 m above the `ground.json` plane (sloped) | a FLAT world z where both silhouettes are cut, so grass and kerbs do not count; leave it out on sloped ground (pf_fit warns when the ground rises more than 0.3 m across the footprint) |
| `CARD`, `FROM_CARD` | none | `structure.json` path relative to model.py (its volumes select the silhouette points and feed the 3D audit); `FROM_CARD = True` marks a model written by `card_model.py` |
| `OWN_BOXES` | model box + 0.5 m | `[(u0, u1, v0, v1, z0, z1)]` local boxes of this building's own points: they are removed from the occlusion cloud |
| `OCCLUDERS` | `[]` | `[(u, v, r, z0, z1)]` thin things the cloud misses (poles, posts): added to the occlusion cloud as cylinders |
| `exclude_points(local_xyz) -> bool[]` | none | cloud points that are NOT this building (ivy, a tree, the neighbour's lean-to): left out of the silhouette and masked in the photos |
| `pixel_mask(crop_bgr) -> bool[h, w]` | none | photo pixels that are neither matched nor scored |
| `view_edges(P, C_local, f)` + `VIEW_PREFIXES` | none | camera-dependent edges (silhouettes of round things: towers, pipes, domes, vases), straight or curved; `VIEW_PREFIXES` = the start of their names |
| `THIN_WIDTHS` | `{}` | `{parameter: ("<part>.thin.json", "radius" or "width")}`: a width measured by [thin_width.py](../scripts/thin_width.py), path relative to model.py. The measurement replaces the initial value; with `pin_width` the bounds close to ±0.5 % |
| `ASYMMETRIC` | `{}` | `{parameter: photo reason}`: a tilt or a side pair the photos really show (see Rules) |

## Curved edges
`(name, group, points)` is one edge that follows a polyline, in `build` and in `view_edges`.
- pf_fit samples it along its whole projected length, so use enough points for a smooth curve (about 48 for a circle);
  their spacing does not matter. Keep the number of points the same for every parameter value.
- Its photo matches must follow one affine motion of the curve within 1.5 px (a straight edge: one straight line).
- `corners.json` lists it in pieces, `<name>~000`, `<name>~001`, ...; `metrics.json` scores it under its own name.
  Every entry has its `part`: the gate compares the .blend with the edges that the photos place (`fit_distance.py`).
- [curves.py](../scripts/curves.py) writes the points: `circle` (also part of one), `arch`, `dome_profile`,
  `revolve_faces` (facets for `build`), `revolve_outline` (what the camera sees as the outline of a turned shape).
- The outline of a turned shape belongs in `view_edges`: it moves with the camera. A rim or an arch belongs in `build`.
- [docs/research/thin-curved-tools.md](../../../../docs/research/thin-curved-tools.md)

## Rules (from the skill)
- Measure first ([bld_sections.py](../scripts/bld_sections.py)). The initial values are those measurements, and the bounds stay tight around what the cloud allows.
- If a parameter ends on its bound, `pf_fit.py` prints `BOUND`. The fitter is escaping a hard edge. Measure the value in the section, pin it (lo/hi 1–2 % apart, comment why), refit, and record it in HANDOFF field 3. The example does this for the eave overhang.
- Symmetric buildings: one parameter for both sides (one pitch, one overhang), so siblings cannot drift. `pf_fit.py` refuses
  to fit a model with a FREE `tilt`/`roll`/`lean`/`skew` parameter or with two free parameters that differ only by a side
  (`ov_S`/`ov_N`, `pitch_l`/`pitch_r`, `hv_front`/`hv_back`). Pinned parameters (lo/hi within 2 %, or within 0.01 around
  zero) are measured values and pass. A real asymmetry the photos show is declared in the model:
  `ASYMMETRIC = {"ov": "north eave lower over the open bay, frames 18 and 77"}` (the parameter, or its name without the side).
- Standard names for a simple gable or hip volume, so the Stage-1 shell comes from the fit itself
  (`360-staged-modelling/scripts/roof_kit.py`, `from_planefit(bid, "params.json", ground_z)`): `yaw` (deg), `ox`, `oy`
  (world centre), `hu`, `hv` (half length along the ridge / half width), `ze` (wall plate: where the roof underside meets
  the wall, world z), `zr` (roof underside at the ridge, world z), `ov` (eave overhang), `og` (verge overhang), `rt` (slab
  thickness). The example model uses them.
- Ground comes from [ground.py](../scripts/ground.py) (`ground.json` next to the model). Use one height for a flat site, or `pflib.ground_z` for a slope.
