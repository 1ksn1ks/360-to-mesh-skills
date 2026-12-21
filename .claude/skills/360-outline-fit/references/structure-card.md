# Structure card (`structure.json`, schema `structure-card/1`)

A short, checkable description of WHAT an object is made of, written from the sparse cloud before anything is
modelled, reviewed by a person, then locked. The model is built from it (`roof_kit.from_card`) and checked against
it after the shell and after the roof (`card_check.py`). The card holds kit names and kit numbers only: no
location, no object-specific code.

Written by [`scripts/structure_card.py`](../scripts/structure_card.py) (CPU, numpy + scipy). It reads only the
object's box from the cloud, in chunks, so a multi-GB splat PLY never loads whole.

```bash
O=.claude/skills/360-outline-fit/scripts
python3 $O/structure_card.py --cloud raw/reconstruction/points.ply --box=-6,-4,8,7 --id b01 --out wiki/b01/structure.json
#   --box=x0,y0,x1,y1 (or --box-order xxyy for x0,x1,y0,y1); --align world_align.json if the cloud is in another frame
python3 $O/structure_card.py --approve wiki/b01/structure.json --by reviewer     # after the human review
```

## Top level

| key | meaning |
|---|---|
| `schema` | `structure-card/1` |
| `domain` | `building` (other domains register their kits and checkers in `360-staged-modelling/scripts/kit_checkers.py`) |
| `id` | object id (the folder name) |
| `up` | `[0, 0, 1]`: the cloud's up axis after `--align` |
| `ground_z` | local ground height (lowest histogram peak holding at least 1/3 of the largest, 0.1 m bins: stray points below ground never set it) |
| `scale` | `{source: gps or reference, residual, confidence}`: where metres come from (drone GPS or a measured reference length) |
| `review` | `{status: pending or approved, by, at}`. `card_check` fails a pending card; the factory holds the object while `structure.review_pause` is on |
| `parts[]` | one entry per volume (below) |
| `graph` | `planes[]` (tilt, points, normal) and `edges[]` (`a`, `b`, `type`: ridge, hip, valley, step, coplanar) |
| `minor_patches[]` | plane groups under `min_part_m2` (chimneys, dormer cheeks, stray patches): listed, not built |
| `needs_review[]` | reasons a person must look: a part with no kit, opposed sheds (an unseen ridge or a split roof), parts that explain under `min_explained` of the roof points |
| `fit` | `roof_points_in_planes`: share of the roof points the parts explain |

## Part

