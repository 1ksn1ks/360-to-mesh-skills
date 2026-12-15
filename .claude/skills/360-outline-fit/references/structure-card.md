# Structure card (`structure.json`, schema `structure-card/1`)

A short, checkable description of WHAT an object is made of, written from the dense cloud before anything is
modelled, reviewed by a person, then locked. The model is built from it (`roof_kit.from_card`) and checked against
it after the shell and after the roof (`card_check.py`). The card holds kit names and kit numbers only: no
location, no object-specific code.

Written by [`scripts/structure_card.py`](../scripts/structure_card.py) (CPU, numpy + scipy + open3d). It reads only the
object's box from the cloud, in chunks, so a multi-GB splat PLY never loads whole.

```bash
O=.claude/skills/360-outline-fit/scripts
python3 $O/structure_card.py --cloud raw/reconstruction/dense.ply --box=-6,-4,8,7 --id b01 --out wiki/b01/structure.json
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
| `kit` | `building.flat`, `building.shed`, `building.gable`, `building.hip`, `building.outshot`; `null` = needs review (L/T plans, valleys, mixed flat and sloped planes) |
| `params` | kit numbers only, metres and degrees: `cx cy yaw_deg length width ground_z wall_h`, plus `pitch_deg eave_over` (sloped) and `gable_over` (gable) |
| `parent`, `joint` | `rigid` (free-standing), `contact` (an outshot against its parent's wall), `hinge` (moving parts, other domains) |
| `symmetry` | `[{param: pitch_deg, with: [part ids]}]`: volumes that share one pitch |
| `fit` | `inlier_rms`, `uncovered` (share of the roof rectangle with no point), `planes`, `edges`, `ridge_z`, `eave_z`, `walls_seen`, `needs_review` (why, when `kit` is null) |

## How a card is made

1. Crop the box (plus `pad`), drop low-opacity splats, apply `--align`.
2. Ground: histogram peak (above). Roof points: the top `top_band` of each 0.5 m cell above `min_roof_h`.
3. Planes: Open3D `detect_planar_patches` (Araújo & Oliveira 2020; [`planes_o3d.py`](../scripts/planes_o3d.py)).
   A voxel grid and a statistical outlier filter are used only to find the patches. Inliers come from the full
   roof cloud, within 3 robust-sigma of each plane, and each plane keeps its largest DBSCAN cluster. A plane
   steeper than `max_slope_deg` is a facade strip; a patch stacked under a larger patch in the same plan cells
   (a wall top under an eave) is not roof. Coplanar neighbours merge. There is no numpy fallback.
   Run 49409886034 failed the eave check and the hip at 7 cm of noise. The finder is frozen; the cause is in
   `docs/research/plane-detection-open3d.md`.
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
6. Wall footprint from facade points under the roof; overhangs = roof rectangle minus walls.

Defaults and every tolerance are in `DEFAULTS` at the top of the script and in the settings log (entries 89, 90 and 91).
Plane-finding numbers (voxel, radius cap, min edge, DBSCAN, the 3-sigma band) are in
`docs/research/plane-detection-open3d.md`, not in `DEFAULTS`.

## Checked after the shell and the roof

`card_check.py` (run in Blender, or by the gate with `--card-check auto|require --card-stage shell|roof|all`):
walls inside each part's footprint must match length and width within 0.6 m and reach `wall_h` within 0.4 m;
roofs must have the card's number of sloped faces (gable 2, hip 4, shed/outshot 1, flat 0 plus a level top), pitch
within 4 degrees, ridge direction within 8 degrees and ridge height within 0.4 m. Objects of parts that match
everything are named as passing (`card_check passed objects:`), which is what the repair loop may lock.
`roof_logic` (run by `mesh_check`) adds HOW the roof is built. A part whose kit has no registered checker fails.
