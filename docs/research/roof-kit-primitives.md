# Roof kit primitives: pyramid, cone and dome volumes, mixed-kit cards, one flat slab

Rules: [AGENTS.md, Research first](../../AGENTS.md#research-first).

Status: implemented (CI round 1 fixes: R5-R9 below)
Fix attempts: 1 (CI run #249: a flush verge, the eave band fitted as a cap, the cap base on the shaft, inside-out
apex roofs, and test fixtures that could not show what they claimed)

## 1. Root cause

### What failed (measured)

On `main` at `f5bdbbd`, spec 009 passed 8/8 unit tests on Ubuntu. A probe on the one building that still failed
`stage shell` gave 0/7 frames, IoU 0.097–0.38, and `top -75` / `-86 px` in two views. The probe also showed:

1. `card_model.py` refused to write `model.py`. Three volumes on the card had `kit: null`: a four-sided roof
   meeting at an apex (no ridge), an N-sided apse/bay roof meeting at an apex, and a tall round tower with a cap.
2. Because of that, `pf_fit.py` reported `ref: "hull"` and `3D: no audit` for the WHOLE building, not only for the
   three volumes.
3. Spec 009 noted a second, separate mismatch: a flat volume built from the card is 0.76 m taller than the card.

### R1. The card has no kit for an apex roof or a cap on a shaft

```python
# .claude/skills/360-outline-fit/scripts/structure_card.py:668-673  (volume_part)
    elif len(group) == 2 and types.count("ridge") == 1:
        kit = "building.gable"
    elif len(group) == 4 and types.count("ridge") >= 1 and types.count("hip") >= 2:
        kit = "building.hip"
    else:
        why = f"{len(group)} planes with edges {types}: not a kit shape"
```

The only kits are flat, shed, gable, hip and outshot. They come from CityGML codes 1000/1010/1030/1040 and OSM
`roof:shape` flat/skillion/gabled/hipped. Three common volume types get `kit: null`:

- **Pyramid.** Four planes meet at one point. N planes meeting at one point give hip edges only. When
  `ridge_pairs` (:521-535) finds two opposite facets whose top points meet, it marks that pair a "ridge". Its line
  is level, through the apex. The 4-plane group then reads as a **hip**. `roof_kit.gable_house(hip=True)` assumes
  one pitch all round and a ridge of length L − W. A rectangular pyramid has two pitches and no ridge, so it is
  built wrong (inferred from the code: the hip test runs first and nothing tests for a common apex).
- **N-gon or partial N-gon roof** (apse, bay, pavilion, turret): N ≠ 2 or 4 sloped planes, hips only, so
  "not a kit shape".
- **Round tower cap** (cone, dome, onion). A curved surface gives either no RANSAC plane (all points left over) or
  many small patches with flat and sloped tilts mixed: "flat and sloped planes in one volume" (:660), or minor
  patches under `min_part_m2`.

```python
# .claude/skills/360-staged-modelling/scripts/roof_kit.py:290      KITS = ("building.gable", ..., "building.flat")
# .claude/skills/360-staged-modelling/scripts/kit_checkers.py:24   "kits": [... five kits ...]
# .claude/skills/360-staged-modelling/scripts/card_check.py:30     EXPECT_SLOPED = {five kits}
# .claude/skills/360-outline-fit/scripts/card_outline.py:37        KIND = {five kits}
```

None of the four places that must agree on a kit (the card writer, the Blender builder, the Blender card check and
the numpy outline) can name these volumes.

### R2. One part without kit numbers drops the card for the whole building

```python
# .claude/skills/360-outline-fit/scripts/sil_ref.py:185-190  (card_prisms)
    for p in parts:
        try:
            v = card_outline.part_values(p, card)
        except (KeyError, TypeError, ValueError) as exc:
            return [], "part {} has no kit numbers ({})".format(p.get("id"), exc)
```

```python
# .claude/skills/360-outline-fit/scripts/pf_fit.py:288-294
        if self.prisms:                              # the card's volumes: independent of the model (R2)
            ins = cut_ok & sil_ref.in_card(self.prisms, A)
        else:                                        # the model's own hull: cannot show a model too small (R2)
            ins = cut_ok & in_convex(hull, A[:, :2], sil_ref.MARGIN) & (A[:, 2] <= zmax)
```

If one part fails, the function returns an empty list, so `self.prisms` is empty. Then the selection falls back to
the model's hull and `evaluate` skips the 3D audit (`pf_fit.py:662`). That throws away the card's selection for the
parts it CAN describe, and the world-metre audit with it. The prisms are also rectangles only (`in_card`,
`sil_ref.py:197-206`). A round or N-gon volume needs its own outline: its bounding square adds (4 − π)/4 = 21 %
of the square's area at the corners.

### R3. A flat volume is built 0.76 m taller than the card measured (separate cause, same schema pass)

```python
# .claude/skills/360-outline-fit/scripts/structure_card.py:714  (card: roof top = ridge_z, 0.15 m slab, no parapet)
        params["wall_h"] = round(ridge_z - ground - o["slab"], 3)
# .claude/skills/360-staged-modelling/scripts/roof_kit.py:215    (builder: 0.25 m slab + 0.6 m parapet + 0.06 coping)
def flat_house(bid, ..., slab=0.25, parapet_h=0.6, parapet_t=0.25, coping_over=0.04, coping_h=0.06, ...
# .claude/skills/360-staged-modelling/scripts/roof_kit.py:323-325  (from_card passes neither)
        elif kit == "building.flat":
            built[p["id"]] = flat_house(bid, ..., pr["wall_h"], ground_z=gz, **common)
```

The card sets the wall plate so that plate + 0.15 = the measured roof top. `from_card` builds plate + 0.25 + 0.6 +
0.06, which is 0.76 m higher. `card_outline` copies the builder (`card_outline.py:42`), so the outline fit and the
shell agree with each other but not with the card. `card_check` hides it: it skips the wall top for flat roofs and
has no roof-top check for them (`card_check.py:122-123`). The fix fits in this pass, because the same four files
change: the card already writes the 0.15 m it assumes, and the builder only has to use it.

### R4. A wrong card volume passes on the other volumes' median (found while writing the multi-volume test)

`pf_fit.py` `evaluate` passes a frame when the median distance of ALL visible model edge samples is <= 4 px
(`r["pass"]`, the line after the per-part loop). On a building with several card volumes a tower whose edges are a
minority of the samples can be 1.5 m off (about 30 px at 35 m with fx 760) and the frame still passes; the card's
own regions follow the wrong card, so the cloud silhouette hides it too. Fix: for a model from the card
(`FROM_CARD`) every card volume with at least `PART_MIN_SAMPLES` (10, the count pf_fit already needs to report a
part: 20 px of outline at 2 px steps) visible scored samples must meet the same 4 px edge limit on its own
(`volumes_bad` in each record; fit_diag names the volume). No new number. Hand-written models keep the old rule
(their parts can be small details). Known-bad test: tests/test_roof_kit_primitives.py (tower 1.5 m low, dome
1.5 m sideways: the volume is named).

### CI round 1 (fix attempt 1): run #249 on `d2fb341`, four failures and their causes

Run #249: 4 of 6 jobs passed. `Build hygiene` failed on one kit build (the apse), and
`tests/test_structure_card.py` failed three cases, which skipped every later step, `Roof kit primitives` included.
Running the skipped steps locally found three more causes (R7 to R9).

**R5. A flush verge reads as "no roof above the gable".** The apse's back wall rises to the apex like a gable, and
its roof ends in that wall's face plane: no verge overhang. The rake probes sit exactly on the roof's edge, so the
vertical ray grazes it and misses.

```python
# .claude/skills/360-staged-modelling/scripts/roof_logic.py:454-467  (check_gables)
            # rakes: points along the two sloped top edges must sit just under (or inside) the roof
                    p = a.lerp(b, k / 10.0)
                    hits, q = [], p + Vector((0, 0, 0.001))
                    ...
                    if not hits:
                        poke = max(poke, 1.0)
```

Fix: the rake is the boundary of the wall's top, and the top lies on one side of the face. Each probe is moved 1 cm
to both sides of the face (the same 1 cm the poke test already allows), and the side under the roof counts.
Vertical faces carry no reliable inside/outside orientation there, so both sides are tried. A roof that stops more
than 1 cm short of the face still leaves both probes bare. New hygiene cases: `flush` (roof ends in the gable's
face plane) must pass, and `short` (roof stops 0.3 m before the gable) must fail for `gable` only.

**R6. The eave band under a gable or hip roof fits a cap of revolution.** RANSAC leaves the eave band, wall tops
and fascias out of the roof planes: 185 points on the clean gable cloud, 304 on the hip, all 2.4–2.9 m high and
0.15–0.45 m from the nearest plane. `cap_parts` fits caps to every roof point no plane holds:

```python
# .claude/skills/360-outline-fit/scripts/structure_card.py:1074, 1100  (cap_parts)
    kit_pts = np.zeros(len(R), bool)                  # only the planes' RANSAC inliers
    rest = np.flatnonzero(~kit_pts & ~null_pts & ~claimed)
```

A ring of those points fits a cap as low as the height bound allows (h = 2 × `ransac_thr` = 0.24 m), where the
3-of-4 height-quarter test (:1009) sits inside one inlier band and rejects nothing. The result was
`building.cone` / `building.dome` next to the gable and the hip. Fix, two geometric rules, no new number:
- `under_roof`: a point inside the plan hull of a kit volume's plane inliers, grown by one cell, and no higher than
  that roof's surface + `ransac_thr` belongs to that volume. A kit roof is convex, so its height over a point is the
  lowest of its planes. A tower or spire rising out of the roof stays out, because it is above the planes.
- The same 3-of-4 rule across the plan radius: a cap seen from above fills its disc, a ring only fills its rim.

**R7. The cap base slides down the shaft.** On the dome tower the fit put the cap base 0.83 m low (wall 7.17,
cap 3.88; truth 8.0, 3.0). `top_points` keeps up to `top_band` (0.6 m) of the shaft's face in the cells along the
rim, down to z 4.15 in the corner cells. The meridian profile had no shaft:

```python
# .claude/skills/360-outline-fit/scripts/structure_card.py:988  (revolution_fit)
            return meridian_dist(r, Q[:, 2], _profile(fam, s, p[4], b), p[2] + s * p[3])
```

so those points could only be met by a lower, wider cap. A dome meets its shaft tangentially, so inside the
0.12 m band its base is fixed only to h·√(2·`ransac_thr`/R) = 3·√(0.24/3) = 0.85 m: the error seen. Every start
converged to the same wrong minimum, so the cause is the model, not the optimiser. Fix: the meridian profile is the
part's own shape, a shaft plus a cap (`roof_kit.dome_house` / `cone_house`): the vertical line r = R below the
base, then the cap. The shaft pins R, and the cap's curvature then sets the base (wall 7.93, cap 3.07). The ring
tests count only the cap's inliers (z ≥ base − `ransac_thr`).

**R8. The apex roof solids were wound inside out.** `kit_shapes` wound every pyramid and cone roof face inward:
signed volume −14.3 m³ for the 9 × 6 pyramid, and negative for every cone. Walls and domes were right.

```python
# .claude/skills/360-staged-modelling/scripts/kit_shapes.py:222, 231
        faces.append((remap[i], remap[j], A))                       # underside facet (normal points up)
    roof = _compact(verts, faces)
```

Blender never saw it, because `roof_kit._solid` recalculates the normals. The numpy consumers did, and so does any
test that asks which faces look up. Fix: the faces are reversed. New test: every kit solid has a positive signed
volume.

**R9. The test fixtures could not show what they claimed to show.** These were found running the skipped step.
- `from_above` (tests/test_roof_kit_primitives.py:221) kept the top of each 0.1 m cell. At 60 points/m² a cell
  holds 0.6 points on average, so nothing hid the slab's underside: 25–50 % of the "roof" points sat 0.21 m below
  the top, more than the 0.12 m inlier band. RANSAC split every facet into parallel planes, cell normals turned
  non-planar (rms up to 0.11 m), and the pyramid lost a facet (3 planes, read as a cone). Fix: sample only the
  faces whose outward normal points up (`up_faces`). A convex roof solid shows only those to a camera above, which
  is now well defined because R8 fixed the winding.
- The renderer shaded faces by 45° sector (`off = SECTOR[int(round(az / 45)) % 8]`, :404). The faces of an octagon
  at yaw 0 point at ±22.5°, on a sector boundary, and `round()` (half to even) put two neighbouring faces in one
  sector: one shade, no edge.
- Faces one sector apart differ by 20 grey levels, a facet and its fascia by 5–15. pf_fit scores against
  `Canny(blur σ 1.2, 30, 80)`. A vertical step needs about 37 levels before Canny seeds it (measured: 34 none,
  40 found). So the known-good apse failed the per-volume gate on edges the "photo" could not show, while the card
  matched the photo to the pixel (checked by projecting the card's edges onto the frame).
- No flat-shading palette fixes that. Walls, fascias, roof facets, ground and sky would need about 10 levels 40
  apart in 0..255 for every pair that can meet (≈ 360 levels).
- Fix: sectors start at 10° (`floor`), so no face at a multiple of 7.5° sits on a boundary. The renderer also
  draws every model crease (not the ground line) that its own z-buffer shows, as a 1 px line 70 levels off the
  face under it: the line that trim, shadow and fascia boards make on a real building. Hidden creases stay hidden,
  so the known-bad cards (tower low, dome moved) still fail on their own volumes.
- `tests/test_shell_fit_rootcause.py:186` asked for more than a fixed 10 % of points outside when a volume is
  missing. R3 dropped the default parapet from flat roofs, so the wing's surface, and its share, fell to exactly
  10.0 %. The check now asks for the share it can derive: the building's points beyond the main volume's plan edge
  + tol, with that edge moved one audit cell (0.1 m) either way (9.7 %–10.0 %; the audit reports 10.0 %).

## 2. Prior art

Licences were read from each project's own LICENSE file on 2026-12-20.

| Source | Link | Licence (from its LICENSE file) | What it does | What we take |
|---|---|---|---|---|
| OSM Simple 3D Buildings, `roof:shape` | wiki.openstreetmap.org/wiki/Key:roof:shape, /Simple_3D_Buildings | wiki text CC BY-SA 2.0 (page footer) | Roof taxonomy: flat, skillion, gabled, hipped, pyramidal, cone, dome, onion, round, half-dome, ... Parameters: `roof:height` (facade height = height − roof:height), `roof:angle`, `roof:direction`, `roof:orientation` | The taxonomy and the one number an apex roof needs: its rise (`roof_h`) above the wall plate. No OSM data is used. Code copied: no |
| CityGML 2.0 roof type code list (SIG 3D) | sig3d.org/codelists/standard/building/2.0/_AbstractBuilding_roofType.xml | no licence statement in the file (a public code list) | LoD2 roof codes 1000 flat … 1070 pavilion, 1080 cone, 1090 copula, 1120 pyramidal broach, 1130 combination | The mapping kit ↔ standard code (table in section 3), so a card stays readable by LoD2 tools. Code copied: no |
| OSM2World | github.com/tordanik/OSM2World | MIT ("Copyright 2010–2026 OSM2World contributors", LICENSE.txt) | Builds 3D buildings from the Simple 3D Buildings tags, roof shapes included | Confirms that the roof types above are built as separate parametric roof classes on a footprint polygon. Its roof classes were not read (the source path 404'd), so no number is taken from it. Code copied: no |
| Blosm (blender-osm), release branch | github.com/vvoovv/blosm | GPL-3.0 (LICENSE) | Blender add-on with roof generators per shape (flat, gabled, hipped, pyramidal, mansard, ... per its wiki entry also dome and onion) | The idea of one generator per roof shape on a footprint polygon. GPL: never copied into this MIT repo. Code copied: no |
| bpypolyskel | github.com/prochitecture/bpypolyskel | GPL-3.0 (LICENSE) | Straight-skeleton hip roofs on arbitrary polygons | The pyramid/cone facets here are the straight skeleton of a convex footprint whose faces all have the same rise (the skeleton of a regular polygon is its spokes to the centre), so no skeleton library is needed. For irregular footprints the GPL add-on stays a separate install (already in roof_kit's docstring). Code copied: no |
| trimesh `creation` | github.com/mikedh/trimesh, trimesh.org/trimesh.creation.html | MIT ("Copyright (c) 2023 Michael Dawson-Haggerty", LICENSE.md) | `cone(radius, height, sections)`, `cylinder`, `revolve(linestring, sections)`: a solid of revolution from a 2D profile | The construction of a cap: revolve a profile r(s) about the vertical axis with a fixed number of sections. Not imported: Blender's Python and the CI checks job do not ship trimesh, and the closed solid needs the same vertices in Blender and numpy (one shared module). Code copied: no |
| Pottmann & Randrup 1998, "Rotational and helical surface approximation for reverse engineering", Computing 60:307-322 | doi.org/10.1007/BF02684378 | paper | Fitting a surface of revolution to points: the distance from a point to the surface is its distance to the profile curve in the meridian plane | The cap fit: residual = distance in the (r, z) meridian plane to the profile, axis held vertical (the card's `up`). Code copied: no |

No open-source tool fits directly. The parametric shapes above all take OSM data or a mesh as input. Our input is a
card fitted from a sparse SfM cloud, and it must give the same solid in Blender (bmesh) and numpy (pf_fit). The new
code is therefore one small shared module of vertex/face lists (`kit_shapes.py`, pure Python) plus the detection
glue in `structure_card.py`.

## 3. Method

### Kits (schema `structure-card/1`, three new kit names, no new top-level keys)

| kit | footprint | roof | params (metres, degrees) | CityGML / OSM |
|---|---|---|---|---|
| `building.pyramid` | rectangle L × W | 4 facets meet at one apex above the centre | `cx cy yaw_deg length width ground_z wall_h roof_h eave_over` | 1070 pavilion / `pyramidal` |
| `building.cone` | regular N-gon (`sides` ≥ 3) or round (`sides` 0), whole (`arc_deg` 360) or partial (`arc_deg` < 360: apse, bay, half-turret) | N facets (or a round cone) meet at one apex above the axis | `cx cy yaw_deg radius sides arc_deg ground_z wall_h roof_h eave_over` | 1080 cone / `cone`, `pyramidal` on an N-gon |
| `building.dome` | regular N-gon or round shaft (a tower is a tall `wall_h`) | a cap of revolution: dome (`bulge` 1) or onion (`bulge` > 1) | `cx cy yaw_deg radius sides ground_z wall_h cap_h bulge eave_over` | 1090 copula / `dome`, `onion` |

Notes:
- `radius` is the distance from the axis to the wall faces. That is the apothem of an N-gon and the radius of a
  circle, so the same number means the same thing for every `sides`.
- `roof_h` is the rise of the roof underside from the wall plate to the apex (OSM `roof:height`).
- `cap_h` is the cap's height from the wall plate to its top.
- A square tower with a pyramid cap is a `building.pyramid` with a tall `wall_h`. A round or octagonal spire is a
  `building.cone`.

Geometry (one module, `360-staged-modelling/scripts/kit_shapes.py`, pure Python, used by `roof_kit` and
`card_outline`, so the shell and the outline model are the same solid):
- **Apex roofs.** The underside passes through the wall line at the plate and through the apex `roof_h` above it.
  This is the same rule as the gable kit: the roof underside meets the plate at the wall line, so no gap can be
  typed in.
- **Eave outline.** It is the wall outline scaled about the apex by λ = 1 + `eave_over` / inradius (inradius =
  `radius`, or W/2 for a pyramid). A homothety keeps every facet planar and the eave level. For a regular N-gon the
  overhang is `eave_over` on every side. A rectangular pyramid gets `eave_over` on the long sides and
  `eave_over`·L/W on the ends. Adjacent facets of different pitch still meet in one hip line.
- **Slab.** The top is the underside raised by th = slab / cos(pitch over the nearest wall), as for the gable.
- **Partial polygon.** Its outline is the arc's vertices plus the axis point. The back faces are vertical, and the
  back wall rises to the apex like a gable wall (its rake lies in the end facet).
- **Round.** 24 segments: the chord sagitta r(1 − cos 7.5°) = 0.0086 r stays under the card's 0.12 m inlier
  distance up to r = 14 m.
- **Dome cap.** A closed solid from the plate to the top. Profile r(s) = R·√(1 − s²)·(1 + (bulge − 1)·sin πs),
  s = (z − plate)/`cap_h`, R = `radius` + `eave_over`. bulge 1 is a hemisphere stretched to `cap_h`. bulge > 1
  swells above a neck of radius R, as an onion does. 8 rings: the sagitta of a 11.25° arc is 0.5 % of R.

### Card (structure_card.py, from the cloud)

1. **Apex test before the hip test.** This applies to an all-sloped group of N ≥ 3 planes with no valley.
   - Solve the least-squares common point x* of the planes. Accept when max_k |n_k·x* + d_k| ≤ `ransac_thr`: the
     apex must be an inlier of every plane, in the same band each plane was fitted to.
   - x* must also lie within one cell of the group's plan hull and no lower than the group's 98th-percentile
     height − `ransac_thr`.
   - A hip roof with ridge length ℓ: two planes hold the ridge, and the two end planes pass ℓ/2 beyond the ridge
     centre. The best common point therefore misses all four by (ℓ/4)·sin(pitch). That is > 0.12 m for ℓ > 0.96 m
     at 30° (shorter for steeper roofs), so a hip with a measurable ridge stays a hip. A hip with a shorter ridge is
     a pyramid within what the cloud can measure.
     (Corrected while implementing: the first draft said (ℓ/2)·sin(pitch) and a 2 × `ransac_thr` band.)
2. **Pyramid or cone.**
   - Pyramid: N = 4, two pairs of opposite normals (horizontal directions within 20° of opposite, the same cosine
     −0.94 `ridge_ok` uses) and the pairs 90° ± 20° apart. Then yaw = the azimuth of one pair. Length, width and
     overhangs come from the roof and facade extents (the existing footprint code). roof_h = median over facets of
     (distance from the apex to that facet's wall) × tan(pitch).
   - Cone: the facet azimuths are sorted, and step = the median gap. Every gap must be a whole number of steps
     ± 20°, and `sides` = round(360/step) must lie in 3..12. Otherwise the group goes to the revolution fit (a round
     cone found as uneven facets).
   - Whole or partial: when facets are missing (a gap of more than one step) and the apex lies within one cell of
     the roof points' plan hull boundary, the polygon is partial (an apse's apex sits on its back wall). Arc =
     360° − largest gap + one step; yaw = the middle of the arc. Otherwise it is whole, and a missing facet was only
     unseen.
   - Radius: the median, over facade points in the arc, of max_k (p − axis)·u_k (the support function of the convex
     polygon equals `radius` on its walls). It needs ≥ 50 facade points, the existing `wall_ok` floor. Otherwise use
     the roof's support function at the 98th percentile − `default_overhang`.
3. **Revolution fit.** It runs on the points of every group still `null`, and on clusters (grid components) of
   roof points no kit part explains with area ≥ `min_part_m2`. The axis is vertical (`up`).
   - Free values: axis x, y, base z_b, height h, base radius R (and bulge for an onion). They are fitted by
     `scipy.optimize.least_squares` (soft-L1) to the meridian-plane distance from each point to the profile polyline
     (Pottmann & Randrup 1998). The start comes from the cluster's top points and percentiles.
   - Families: cone r = R(1 − s), dome (bulge 1), onion (bulge in (1, 1.6]).
   - Choice: the fewest free values whose inliers (within `ransac_thr`, the plane inlier band) explain
     `min_explained` (0.6) of the points. That is the same share a whole card must explain. Between cone and dome,
     the larger share wins. The onion is taken only when neither passes.
   - Acceptance, all required:
     - The inliers cover ≥ 270° of azimuth in 30° bins (the axis is fixed only by points on opposite sides). The
       exception is a cone whose axis lies within one cell of the points' hull boundary: it is partial (a round apse),
       with arc = the covered azimuth rounded to 15°.
     - They span ≥ 3 of the 4 quarters of the cap height. A ring of eave points is not a cap.
     - R ≥ 2 cells (a narrower cap is a finial: minor) and h ≥ 2 × `ransac_thr`.
     - At least `MIN_WALL_H` (1 m) of wall stands under the cap.
     - A cap found in a leftover cluster, not in a kit null volume, needs a wall seen under it (≥ 50 facade points
       around the axis). A cap no wall stands under is a tree crown or clutter, not a building volume.
   - Kit: a cone becomes `building.cone` with `sides` 0. A dome or onion becomes `building.dome`, with `wall_h` =
     z_b − ground and `cap_h` = h.
   - A kit null volume is fitted on its own points plus the unexplained roof points over its plan hull. If the fit
     is accepted, the cap replaces it.
4. **Flat.** It keeps wall_h = ridge_z − ground − slab and now writes `slab` (0.15) and `parapet_h` (0.0) into its
   params. A reviewer who sees a parapet sets `parapet_h` and lowers `wall_h` by the same amount.

A kit null part now records `fit.outline` (the plan convex hull of its points, ≤ 32 vertices) and `fit.z_top` (98th
percentile). This uses no new kit numbers, only what the points show, so the outline fit can still select its
points.

### Builder and checks

- **roof_kit.** It gets `pyramid_house`, `cone_house` and `dome_house`. `from_card` builds them. The flat kit passes
  the card's `slab` and `parapet_h` (default 0.15, 0.0; coping only with a parapet). `KITS` and
  `kit_checkers.REGISTRY` list the three new kits.
- **card_check, shell stage.** It compares the wall footprint with the kit's own footprint extents (rectangle,
  N-gon, circle).
- **card_check, roof stage.** The expected sloped-face count is pyramid 4 and cone N·arc/360. A round cone or a dome
  has no face count (its segments are not separate planes in the photos). The pitch is checked against the kit's
  own facet pitches. The top is checked against `fit.ridge_z` ± 0.4 m. The flat kit's wall plate is checked now
  that its parapet is explicit.
- **roof_logic** runs unchanged. Apex facets end in a point, so `ridge_pairs` (top edge < 0.5 m) never pairs them.
  The partial polygon's back wall is a gable whose rakes lie in the end facets.

### Outline model and silhouette

- **card_outline / card_model.** They build the same solids from `kit_shapes`. The free parameters are centre,
  yaw (not for a whole round volume), radius or length/width, wall, and `roof_h` or `cap_h`, plus eave when the
  card has it. `sides`, `arc_deg` and `bulge` stay constant. Bounds are the card's resolution, as in spec 009:
  - radius ± 1 cell (a half-extent, like each side of length ± 2 cells);
  - roof_h ± (inlier + cell × tan pitch), the same as the plate;
  - cap_h ± (inlier + cell);
  - polygon yaw ± atan(cell / corner radius).
- **Edges.** Polygon walls give corners and hips. Round shafts and round cones give view-dependent outline edges
  (`view_edges`, which pf_fit already supports): the vertical tangent lines of the shaft, and the cone's tangent
  generators from the apex (the tangent points of the line through the camera and the apex, where it meets the eave
  plane, Q, on the eave circle). A dome's outline has no edges; IoU scores it.
- **sil_ref.** `card_prisms` returns (regions, why, skipped):
  - a convex plan outline + top for every part with kit numbers (rectangles exactly as before; N-gon, circle and
    partial arc by their eave outline; grown by MARGIN through the edge lines);
  - the recorded `fit.outline` for a null part;
  - the model's hull only for null parts with no outline (older cards), listed in `cloud.skipped`.
  The 3D audit runs whenever at least one region exists. `fit_diag` names the parts that fell back to the hull.

### Thresholds (none new and none tuned)

- `ransac_thr`: the apex band and the revolution inlier band.
- `min_explained` (0.6): the revolution inlier share.
- 20° (cos −0.94, `ridge_ok`): azimuth tolerance.
- 50 facade points (`wall_ok`).
- `min_part_m2`, `default_overhang`, cell: structure_card DEFAULTS.
- 2 cells: the smallest cap radius the 0.5 m grid resolves.
- 270°: three of four quadrants, the axis fixed from both sides.
- 3..12 sides: beyond 12 a facet is < 30° wide and RANSAC on a sparse cloud cannot separate them, so the round fit
  takes over.

### Limits

- Irregular polygons, L/T plans with valleys, and a cap whose axis is not vertical stay `null` (straight skeleton:
  bpypolyskel, separate GPL install).
- Domes are whole only (no half-dome kit yet).
- A cap standing on another roof (not on the ground) keeps the card's ground_z and a tall `wall_h`.
- Shaft taper, drums and lanterns are details for the roof stage.

## 4. Tests

Known-good (must pass):
- Synthetic clouds sampled from the three kit solids (noise σ = 0.03 m, a 0.5 m-cell density) give the right kit:
  - a pyramid on 9 × 6 m: kit, apex height ±0.25 m, length/width ±0.5 m;
  - a regular octagon (`sides` 8): sides and radius ±0.3 m;
  - a half-octagon apse: arc 180;
  - a round cone tower: `sides` 0;
  - a dome tower;
  - a hip roof (ridge 4 m) stays `building.hip`.
- `kit_shapes` solids are closed (every edge in exactly two faces). The apex and plate heights match the params.
  The eave is level. Partial polygons close at the back.
- `card_outline.part_geometry` and `kit_shapes` give the same vertices, so the outline equals the shell.
- A synthetic multi-volume card (gable nave + half-octagon apse + square pyramid tower + round dome tower, on
  sloped ground):
  - `card_model.py` writes a model;
  - `pf_fit.py` on rendered silhouettes of the truth passes every frame with IoU ≥ 0.9 at the card's numbers;
  - the 3D audit holds < 5 % outside.
- `sil_ref.card_prisms` on a card with one null part returns regions for the others plus the null part's outline,
  and the audit runs.
- Blender:
  - every new kit built by `roof_kit` passes `mesh_check`'s roof rules;
  - `from_card` on the multi-volume card passes `card_check`;
  - the flat kit from the card has its roof top at ground + wall_h + 0.15.

Known-bad (real failures, must fail; each one also goes in `tests/known_bad/`):
- A four-facet roof meeting at an apex comes out as a hip, or as kit null: the apex test must make it a pyramid.
- An N-gon apse or a round tower cap is kit null, so `card_model.py` refuses the building.
- One kit null part drops the card selection and the 3D audit for the whole building: `ref` must stay card-based
  for the other parts.
- A pyramid tower built 1.5 m too low, or a dome tower moved 1.5 m sideways, against the same silhouettes: pf_fit
  must fail it (IoU < 0.9 in the affected views or the parameter ends on its bound) and the 3D audit must show the
  offset.
- The flat kit built from the card stands 0.76 m above the card's roof top (0.25 slab + 0.6 parapet + 0.06
  coping vs a 0.15 slab).
- Blender: a cone-kit card built as a pyramid (wrong face count), or a pyramid with the apex 1 m off `fit.ridge_z`,
  fails `card_check`.

Where the heavy runs go: `HANDOFF.md`, "Run on Ubuntu": the unit tests, then the card, `card_model.py` and
`pf_fit.py` again on the building that failed. Pass rule: no `kit: null` among the three volume types, `ref: card`,
and the 3D audit present.