| key | meaning |
|---|---|
| `id` | `<id>_v<n>` |
| `kit` | `building.flat`, `building.shed`, `building.gable`, `building.hip`, `building.outshot`, `building.pyramid`, `building.cone`, `building.dome`; `null` = needs review (L/T plans, valleys, irregular polygons, mixed flat and sloped planes) |
| `params` | kit numbers only, metres and degrees: `cx cy yaw_deg ground_z wall_h`, plus by kit: `length width pitch_deg eave_over` (shed, gable, hip, outshot), `gable_over` (gable), `length width slab parapet_h` (flat: roof top = plate + slab, no parapet unless a reviewer sets one and lowers `wall_h` by it), `length width roof_h eave_over` (pyramid), `radius sides arc_deg roof_h eave_over` (cone), `radius sides cap_h bulge eave_over` (dome). `radius` is the axis-to-wall distance (apothem of an N-gon); `sides` 0 = round; `arc_deg` < 360 = a partial polygon (apse, bay) whose back wall rises to the apex; `roof_h` is the rise from the plate to the apex; `bulge` 1 = dome, > 1 = onion. Geometry: `360-staged-modelling/scripts/kit_shapes.py` |
| `parent`, `joint` | `rigid` (free-standing), `contact` (an outshot against its parent's wall), `hinge` (moving parts, other domains) |
| `symmetry` | `[{param: pitch_deg, with: [part ids]}]`: volumes that share one pitch |
| `fit` | `inlier_rms`, `uncovered` (share of the roof rectangle with no point), `planes`, `edges`, `ridge_z`, `eave_z`, `walls_seen`, `needs_review` (why, when `kit` is null); apex parts add `apex_miss_m`, caps `revolution`, `inlier_share`, `cover_deg`; a null part records `outline` (plan hull) and `z_top` so the outline fit can still select its points |

## How a card is made

1. Crop the box (plus `pad`), drop low-opacity splats, apply `--align`.
2. Ground: histogram peak (above). Roof points: the top `top_band` of each 0.5 m cell above `min_roof_h`.
3. Planes: sequential RANSAC with local seeds (Fischler & Bolles 1981; the local-sampling idea of Schnabel, Wahl &
   Klein 2007, *Efficient RANSAC for point-cloud shape detection*), each plane cut to its largest connected patch.
   A normal is the cell's own plane when that cell holds at least 6 points. When the median occupied cell holds
   fewer, the normal is the 6 nearest neighbours, and the inlier distance stays 0.12 m. A missing normal does not
   vote. `--box -1,0,2,3` is accepted; argparse would otherwise read the leading minus as a flag.
   A refitted plane steeper than `max_slope_deg` is a facade strip; a patch stacked under a larger patch in the
   same plan cells (a wall top under an eave) is not roof. Coplanar neighbours merge.
4. Roof topology graph: patches that touch on the grid share an edge, typed from the two planes (level convex =
   ridge, sloped convex = hip, concave = valley, a height jump = step). This is the roof-topology-graph idea of
   Verma, Kumar & Hsu 2006 (*3D building detection and modeling from aerial LIDAR data*, CVPR), Oude Elberink &
   Vosselman 2009 (*Building reconstruction by target based graph matching on incomplete laser data*, Sensors
   9(8)) and Xiong et al. 2014 (*A graph edit dictionary for correcting errors in roof topology graphs*, ISPRS J.
   93). Two opposite planes whose tops meet on their shared level line are paired as a ridge even where the grid
   boundary is missing.
5. Volumes = components joined by ridge, hip, valley or coplanar edges. Each volume becomes a kit by its plane
   count and edge types (1 sloped = shed, 2 + ridge = gable, 4 + ridge + 2 hips = hip, level = flat); anything else
   is `null` with the reason. A shed whose high side meets a taller volume becomes that volume's outshot.
   Before the hip test, an all-sloped group of 3 or more planes is tested for one common point (an inlier of every
   plane): 4 facets 90 degrees apart = pyramid, N facets at regular steps (3..12) = cone, partial when facets are
   missing behind an apex on the roof's edge. A hip with a ridge over ~1 m misses the common point and stays a hip.
5b. Caps of revolution (cone, dome, onion; vertical axis, Pottmann & Randrup 1998 meridian distance to a shaft +
   cap profile) are fitted to kit-null volumes and to roof clusters no volume explains. Points under a kit roof
   (inside its plan hull, no higher than its planes + the inlier band) belong to that roof. A cap needs 60 % inliers,
   3 of 4 quarters of its height and of its radius, >= 270 degrees of cover (or a partial cone on the hull edge),
   1 m of wall under it, and, in a leftover cluster, a wall seen under it. See
   [docs/research/roof-kit-primitives.md](../../../../docs/research/roof-kit-primitives.md).
6. Wall footprint from facade points under the roof; overhangs = roof rectangle minus walls.

Defaults and every tolerance are in `DEFAULTS` at the top of the script and in the settings log (entry 74, sparse path entry 117).

## Checked after the shell and the roof

`card_check.py` (run in Blender, or by the gate with `--card-check auto|require --card-stage shell|roof|all`):
walls inside each part's footprint must match length and width within 0.6 m and reach `wall_h` within 0.4 m;
roofs must have the card's number of sloped faces (gable 2, hip 4, shed/outshot 1, flat 0 plus a level top, pyramid
4, an N-gon cone N x arc/360; a round cone or dome has no face count), pitch
within 4 degrees, ridge direction within 8 degrees and ridge height within 0.4 m. Objects of parts that match
everything are named as passing (`card_check passed objects:`), which is what the repair loop may lock.
`roof_logic` (run by `mesh_check`) adds HOW the roof is built. A part whose kit has no registered checker fails.
