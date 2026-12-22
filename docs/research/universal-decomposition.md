# Universal decomposition: calibrated views → metric procedural mesh

Status: architecture proposal, revision 8 · 2026-12-22. Revision 3 verifies the remaining licences
against their LICENSE files (§9) and implements build steps 1–3 as Spec 011 (§13). Revision 4 implements
steps 4–5 (MDL selector, grouping and arrays, `card.json`) as Spec 012 (§14). Revision 5 adds stage 2
segmentation, parent-plane locking from repeated children and the repair tree as Spec 013 (§15). Revision 6
adds the watertight manifold3d builder, the Blender 4.2 LTS bridge and the real-cloud CLI as Spec 014 (§16).
Revision 7 adds the per-part multi-view renderer with evidence from photographs, the recess / opening repair,
missing volumes from views and the cropped, seam-closed wrap as Spec 015 (§17). Revision 8 closes the
open items of §17.6 as Spec 016 (§18): a gain stop on the recoded data, free space from visibility, photographs
with real-world effects, a remeshing study, missing volumes in the part families, speed, and recesses in curved
faces.

**Decision.** Parts and primitive families are chosen from surface geometry alone. A kinematic
normal test proposes the top 2–3 candidate families per patch. Minimum description length (MDL),
scored against measured per-source noise and against multi-view silhouette, free-space and crease
evidence, picks the winner. A residual-driven repair tree with a relative-gain stop fixes failures
or falls back to a watertight remeshed surface. No stage knows object categories. AI/VLM agents
name parts, tag clutter and suggest splits; they never supply a number or choose a family.

**Project rules this revision enforces**

- **No SAM** of any version. Material and part boundaries come from multi-view photometric and
  chromaticity edges, 3D lines and normal breaks.
- **Commercial-safe only.** Our repo is MIT. GPL tools are separate installs called over file I/O.
  AGPL and non-commercial code or weights are excluded, including when they arrive as a
  dependency's default (section 9).

### Changes in revision 2

| # | Review item | Where |
|---|---|---|
| 1 | SAM2 / `sam_id` removed | §1, §2, §3 |
| 2 | LIMAP detector and matcher pinned to commercial-safe options | §1, §9 |
| 3 | MVS scoped to per-object view subsets; per-source bias and confidence | §1, §2 |
| 4 | Mesh fallback repriced at 14–20 bits/vertex with calibrated λ | §6 |
| 5 | Silhouette, free-space and crease-to-edge terms inside MDL | §6 |
| 6 | N-gon init from a circular harmonic spectrum; IRLS refinement with one-sided ray tangency | §5 |
| 7 | Soft LIMAP boundaries, 2DGS normal down-weighting near creases, top-k families, watertight wrap, seam locking, new repair budget, SuperDec candidate | §3, §4, §6, §8 |

### Changes in revision 3

| # | Item | Where |
|---|---|---|
| 1 | COLMAP, Open3D, gsplat, QuadriFlow and SuperDec read from their own LICENSE files | §9 |
| 2 | SuperDec: code MIT, released checkpoints trained on ShapeNet (non-commercial terms), so the weights are excluded | §6, §9 |
| 3 | Spec 011: synthetic generator, noise model, kinematic classifier, N-gon estimator, with three method refinements found while testing | §13 |

### Changes in revision 4

| # | Item | Where |
|---|---|---|
| 1 | Spec 012: every family priced on the same thinned points; hard free-space reject; 30-bit tie rule; λ grid | §14.1–14.3 |
| 2 | L_3D codes an inlier's position on the observed part of the surface and an inlier/outlier flag per point | §14.3 |
| 3 | Silhouette term codes the observed contour; crease term is two-sided | §14.3 |
| 4 | Arrays found from family-free descriptors; the base family is chosen on the pooled members | §14.4 |
| 5 | `card.json` emitter and validator with locked welded seams and a manifold3d build block | §14.5 |

### Changes in revision 5

| # | Item | Where |
|---|---|---|
| 1 | Section 3 affinity rewritten as log-odds: a 3D line or colour edge halves the odds, never cuts alone (B11) | §15.1, §15.3 |
| 2 | Thin structures found by peeling linear points (a1D ≥ 0.5) after surface patches | §15.3 |
| 3 | Patches to parts by local convexity (LCCP); tubes are whole parts | §15.3 |
| 4 | Parent plane locked to a child array's support plane when MDL agrees | §15.3 |
| 5 | Repair tree: family action refits all top-k families (B7 in 1 action); stop rules of §8 | §15.3 |
| 6 | Found while coding: a second, bilaterally filtered pass of the edge odds; per-point spacing h; robust tube PCA; a width-based strip test; a density-contrast cluster pass; convex-cell assembly with a touch rule | §15.5 |
| 7 | Found while coding: two fit fixes (unobserved prism faces re-measured in the refined frame; round outlines need curvature above noise), fit at a part's own noise and price at the scene's | §15.5 |

### Changes in revision 6

| # | Item | Where |
|---|---|---|
| 1 | Builder: card → closed solids with manifold3d (Apache-2.0, optional), tessellation at σ̄, per-part check and inversion fix | §16.1, §16.3 |
| 2 | Weld closes a seam gap up to the 3σ̄ contact rule by moving the child, never the parent; larger gaps are reported, not closed | §16.3 |
| 3 | Watertight fallback is an offset wrap (dilate, fill, erode) closed by manifold's level set, not Screened Poisson | §8, §16.3 |
| 4 | Independent numpy watertight check before any file is written; OBJ / GLB / PLY with per-part groups and measured median colour | §16.3 |
| 5 | Real-cloud CLI: own PLY reader (plyfile is GPL-3.0), PCA + MST normals, σ and σ_n measured from the cloud | §16.2, §16.3 |
| 6 | Blender 4.2 LTS bridge over files, checked by the existing `mesh_check.py` | §16.3 |

### Changes in revision 7

| # | Item | Where |
|---|---|---|
| 1 | Per-part z-buffer render from real `frames.json` poses: id map, silhouette / occluding contours, seams, visible creases | §17.3 |
| 2 | Free space and edges from the photographs (sky mixture, Y/u/v gradient edges at a Rayleigh false-alarm threshold), attributed to parts | §1, §17.3 |
| 3 | MDL view terms take occluder depth and contour edges; the pipeline re-scores parts with attributed evidence | §6, §17.3 |
| 4 | Recess / opening action: signed residuals, difference model, cutter extrusion as a `subtract` join | §8, §17.3 |
| 5 | Missing volumes: carving by free space, support from outlines in ≥ 3 views ≥ 30° apart, MDL acceptance | §8, §17.3 |
| 6 | Wrap cropped to its support and closed against locked neighbours; σ̄ decimation; optional QuadriFlow in Blender | §8, §17.3 |

---

## 1. Pipeline stages and exact I/O

All coordinates are metric, in the georeferenced scene frame (Z up). Units: metres, radians, bits.

| # | Stage | Input | Output |
|---|---|---|---|
| 0 | Capture and calibration (existing) | Video, `frames.json` (`c2w` 4×4, `K`, `w`, `h` per crop), sparse COLMAP/GLOMAP | same |
| 1a | View subset | Object bounding box, `frames.json` | `views.json`: 150–300 crops per object, chosen for visibility of the box and even angular coverage (greedy max-min azimuth/elevation spread) |
| 1b | Depth sources | Subset crops + poses | Per source `s ∈ {mvs, mapany, 2dgs}`: depth + normal maps. COLMAP MVS runs **only on the subset**, never on the whole scene |
| 1c | Bias correction and fusion | Depth maps, sparse SfM points, LIMAP 3D lines | `fused.ply`, per point: `x y z nx ny nz sigma sigma_n src w_src n_views chroma_u chroma_v crease_dist clutter` |
| 1d | 2D evidence | Subset crops | `edges/<frame>.npz`: DeepLSD/SOLD2 segments + photometric/chromaticity edge map · `free/<frame>.png`: sky/free-space mask (no learned segmenter) · `lines.json` (LIMAP 3D lines) · `clutter.json` (VLM 2D boxes in ≥ 3 views, triangulated to 3D volumes) |
| 2 | Patch segmentation | `fused.ply`, `lines.json` | `patches.json`: `[{id, point_idx[], boundary: [{line_id, hard}], area_m2}]` |
| 3 | Kinematic classification | Patch points, normals, σ, σ_n | per patch `{k, C[6], candidates: [{family, params, score}] (top 2–3), rms_eps}` |
| 4 | Grouping | Classified patches | `parts.json`: `[{id, patch_ids[], shared_axis or shared_dir, symmetry: {type: rot/trans, N or t, count, mask}}]` |
| 5 | MDL family selection and fit | Parts, points, 2D evidence | `card.json` (schema below) |
| 6 | Build | `card.json` | `model.blend` (live modifiers / geometry nodes), `model.glb` (baked, watertight, game-ready) |
| 7 | Verify and repair | `model.glb`, subset crops, poses, `free/`, `edges/` | `verify.json` per part `{pass, edge_px_median, iou or contour_px, n_views, repair_tree}`; failing parts loop to stage 5 |

### Sky and free-space masks without a learned segmenter

A pixel is free space in view v if its ray hits no fused surface within the scene bounds **and**
its brightness and chromaticity fall inside a per-image sky model: a 2-component Gaussian mixture
fitted to the top 10 % of the image, kept only if it is consistent with depth-less rays. Pixels
that fail either test stay "unknown" and are never used as free-space evidence.

### Material boundaries without a learned segmenter

- Per fused point, chromaticity `(u, v) = (R, G)/(R + G + B)` is the median over the views that see
  it, after per-image exposure normalisation.
- An edge between neighbouring points is a **material boundary** if `|Δ(u, v)| > 3·σ_chroma` and the
  same 2D chromaticity edge is seen in ≥ 3 views.
- These combine with LIMAP lines and normal breaks in stage 2.

### `card.json`

```json
{
  "parts": [{
    "id": "p07",
    "family": "ngon_revolve",
    "params": {
      "axis_point": [12.31, -4.02, 0.0], "axis_dir": [0.0, 0.003, 1.0],
      "N": 8, "theta0": 0.174,
      "profile": [{"z": 21.40, "R": 1.92}, {"z": 22.10, "R": 2.31}],
      "profile_segments": [{"type": "arc", "z0": 21.40, "z1": 23.05}]
    },
    "dl_bits": 595.4, "rms_over_sigma": 1.12, "n_points": 3810, "n_views": 41,
    "evidence": ["mvs", "limap", "silhouette"], "status": "verified",
    "repair_tree": {"depth": 1, "retries": 1, "actions": ["split@z=23.05"]}
  }],
  "joins": [
    {"a": "p03", "b": "p07", "op": "union", "seam": "weld",
     "seam_curve": "auto", "tolerance": "sigma", "locked": true},
    {"a": "p03", "b": "p09", "op": "subtract", "seam": "none", "locked": false}
  ],
  "build_order": ["p03", "p07", "p09"]
}
```

- **`joins`** is the only place parts are combined. `union` and `subtract` run in `build_order`
  through manifold3d, so the result is always manifold.
- **`seam: weld`** makes both parts share one boundary loop: vertices merged within σ̄.
- **`locked: true`** means later repairs on either part are refitted *with the seam as a
  constraint*; they may not move it.

Families: `prism`, `extrusion` (2D outline on a plane + depth), `sweep` (profile along a 3D curve,
includes helix), `ngon_revolve` (N ∈ {3…16, ∞}), `loft`, `superquadric`, `array` (wrapper: base
part + generator + count + missing-member mask), `mesh` (fallback).

---

## 2. Noise model: per source, measured, with bias

Dense sources do not fail in the same way. MVS noise is roughly Gaussian. Learned depth
(MapAnything) and 2DGS show **systematic bowing** and range-dependent drift, which is not Gaussian
noise and must not be averaged in as if it were. Each source is therefore modelled separately.

### Per-source bias correction

For each source s and view v, fit a low-order correction in inverse depth against an anchor set
(sparse SfM points + points on LIMAP 3D lines visible in v):

```
1/z_corrected = a_sv · (1/z_raw) + b_sv + c_sv · x̂ + d_sv · ŷ + e_sv · r̂²
```

`x̂, ŷ` are normalised image coordinates and `r̂² = x̂² + ŷ²`. Fit by Huber regression; keep only
the terms that lower the anchors' DL (section 6). After correction:

- `σ_s(z)`: 1.4826·MAD of anchor residuals per depth bin, per source.
- `w_s(z)`: source confidence = `1/σ_s(z)²`, set to 0 where fewer than 50 anchors support the bin.
- **MapAnything-Apache:** the reviewer reports drift beyond about 20 m. Until we measure it on our
  data, its weight is 0 beyond 20 m from the camera, and it never overrides MVS where MVS has
  support.

### Fusion

Per fused point: the weighted median over sources, with weights `w_s`. `src` records the dominant
source; `σ_i = σ_src(z_i)`. The MDL data term always uses that per-source σ_i, never one pooled σ.

### Point noise σ_i and normal noise σ_n,i

```
σ_i   = max( σ_src(z_i),  κ · (z_i / f_i) / max(sin β_i, 0.1) )      # metres
```

- `f_i` focal length in pixels; `β_i` the largest triangulation angle among views that see the
  point; κ the matching precision in pixels.
- **Calibrate κ:** fit large planes by RANSAC; set κ so the median predicted σ_i on those planes
  equals `σ̂ = 1.4826 · MAD(d)` of point-to-plane distances.
- `σ_n,i`: 1.4826·MAD of the angle between point normals and the plane normal on the same planes,
  per source and depth bin.
- **2DGS normals near creases:** 2DGS smooths normals across sharp edges. For points with
  `src = 2dgs`, divide the normal weight by `1 + (2h / max(crease_dist_i, h/4))²`, where
  `crease_dist_i` is the distance to the nearest LIMAP 3D line. Within about 2h of a crease their
  influence drops by roughly 5× or more.
- `σ̄` for a part = median σ_i over its points; `R` = bounding-box diagonal.

**Thinning.** Before any MDL term, Poisson-disk thin each part to spacing `h ≥ 2·σ̄_xy` (the pixel
footprint) so residuals are close to independent. Without this the data term dominates and
over-segments.

---

## 3. Stage 2: patch segmentation with soft line boundaries

Region growing on the k-NN graph of `fused.ply` (k = 12). Affinity between neighbours i, j:

```
a_ij = exp(−θ_ij² / (2 τ_n²)) · exp(−|Δchroma_ij|² / (2 τ_c²)) · (1 − β · L_ij)
```

- `θ_ij`: angle between normals; `τ_n = 3 · median σ_n`.
- `Δchroma_ij`: multi-view chromaticity difference; `τ_c = 3 σ_chroma`.
- `L_ij = 1` if the edge i–j crosses a LIMAP 3D line (within 2h), else 0. `β = 0.5`.
- Grow while `a_ij ≥ 0.5`.

A LIMAP line is a **soft** boundary by default: it only lowers affinity. It becomes a **hard cut**
only when the same edge also shows a normal jump (`θ_ij > 20°`) or a depth jump (`|Δd| > 3σ̄`).
Painted lines, shadows and texture edges therefore cannot split a flat wall on their own.

---

## 4. Stage 3: kinematic normal classifier (exact math)

A surface is invariant under a uniform (helical) motion with velocity field
`v(x) = c̄ + c × x` iff, at every point, the velocity is tangent: `v(p_i) · n_i = 0`.

```
v(p_i)·n_i = c̄·n_i + (c × p_i)·n_i = c̄·n_i + c·(p_i × n_i) = m_iᵀ C
m_i = [ p_i × n_i ; n_i ] ∈ R⁶     (Plücker coordinates of the normal line: moment, direction)
C   = [ c ; c̄ ]          ∈ R⁶
```

### Algorithm

1. **Normalise:** `μ` = weighted centroid, `s` = RMS distance to μ; `p_i ← (p_i − μ)/s`.
2. **Weights:** `w_i = w_src,i / σ_n,i²`, with the 2DGS crease down-weighting from §2.
3. **Scatter matrix:** `M = Σ w_i m_i m_iᵀ` (6×6, symmetric PSD). Eigen-decompose:
   `λ_1 ≤ … ≤ λ_6`, unit eigenvectors `e_j`.
4. **Normalised residual** (sine of the angle between velocity and tangent plane):

   ```
   ε_i(C) = (m_iᵀ C) / |c̄ + c × p_i|
   ```

   Points with `|c̄ + c × p_i| < 0.05` (near a rotation axis) are excluded from this RMS.
5. **Motion-space dimension:** `k` = number of leading eigenvectors (in λ order) with
   `RMS_w(ε_i(e_j)) ≤ τ`, `τ = 3 · median(σ_n,i)`. Stop at the first failure.
6. **Interpret** (rows are hypotheses, not a final answer):

| k | Test | Class | Parameters |
|---|---|---|---|
| ≥ 3 | Normals all within τ of their mean | plane | normal, offset |
| ≥ 3 | otherwise | sphere | centre = least-squares point nearest all normal lines |
| 2 | One eigvec has `|c| ≈ 0` (translation t); the other's rotation axis ∥ t | cylinder | axis dir t, axis line from the rotation eigvec |
| 2 | Translation eigvec present, rotation axis not ∥ t | extrusion (curved outline) | direction t |
| 1 | Pure translation fits: smallest eigvec t of `Σ w n nᵀ` with `RMS(n_i·t) ≤ τ` | extrusion | direction t |
| 1 | otherwise, `C = e_1` | revolve or helix | `d = c/|c|`, `a = (c × c̄)/|c|²`, `pitch = (c·c̄)/|c|²` |
| 0 | none | freeform | loft / superquadric / mesh |

7. **Top-k candidates to MDL.** Stage 3 never commits. It passes the **top 2–3 families** to stage 5,
   ranked by RMS ε: the class from the table, the class implied by the next eigenvector, and
   freeform when the margin `RMS(ε(e_k+1)) / τ < 1.5` (an ambiguous patch). Examples: a near-circular
   extrusion passes {extrusion, revolve}; a gently curved facet passes {extrusion, cylinder}.
   Revolve versus helix is always decided by MDL (the helix pays one extra parameter).
8. **Back-transform:** `a_world = s·a + μ`, `pitch_world = s·pitch`; directions unchanged.

### Revolve profile extraction

```
z_i = d·(p_i − a),   ρ_i = |(p_i − a) − z_i d|,   φ_i = atan2 in the plane ⟂ d
```

Bin z at width 2σ̄, take the median ρ per bin, then segment r(z) into line / arc / cubic segments
by dynamic programming that minimises summed DL (§6). Breakpoints are cornices and kinks.

### Numerical check (2026-12-21, normal noise 0.03 rad, τ = 0.09)

| Shape | RMS ε of leading eigvecs | k | Recovered |
|---|---|---|---|
| Cylinder r = 1, axis through (2, 1) | 0.030, 0.030, 0.450 | 2 | axis point (2.000, 1.000), pitch ≈ 0.02 |
| Smooth revolve r = 1 + 0.5 sin z | 0.029, 0.189 | 1 | axis dir (−0.003, −0.002, 1.000), pitch ≈ 0 |
| Plane | 0.030, 0.031, 0.031, 0.999 | 3 | normal ≈ Z |
| Octagon facet (N = 8) | 0.030, 0.052, 0.094 | 2 | translation dir = `e_k` exactly; second motion = rotation about an axis ∥ `e_k` |
| N-gon polar equation vs sampled facet | max error 4e−16 | — | formula exact |

---

## 5. Stage 4: grouping, faceted N-gon revolves, arrays

### Why faceted revolves need their own path

Each flat facet of an octagonal dome is **developable**: its normal is constant along each
horizontal ruling and perpendicular to the facet's horizontal edge direction `e_k`. Stage 3 therefore
classifies a facet as an extrusion along `e_k` (k = 1), or as a "cylinder" with axis ∥ `e_k` (k = 2)
when its profile is close to a circular arc. Either way the facet exposes `e_k`, and stage 4 groups
on it.

**Merge trigger:** ≥ 3 facet patches whose `e_k` are all ⟂ to a common axis d (within τ) form an
`ngon_revolve` candidate.

### Initialising (N, θ0): circular harmonic spectrum of facet normals

Use the normals of all candidate facet points, projected into the plane ⟂ d:

```
α_i  = azimuth of n_i projected ⟂ d
q_i  = |n_i − (n_i·d) d|                       # horizontal normal component
u_i  = 1 / count(azimuth bin of α_i)           # coverage normalisation, 360 bins
w_i  = q_i · u_i · w_src,i

S(m) = | Σ w_i e^{i m α_i} | / Σ w_i,          m = 3 … 16
n_eff = (Σ w_i)² / Σ w_i²
```

- Facet normals of a regular N-gon point at the apothem directions `θ0 + π/N + 2πk/N`, so
  `Σ e^{i m α}` is non-zero only when m is a multiple of N.
- **N̂** = the smallest m with `S(m) ≥ max(0.5 · max_m S(m), 3/√n_eff)`.
- **Smooth revolve (N = ∞)** if `max_m S(m) < 3/√n_eff`.
- **θ0** = `(arg Σ w_i e^{i N̂ α_i} − π) / N̂`, taken mod `2π/N̂`.
- Coverage normalisation `u_i` stops densely observed facets from dominating, so missing or
  occluded facets shift θ0 much less than a raw angular fit. It adds no bias when facets are absent;
  absence only lowers n_eff.

**Numerical check (2026-12-21, normal azimuth noise 0.03 rad, facet 0 oversampled 4×):**

| Case | Recovered N | Recovered θ0 (true) |
|---|---|---|
| N = 8, all facets | 8 | 10.14° (10°) |
| N = 8, 3 adjacent facets missing | 8 | 10.50° (10°) |
| N = 6 | 6 | 25.01° (25°) |
| Smooth revolve (uniform azimuths) | ∞ (max S = 0.001 < threshold 0.05) | — |

### Refinement: robust IRLS with one-sided perspective ray tangency

The N-gon slice at height z has polar equation, with circumradius R(z):

```
ψ = (φ − θ0) mod (2π/N)
ρ(φ, z) = R(z) · cos(π/N) / cos(ψ − π/N)
```

Unknowns: θ0 (one, global), R(z) per bin, axis (point + direction). Minimise by iteratively
reweighted least squares (10–20 iterations) over two terms:

1. **3D points:** `Σ_i ρ_Huber(d_i / σ_i)`, Huber δ = 1.345.
2. **Silhouette rays.** For a convex polygon, every tangent line from an outside point touches a
   **corner**. So each perspective silhouette ray grazes one corner and constrains that corner
   directly. Let `r_j` be the signed distance in the slice plane from silhouette ray j to the N-gon:
   negative when the ray cuts into the polygon (model too big, so free space is violated), positive
   when it passes outside (gap).
   - `r_j < 0`: Huber with δ = 1.345σ, full weight. Violations are trusted.
   - `r_j > 0`: Cauchy with scale 3σ. Tolerant, because clutter such as light strings and cables
     can only enlarge the observed silhouette.

Use only silhouette samples where the contour is against free space (from `free/`), never against
another object.

### Other grouping rules

- **Coaxial merge:** revolve patches with axis directions within τ and axis lines ≤ 3σ̄ apart.
- **Codirectional merge:** extrusions with directions within τ and outline planes within 3σ̄.
- **Arrays:** parts with the same family and parameters within 3σ are paired; pairwise
  translations (or rotations about a shared axis) are clustered by mean-shift. A cluster gives
  generator t, start x0 and count K (positions `x0 + j·t`). Keep the array if its DL beats the sum of
  the separate parts. Missing members are encoded as a mask (1 bit each).
- **Seams:** every merge or array writes a `joins` entry with `locked: true` for the shared boundary.

---

## 6. Stage 5: MDL score (bits)

For part P with thinned points `x_i`, family F with parameters θ:

```
DL(F, θ) = L_family + L_params + L_3D + L_sil + L_free + L_crease
```

### Model cost

```
L_family = log2 |𝓕|                                 # |𝓕| = 8 families
L_params = Σ_lengths log2(R / σ̄)                    # quantised at σ̄
         + Σ_angles  log2(2π R / σ̄)                 # angular resolution σ̄/R
         + Σ_ints    log2(n_max)                     # N sides, array count, …
```

**Mesh fallback** (watertight wrap, QEM-decimated to σ̄, V vertices):

```
L_params(mesh) = λ · V · (b_geom + b_conn)
b_geom ≈ 12–16 bits/vertex   # coordinates quantised at σ̄ with predictive (parallelogram) coding
b_conn ≈ 2 bits/vertex       # connectivity
default: b_geom + b_conn = 17 bits/vertex, λ = 1 until calibrated
```

**Calibrating λ:** on a set of known scans, each labelled "primitive" or "organic" per part by hand,
choose λ to maximise agreement between the selector and the labels (grid search λ ∈ [0.25, 4]).
Rerun when σ or the source mix changes. (Revision 1 priced coordinates at `3·log2(R/σ̄)` ≈ 30
bits/vertex without prediction. That over-priced meshes; the predictive price replaces it.)

### 3D data term

```
L_3D = Σ_{i∈in} [ d_i² / (2σ_i² ln 2) + ½ log2(2π) ]   # inliers: |d_i| ≤ 3σ_i
     + |out| · L_out,   L_out = 3 · log2(R / σ̄)       # outliers coded as raw points
```

`d_i` = signed distance from `x_i` to the surface of F(θ); `σ_i` is per source (§2).

### Multi-view terms (scored inside MDL, not only in the gate)

**View subsample V′:** up to 24 views from the subset, pairwise angular separation ≥ 15°, the part
visible and unoccluded. **Sample spacing:** contour and crease samples are spaced so their
back-projected spacing is ≥ 2σ̄_xy, which keeps them roughly independent of each other and of the
3D points. Pixel noise `σ_px` = 0.7 px by default, measured from DeepLSD/SOLD2 line residuals on
LIMAP-confirmed lines.

```
L_out2D = log2(W · H)                                  # bits to code a pixel position

L_sil    = Σ_{v∈V′} Σ_{j∈contour, against free space}
             min( e_vj² / (2 σ_px² ln 2) + ½ log2(2π),  L_out2D )
           # e_vj: pixel distance from model contour sample j to the observed free-space boundary

L_free   = Σ_{v∈V′} Σ_{surface samples} [ projects > 3σ_px inside free space ] · L_out2D

L_crease = α · Σ_{v∈V′} Σ_{j∈creases, visible}
             min( e_vj² / (2 σ_px² ln 2) + ½ log2(2π),  L_out2D )
           # creases: model edges with dihedral angle > 20°; e_vj: distance to the nearest
           # DeepLSD/SOLD2 segment or photometric/chromaticity edge; α = 1 by default
```

**Hard reject** (kept from revision 1, now a backstop): any candidate with free-space violations on
more than 5 % of its surface samples in ≥ 3 views.

### Selection

`F* = argmin DL` over the top-k candidates from stage 3, plus `superquadric` and `mesh` for every
part. Within 30 bits, the candidate with fewer parameters wins.

**`superquadric`** sits between the analytic families and mesh. SuperDec (ICCV 2025) can propose
superquadrics for curved or organic parts; they are refined by least squares and scored like any
other family. SuperDec's code is MIT (its LICENSE file, read 2026-12-21). Both released checkpoints
(`shapenet`, `normalized`) are trained on ShapeNet, whose terms allow only non-commercial research
and educational use. We therefore never download those weights. SuperDec stays optional and is
usable only with a checkpoint trained on commercial-safe data. Without one, `superquadric` is
fitted directly by least squares from a bounding-box start.

### Scale check (R = 10 m, σ̄ = 1 cm, so log2(R/σ̄) ≈ 10 bits)

- **Box:** 9 parameters ≈ 90 bits + data. The same box as an 8-vertex mesh ≈ 8 × 17 = 136 bits +
  the same data. The primitive wins.
- **Statue:** no family explains most points; about 20k outliers × 30 bits ≈ 600k bits. A
  2,000-vertex mesh ≈ 34k bits + a small data term. The mesh wins.

---

## 7. Stage 7: verification gate

Per part, over views where the part is visible and unoccluded:

| Part type | Metric | Pass |
|---|---|---|
| Large (projected width > 40 px) | median edge distance; silhouette IoU | ≤ max(2 px, 3σ_px) and IoU ≥ 0.90, in ≥ 6 views |
| Slender (spire, finial, bar) | bidirectional contour/chamfer distance | ≤ 2 px, in ≥ 6 views |
| Thin see-through (ironwork) | chamfer in the rectified plane + edge reprojection | ≤ 2 px, in ≥ 3 views |
| All | 3D residual | RMS ≤ 1.5σ̄ and no structure (χ² test below, p ≥ 0.01) |

Each part is gated on its own, never on a building-wide median. MDL already scores silhouettes and
creases continuously; the gate is the final, binary check.

---

## 8. Residual diagnosis and repair

For a failing part, compute signed residuals `s_i` (positive = data outside the model). The diagnosis
only **proposes** candidate actions; MDL picks.

| Residual pattern | Exact trigger | Candidate action |
|---|---|---|
| Protrusion | Connected component (radius 2h) of points with `s_i > 3σ_i`, ≥ 30 points, not inside a clutter volume | Add child part (run stages 3–5 on the component) and a `union` join |
| Recess / opening | Model-surface samples with no data within 3σ and free space or data behind (`s_i < −3σ_i`), component area > (10h)² | `subtract` join with an extrusion of the component outline, depth = median(−s) |
| Two regimes | 2-means on `[x_i, γ·s_i]` (γ = R/σ̄) gives two clusters of ≥ 30 points each, or a profile change-point | Split at the cluster boundary or change-point; new seam joins locked |
| Systematic | Binned residuals along the main parameter (z for revolves, arc length for outlines): `χ² = Σ_b n_b · mean_b² / σ̄²` above the 0.99 quantile of χ²(B) | Next family on the ladder: prism → extrusion → loft → ngon_revolve → sweep → superquadric → mesh |
| Noise only | RMS ≤ 1.5σ̄ and χ² passes | Accept |
| Thin evidence | < 30 points or < 3 views | Mark `unverified`; never repair |

**Choosing:** refit each candidate locally, respecting locked seams. Compute ΔDL and apply the most
negative only if it passes the stop rule below. Ties break in a fixed order: child, inset, split,
family switch.

### Repair tree and stop rules

Repairs form a tree: a part is the root; a split or child action creates child nodes.

1. **Depth:** at most 3 levels by default, 4 at most.
2. **Retries:** at most 3 accepted actions per leaf node.
3. **Relative-gain stop:** apply an action only if `−ΔDL ≥ max(30 bits, 0.02 · DL_node)`.
   Otherwise the node is finished.
4. **Monotone:** total DL strictly decreases with every accepted action; otherwise roll back.
5. **Tabu:** each (node lineage, action type) pair is applied at most once.
6. **Cycle hash:** hash the canonical card (parameters quantised to σ̄); a repeat stops the loop.
7. **Fallback:** a node that still fails the gate once rules 1–3 stop it becomes `mesh` (below).
8. **Termination:** DL is bounded below and strictly decreasing over a finite move set, so the loop
   always ends.

**Missing volumes** are added only as proposals: 2D outlines in ≥ 3 views at least ~30° apart,
triangulated, then accepted only if they pass the stop rule and the free-space backstop.

### Watertight mesh fallback

Open patches are never sent straight to remeshing.

1. Wrap the part's points watertight. Revision 6 (§16.3): an offset wrap (dilate, fill enclosed cavities,
   erode back) closed by manifold3d's level set, the idea of **3D Alpha Wrapping** (CGAL, GPL, idea only).
   Screened Poisson closes unobserved holes with a membrane, so it is no longer the default.
2. Crop to the part's support (points within 3σ̄) and close the crop against locked seams. Revision 7 (§17.3):
   the wrap minus every locked neighbour's solid, so the seam face lies on the neighbour.
3. QEM-decimate to tolerance σ̄ (manifold3d `simplify`).
4. QuadriFlow remesh (built into Blender), optional, kept only if still watertight and within σ̄.
5. Price with the mesh formula in §6.

---

## 9. Dependencies and licences

Repo policy: **MIT.** Permissive dependencies are imported. GPL tools are separate installs, called
as subprocesses/CLIs over files. AGPL and non-commercial code or weights are excluded. A CI check
fails the build if any excluded package or weight file is present (test L1).

### Verified from project pages and LICENSE files (2026-12-21)

| Component | Use | Licence | How we use it |
|---|---|---|---|
| COLMAP | SfM, per-object MVS | BSD-3-Clause ("new BSD"), read from `LICENSE` on `main`; the file warns that building with some dependencies can change the binary's licence | separate binary (Ubuntu archive or conda-forge build) |
| Open3D | normals, Screened Poisson, I/O | MIT, read from `LICENSE` (SPDX MIT) | import |
| gsplat | 2DGS surfaces | Apache-2.0, read from `LICENSE` | import; its own 2DGS rasteriser, never the Inria-based repo |
| QuadriFlow | quad remesh (bundled in Blender as `extern/quadriflow`) | BSD-3-Clause plus a clause that grants the authors a licence to any enhancements you choose to publish to them (same text in the upstream `LICENSE.txt` and in Blender's copy) | through Blender only; nothing copied |
| SuperDec (code) | optional superquadric proposals | MIT, read from `LICENSE` | separate install, optional; see the weights row under Excluded |
| LIMAP (cvg/limap) | 3D line mapping | BSD-3-Clause | import, with **pinned config** below |
| SOLD2 | line detection + description/matching | MIT (code and Kornia weights) | import |
| DeepLSD | line detection and refinement | MIT per mirror metadata (reviewer: BSD-3); permissive either way, re-check LICENSE | import, **with a non-AGPL detector backend** (see trap) |
| MapAnything, `facebook/map-anything-apache` weights | depth prior | Apache-2.0 | import; pin these weights; ≤ 20 m until drift is measured |
| pyransac3d | quick primitive fits | Apache-2.0 | import |
| manifold3d 4.0.0 (elalish/manifold) | booleans, welds, revolve / extrude, level-set wrap | Apache-2.0, read from `LICENSE` on `master` and from the wheel's `licenses/LICENSE` (2026-12-22) | import, optional: `udecomp/build.py` only, inside functions |
| Clipper2 (inside manifold's CrossSection) | 2D outlines | Boost Software License 1.0, read from `LICENSE` | through manifold3d |
| PoissonRecon | Screened Poisson | MIT, read from `LICENSE` | not used (§16.3) |
| CGAL Shape Detection | Efficient RANSAC, region growing | GPL | separate install, CLI only |

### The LIMAP licence trap and our pinned config

LIMAP's own code is BSD-3, but several detectors and matchers it can load are not commercial-safe:

- **LSD via pytlsd:** the original LSD source is AGPL. DeepLSD's install also pulls pytlsd for its
  handcrafted detection stage. Our DeepLSD build must swap in a non-AGPL backend (for example an
  MIT LSD reimplementation) or skip that stage.
- **SuperPoint:** academic, non-commercial research only.
- **GlueStick:** code MIT, but it runs on a SuperPoint backbone, so the system as shipped is
  non-commercial.

Pinned LIMAP config:

```
line2d.detector  = sold2      # or deeplsd with a non-AGPL backend
line2d.extractor = sold2
line2d.matcher   = sold2
# Never: lsd, superpoint_endpoints, gluestick, superglue, any SuperPoint-based point features
```

### From prior knowledge; re-check each LICENSE before release

| Component | Use | Licence | How we use it |
|---|---|---|---|
| OpenCV | photometric/chromaticity edges | Apache-2.0 | import |
| NumPy, SciPy, scikit-learn | maths, robust fits, clustering | BSD-3-Clause | import |
| trimesh | mesh I/O, distances | MIT (read 2026-12-22, §16.2) | idea only; not imported |
| Shapely | 2D outlines | BSD-3-Clause | import |
| CGAL 3D Alpha Wrapping | watertight wrap | GPL (read 2026-12-22, §16.2) | idea only (§16.3) |
| Blender (bpy) | build, runs QuadriFlow | GPL-2.0-or-later | separate install; our builder module stays MIT (GPL-compatible) |
| PyMeshLab | optional repair | GPL-3.0 | separate install, optional |

### Excluded; ideas only, no code or weights

| Component | Why | What we take |
|---|---|---|
| SAM, SAM 2 | project rule | — |
| pytlsd / original LSD | AGPL | — |
| SuperPoint, SuperGlue, GlueStick (as shipped) | non-commercial weights or backbone | — |
| MapAnything default weights `facebook/map-anything` | CC-BY-NC-4.0 | — |
| Point2CAD | code CC-BY-NC 4.0 | architecture: segment → per-segment primitive or freeform fit → topology |
| CAD-Recode | dataset and demo CC-BY-NC-4.0 | the card as an executable program |
| PartField | NVIDIA Source Code License | part-feature fields as a concept |
| Original 2DGS repo | built on Inria Gaussian-Splatting code (licence not verified) | use gsplat's 2DGS |
| PrimitiveAnything, Marching-Primitives | licence not verified | at most coarse proposals |
| python-plyfile | GPL-3.0 (`COPYING`, read 2026-12-22) | the PLY format only; our own reader |
| SuperDec released checkpoints (`shapenet`, `normalized`) | trained on ShapeNet: "non-commercial research and educational purposes" only | the code (MIT) with our own commercial-safe training data, if ever |

---

## 10. Synthetic test suite (run before any drone data)

### Generator (shared by all cases)

- Sample surfaces at spacing h = 2 cm; Gaussian noise along the normal σ = 1 cm; normal noise
  σ_n = 3°.
- 2 % uniform outliers inside the bounding box. Remove points with normals facing −Z (unseen
  underside) and one random 20 % cap (occlusion).
- Render each case into 60 synthetic calibrated views (pinhole, 2000 × 1500 px) to produce
  silhouettes, free-space masks and crease edges for the multi-view terms.
- Fixed seeds. Every case also runs at σ = 0.5 cm and σ = 2 cm.
- Ground truth is stored per case; assertions compare the card to it.

### Known-good cases (must recover the structure)

| ID | Shape | Expected result | Tolerance |
|---|---|---|---|
| G1 | Box 4 × 3 × 2.5 m, rotated 17° about Z | 1 `prism`, rectangular outline | dims ≤ 2σ, yaw ≤ 0.5° |
| G2 | Gable house: pentagon 8 m wide, ridge 6 m, length 12 m | 1 `extrusion`, 5-vertex outline | vertices ≤ 2σ |
| G3 | Cylinder r = 1 m, h = 3 m | k = 2; top-k contains extrusion and revolve; either accepted | r ≤ 2σ, axis ≤ 0.5° |
| G4 | Smooth onion dome: bulb + neck + spire, max R = 2.3 m | `ngon_revolve` N = ∞, ≥ 3 profile segments; spectrum below threshold | profile RMS ≤ 1.5σ |
| G5 | Octagonal onion dome, same profile, N = 8, θ0 = 10° | 8 facet patches (k = 1 or 2, each exposing `e_k`) merged into `ngon_revolve` N = 8 | N exact, θ0 ≤ 1°, R(z) RMS ≤ 1.5σ |
| G5b | G5 with 3 adjacent facets removed | spectrum still gives N = 8 | θ0 ≤ 1.5° |
| G6 | Gate: 2 box posts 0.4 m, 14 bars r = 12 mm at 120 mm spacing, 2 m tall, top rail | `array` of 14, 2 prisms, 1 rail. Run with dense points only, and with 3D lines only | count exact, spacing ≤ 5 mm |
| G7 | Helical handrail: pitch 3 m, radius 1.2 m, tube r = 25 mm | `sweep` along a helix; helix beats revolve by DL | pitch ≤ 2 %, radius ≤ 2σ |
| G8 | Composite: box tower + octagonal helm + 4 gabled dormers | 1 prism, 1 ngon_revolve, 4 extrusions; `union` joins with locked welded seams; output watertight | as G1/G2/G5; manifold check passes |
| G9 | Organic statue: sum of 12 random Gaussian bumps, ~2 m | `mesh` (or `superquadric` if enabled), watertight | ≤ 1 analytic part (base allowed) |
| G10 | Open patch: half-dome shell seen only from outside | the watertight wrap (§16.3) is one closed shell before QuadriFlow | manifold, genus 0, no holes |

### Known-bad / adversarial cases (must not invent structure)

| ID | Input | Must do | Must not do |
|---|---|---|---|
| B1 | Uniform noise cloud in a 3 m cube | 0 parts, or one `mesh` marked low confidence | output any primitive |
| B2 | G1 box with one face unobserved | `prism`, that face flagged `unobserved` | shrink the box or add parts |
| B3 | Elliptic cylinder, axes 1.00 / 1.10 m, σ = 1 cm | extrusion with an ellipse-like outline | classify as revolve |
| B4 | Same at σ = 8 cm | revolve or extrusion, low-confidence flag | over-segment |
| B5 | G5 dome + a wavy wire 2 cm off the surface | wire ignored (inside a clutter volume or rejected as a child by the stop rule); θ0 unaffected thanks to the one-sided silhouette loss | add child parts; enlarge R(z) |
| B6 | Two coplanar slabs with a gap of 1.5σ | finishes within the tree limits; result consistent across seeds | oscillate split ↔ merge (cycle hash never repeats) |
| B7 | Cone, fit forced to start as `prism` | reaches `ngon_revolve` N = ∞ in ≤ 2 actions | break the stop rules |
| B8 | G6 gate with 3 bars missing | `array` with a missing-member mask, count 14 | 11 separate bars or a wrong spacing |
| B9 | G4 dome with an oversized proposal (R + 30 cm) | rejected by L_free and the free-space backstop | accept it |
| B10 | Flat 20 × 10 m wall seen by a "learned depth" source with 1 % quadratic bowing at 30 m, plus clean MVS | bias model removes the bowing; one `prism`/plane | classify the wall as curved |
| B11 | Flat wall with a painted stripe that LIMAP reports as a line | one patch (soft boundary; no normal or depth jump) | hard-cut the wall |
| B12 | G1 box with 2DGS-style smoothed normals near edges | correct prism; down-weighting keeps k = 3 on faces | round the box into a superquadric or mesh |
| B13 | Mesh-pricing check: G1 box vs a 6-vertex-per-face mesh of the same box | prism wins by ≥ 30 bits | mesh wins |

### Licence and rule checks

| ID | Check | Must do |
|---|---|---|
| L1 | CI scans the environment and weight files | fail if `sam`, `sam2`, `pytlsd`, SuperPoint/SuperGlue/GlueStick weights or `facebook/map-anything` (non-Apache) are present |
| L2 | LIMAP config | fail unless detector/extractor/matcher come from the pinned list |

### Unit-test targets

```
tests/
  test_noise_model.py        # κ calibration ±10 % on G1; per-source σ; B10 bias removal
  test_segmentation.py       # B11 soft LIMAP boundary; material edges without SAM
  test_kinematic.py          # k, class and top-k per patch: G1–G7, B3, B4, B12
  test_ngon.py               # G5, G5b spectrum init; IRLS θ0; B5 one-sided loss
  test_arrays.py             # G6, B8
  test_mdl.py                # G3 tie rule, G9 mesh/superquadric, B1, B9, B13; λ calibration
  test_repair_tree.py        # B6 termination, B7 ≤ 2 actions, relative-gain stop
  test_build.py              # G8 seams locked and welded; G10 watertight; manifold3d unions
  test_licences.py           # L1, L2
```

---

## 11. Build order

1. Synthetic generator, renderer for multi-view evidence, test scaffold, licence checks (L1, L2).
2. Per-source bias model, noise model, κ calibration.
3. Free-space masks and material/crease edges without SAM; soft-boundary segmentation.
4. Kinematic classifier with top-k output; profile extraction.
5. Grouping, spectrum N-gon init, IRLS refinement, arrays, seam joins.
6. MDL with 3D, silhouette, free-space and crease terms; λ calibration on known scans.
7. Card → Blender builder (MIT module, run inside Blender); manifold3d joins; watertight fallback.
8. Verification gate and repair tree.
9. First real scene, with the synthetic suite in CI.

## 12. Open questions for reviewers

1. Which known scans should calibrate λ, and how many labelled parts are enough?
2. Should α (crease weight) be calibrated per source, since 2DGS creases are systematically softer?
3. What is the measured MapAnything-Apache drift on our captures, and should the 20 m cut become a
   per-capture value?
4. Is the coverage-normalised spectrum enough when more than half the facets are unseen, or should
   the silhouette corners alone initialise θ0 in that case?

## 13. Spec 011: build steps 1–3 as a library (implemented)

Spec: [specs/011-universal-decomposition](../../specs/011-universal-decomposition/spec.md). Code: `udecomp/`,
standalone MIT, numpy and scipy only, no Blender, no GPU. Nothing in the pipeline imports it yet.

| Module | Section | What it does |
|---|---|---|
| `synth.py`, `cases.py` | 10 | Samplers, the degradation of §10, slice silhouette rays; G1–G9, G5b, G5h (hexagon), B1–B10, B12 with fixed seeds |
| `noise.py` | 2 | RANSAC planes, κ and σ_n, σ_i, crease weights, Poisson-disk thinning, inverse-depth bias, source confidence, fusion |
| `kinematic.py` | 4 | Plücker scatter matrix, k, class, 2–3 candidate card families with a point-level check |
| `profile.py` | 4 | r(z) bins, line / arc / cubic segments by description length |
| `ngon.py` | 5 | Facet merge, axis point, harmonic (N, θ0), IRLS with one-sided rays, free-space violations |

Tests: `tests/test_udecomp_synth.py`, `test_noise_model.py`, `test_kinematic.py`, `test_ngon_merge.py`,
`test_udecomp_licences.py` (L1, L2), in the CI job `udecomp`. Patches come from the generator's labels: stage 2
segmentation is a later spec, so these tests do not cover B11.

### 13.1 Method changes found by the tests

Each change below came from a test that failed with the revision 2 method. Each is a universal rule, not a tuned number.

1. **κ uses each residual's own range factor, and planes need normal agreement.** §2 sets κ so that the median
   predicted σ equals 1.4826 MAD of the plane residuals. That is exact only when g_i = (z/f)/max(sin β, 0.1) is
   constant. We use u_i = d_i / g_i ~ N(0, κ²) and κ = 1.4826 MAD(u), with inliers re-selected per point
   (|u_i| ≤ 3κ). The larger error was elsewhere. With a metric RANSAC band, each plane also took the edge band of
   the neighbouring faces as "noise", and κ came out 39 % high (0.836 against 0.6). With the plane test
   |n_i · n| ≥ 0.9 (the default `normal_threshold` of CGAL Efficient RANSAC; Schnabel et al. 2007), κ = 0.596.
   The §2 rule then gives 0.599 on this box. Both agree once the inliers are right.
2. **σ_n is the Rayleigh scale.** The angle between a noisy normal and the plane normal is Rayleigh(σ_n), so
   σ_n = median(angle) / √(2 ln 2). 1.4826 MAD of an unsigned angle measures its spread, not σ_n.
3. **The harmonic spectrum subtracts the coverage window.** W(m) is the spectrum of the point azimuths φ with the
   same weights. A smooth revolve has α = φ, so S(m) ≤ W(m). An N-gon collapses α onto N directions, so S(N) stays
   high whatever facets are missing. Faceted orders need S(m) − W(m) ≥ 3/√n_eff. N is the smallest such m within
   3/√n_eff of the largest S; harmonics lose because noise damps S(m) like exp(−m²σ²/2). The revision 2 rule
   ("smallest m with S ≥ 0.5 max S"), measured:

   | Case | S(m) peaks | Revision 2 rule | Now |
   |---|---|---|---|
   | Octagon, 3 adjacent facets missing (G5b) | S(7) = 0.274, S(8) = 0.435 | **7** | 8 |
   | Smooth dome, 50 % occluded | max S = 0.165, threshold 0.029 | **3** | ∞ |
   | Octagon (G5), hexagon (G5h), smooth dome 20 % occluded | | 8, 6, ∞ | 8, 6, ∞ |

   Not changed, but noted: the coverage normalisation u_i = 1/count(α bin) gives every sparse, noisy α bin the
   weight of a whole facet, so S(8) of a full octagon is 0.43, not about 1. The detection still has a 10× margin.
4. **Top-k candidates get a point-level check.** τ = 3 median σ_n is loose (9° at 3° noise). The revolve
   hypothesis of a 10 % elliptic cylinder has RMS ε = 0.081 < τ = 0.157, so B3 has k = 2 and the normals alone
   cannot reject the revolve. Each candidate is therefore also checked against the points: the band thickness of
   the points about the candidate's surface, in the meridian plane (revolve), the cross-section plane (extrusion)
   or the plane itself. It must be ≤ 1.5 σ̄ (§7). The band estimate takes the median of the per-window
   1.4826 MAD about a local quadratic, in windows of radius 10 σ̄. A query-centred offset reads near zero inside a
   filled region, which made the noise cube "consistent"; per-window spread does not. A region wider than the
   window reads as about window / 2. Ranking: the primary class first, then consistent before inconsistent, then
   by RMS ε. `low_confidence` is set when two consistent families are rivals, not special cases of each other
   (prism ⊂ extrusion, ngon_revolve ⊂ sweep). Result: B3 → extrusion, revolve 3.3 σ; B4 → low confidence; G3 →
   both (a true cylinder is both; MDL breaks the tie).
5. **R(z) is piecewise linear between nodes.** The node spacing is max(2σ̄, height/100): the cap keeps the IRLS at
   ≤ 101 unknowns. Linear interpolation means a bin need not be 2σ̄ wide on steep parts. R stays linear in the
   nodes, so each IRLS step solves a small banded system, plus a 1e-6 second-difference ridge for nodes without data.
6. **The one-sided ray loss helps only against gross clutter.** At 5σ, Cauchy(3σ) and Huber(1.345σ) give almost the
   same weight (0.26 and 0.27). With 30 % of rays pushed 5σ out, both grew R by 8 mm. At 20σ, one-sided grew R by
   2.7 mm and Huber by 8.2 mm. On B5 (a wire 2 cm = 2σ outside) both are equal, because the wire is too close to
   matter: θ0 moved 0.003° and R(z) 3 mm.
7. **One plane cannot identify a depth bias.** On a plane, 1/z is exactly linear in the image coordinates, so
   wall-only anchors let `b + c x + d y` absorb any bias. The B10 fixture has a ground plane too. On real data,
   fit the bias model only when the anchors are not all on one plane (stage 1c rule).

### 13.2 Measured on the synthetic suite (σ = 1 cm, 3° normals, 2 % outliers, 20 % occlusion)

| Check | Result | Pass rule |
|---|---|---|
| κ (true 0.6 px) | 0.596 | ±10 % |
| B10 learned-depth wall, plane residual | 5.5 cm raw → 1.8 cm corrected (noise 2 cm) | ≤ 1.5 × noise |
| G5 octagon: θ0 spectrum / IRLS, R(z) RMS | 0.18° / 0.001°, 2.4 mm | ≤ 1°, ≤ 1.5σ |
| G5b, 3 facets missing | 0.04° / 0.007°, 2.3 mm | ≤ 1.5°, ≤ 1.5σ |
| G5h hexagon | 0.06° / 0.012°, 3.1 mm | ≤ 1°, ≤ 1.5σ |
| G4 profile | line, cubic, cubic, line; 1.1σ point residual | ≥ 3 segments, ≤ 1.5σ |
| G7 helix pitch | 2.98 m per turn | ±2 % of 3 m |
| B9 proposal R + 30 cm | 100 % of rays violate free space (fit 0.4 %) | > 5 % |

The G4 profile has no data on the lower bulb, whose normals face down (unseen by design). Across that gap the
extrapolated segment is up to 0.5 m wrong. Stage 5 must score r(z) only where it has bins, or carry the gap as
`unobserved`.

### 13.3 Not in this spec

Stage 2 segmentation (B11), the multi-view evidence renderer, arrays (G6 counts, B8), MDL (G9 mesh, B1, B13),
the repair tree (B6, B7), build and watertight fallback (G8 joins, G10). These cases are generated and checked by
`tests/test_udecomp_synth.py` and listed there as pending.

Open questions added for reviewers:

5. Should the Cauchy scale for silhouette gaps be smaller (for example 1.5σ), so the one-sided loss differs from
   Huber at the 3–6σ clutter that cables and light strings make?
6. Should the coverage normalisation of the spectrum count points per facet-sized α window instead of per 1° bin?

## 14. Spec 012: build steps 4–5 as a library (implemented)

Spec: [specs/012-universal-decomposition-mdl](../../specs/012-universal-decomposition-mdl/spec.md). Code: `udecomp/`,
still MIT, numpy and scipy only, no Blender, no GPU. Section 11 lists MDL as step 6. We built it together with
grouping (step 5) because arrays are kept only when they lower the description length.

| Module | Section | What it does |
|---|---|---|
| `models.py` | 1, 6 | Families as models: prism (box), extrusion (polygon, circle, ellipse outline), ngon_revolve (smooth or N-gon, closed profile with caps), sweep (helix tube), loft (star sections), array (translation or rotation, missing-member mask), mesh (same-surface copy or octree proxy). Each gives distance, surface samples, creases with both face normals, area, parameter counts, rigid moves |
| `fit.py` | 4 | Least-squares fit of every family for one part, from the kinematic classifier's directions and axes |
| `views.py` | 6 | Ring cameras, view subsample (≥ 15° apart, ≤ 24), splat rendering, observed evidence (free-space distance, contour samples, 2D crease edges) |
| `mdl.py` | 6 | Thinning, L_family, L_params, L_3D, L_sil, L_free, L_crease, hard reject, tie rule, λ calibration |
| `group.py` | 5 | Coaxial revolves, codirectional extrusion outlines, N-gon facets, translational and rotational arrays |
| `card.py` | 1 | `card.json` emitter, join inference, build order, validator, strict JSON |

Tests: `tests/test_mdl.py` (thinning and terms, G3 tie, G9, B1, B2, B9, B13, creases, λ) and `tests/test_arrays.py`
(G6, B8, rotational ring with missing members, pairs and dissimilar parts, coaxial merge, G2 outline, G8 card, broken
cards, array part in a card), in the CI job `udecomp` on both matrix rows.

### 14.1 Prior art used (ideas only, no code copied)

- **Two-part MDL**: Rissanen 1978; Grünwald 2007. Parameters are quantised at σ̄, so a length costs log2(R/σ̄).
- **Mesh price**: Touma and Gotsman 1998 (parallelogram prediction, 12–16 bits/vertex at σ̄ quantisation) and
  Edgebreaker (Rossignac 1999, about 2 bits/vertex of connectivity), the 17 bits/vertex of section 6.
- **Repeated parts**: transformation voting (Mitra et al. 2006, partial and approximate symmetry; Pauly et al.
  2008, regular structures in 3D geometry). Votes are clustered by mean-shift (Comaniciu and Meer 2002). We
  implement the flat-kernel version in 20 lines rather than import scikit-learn's `MeanShift` (BSD-3, but a
  large dependency for one function).
- **Global relations between primitives**: GlobFit (Li et al. 2011). It suggests coaxial and codirectional
  merges; we keep the section 5 rules and do not use its full relation graph.
- **Booleans**: manifold3d (Apache-2.0, section 9). The card names it as the stage 6 engine; this library does
  not import it.

### 14.2 How a part is priced

1. **Thin** the part's points by Poisson-disk sampling at h = max(h_input, 2σ_xy) (`noise.poisson_thin`).
   Every term uses these points.
2. **Fit every family** (`fit.candidates`): prism, round extrusions (circle, ellipse) along the classifier's
   translation, smooth and (when the spectrum finds facets) N-gon revolves about its rotation axis, a sweep when the
   helix explains the normals better than the revolve, a loft, and the octree mesh proxy on the thinned points.
   The classifier orders the work. It never removes a family from the price list.
3. **Score** each candidate: DL = L_family + L_params + L_3D + L_sil + L_free + L_crease, with the changes of 14.3.
   A candidate with free-space violations on more than 5 % of its surface samples in at least 3 views is
   rejected outright.
4. **Select**: within 30 bits of the lowest DL, the candidate with fewer parameters wins. "No part", which codes
   every point and every observed contour and edge raw, is always a candidate.
5. **λ**: grid 0.25 … 4 (9 values). The selector must agree with hand labels (primitive or organic). Ties go
   to the λ closest to 1.

Parts of one scene share the scene's R and L_out (section 6 defines both on the scene extent). Priced in its own
tight box, a 12 mm bar codes a raw point in 12.8 bits, below its own surface code (about 14 bits).

### 14.3 Method changes found by the tests

Each change came from a test that failed with the section 6 formulas as written. Each is a general rule, not a
tuned number.

1. **An inlier codes its position on the surface, and every point codes its inlier flag.** Section 6 codes only
   the normal offset of an inlier. Then a box drawn through the B1 noise cube catches about 6 % of the points
   in its ±3σ shell, and each one saves about 21 bits against raw coding: the box beats "no part". The fix adds
   two terms.
   - Each inlier also costs log2(A/σ̄²) for its foot point on the surface.
   - Every point costs one inlier/outlier flag, n · H2(outlier fraction).
   - Outliers code inside the part's box: L_out = Σ log2(extent/σ̄), which is 3 log2(R/σ̄) for a cube.

   Result: B1 → no part (the best primitive is 371 bits worse).
2. **The surface area is the observed part only, counted on a fixed lattice.** Over the whole model area, each
   unseen face costs every point log2(A_model/A_seen) bits. That penalty grows with point density, so a mesh of
   the seen part beat the B2 box. The fix counts only the model surface within 5 h of the data. Random model
   samples made this count noisy: about ±70 bits on the G3 cylinder, more than the 30-bit tie window. Nodes
   of a fixed world lattice (cell c = 2.5 h, nodes within c/2 of the surface, c² each) give the same area for the
   same surface, whichever family writes it. The same cylinder written as an extrusion and as a revolve now
   differs by 5.3 bits in total, parameters included.
3. **The silhouette term codes the observed contour.** Section 6 sums over the model's contour samples, so "no
   part" pays nothing in that term and beat the G9 mesh (whose underside is missing). The fix uses observed
   contour samples, spaced ≥ 2σ_xy apart at the contour depth, against the model's contour. Every candidate then
   codes the same samples. A model contour lying outside the object is already charged by L_free.
4. **The crease term is two-sided, and visibility is strict only for the penalty.** Charging only model creases
   lets every crease-free candidate (mesh proxy, smooth revolve) win that term for free. The term has two parts.
   - Observed edge samples cost the Gaussian pixel code against the nearest visible model crease, or L_out2D
     when nothing is near.
   - Model creases more than 3σ_px from every observed edge cost L_out2D each.

   Visibility needed care. A cap seen at a 3° grazing angle spans 25 cm of depth per pixel, so a strict depth
   test hides one copy of a rim and keeps the other: a 5 mm change in length gave 209 "unseen" creases. Observed
   edges, and the model creases that may explain them, now use a lenient depth tolerance (5 % of the depth). Only
   the unseen-crease penalty uses the strict one.
5. **A mesh-proxy leaf must be a surface patch, and V counts a quad grid.** A plane through a strand thinner than
   the noise band fits any orientation, so each 12 mm bar was a one-vertex mesh. A planar leaf now has to span
   ≥ 6σ̄ in both in-plane directions. With F planar leaves as faces of a square quad grid, V = (√F + 1)². That is
   4 for one leaf and +7 % for 800 leaves, instead of 1 vertex per face.
6. **Fits had to be robust to the cases' 2 % outliers.**
   - Profile bins built from outliers past the ends kept the revolve 28 cm too long. The profile is now refitted
     on the inliers of the lateral profile (caps excluded), and its end nodes sit at the bin edges, not the
     centres.
   - A box face now needs a dense plane: its densest 6σ̄ window must hold ≥ 50 points and ≥ 25 % of the
     normal-agreeing points. An unseen face takes the extent of the other faces' inliers.
   - In the box refinement, face inliers also need normal agreement, and each fitted face normal is weighted by
     its information in the Procrustes step. Without the normal test the edge bands shrank the box by 5 mm.
     With equal weights the small top face tilted the axes by 0.17°.
7. **Arrays are found without families.** One 12 mm bar at 1 cm noise cannot tell a cylinder from a square
   bar. Per-bar selection split the gate into prisms, circle extrusions and revolves, and no array formed. The
   pipeline now runs in four steps.
   - Similar parts are grouped by family-free descriptors: cross-section extents for elongated parts, all
     three extents otherwise.
   - Their anchors vote for the lattice.
   - The members are aligned onto one site and pooled; MDL chooses the base family once, on 14× the evidence.
   - A part cut by the occlusion cap (smaller descriptor) still joins an empty site if the member there
     explains ≥ 80 % of its points.

   The array is kept only if it codes the members' points in fewer bits than separate copies of the base at
   their measured positions.

### 14.4 Grouping rules as built

- **Coaxial**: revolve, sweep and loft models with axes within τ and axis lines ≤ 3σ̄ apart. The merged revolve
  uses the point-weighted mean axis and refits the profile on the union.
- **Codirectional**: plane patches whose normals are perpendicular to one direction t (within τ). t comes from the
  cross product of two normals, maximising the side count; caps are planes with normals along t. A side joins
  only if ≥ 50 % of its extent along t overlaps the consensus, and the extrusion spans the members' union. The
  outline is the polygon of consecutive side lines, sorted by normal angle (convex outlines only). Where
  consecutive normals turn by ≥ 180° − τ no corner is observed: the segment ends close the outline and that edge
  is listed in `unobserved_edges` (a floor seen from above).
- **N-gon**: section 5 unchanged (ruling merge, axis point, harmonic (N, θ0), IRLS), then the profile is
  segmented in circumradius units.
- **Arrays**: translational votes are the pairwise anchor offsets. Elongated parts' anchors are projected along
  the mean axis, so a bar shortened by occlusion does not move. Mean-shift with a 6σ̄ bandwidth; each mode is
  refined as a lattice x0 + k g by least squares. Most members wins, then the longer generator (g/2 fits the same
  parts with empty odd sites). Rotational votes are angle differences about the circle through the anchors,
  snapped to a full ring when count × angle = 2π within 3σ̄ of arc. An array needs ≥ 3 members: a pair is a
  repeat, not a lattice.

### 14.5 `card.json` as emitted

Top level: `schema` (`udecomp.card/1`), `units` (m), `sigma_bar`, `parts`, `joins`, `build_order`, `build`.

- **Parts.** Section 1 fields plus `n_params` and `unobserved` (unseen box faces). An array stores its base family
  and parameters, count, missing indices and generator (or axis and angle).
- **Joins.** Every pair of parts that touch (≥ 20 surface samples within 3σ̄ of the other part) gets one join:
  `union`, `weld`, `seam_curve: "auto"`, `tolerance: "sigma"` with `tolerance_m` = σ̄, `locked: true`. The earlier
  part in build order is `a`. `subtract` always has `seam: none` and is never locked.
- **Build order.** Ground up: parts sorted by the height of their lowest surface, larger area first on ties.
- **Build block.** `boolean_engine: manifold3d`, `order: build_order`, `union_all_joins`, `weld_tolerance_m`,
  `require_manifold: true`, `watertight_fallback: mesh`. Stage 6 runs every join in order through manifold3d
  and fails unless the result is manifold.

`validate_card` rejects all of the following:

- non-strict JSON (NaN, Infinity);
- duplicate or empty ids, or an unknown family or status;
- a join to a missing part;
- a weld that is not a union, or a weld without the σ tolerance or a seam curve;
- a locked seam that is not a weld;
- a child before its parent in build order, or a build order that misses a part;
- a build block without manifold3d and the manifold check;
- an array with a bad count, missing indices outside [0, count), or a mesh or array base.

### 14.6 Measured (σ = 1 cm, 3° normals, 2 % outliers, 20 % occlusion, 12 views 640 × 480)

| Check | Result | Pass rule |
|---|---|---|
| G3: fitted extrusion vs revolve | 0.18 % apart; the same cylinder in both families: 5.3 bits apart, the extrusion (7 parameters, against 9) wins | both offered; tie → fewer parameters |
| G9 organic blob | mesh, V = 296; the best primitive is 0.99 Mbit worse | mesh |
| B1 noise cube | no part; the best primitive is 371 bits worse | no primitive |
| B2 box with one face unseen | prism 4.00 × 3.00 × 2.50 m (≤ 2 mm), unseen faces listed | prism, no shrink |
| B9 dome + 30 cm | rejected: 12 of 12 views over 5 %, worst 32 % (fit 0 %) | hard reject |
| B13 box vs a mesh of the same box | prism wins by 518 bits (36 vertices) and 42 bits (8 vertices); crossover λ 0.15 and 0.69 | ≥ 30 bits; 36 vertices never flips in the grid |
| Crease term | smooth dome as N = 12: 27,589 unseen creases, 511 kbit; octagon as N = 8: 3 unseen, 45 kbit | unseen creases charged |
| λ calibration | 4 of 4 labels agree for λ 0.5 … 4; λ = 1 | agreement 1 |
| G6 gate | one array of 14 bars, 119.99 mm, circle-extrusion base, posts and rail separate | count exact, ≤ 5 mm |
| B8 gate, 3 bars missing | one array of 14, mask [5, 6, 7], 120.03 mm | never 11 bars |
| Ring of 12 pillars, 2 missing | full ring of 12, 30°, axis 0.12° off vertical, mask = empty + occluded slots; 2 cut pillars admitted | mask exact |
| G2 outline | 5 vertices within 3.7 mm, floor edge flagged unobserved | ≤ 2σ |
| G8 card | tower prism, helm N = 8 (θ0 22.51°), 3 dormers; tower+helm and helm+dormer joins locked welds; valid, round-trips | valid card |

### 14.7 Not in this spec

- Stage 2 segmentation: parts still come from the generator's labels.
- The real multi-view renderer: evidence is splatted from the true surface.
- `superquadric`: it has no model yet, so G9 is decided between the analytic families, the mesh proxy and "no
  part".
- The repair tree (B6, B7), the Blender build and manifold3d unions (G8 watertight, G10).
- Sweeps along curves other than a helix, and non-convex extrusion outlines.

Open questions added for reviewers:

7. The observed area uses a 5 h coverage radius. Should it scale with the view footprint instead, so sparse but
   genuine coverage is not under-counted?
8. Should the lenient crease visibility come from a per-pixel depth slope instead of 5 % of the depth?

## 15. Spec 013: segmentation, parent-plane locking and the repair tree (implemented)

Spec: [specs/013-udecomp-seg-repair](../../specs/013-udecomp-seg-repair/spec.md). Code: `udecomp/segment.py`,
`udecomp/coplanar.py`, `udecomp/repair.py`, `udecomp/pipeline.py`, plus part assembly in `udecomp/group.py`.
MIT, numpy and scipy only. Up to Spec 012 every test cut the cloud into parts with the generator's labels.
This spec removes that crutch, so the library goes from a raw scene cloud to a validated `card.json`.

### 15.1 Root causes found before writing code

1. **Section 3 cuts every painted line.** The affinity `a = exp(−θ²/2τ_n²) · exp(−Δc²/2τ_c²) · (1 − β L)` with
   β = 0.5 and the rule "grow while a ≥ 0.5" cannot grow across any line crossing: with L = 1 it needs
   exp(·) = 1, which noisy normals never give. So a soft line acts as a hard cut, and B11 fails by construction.
   A chromaticity edge (a painted stripe is one) does the same through its Gaussian factor.
2. **Normal-smoothness growing cannot see thin parts.** The gate bars (r = 12 mm) and the handrail tube
   (r = 25 mm) are about the size of the noise (σ = 1 cm) and of the spacing (h = 2 cm). Neighbours 2 cm apart on
   a 12 mm circle differ in normal by about 95°. Rabbani-style growing shatters them into strips or drops them.
3. **Patches are not parts.** A box is 5 patches, an octagonal helm 8, a dormer 5–6. The existing grouping
   (codirectional extrusion, N-gon facets, coaxial revolves) was fed hand-picked patch sets. Run over a whole
   connected component, it mixes parts: the helm facets at 90° and 270° are perpendicular to a dormer axis.
4. **The family ladder is too slow for B7.** Section 8 moves one rung per action (prism → extrusion → loft →
   ngon_revolve). A cone that starts as a prism needs 3 actions, but B7 allows 2.
5. **A noisy parent plane ignores its children.** Six window frames on a wall carry many clean, pooled
   points. A wall seen only as a thin, noisy sliver gets its tilt from its own few points. GlobFit's
   observation applies: a relation between parts removes degrees of freedom, and the better-observed side should
   fix the worse one.

### 15.2 Prior art (ideas only; licences read from the LICENSE files on 2026-12-21)

| Work | What we take | Code licence |
|---|---|---|
| Rabbani, van den Heuvel and Vosselman 2006, smoothness-constrained region growing; PCL `RegionGrowing` | k-NN graph, neighbour normal test, curvature-free growing on surfaces | PCL: BSD (3-clause), `LICENSE.txt` and the `region_growing.h` header |
| Stein, Schoeler, Papon and Wörgötter 2014, LCCP (local convexity); PCL `LCCPSegmentation` | Adjacent patches with a convex junction belong to one solid; a concave junction separates parts | PCL: BSD (3-clause), `lccp_segmentation.h` header |
| Schnabel, Wahl and Klein 2007, efficient RANSAC | Peel off what is explained, then repeat on the rest | ideas only (pyransac3d Apache-2.0 and Open3D MIT, both verified in §9) |
| Demantké, Mallet, David and Vallet 2011, dimensionality features | a1D = (σ1 − σ2)/σ1 of the local PCA marks linear structures | paper only |
| Lafarge and Mallet 2012, creating large-scale city models from 3D point clouds | Planar, linear and scatter classes treated separately before fitting | paper only |
| Attene, Falcidieno and Spagnuolo 2006, hierarchical fitting primitives | Merge or split only when the fit cost goes down | paper only |
| Li et al. 2011 GlobFit; Pauly et al. 2008 regular structures | Parallel, coplanar and coaxial relations between parts, kept only when they pay for themselves | paper only |
| scikit-learn `DBSCAN` and `KMeans` | Same connected-component and 2-means ideas, re-written with scipy | BSD-3-Clause, `COPYING` |
| CGAL Shape Detection (region growing) | Not used: GPL, separate install only (§9) | GPL |

No SAM, no learned segmenter, and no weights of any kind. Chromaticity and 3D lines are optional inputs.

### 15.3 Method

**Stage 2a. Surface patches with odds, not affinity** (fixes 15.1-1). Every edge i–j of the k = 12 nearest-neighbour graph,
cut at 3 h, gets the log-odds that both points lie on one smooth surface:

```
log O_ij = log LR_θ + log LR_δ + L_ij · log(1 − β) + C_ij · log(1 − β)        grow if log O_ij ≥ 0
LR_θ = Rayleigh(θ; s) / (sin θ / 2),   s² = σ_n,i² + σ_n,j²       same surface vs. any relative orientation
LR_δ = N(δ; 0, σ_i² + σ_j²) / (1 / 2d_ij),   δ = (p_j − p_i) · n̄  same surface vs. anywhere within the edge
```

- A 3D line within 2 h of the edge (L_ij = 1) and a chromaticity jump above 3√2 σ_c (C_ij = 1) each multiply
  the odds by 1 − β = 1/2. That is section 3's β, now as an odds factor.
- At σ_n = 3° the normal alone stops growth at θ = 14.6°. A line drops that to 13.7°, a line and a colour
  edge together to 12.8°. Pure noise exceeds 12.8° on 1.0 % of edges, so a painted stripe cannot cut a wall
  that has many paths around it (B11). A real crease of ≥ 20° still cuts with or without the line, so the
  section 3 hard-cut rule holds automatically.
- Patches are the connected components of the accepted edges. That is order-free, so the result does not
  depend on seeds (B6).
- A patch needs ≥ 30 points (section 8, thin evidence). It must also span ≥ 6σ̄ in both in-plane directions
  (2–98 % quantiles along its two main axes), the same rule as a planar leaf of the mesh proxy (§14.3).
  Anything narrower cannot fix a normal from positions and goes back to the leftovers.

**Stage 2b. Thin structures by peeling** (fixes 15.1-2).
- On the leftover points only, a local PCA within the curve window r = BAND_WINDOW σ̄ = 10σ̄ (§13) marks a point
  linear when a1D ≥ 0.5. At that value linear is the dimensionality argmax whatever the other two are, so the
  neighbourhood is at least twice as long as it is wide.
- Linear neighbours join under the same odds:
  - LR on the angle between their axes, a Rayleigh with s from each PCA's axis error, √((λ2 + λ3)/(λ1 n)),
    against sin θ on the half-sphere;
  - an offset LR for the distance from each other's axis line, a Rayleigh with the tube's own spread against
    uniform in the disc of radius d_ij.
- T-junctions (a bar entering a rail) are not linear, so they never chain two structures.
- Components with ≥ 30 points and a length of ≥ 6σ̄ become tube patches. The pass repeats on what is left until
  it finds nothing, at most 3 times. With the bars peeled off, the rail becomes linear on the second pass.

**Stage 2c. Patches to parts** (fixes 15.1-3). These rules are in `group.assemble`.
- Adjacent patches (≥ 5 graph edges between them) join one part when their junction is convex: the median of
  (n_i − n_j) · (p_i − p_j) over the joining edges is > 0 (LCCP). A concave junction separates parts: a dormer
  on a roof, a rail entering a post, an onion bulb on its neck.
- A patch only partly inside the part's convex cell is split where the part's faces end on its plane (the touch
  rule of §15.5); collinear tube pieces merge into one thin part; a tube that is the narrow face of a surface part
  joins it (§15.5). Clusters are their own parts.
- Curved parts on one axis then merge as in §14.4 (coaxial), kept only when one revolve over the union codes
  them in fewer bits than the pieces (`pipeline.run`).
- Each part then gets the existing grouping on its own patches only: codirectional extrusion, N-gon facets, or
  a prism. Candidates are fitted on the part's points, and MDL picks (§14), as before.
- 5 edges is far below a real seam (a 3 h seam carries about 18) and above stray links, because outliers stay
  unassigned.

**Stage 4b. Parent-plane lock from repeated children** (fixes 15.1-5). This is `coplanar.lock_parent`.
- **Parent face.** The parent's points whose normals lie within τ of a base face normal (≥ 30 points). Its normal
  is whichever estimate is better known: positions (SVD; tilt error σ / (s₂√m), s₂ the smaller in-plane spread)
  or the mean point normal (σ_n / √m). A band narrower than its noise cannot fix a normal from positions; its
  normals still can.
- **Support plane.** A translational array's members are aligned and pooled (§14.4). Of the pooled base prism's
  two faces on that axis, the one nearer the parent face is the contact face. Its normal is made perpendicular to
  the lattice generator g, so the plane holds the whole row; its offset is the mean over the members' contact
  faces. An unseen contact face (frames touching a wall) comes from the extent of the members' side faces.
- **Proximity.** The support plane must pass within one member size of the parent face.
- **Locked model.** The parent's selected model, whatever its family, moves rigidly so that its face lies on the
  support plane: the rotation taking the face normal onto the support normal about the face centroid, then the
  shift along the normal. A locked revolve axis refits the profile on the new axis, because the profile had
  absorbed the old one (GlobFit: enforce the relation, re-optimise the free parameters).
- **MDL test.** A locked plane no longer pays its own normal (2 angles) or offset (1 length), because the array
  already codes them. The lock is kept only if
  `DL(parent locked) − (2 log2(2πR/σ̄) + log2(R/σ̄)) ≤ DL(parent free)`.
  A wrong support (a fence in front of the wall, a tilted row) loses hundreds of bits in L_3D and is refused.
- **Rotational arrays.** These lock a revolve parent's axis under the same test (2 angles and 2 lengths saved).

**Stage 8. Repair tree** (section 8; fixes 15.1-4). This is `repair.repair`.
- **Diagnosis** on a node's points against its model:
  - *outliers*: d_i > 3σ_i;
  - *protrusion*: connected components (radius 2 h) of outliers with ≥ 30 points;
  - *two regimes*: 2-means on positions, seeded at the extremes of the main axis, both halves ≥ 30 points;
  - *systematic*: the binned χ² of section 8 above its 0.99 quantile.
- **Actions**, each evaluated as a refit:
  - *child*: fit candidates on the largest protrusion and refit the node on the rest;
  - *split*: the two halves, joined by a locked weld;
  - *family*: refit every family that `fit.candidates` offers, kinematic top-k included, and MDL picks. The
    section 8 ladder only breaks ties, so a cone reaches `ngon_revolve` in one action;
  - *mesh*: the octree proxy.
- **Stop rules** are those of section 8:
  - accept an action only if −ΔDL ≥ max(30 bits, 0.02 DL_node);
  - total DL strictly decreasing;
  - depth ≤ 3, at most 3 accepted actions per leaf;
  - tabu on (lineage, action);
  - a cycle hash of the canonical card with parameters quantised to σ̄.
- **Ties** break child, split, family, mesh. Every candidate list is sorted, so the tree is deterministic.
- **Termination.** DL is bounded below and strictly decreasing over a finite move set, so the loop ends.

**Pipeline.** `pipeline.run(cloud, lines=None, chroma=None, evidence=None)` runs:
- segment, assemble;
- candidates and MDL per part, all parts priced in the scene's R and L_out;
- arrays (§14.4), parent lock, repair;
- `card.make_card` and `card.validate_card`.

With evidence it applies the per-part free-space reject (free space is free of every part). Per-part silhouette
and crease terms need per-part attribution of image evidence, which comes with the real renderer (Spec 014).

### 15.4 Tests (known-good and known-bad)

| Test | Case | Must | Must not |
|---|---|---|---|
| `test_segment.py` | B11: flat wall, painted stripe reported as two 3D lines and as a chromaticity band | one patch covering ≥ 95 % of the wall | cut along the stripe |
| | B11 controls: the same line on a 25° fold, and on a 10 cm step | two patches (line plus normal or depth jump) | stay one patch |
| | G1, G2, G3, G4, G5, G7, G9, B4 (σ = 8 cm) | patch purity ≥ 0.95 against the generator labels; curved and noisy surfaces not over-segmented | split a smooth surface |
| | G6 / B8 gate | 2 posts, 1 rail, every observed bar as its own tube | merge bars with the rail |
| | B1 noise cube | no patch | invent a surface |
| `test_parent_lock.py` | Wall seen as a thin noisy sliver plus 8 window frames in a row | locked plane within 0.5° and 1 cm of the truth, better than the free fit; lock kept by MDL | — |
| | The same frames 0.5 m in front of the wall (a fence) | lock refused, parent unchanged | move the wall |
| | A frame row tilted 10° off the wall | lock refused | tilt the wall |
| `test_repair_e2e.py` | B7: cone forced to start as a prism | `ngon_revolve` N = ∞ in ≤ 2 accepted actions | break a stop rule |
| | B6: two coplanar slabs, gap 1.5σ, 3 seeds | terminates within the limits; same part count and families for every seed; no repeated cycle hash | oscillate |
| | Pure noise on a fitted plane | no action accepted (relative-gain stop) | split noise |
| | End to end: G1, G8, B8 gate, wall with frames | from the raw cloud, without labels: prism; prism + N = 8 helm + dormers with locked welds; posts, rail and one array of 14 with mask [5, 6, 7]; wall locked; every card valid | read a label |

### 15.5 Measured results and what changed while coding

Local runs on Windows (Python 3.12), the same scripts CI runs on Ubuntu.

| Test | Result |
|---|---|
| B11 stripe (two 3D lines and a colour band on a flat wall) | one patch holds 100 % of the wall; the soft boundaries were seen (line and chroma edges > 0) |
| B11 fold 25° and step 10 cm | cut into two patches, purity 1.0 |
| G1, G2, G3, G4, G5, G9, B4 (σ = 8 cm) | every surface patch purity ≥ 0.95 (all 1.0); no two touching patches of one true surface; ≥ 90 % of points assigned |
| G7 helix | ≥ 90 % of the handrail in tube segments (5 tubes; 3 short strips stay surfaces) |
| G6 and B8 gates | 2 posts, 1 rail, one tube per observed bar (purity ≥ 0.9), no bar merged with the rail |
| G8 | tower, helm and the 3 visible dormers as separate parts |
| B1 noise cube | nothing |
| W1 wall + 8 frames | locked wall within 0.024° and 0.09 cm of the truth; free fit 0.23° and 0.17 cm; 37 bits saved |
| W1 fence (0.5 m in front) / tilted row (10°) | refused: the lock costs 998 / 577 bits more |
| Ring of 12 pillars on a revolve fitted on a 2° tilted axis | axis locked onto the ring axis; a ring 0.4 m off refused |
| B7 cone started as a prism | smooth `ngon_revolve` in 1 accepted action (family) |
| B6, seeds 206, 1206, 2206 | same parts and families for every seed; total DL strictly decreasing; no repeated state |
| Noise on a fitted plane | no action (noise-only gate) |
| End to end, no labels | G1: one box 2.5 × 3 × 4 m within 5 cm; G8: box tower, N = 8 helm, 3 dormers, all with locked welds; B8: posts, rail, one array of 14 with mask [5, 6, 7]; W1: wall locked to its row; every card valid and round-trips |

Method changes found while coding (each fixed a measured failure, none tunes a threshold):

- **Second pass of the edge odds.** Three noise-tail edges (θ ≈ 13°) chained the two sides of the 25° fold. The
  test is repeated on bilaterally filtered normals (mean of the first-pass neighbours, error σ_n/√m), robust local
  planes (median offset, error 1.2533σ/√m) and a curvature allowance (median θ/d along accepted edges).
- **Per-point spacing.** 3D nearest-neighbour distances were inflated by noise along the normal (h 2.9 cm for a
  2 cm cloud). h is measured in each point's tangent plane, per point, so a far 15 cm wall and close 2 cm parts
  each keep their own graph radius.
- **Robust tube PCA.** Single outliers inside the 10σ̄ window inflated λ2 and broke bars into pieces; one bar
  chained into the rail at a T-junction. The perpendicular spread is now a median, and the axis is refitted twice
  on the neighbours within 3σ of it, so the axis flips sharply at a junction.
- **Width-based strip test.** Curved strips along the helix passed the global span test. A patch is a strip when
  more than half of its sampled points have a local width below r/2 in a window r = max(6σ̄, 3h); 6σ̄ keeps a
  12 cm frame side (a 10σ̄ window broke it).
- **Cluster pass with a density contrast.** A 6 cm rail is neither a surface nor a tube at 1 cm noise, so dense
  leftovers become a cluster (DBSCAN idea, radius 6σ̄). A core point needs more neighbours than the Poisson tail
  of the leftovers' own background rate allows (false-alarm rate 1/n): at σ̄ = 8 cm a 48 cm radius had turned
  uniform outliers into a cluster (B4).
- **Convex-cell assembly with a touch rule.** A flush top over two posts and a rail is one correct patch over three
  solids. A candidate patch only partly inside the part's convex cell is split, but only where the part's faces
  end on its plane (their 5th highest point within 3σ̄ + h). A tower corner poking through a helm facet fails
  that test. A tube that is the narrow face of a surface part (a rail face a few h wide) joins it when it touches
  the part, runs along one of its edges (n_a × n_b within τ) and lies in its convex cell; a bar ending on the rail
  runs across it and stays separate.
- **Outlier sheet in a flat scene.** The generator's 2 % outlier box took the noiseless bounding box; for a flat
  wall scene that box was 14 cm thick, so the outliers formed a sheet inside the wall's noise band and took 31 %
  of the wall points' neighbours. The W1 case now pads the outlier box by at least 1 m (`outlier_pad`; other cases
  unchanged).
- **Unobserved prism faces in the refined frame.** `fit_prism` measured an unseen face's extent in its first axis
  guess and never again; a 1° guess error over a 0.8 m frame moved the unseen back face by 0.7–1.9 cm. The extent
  is now re-measured after every refinement (frame depth 0.120 m instead of 0.101 m).
- **Curvature above noise.** A wall band won as a circular extrusion of radius 407 m. A round outline is now offered
  only when its sagitta over the part's own chord exceeds 3σ of the part (Occam: below that the arc is a plane).
- **Fit at the part's noise, price at the scene's.** `fit_prism` with the scene σ̄ (1 cm) found no face in a band at
  σ = 8 cm. Fitting windows use max(scene σ̄, the part's median σ); every DL is still priced in the scene's σ̄, R
  and L_out, so parts compare.
- **Rigid lock, any family.** The parent's selected model may be an extrusion or a revolve, not only a prism, so
  the lock is a rigid move of that model (and a profile refit for a revolve axis).

Known limits: a band only ~2 h wide is effectively 1D-sampled, and the 3h graph cut can split it at a random gap.
G7 keeps 3 short surface strips (≤ 74 points each) next to its tubes. In G8 and G1, MDL may write a box as a
4-gon revolve or a 4-sided polygon extrusion when that codes the observed area in fewer bits (398 bits for G1);
the tests accept any of the three box forms and check the dimensions.

### 15.6 Not in this spec (Spec 014)

- The Blender / manifold3d builder that turns `card.json` into closed solids (union, weld, locked seams).
- A real multi-view renderer with per-part attribution of silhouettes and creases; until then the pipeline uses
  only the per-part free-space reject from evidence.
- A real-cloud CLI (COLMAP / 2DGS point clouds with per-source σ, LIMAP lines, image chromaticity) feeding
  `pipeline.run`.
- The recess / opening action of §8 (a `subtract` join) and the missing-volume proposals from views.

## 16. Spec 014: watertight builder and real-cloud CLI (implemented)

Spec 014 closes stage 6 of §1 for the library. A validated `card.json` becomes closed, 2-manifold solids with
outward normals. Every union, weld and subtract of the card runs through manifold3d. A Blender 4.2 LTS script
turns the solids into a `.blend`. A command line runs the whole chain on a real point cloud. G8 (compound join)
and G10 (open patch) are now asserted, so stage 6 joins the asserted stages. The core stays numpy + scipy:
`import udecomp.pipeline` never loads manifold3d or bpy.

### 16.1 Root causes found before writing code

Each item was measured with manifold3d 4.0.0 (the current wheel) before the design was fixed.

1. **Fitted parts do not touch.** Joins are inferred when two parts come within TOUCH_K σ̄ = 3σ̄ of each other
   (`card.infer_joins`). Two fitted surfaces in contact can therefore be up to 3σ̄ apart. A 5 mm gap between two
   unit cubes stays 2 components after a manifold3d union, and `min_gap` reports 5.0 mm. A plain union of a
   card's parts leaves the helm floating above the tower. The weld has to close the gap.
2. **No error does not mean outward.** manifold3d builds a solid from an inside-out mesh with status `NoError`
   and volume −2.83. Orientation has to be checked with the signed volume of each shell, not with the status.
3. **Open meshes cannot be joined.** A mesh with two triangles removed raises `ManifoldError: Not manifold`. An
   open fallback patch (the G10 half-dome seen only from outside) cannot enter a boolean until it is wrapped.
4. **A `mesh` part has no geometry in the card.** `Mesh.params()` writes only the vertex count and the source.
   The builder needs the part's own points to wrap. The CLI keeps them in `part_points.npz` next to the card.
5. **Single-precision export.** `Manifold.to_mesh()` returns float32 positions. At 5 × 10⁵ m (projected or
   ENU-offset scene coordinates) float32 has a 3 cm spacing, more than σ̄. The builder reads `to_mesh64()`, and
   the writers keep float64 where the format allows (PLY `double`, OBJ text). GLB positions are float32 by the
   glTF spec, so GLB is written relative to a stored origin (node translation in float64-safe metres).
6. **Real clouds are not synthetic clouds.** A real cloud has no σ, σ_n or labels, often no normals, and comes
   as ASCII or binary PLY with extra properties. The common Python PLY reader, plyfile, is GPL-3.0 (§16.2), so
   it cannot be imported. The library reads PLY itself.

### 16.2 Prior art and licences (read from the LICENSE files on 2026-12-22)

| Source | Licence (file read) | What we take |
|---|---|---|
| manifold (elalish/manifold), Python wheel `manifold3d` 4.0.0 | Apache-2.0: `LICENSE` on `master`, and `licenses/LICENSE` + `AUTHORS` inside the wheel. The Windows wheel bundles only the MSVC runtime. | **Imported, optional** (builder only). Booleans (`+`, `-`, `batch_boolean`), `revolve`, `extrude`, `cube`, `level_set` (marching tetrahedra on a body-centred cubic grid, manifold output by construction), `simplify(tolerance)`, `min_gap`, `decompose`, `as_original` + `run_original_id` for per-part face groups |
| Clipper2 (used by manifold's `CrossSection`) | Boost Software License 1.0 (`LICENSE` on `main`) | Through manifold only |
| CGAL 3D Alpha Wrapping (Portaneri, Rouxel-Labbé, Hemmer, Cohen-Steiner, Alliez; CGAL 5.5) | GPL (CGAL package overview) | **Idea only**: wrap by dilation, then erosion back towards the input (an offset surface), so an open patch becomes a thin closed shell and gaps narrower than the dilation are bridged |
| Screened Poisson reconstruction (Kazhdan and Hoppe 2013), PoissonRecon | MIT (`LICENSE`, © 2015 mkazhdan) | Considered, not used: see 16.3 |
| Hoppe, DeRose, Duchamp, McDonald and Stuetzle 1992, *Surface reconstruction from unorganized points* | paper | PCA normals and orientation by propagation along a minimum spanning tree of the k-NN graph |
| trimesh | MIT (`LICENSE.md`, © 2023 Michael Dawson-Haggerty) | Idea only, not imported: watertight = every edge shared by exactly two faces in opposite directions; winding-consistent signed volume |
| python-plyfile | **GPL-3.0** (`COPYING`) | **Excluded.** Our own PLY reader (header + numpy structured dtype), written from the PLY format description |
| glTF 2.0 specification (Khronos) | text CC-BY-4.0 | GLB layout: magic `0x46546C67`, JSON chunk `0x4E4F534A` first, BIN chunk `0x004E4942` second; "when normals are not specified, the mesh primitive has implicit flat normals" |
| Blender 4.2 LTS (`bpy`) | GPL-2.0-or-later | External binary, run as `blender --background --python scripts/udecomp_to_blend.py` over files. Our script is MIT (GPL-compatible) and nothing under `udecomp/` imports `bpy` |

### 16.3 Method

**Card to models.** `build.model_from_params` is the exact inverse of each `params()` in `models.py`: prism
(centre, size, axes), extrusion (origin, direction, u, length, polygon / circle / ellipse), ngon_revolve
(axis, frame, N or ∞, θ0, profile), sweep (helix and tube radius), loft (sections × azimuths), array (base
family, translate or rotate, count, missing members, start). A part with non-finite numbers, an unknown family or
an array whose base is an array or a mesh is refused before anything is built.

**One solid per family.** Each solid is meshed at one geometric tolerance, the card's σ̄. A curve of radius R is
cut into n ≥ π / arccos(1 − σ̄ / R) segments, so the chord leaves the true surface by at most σ̄, the noise of the
points it was fitted to. The minimum is 6 segments, so a round part thinner than σ̄ never collapses into a sheet.

| Family | Solid |
|---|---|
| prism | `Manifold.cube(size, center)` moved by the axes and centre (a reflection frame is made right-handed first) |
| extrusion | `CrossSection(outline)` → `extrude(length)` in the frame (u, v = t × u, t), a right-handed frame by construction |
| ngon_revolve | profile (0, z₀), (R₀, z₀) … (R_K, z_K), (0, z_K) → `revolve(N)` for an N-gon (manifold puts the first corner at angle 0, and R is the circumradius as in the model), or `revolve(n)` for N = ∞; turned by θ0 into the frame (e1, e2, d) |
| sweep | a closed tube mesh along the helix: rings of m ≥ 6 vertices, capped ends. The ring polygon and the centreline step each get σ̄/2, with the step measured on the outer fibre (16.5) |
| loft | rings of the M azimuth columns at the K section heights, bilinear quads cut into triangles, two capped ends |
| array | the base solid moved to every present member (j + start) · generator, or rotated by (j + start) · angle about the axis; missing members are not built |
| mesh | the watertight wrap of the part's own points (below) |

Every part solid is checked on its own: status `NoError`, not empty, and positive volume. A negative volume is
an inverted winding and is flipped. If a closed analytic mesh cannot be formed (a self-crossing tube, or a loft
ring of zero radius), the solid falls back to the wrap of the model's own surface samples at spacing σ̄. The
report records this as `fallback: wrap` with the reason. A part whose area is below σ̄² is refused as degenerate.
The builder never wraps a single point into a ball.

**Joins, in build order.** Parts start as singleton groups. Joins are applied in the order of the rank of their
`b` part in `build_order`, so a child is joined only after its parents.

- `union` with `seam: weld`. First the intersection volume of group(a) and group(b) is measured.
  - If it is positive, the solids overlap and are unioned.
  - If they touch or overlap and the union is one shell (fewer shells than the two inputs), they are joined.
  - Otherwise the gap g = `min_gap` is measured. If g ≤ TOUCH_K · `tolerance_m`, the same 3σ̄ contact rule that
    created the join, a seam band fills it: the points within r = g + `tolerance_m` of both solids,
    (A ⊕ B_r) ∩ (B ⊕ B_r), a Minkowski dilation by a ball of radius r, with both solids first clipped to their
    common box so the band stays local. The band overlaps each solid by σ̄, so A ∪ B ∪ band is one shell.
  - **No part moves.** Parent and child keep their fitted positions, so locked seams hold, and a part held by two
    parents (a rail between two posts) keeps both seams. The first design moved the child; 16.5 explains why it
    was replaced.
  - A gap above the rule is not closed. The join is reported as not welded with the gap, the two solids stay
    separate closed shells, and the summary lists the join as failed.
- `union` with `seam: none`: plain union.
- `subtract`: group(a) − solid(b). The cutter b is not emitted. A cutter that also appears in a union join is
  refused (its volume cannot be both added and removed).

**Watertight wrap (G10 and every fallback).** This is the offset-wrap idea of Alpha Wrapping, computed on a grid
with scipy and closed by manifold's level set:

1. Grid spacing e = max(h, σ̄). h is the median nearest-neighbour spacing of the points, measured on the points.
2. Occupancy: voxels holding a point. Dilation: every grid node within r_out = 3e of a point. The candidate band
   comes from a distance transform of the occupancy, and the exact point distance from a KD-tree. Gaps up to
   2 r_out = 6 point spacings are bridged. A larger hole, such as the occluded cap, is not bridged.
3. Cavities fully enclosed by the dilation are filled (`binary_fill_holes`). A closed cloud becomes a solid, and
   an open patch stays a shell.
4. Signed distance to the dilated set, d = d_in − d_out (two distance transforms), then f = d − e/2. The zero
   level lies half a grid step inside the boundary nodes of the dilated set. An exact distance transform takes
   only the values √n · e, so no grid node lies on the surface. The surface is about r_out − e/2 = 2.5e outside
   the points, more than the √3/2 · e snapping error, so a thin shell cannot be perforated. An open patch
   becomes a closed shell about 5e thick, and a closed cloud becomes a solid 2.5e larger than its points. The
   report records `offset_m`. (The first design eroded back to e; 16.5 explains why it changed.)
5. `Manifold.level_set(f, bounds, e)` with trilinear interpolation of f. Its marching tetrahedra on a BCC grid
   give a manifold surface whatever f is.
6. `simplify(σ̄)`: edge collapses within σ̄, the QEM step of the §8 fallback.

The grid is capped at 8 · 10⁶ nodes. This is a compute budget, not a fit parameter: above it, e grows until the
grid fits, and the report records the e used.

Screened Poisson was not chosen, for three reasons:

- On an open patch it returns either a closed membrane over the hole that was never observed, or, after density
  trimming, an open surface again. Neither is the closed shell of what was seen.
- It needs Open3D or a PoissonRecon binary as a new dependency.
- Its output still needs a manifold repair before booleans.

The wrap above needs only scipy and manifold3d, which the builder already uses.

**Independent check before anything is written.** `meshio.mesh_report(V, F)` uses numpy only, never manifold3d's
own status. It counts:

- boundary edges (one face);
- non-manifold edges (more than two faces, or two faces with the same direction);
- the Euler characteristic and genus per connected component;
- the signed volume per component, which must be positive.

A solid passes only with 0 boundary edges, 0 non-manifold edges and every component's volume > 0. A failing
solid stops the build with a `BuildError`, and nothing is written.

**Exports.** Per-part grouping comes from manifold's run ids: each part solid gets its own original id, so after
the unions every triangle still names its part.

- **OBJ**: `o` per solid, `g` + `usemtl` per part, positions in float64 text, and an `.mtl` with Kd (sRGB),
  `Pr` and `Pm`.
- **GLB**: one node per solid and one primitive per part. All primitives share one POSITION accessor, so the
  solid stays watertight in the file. There is no NORMAL attribute (glTF: implicit flat normals). Materials are
  `pbrMetallicRoughness` in linear colour.
- **PLY**: binary little-endian, double positions, and per face the part index and its sRGB colour.

**Colour (no photo textures).** A part's material holds:

- `base_color_srgb`: the per-channel median of its points' RGB, when the cloud has colour;
- `roughness` 0.5 and `metallic` 0.0, written with `pbr_source: "default, not measured"` (Blender's Principled
  defaults). A point cloud does not measure them.

Linear colour for glTF and Blender is the sRGB transfer function applied to the median. No texture is baked or
projected.

**Real-cloud CLI.** `python -m udecomp.cli CLOUD.ply --out DIR [--frames frames.json] [--lines lines.json]
[--build] [--blender BLENDER]`.

- **PLY reading.** The header is parsed and the vertex element read as a numpy structured array (ASCII, binary
  little- or big-endian). Faces and other elements are skipped. A list property before the vertex element is
  refused in a binary file, because its size is unknown.
- **Refusals (exit 2).** Fewer than `segment.MIN_POINTS` points, a missing x/y/z, non-finite coordinates, a
  truncated body, or an unknown format.
- **Normals.** When the file has none, PCA over k = 16 neighbours (Hoppe 1992). Each normal is oriented by
  propagation along the minimum spanning tree of the k-NN graph (weight 1 − |nᵢ·nⱼ|), seeded at the highest
  point of each component facing +z (the topmost surface of anything seen from above faces the sky). With
  `frames.json`, each normal faces its nearest camera centre that has it in front.
- **σ.** From the file (`sigma` property) if present. Otherwise the median over points of
  √(λ₀ · k / (k − 3)), where λ₀ is the smallest eigenvalue of the k-neighbourhood covariance. A plane fitted to
  k points absorbs 3 of the k residual degrees of freedom, so E[λ₀] = σ²(k − 3)/k on a plane. The median
  ignores edge and corner neighbourhoods.
- **σ_n.**
  - From the file if present.
  - For supplied normals: the angle between nearest-neighbour normals is Rayleigh with scale σ_n √2, so
    σ_n = median / (√(2 ln 2) · √2).
  - For PCA normals: the slope error of a least-squares plane, σ_n = σ / √(k · √(λ₁λ₂)), median over points.
- **Thinning.** Clouds above `--max-points` (default 200 000, a compute budget recorded in the summary) are
  Poisson-disk thinned with `noise.poisson_thin`.
- **3D lines.** JSON list of segments `[[x, y, z], [x, y, z]]` or `{"start", "end"}`, passed to the
  segmentation as soft boundaries.
- **Frames.** `frames.json` records (`c2w`, `fx`, `fy`, `cx`, `cy`, `width`, `height`, OpenCV axes) orient the
  normals and give each part `n_views`, the number of frames whose image contains the part's anchor in front of
  the camera.
- **Outputs.** `card.json` (validated), `part_points.npz` (mesh parts), `summary.json`, and with `--build`:
  `model.obj` / `.mtl` / `.glb` / `.ply` and `build.json`, plus `model.blend` with `--blender`.
- **Exit codes.** 0 done; 2 bad input; 3 invalid card; 4 build failed (manifold3d missing, a solid not
  watertight, or Blender failed).
- **`summary.json`.** Part count; families; `mdl_bits_total`; `mdl_bits_raw` (the parts' points coded as
  outliers, n · L_out); `bits_saved` = raw − total; parent-plane locks with their saved bits; residuals
  (rms/σ per part); and the watertight status per solid with failed joins.

**Blender bridge.** `scripts/udecomp_to_blend.py` reads `model.obj` and `build.json`. Blender stores vertices and
locations as float32, so the scene's integer-metre origin is a float64 scene property `udecomp_origin`, and the
objects sit at small offsets from it.

- One object per solid, with one material slot per part. Each slot is a Principled BSDF with the linear base
  colour, roughness and metallic. Each object keeps the part ids as a custom property.
- It checks in Blender, with bmesh, that every edge has two faces, the signed volume is positive, and
  Recalculate Outside flips no face. Then it saves the `.blend`.
- Exit 1 when a check fails. CI then runs the existing `mesh_check.py --no-logic` on the saved file, so the
  same rules as every built building apply: closed solids, 0 non-manifold edges, no inside-out faces.

### 16.4 Tests (known-good and known-bad)

| Test | Case | Must | Must not |
|---|---|---|---|
| `test_udecomp_build.py` | G1 truth card (box 4 × 3 × 2.5 m, yaw 17°) | one closed shell, volume 30 m³ to 10⁻⁶, outward | — |
| | B8 truth card: posts, rail, array of 14 bars with missing [5, 6, 7] | 11 bars built (bar centres inside, missing centres outside), every solid watertight | build a missing bar |
| | G8 truth card with the helm 1.5σ̄ above the tower | the weld closes it: one shell, no part moved, volume within 0.5 % of the gap-free union | leave a floating helm |
| | G8 truth card with the helm 10σ̄ above the tower | not welded, with the gap; two closed shells | move a part, or bridge beyond 3σ̄ |
| | G8 raw cloud → `pipeline.run` → build | every union join welded or overlapping, compound watertight, outward | open or inverted shell |
| | G10 half-dome shell seen only from outside, wrapped | one closed shell, genus 0, ≥ 95 % of the shell's points within `offset_m` + 3σ of the wrap | holes, or a membrane over the open base |
| | N-gon corners, smooth tolerance, subtract, sweep, loft | corners at θ0 + 2πk/N on R; chords ≤ σ̄; a wall minus an opening has genus 1; tube faces within σ̄ of the tube | fall back to the wrap |
| | Exports at 5 × 10⁵ m | OBJ / GLB / PLY read back watertight with the same part groups and colours | float32 drift above σ̄ / 10 |
| | Broken cards | refused: invalid card, unknown family, NaN parameters, a mesh part without points, a cutter in a union, a degenerate part | crash or emit a solid |
| `test_udecomp_cli.py` | G1 written as binary and as ASCII PLY | the same card from both, one box within 5 cm, watertight build | — |
| | G1 without normals | normals estimated, σ within 20 % of 1 cm, one box within 5 cm | — |
| | Empty, header-only, truncated, no z, NaN, garbage files | exit 2 with a reason, no card written | a traceback or exit 0 |
| | `--build` without manifold3d (core matrix) | exit 4 with an install hint | traceback |
| `test_udecomp_blender.py` (Blender 4.2 job) | the build of the cases above | `.blend` saved, bridge checks pass, `mesh_check.py --no-logic` passes, base colours read back | — |
| `test_udecomp_licences.py` | L1 | manifold3d only in `build.py` and only inside functions; `udecomp.pipeline`, `.build`, `.cli` import with manifold3d blocked | a module-level manifold3d or bpy import |

### 16.5 Measured results and what changed while coding

Measured on Windows with manifold3d 4.0.0 and Blender 5.3 for the local bridge run; GitHub CI repeats the
same tests on Ubuntu with Blender 4.2 LTS.

| Test | Result |
|---|---|
| `test_udecomp_build.py` | 10/10 in 198 s. G1 box: one shell, genus 0. B8 gate: posts, rail and the bar array with missing members, one shell. G8 truth card with the helm 1.5σ̄ above the tower: one shell, no part moved, volume within 0.5 % of the parts' sum; helm 10σ̄ above: reported as not welded, two closed shells. G8 raw cloud → `pipeline.run` → build: 5 parts, 4 joins all overlapping, one watertight outward shell (169 s, mostly the pipeline). G10 wrap: offset 0.0344 m on a 0.0138 m grid, 106 620 faces, genus 0, 100 % of the points within offset + 3σ, 19 s. N-gon corners on θ0 + 2πk/N, chords ≤ σ̄; wall minus opening genus 1; helix tube faces within σ̄ (worst side face 1.06 cm, the worst overall is an end cap). Exports at (512 345, 5 123 456, 120) m: OBJ, GLB and PLY read back watertight with the same parts and colours. Eight kinds of broken card refused (schema, unknown family, superquadric without a model, NaN, short vector, mesh without points, cutter in a union, degenerate part). |
| `test_udecomp_cli.py` | 5/5 in 87 s. Binary and ASCII PLY give the same card; G1 box [2.498, 3.000, 4.000] m against truth [2.5, 3, 4]; σ estimated 0.912 cm against 1 cm, σ_n 3.05°; 1 281 190 MDL bits saved. Nine malformed files and a bad frames file exit 2 with a reason; `--build` with manifold3d blocked exits 4 with the install hint. |
| `test_udecomp_blender.py` | 3/3 in 22 s: G8 (shifted, coloured), B8 and G10 `.blend` files saved, bridge checks pass (every edge has 2 faces, positive volume, no normal flips), `mesh_check.py --no-logic` PASS, base colours read back. |
| `test_udecomp_licences.py` | 7/7: manifold3d only inside functions of `build.py`; `udecomp.pipeline`, `.build` and `.cli` import with manifold3d blocked; a module-level import is caught. |

Method changes forced by failing checks (no threshold was changed to pass a test):

1. **Weld by band, not by move.** The first design moved the child along the closing direction. Two parts
   touching at zero gap had no closing direction, and in B8 moving the rail onto the first post opened its
   seam with the second post. The weld now adds a seam band, (A ∩ box ⊕ ball_r) ∩ (B ∩ box ⊕ ball_r) with
   r = gap + tolerance, and no part moves. A first band built from the convex hull of nearby vertices missed
   face-to-face contact (the G8 helm on the tower top); the Minkowski band covers it. A join counts as
   joined only if the union has fewer shells.
2. **Wrap level set without lattice ties.** Dilation snapped to the grid, then eroded by e, gave genus 1–2;
   Gaussian smoothing made it worse (genus 8, reverted). With the level at a whole multiple of e, distances
   of √n·e on the lattice tie with the level and gave a raw genus of 33 at an offset of 2e. The dilation is
   now exact (KD distance inside a band found by an EDT), and the level is f = EDT(D) − EDT(¬D) − e/2, so no
   lattice distance equals the level. Genus 0 before `simplify`; the offset is 2.5e.
3. **Winding of the hand-made tube and loft meshes.** The checks found 16 (tube) and 24 (loft) edges used
   twice in the same direction; the side triangles were flipped.
4. **Sweep tolerance split.** With σ̄ spent on the ring alone, the helix tube's faces were 1.13 cm from the
   true tube at σ̄ = 1 cm. The budget is now σ̄/2 for the ring and σ̄/2 for the centreline step, measured on
   the outer fibre.
5. **Helix test expectation.** The first test asked for the helix volume within 2 % of πr²L. A 6-sided ring
   that meets σ̄ holds 0.83 of the circle, and skew quads cost another 2.7 %, so the expectation was wrong,
   not the builder. The test now checks the promise the builder makes: volume in [π(r − σ̄)²L, πr²L] and
   faces within σ̄.
6. **Blender float32 locations.** Object locations are float32 in Blender, so a site at 5 × 10⁶ m lost
   centimetres. The bridge stores the float64 floor of the minimum as the scene property `udecomp_origin`
   and puts each object at its offset from it.
7. **An L1 bug in the test itself.** `out += …` inside a nested function made the AST walk raise instead
   of report; it now uses `out.extend`.

### 16.6 Not in this spec (Spec 015)

- A real multi-view per-part renderer: each part's silhouette and crease edges rendered in every frame and
  attributed to that part, so the pipeline can price per-part silhouette and crease terms on real images.
- The recess / opening action of §8: signed residuals below a fitted face → a `subtract` join with a cutter
  (the builder already executes subtract joins).
- Missing-volume proposals from views (§1), and closing the wrap against locked seams (§8, fallback step 2).
- QuadriFlow remeshing inside Blender (§8, fallback step 4).

## 17. Spec 015: per-part views, recess repair, missing volumes, wrap completion

Spec 015 does the four items that §16.6 left open. (1) A per-part multi-view renderer reads real camera poses
and keeps track of which part owns every pixel, contour and crease, occlusion included. It compares the renders
with free space and edges measured from the photographs, and its evidence replaces the evidence splatted from
the true surface in `views.py`. (2) The §8 recess / opening action becomes a `subtract` join. (3) Missing volumes
are proposed from 2D outlines seen in ≥ 3 views ≥ 30° apart. (4) The offset wrap is cropped, closed against
locked seams, decimated and optionally remeshed by QuadriFlow. The core stays numpy + scipy. manifold3d, Pillow
and Blender stay optional.

### 17.1 Root causes found before writing code

1. **The view evidence is fake on real data.** `views.observe_model` renders the observed free space, contours
   and creases from the true surface. On real input there is no true surface, only photographs. Until the
   evidence comes from pixels, the MDL view terms of §6 never run on real data.
2. **Evidence is not attributed to parts.** `pipeline._free_space_only` strips the silhouette and edge samples,
   because nothing says which part an observed contour pixel belongs to. A contour pixel where part A hides
   part B is A's contour. B's silhouette behind A is not observed at all. Scoring B against it charges B for
   an edge nobody can see, and `view_bits` renders each candidate alone.
3. **`frames.json` cameras are not ring cameras.** `views.project` uses one focal length. Real frames have
   fx ≠ fy and images up to 8k wide. At full resolution a 24-view render of a 20-part card does not fit in
   memory.
4. **Residuals are unsigned.** Every `Model.residual` returns |d|, so "data behind the surface" (s_i < −3σ_i,
   §8) cannot be computed. There is also no model for "part minus cutter", so a recess cannot be priced.
5. **No recess, no volume, no crop.** `repair.py` proposes child, split, family and mesh only. Nothing
   proposes geometry from views. The wrap of §16 overlaps a locked neighbour by its offset (2.5e), so step 2 of
   the §8 fallback is missing.
6. **A data hole is not a recess.** A face can lack points because it was occluded, too dark or never imaged.
   Cutting every data hole would invent recesses. The trigger must need positive evidence behind the hole:
   data deeper than 3σ, or free space seen through it.

### 17.2 Prior art and licences (read from the LICENSE files on 2026-12-22)

| Source | Licence (file read) | What we take |
|---|---|---|
| PyTorch3D rasterizer (`pix_to_face`, `zbuf`) | BSD-3-Clause (`LICENSE` on `main`, © Meta Platforms) | **Idea only**: a z-buffer that stores, per pixel, the id of the nearest primitive, so attribution and occlusion come from one depth test. We store the part id |
| Open3D `VoxelGrid.carve_silhouette` / `carve_depth_map` | MIT (`LICENSE` on `main`, © 2018-2026 www.open3d.org) | **Idea only**: space carving. A voxel is removed when it projects onto a pixel known to be empty. We carve with free space only, never with unknown pixels |
| Laurentini 1994, *The visual hull concept for silhouette-based image understanding* | paper | The visual hull is the largest shape that agrees with the silhouettes. It is why ≥ 3 well-separated views are needed before any volume is trusted |
| scikit-image `feature.canny` | BSD-3-Clause (`LICENSE.txt` on `main`, © the scikit-image team) | **Idea only**: Gaussian gradient, non-maximum suppression along the gradient direction, a threshold from the noise |
| scikit-learn `GaussianMixture` | BSD-3-Clause (`COPYING` on `main`) | **Idea only**: EM for a 2-component Gaussian mixture (the sky model of §1), written in numpy |
| QuadriFlow (Huang, Zhou, Nießner, Shewchuk, Guibas 2018) | BSD-3-Clause (`LICENSE.txt` on `master`; an extra clause grants the authors a licence to enhancements sent to them, not a use restriction) | **External, optional**: Blender's built-in `object.quadriflow_remesh`, run in Blender 4.2 LTS over files. Not copied |
| Pillow | MIT-CMU (`LICENSE` on `main`) | **Optional import** in `imgio.py` only, for JPEG and other formats. PNG is decoded with the standard library (`zlib`) |
| Blender 4.2 LTS | GPL-2.0-or-later | External binary over files (as §16). The 4.2 API page answered 403. The operator's parameters were read from a local Blender with `get_rna_type()`: `mode` FACES / EDGE / RATIO, `target_faces`, `use_preserve_sharp`, `use_mesh_symmetry`, `seed` |

Still excluded: nvdiffrast and Kaolin (NVIDIA non-commercial), 2DGS (Inria licence), SAM of any version,
SuperPoint and GlueStick, LSD (AGPL), city / GIS / OSM data. Nothing in this spec invents geometry: a missing
volume is the visual hull of real outlines, and it is accepted only by MDL against those outlines.

### 17.3 Method

**Cameras and the view subset (§1 stage 1a, §6).** `render.cams_from_frames` reads `frames.json` (c2w, fx, fy,
cx, cy, width, height) and keeps fx and fy apart (`views.project` now uses them when present). Images are
reduced by an integer block mean until the long side is ≤ 1024 px. σ_px = 0.7 px is defined at that working
resolution, and the intrinsics are scaled by the same factor. `render.select_subset` keeps the frames that
contain the object's bounding sphere and then picks greedily, max-min on viewing directions, between 150 and 300
frames. With fewer than 150 usable frames all of them are kept, and the shortfall is reported. The MDL terms use
the §6 subsample V′ of that subset (≤ 24 views, pairwise ≥ 15°).

**Per-part render.** For every view and every part, surface samples at 0.5 px spacing are splatted into the
part's own mask (closed, holes filled) and depth buffer. Pixels inside the mask that got no sample take the
3 × 3 minimum of their neighbours, twice. The parts are then composited by depth into one id map (−1 =
background) and one depth map, as a z-buffer with part ids. From the id map:

- **silhouette contour of part k**: pixels of k with a 4-neighbour in the background;
- **occluding contour of k**: pixels of k with a 4-neighbour of another part j that is farther than the depth
  tolerance (3σ̄ + 3 px footprints, the tolerance of `views.visible_creases`). A boundary pixel where j is in
  front belongs to j, never to k;
- **seam**: a 4-neighbour of another part at the same depth (within the tolerance). It belongs to both;
- **visible creases of k**: crease samples of k that face the camera and are not behind the composite depth.

A part fully hidden in a view gets nothing in that view.

**Evidence from photographs (§1 stage 1d).** Per working image:

- **hit mask**: the fused points are splatted, then closed with as many iterations as their projected spacing in
  pixels, and holes are filled. A hit pixel has data.
- **sky model**: a 2-component Gaussian mixture in (Y, u, v) (luma and chromaticity) fitted by EM to the non-hit
  pixels of the top 10 % of rows. It is kept only if at least half of that band is non-hit; otherwise there is
  no sky in the view and no free space. A pixel is sky-coloured when its Mahalanobis distance² to a component is
  ≤ 14.16, the 0.9973 quantile of χ²(3) (3σ in three channels).
- **free** = non-hit and sky-coloured. **Object** = hit. Everything else is **unknown** and is never used as
  free-space evidence.
- **observed contour**: object or unknown pixels with a 4-neighbour that is free, thinned so that samples are
  ≥ 2σ̄ apart at the contour's depth (as in `views.observe`).
- **edges**: the Gaussian-gradient magnitude (σ = 1 px) of Y, u and v. Each channel's noise σ_g is the
  1.4826 · MAD of its gradient components, which edges barely move because they are sparse. For pure noise the
  magnitude is Rayleigh(σ_g), so a false-alarm rate p per pixel per channel needs t = σ_g √(2 ln(1/p)). We use
  p = 10⁻⁴ / 3, so t = 4.54 σ_g. Then non-maximum suppression along the gradient direction. Edge points sit at
  pixel centres. The quantisation error is 0.29 px, below σ_px.

**Attribution.** An observed contour or edge sample is given to the part whose visible region is nearest in that
view, if that distance is ≤ 10h back-projected at the part's median depth. 10h is the smallest structure the
repair tree adds (§8: recess area (10h)², protrusion 30 points ≈ 10h along a line). Farther samples are
unexplained. They stay with the scene and feed the missing-volume search.

**MDL with attributed evidence.** `mdl.view_bits` reads two optional keys per view, so the old synthetic
evidence still scores the same:

- `occ_depth`: the depth of all other parts. A candidate's contour and crease pixels behind it are hidden and are
  neither charged nor used.
- `edges_from_contours`: in a photograph every visible model contour is also an image edge. Observed edges are
  therefore explained by the nearest visible crease *or* visible contour pixel of the candidate.

The free-space term is unchanged: a free pixel has no surface at all, so no other part can hide a violation.
`pipeline.run` with image evidence works in two passes. Pass 1 is the current free-space-only pass. Pass 2
renders the pass-1 card, attributes the evidence, then re-selects and repairs every part with its own
silhouette, free-space and crease terms.

**Signed residuals and the difference model.** `models.signed_distance(model, P)` uses an exact signed distance
where the family has one (prism, extrusion). Otherwise it takes the sign of (P − x)·n at the nearest surface
sample x, sampled at spacing h. `models.Difference(base, cutters)` is a repair-internal model. Its signed
distance is max(sd_base, −min sd_cutter). Its surface is the base outside the cutters plus the cutters inside the
base, with flipped normals. Its creases are the base creases outside the cutters, the cutter creases inside the
base, and the mouth rim. Its area is counted from those samples, and its cost is the base cost plus the cutter
costs. A card never holds a `difference`: `pipeline` writes it as the base part, one `extrusion` part per cutter
and a `subtract` join, which the Spec 014 builder already carries out (the cutter is not emitted).

**Recess / opening action (§8).**

1. Sample the node's model at the thinning spacing h.
2. A sample is a candidate when no cloud point lies within 3σ̄ of it (all points near the part, not only the
   part's own, so a recess floor segmented into another part still counts) **and** there is evidence behind
   it: a point with s < −3σ whose nearest sample is this one, or, with views, a view where the sample faces the
   camera, is not hidden, and lands on a free pixel.
3. Components of candidates (radius 2h, as for protrusions) with area > (10h)² are proposals. Area = sample
   count × model area / total sample count.
4. The outline is the component rasterised at h in its best-fit plane (closed once, holes filled, largest
   region), traced and simplified at h/2. It is then offset outward by 3σ̄. Step 2 drops every sample within
   3σ̄ of the rim data, so the raw outline is exactly 3σ̄ too small.
5. Depth is the median of −s over the points behind. With free space and no data behind (an opening), the
   depth is the model's thickness along −n at the component centroid plus 3σ̄.
6. The cutter is an extrusion along −n that starts 3σ̄ outside the surface (the contact rule TOUCH_K σ̄, so the
   boolean never meets a coplanar face). It is priced inside the difference model plus JOIN_BITS.

Cutters are added greedily in order of area. Each one is kept only if it lowers DL by ≥ 30 bits, the absolute
floor of rule 3. The whole action must pass rule 3, −ΔDL ≥ max(30 bits, 0.02 DL_node), like every other action.
It breaks ties after child and before split (§8: child, inset, split, family switch).

**Missing volumes (§8).**

1. Per view, the unexplained region is the pixels that are neither free nor rendered by the card nor hit by data.
   Its connected components that do not touch the image border are **outlines**: every pixel around them is
   observed (free, card or data).
2. A voxel grid over the scene box, enlarged by half its size on every side (an upper part, such as a missing
   spire, lies outside the cloud's box), with at most 2 × 10⁶ voxels.
3. A voxel is **carved** if it lands on a free pixel in any view where it is in frame. It is **supported** in a
   view if it lands inside an outline there. Card and data pixels neither carve nor support, because they may
   hide the voxel.
4. Connected components of uncarved voxels supported in ≥ 3 views become proposals, but only if the supporting
   viewing directions (from the component's centroid) include 3 that are pairwise ≥ 30° apart, chosen greedily.
   Otherwise they are refused, with the count and spread recorded.
5. A proposal is an oriented box. Its axes are the voxel principal axes, kept vertical when the first axis is
   within 15° of Z. Its extent is the voxel extent. It is priced against the attributed evidence: L_family +
   L_params + L_sil over the outline samples it explains, against the same samples coded raw at L_out2D, plus
   L_free.
6. It is accepted only if it passes the hard free-space backstop (≤ 5 % of samples free in fewer than 3 views)
   and rule 3 against the raw coding of the outline samples. An accepted volume becomes a part with
   `evidence: ["views"]` and status `proposed`. A join with a touching part is inferred as usual.

**Wrap completion (§8 fallback, steps 2–4).** `build.wrap_part(points, sigma_bar, neighbours)`:

1. **Support**: the part's points without those deeper than 3σ̄ inside a locked neighbour's solid. Those belong
   to the neighbour, or are seam noise.
2. Offset wrap of the support (§16.3).
3. **Crop and close**: W − ⋃ neighbours with manifold3d. The crop is closed by construction: its seam face lies
   on the neighbour's surface, so the later union is exact. A gap up to 3σ̄ left by step 1 is closed by the Spec
   014 seam band.
4. `simplify(σ̄)` (QEM-like decimation at tolerance σ̄).
5. **Optional QuadriFlow**: `scripts/udecomp_quadriflow.py` in Blender 4.2 LTS, `quadriflow_remesh(mode='FACES',
   target_faces = F/2, use_preserve_sharp=True, use_mesh_symmetry=False, seed=0)`. F/2 quads keep the vertex
   budget of the σ̄-decimated mesh. The result is accepted only if `meshio.mesh_report` says watertight and
   outward, and every vertex of each mesh lies within σ̄ of the other mesh. Otherwise the decimated mesh is
   kept and the reason recorded, so the output is always watertight.

**CLI.** `python -m udecomp.cli CLOUD --frames frames.json --images DIR` matches images to frames by `file`,
then `name` (with any image extension). It reads PNG itself and other formats through Pillow (optional, with an
install hint), builds the evidence, and runs pass 2, the recess action and the volume search. `summary.json`
gains `views` (available, subset, V′), per-part view terms, `recesses`, `volumes` (accepted and refused with
reasons) and `wrap`.

### 17.4 Tests (known-good and known-bad)

| Test file | Case | Must | Must not |
|---|---|---|---|
| `test_udecomp_render.py` | two boxes, the far one partly behind the near one, 12 frames | the near box owns the occluding contour; the far box's hidden silhouette is attributed to nobody; its visible silhouette is its own | the far box charged for contour pixels inside the near box |
| | photograph of G1 against a sky (Lambert shading, noise 2/255) | free space inside the true background in every view, ≥ 99 % of the observed contour within 3σ̄·f/z + 0.5 px of the true contour (§17.5: 1.5 px was below the noise), crease edges found | free pixels on the object, or free space in a view without sky |
| | MDL on G1 with photograph evidence | prism selected; per-part terms finite | a mesh or no-part winning |
| | `select_subset` on 1000 frames / 40 frames | 150–300 frames, covering radius ≤ 2 × the hexagonal optimum (the farthest-point bound) / all 40, shortfall reported | frames that look away |
| `test_udecomp_recess.py` | 2.4 × 0.6 × 3 m pier with a 1.2 × 1.6 m niche 0.30 m deep (§17.5: the planned 6 m wall is the rule-3 refusal case) | one subtract cutter, every mouth edge within 2h + 3σ̄, depth within 3σ̄, rule 3 passed; through the pipeline, the niche's floor and side parts merged by MDL | — |
| | the same niche in a 6 m wall | proposed, refused by rule 3 (saves < 2 % of the wall) | a cutter |
| | the pier with a through opening, 12 photographs at 320 × 240 against a sky | cutter through the wall from the free space seen through it (pipeline, pass 1 and 2) | a volume added |
| | flat wall (noise only) | no recess | any cutter |
| | wall with an unobserved hole (no data, nothing behind) | no recess | a cutter from a data hole |
| | card + build | the subtract join is built watertight, genus up by 0 (recess) or 1 (opening) | — |
| `test_udecomp_volumes.py` | G1 + a second box with no points, 12 ring views | one accepted box, every face within 3σ̄ + 1.5 px at the box's depth | — |
| | the same box in 2 views | refused: fewer than 3 views | a volume |
| | the same box in 3 views within 20° | refused: spread < 30° | a volume |
| | both boxes already in the scene | no volume accepted | — |
| `test_udecomp_build.py` (+) | dome wrap on a locked tower, 400 tower points given to the dome | the points inside the tower cropped; the wrap watertight with no overlap with the tower; the card one shell of genus 0 | an open crop, overlap, or a hollow under the dome |
| | remeshers returning the same mesh / an open mesh / a closed mesh 3 % smaller | kept / refused (not closed) / refused (deviation > σ̄) | an open or distant mesh kept |
| | W2 recess and opening through the pipeline | one watertight solid each, genus 0 and genus 1 | — |
| `test_udecomp_blender.py` (+) | QuadriFlow on the cropped wrap in Blender 4.2 | watertight result accepted or the fallback kept, reason recorded | an open output |
| `test_udecomp_cli.py` (+) | PNG images + frames.json (G1 + unpointed box) | summary has views, per-part terms, volumes; the box added with `evidence: ["views"]`; exit 0 | — |
| | missing image, mismatched size, unreadable PNG, `--images` without `--frames` | exit 2 with a reason, no card | traceback |
| `test_udecomp_licences.py` | L1 | Pillow only inside functions of `imgio.py`; the core imports with manifold3d and Pillow blocked | a module-level optional import |

### 17.5 Measured results and what changed while coding

**Measured (synthetic, local run on 2026-12-22; CI runs the same scripts).**

| Test | Result |
|---|---|
| view subset | 1000 frames → 300, covering radius 5.54° (bound 2 × 5.14° = 10.28°; 300 random frames: 10.88°); 40 frames → all 40, `below_min` |
| G1 photographs | 0 free pixels on the object; ≥ 99 % of the observed contour within 3σ̄·f/z + 0.5 px; 99.9 % of the visible crease samples meet an image edge |
| MDL with photographs | prism 1,028,952 bits, mesh 1,108,840 bits (L_crease 13,008) |
| recess (pier) | one cutter, 17,463 bits saved (3.0 %); mouth x −0.630…0.631, z ±0.82 around 1.30 (truth ±0.6 / ±0.8 plus the 3σ̄ offset); depth 0.293 m (truth 0.30) |
| recess (6 m wall) | proposed, refused by rule 3 (saves 1.1 % of the wall) |
| flat wall, data hole | no proposal |
| recess, pipeline | the floor and side parts merged into the wall (MDL), one cutter, subtract join; built 3.749 m³ (truth 3.744), genus 0 |
| opening, photographs | wall rejected by free space, cut variant selected; side parts merged (12,225 bits saved, 9,689 needed); built 3.211 m³ (truth 3.168), genus 1 |
| volume, 12 views | box c (4.011, 0.603, 0.888), size 1.172 × 1.241 × 1.827 (truth (4, 0.6, 0.9), 1.2 × 1.2 × 1.8); worst face 0.032 m (bound 0.066); 88,005 bits saved, 2,074 needed; 8 supporting views |
| volume, 2 views / 3 views over 20° | refused: no voxel supported in ≥ 3 views / only 1 pair ≥ 30° apart |
| dome on a locked tower | 400 points cropped, 0.39 m³ of wrap inside the tower removed, one shell of genus 0 |
| QuadriFlow (Blender 5.3 locally, 4.2 in CI) | first output had a 6-edge hole (now filled in the script); then 0.026–0.027 m from the wrap > σ̄ = 0.01 m: refused, the wrap kept, watertight |
| CLI, V1 photographs | 2 parts, the box 1.172 × 1.241 × 1.827 from 8 views, 93 s; bad images exit 2 |
| Specs 011–014 suites | all pass with the new repair and pipeline code (repair e2e 7/7, MDL 9/9, build 10/10, CLI 5/5, …) |

**What changed from §17.3 while coding, and why.**

| Planned | Changed to | Why (measured) |
|---|---|---|
| hit mask closed with holes filled | only points with ≥ 3 neighbours within 2h are splatted; non-free specks ≤ 2 px with no hit are filled; no hole fill | stray points and sky false negatives put the observed contour 10 px off; filled holes hid sky seen through openings |
| one chroma noise σ per image | σ_u, σ_v scaled by brightness: σ_rgb·√((S−R)² + 2R²)/S² | chromaticity noise grows in dark faces: 94 % of the edges were false alarms inside faces |
| part layer: empty pixels take the 3 × 3 minimum, twice | a 3 × 3 median fills see-through pixels | random samples leave e⁻⁴ ≈ 1.8 % pixels empty, where back faces showed through; crease edges explained rose from 14 % to 98 % |
| observed contour within 1.5 px | within 3σ̄·f/z + 0.5 px | 3σ of point noise alone is 1.7 px at 9.6 m with f = 543 px: an expectation error, not a threshold change |
| subset "even coverage" | covering radius ≤ 2 × the hexagonal optimum | the farthest-point rule is a 2-approximation of the k-centre optimum |
| data behind: the point's nearest sample | every sample within √(d² + h²) whose lateral offset is ≤ h | the floor lies between the two faces, so a nearest-sample test split it between them and flagged too few samples |
| outline simplified at h/2 | MDL chooses among h, 2h, 4h | raster stairs stray 0.71h from a straight edge: h/2 left 124 vertices |
| candidates = samples with evidence | connected empty areas whose samples are mostly supported (data behind or free); kind by majority (data behind = recess, free = opening) | seen at a slant, the bottom of an opening shows its own side face (neither behind nor free); rim samples catch the opening's side walls as data behind |
| split / child priced by their parts | plus assignment bits Σ n_c log₂(n / n_c) | root cause in Specs 012–013: a split saved ≈ 1 bit per point for free (the tangential term), now paid by naming each point's part |
| proposals scored with the node's evidence | every repair proposal scored with the free-space evidence (silhouette and edge samples stripped) | root cause: `_best` scored family / child / split candidates without evidence while the node had it, so with photographs they looked 850 kbit cheaper; silhouette samples are not attributed among the pieces of a split, so the full view terms stay in pass 2 |
| recess action inside repair only | `pipeline._absorb_recesses` merges parts that lie (by majority) inside a proposed or existing cutter, by the rule-3 stop; cut variants join pass-1 and pass-2 selection | the segmenter makes the floor and sides parts of their own, so the base had nothing to gain; sky through an opening rejects the uncut wall by free space, so the mesh won |
| niche 1.2 × 1.0 × 0.2 m in a 6 m wall | 1.2 × 1.6 × 0.3 m niche in a 2.4 m pier; the 6 m wall is the refusal case | rule 3 (2 % of the node) refused it: a recess point saves only 3–5 bits. Rule 3 is not changed (§17.6) |
| volume box = voxel extent (PCA axes) | yaw from the minimum-area rectangle; the six faces then moved to minimise the outline XOR over observed pixels | PCA of a square footprint gave 45°; the 12-view visual hull bulges (x 3.43–4.74 for 3.4–4.6), so the hull's box entered free space |
| — | splat sampling capped at 5 × 10⁶ samples (`mdl.RENDER_BUDGET`) | a 100 m revolve fitted to one face asked for 6.5 × 10⁹ samples |
| wrap minus neighbours | the neighbours' interiors count as occupied in the wrap grid before the cavity fill; the remesh runs before the subtraction | a dome open at its base left a −1.72 m³ hollow on the tower; subtracting last keeps the seam exact |

### 17.6 Not in this spec

1. **Rule 3 is biased against small features in large parts.** A recess point saves 3–5 bits, so a niche must hold
   ≥ 2 % of the part's bits: in a 6 m wall a 1.2 × 1.6 m niche is refused. A per-region or per-feature gain rule
   needs its own derivation and known-bad cases.
2. **Sky only.** Free space comes from a sky model fitted to the top 10 % of rows. Views without sky there (indoors,
   close-ups, ground behind an opening) give no free space, so openings and volumes are not found in them.
3. **Synthetic photographs only.** Lambert shading, uniform sky, Gaussian noise. Real photographs (shadows,
   reflections, vegetation, exposure changes between frames) are not yet tested.
4. **QuadriFlow rarely passes.** On the test dome it came within 0.026 m of the wrap, more than σ̄ = 0.01 m, so the
   decimated wrap is kept. The gate works; the remesh is mostly a no-op.
5. **Volumes are boxes.** A missing cylinder or roof is proposed as its bounding box fitted to the outlines.
6. **Cost.** The opening through the pipeline takes ≈ 2 min at 320 × 240 with 12 views; 150–300 views at 1024 px
   need the CI budget checked on real data.
7. **Recesses in curved faces** use the best-fit plane of the empty area; they are untested.

## 18. Spec 016: the open items of §17.6

Spec 016 closes the seven items of §17.6. (1) A gain stop that judges a local feature on the data it recodes.
(2) Free space from visibility as well as from the sky. (3) Synthetic photographs with texture, shadows, glass,
foliage and exposure changes, with the evidence fixed where they break it. (4) A remeshing study against the
unchanged σ̄ gate. (5) Missing volumes chosen among box, cylinder and gable prism by MDL. (6) Timings at
150–300 views at 1024 px, with the bottleneck removed and results unchanged. (7) Recesses in curved faces. The
core stays numpy + scipy.

### 18.1 Root causes found before writing code

1. **Rule 3 judges a local feature against the whole node.** `repair.py:383`
   `need = max(GAIN_BITS, GAIN_REL * nd["dl"])` and `pipeline.py:128`
   `need = max(RP.GAIN_BITS, RP.GAIN_REL * old)` apply 2 % of the DL of the *whole* node to every action. A cutter
   changes the code of the points in its own reach only. In the 6 m wall the niche saves 19,230 bits (a
   likelihood ratio of 2^19230) and is refused because it needs 25,830 bits, 2 % of the 1.29 Mbit wall. The
   2 % margin guards against gains that come from a misfit model (wrong noise level, slight bending), and such
   gains grow with the number of points an action recodes, not with the size of the node.
2. **Free space only from the sky.** `render.py:423` `free = (~hit & sky) if sky is not None else
   np.zeros(hit.shape, bool)`. A view whose top 10 % holds data (indoors, a close-up, a drone looking down) has no
   free space at all, although every pixel that sees a surface also sees the empty space in front of it. Through
   an opening such a view sees ground, not sky, so the opening is never found there.
   **The trap:** a z-buffer of the cloud is not visibility. Through a data hole (a dark or textureless patch with
   no points) the nearest point along a ray may lie on a surface that this camera does not see: the back face of
   the same wall, or ground behind it that other cameras reconstructed. Free space up to that point would cut
   the wall at every data hole, the §17.1 item 6 failure in a new form.
3. **Real-world photographs (measured, §18.5).** On the synthetic suite rendered with texture, a gradient sky
   with clouds, cast shadows and exposure changes of ±35 % between frames, the free space, contours, recess
   proposals and volumes keep their known-good results (G1 prism, W2 opening proposed, flat wall and data hole
   untouched, V1 box accepted). Two effects do break the evidence:
   - texture and shadow edges make 83–96 % of the edge samples (2–3 % without texture). They do not create
     structure here, because they cost every candidate the same, but the crease term is diluted;
   - **foliage with no points against the sky is an outline** (not free, not hit, not rendered) and becomes a
     missing-volume box. MVS fails on foliage because it moves and is thin, not because it lacks texture, so
     the outline is not evidence of a textureless solid.
   A mirror (glass reflecting the sky, no points) on a solid is already safe: the hit mask holds *every* point
   along the ray, back faces included, so the reflected sky is never free when anything behind it was
   reconstructed (measured: 0 free pixels on the object, no proposal).
4. **QuadriFlow cannot meet σ̄ by settings alone (measured, §18.5).** The wrap given to the remesher is the
   σ̄-decimated mesh, so its faces already lie up to σ̄ from the level-set surface. A second tessellation with other
   vertices, itself within σ̄ of the same surface, can lie up to 2σ̄ from the first. On the dome over 15 settings
   (target F/4 … 4F, sharp on / off, shrinkwrap nearest or project) the wrap-to-remesh distance stays 0.012–0.028 m
   > σ̄ = 0.01 m, while shrinkwrap makes the remesh-to-wrap distance 0.
5. **Volumes are boxes.** `volumes.py:224` `box = oriented_box(X, vox)` is the only proposal, so a missing
   cylinder is its bounding box, which leaves the outline at the corners in every view.
6. **Cost grows with views × pixels, and V′ is not applied.** The profile of the 12-view opening (111 s at
   320 × 240) puts 79 s in `mdl.view_bits`: every score splats the candidate into every view (`mdl.py:150`
   `mask, zb = VW.splat(cam, Xs)`), with `np.minimum.at` (`views.py:76`, an unbuffered scatter) and a closing and a
   hole fill over the whole image (`views.py:80`); `Difference` re-samples its base and re-evaluates every cutter
   on every call (25 s in `_seg_dist2`). Samples grow with the square of the resolution and the calls with the
   number of views. §17.3 says the MDL terms use the §6 subsample V′ (≤ 24 views, pairwise ≥ 15°), but
   `cli.py:139` passes the whole 150–300 frame subset to the pipeline.
7. **Recess in a curved face: a skin over the mouth and a shallow floor (measured).** `repair.py:234-235`
   `c0 = S[idx].mean(0)` puts the cutter's start plane at the mean of the mouth samples, and `repair.py:259`
   `Extrusion(c0 + margin * n, ...)` starts it 3σ̄ in front of that plane. On a convex face of radius r a mouth of
   width w has sagitta s = r − √(r² − w²/4), and the mean of its samples lies about s/3 inside the outermost one.
   With s/3 > 3σ̄ the cutter starts inside the wall. Measured on a cylinder r = 1.2 m with a 1.2 × 1.6 m niche
   0.30 m deep: a 2.4 cm skin is left over the middle of the mouth, and the floor comes out 1.9 cm shallow,
   because depth = median(−s) is measured from the curved surface and then laid off from the flat start plane.
   At r = 2 m (s/3 = 3.1 cm ≈ 3σ̄) it passes by a margin of 1 mm. Rule 3 also refuses both (item 1).
8. **Many views give wrong cards, not only slow ones (measured with the benchmark, item 6).** The W2 opening,
   photographed by a ring at three elevations, gives the right card (the wall, one cutter) at 12 views and
   320 × 240. At 150 views and 1024 × 768 it gives the wall, its cutter, three mesh parts and a volume. Two causes,
   separated by two diagnostic runs:
   - **Correlated views counted as independent evidence.** At 150 views and 320 × 240 the cut wall loses to a mesh
     in the repair tree and no cutter is left. Views 2.4° apart see the same pixels of the same misfit, but each
     view is charged L_free in full, so the view terms grow with the number of views while L_3D does not, and the
     data-hugging mesh wins. §6 limits the MDL view terms to V′ (≤ 24 views pairwise ≥ 15°) for this reason, but
     the pipeline scores with every view it is given (`cli.py:139` gives it the whole subset).
   - **Outline specks next to the card become volumes.** At 12 views and 1024 × 768, two single-voxel boxes
     (3 cm) at the wall's own corners are accepted (gains 1,054 and 221 bits against a 30-bit floor). Their
     outline pixels lie next to the rendered wall. By the §17.3 attribution rule such pixels belong to the wall
     (they are its misfit), and nothing smaller than 10h is ever added by the repair tree, but `volumes.propose`
     uses every unexplained pixel as support and has no size floor.

### 18.2 Prior art and licences (read from the LICENSE files on 2026-12-22)

| Source | Licence (file read) | What we take |
|---|---|---|
| OctoMap (Hornung, Wurm et al. 2013) | New BSD, 3-clause (`octomap/LICENSE.txt` on `devel`, © 2009-2013 K.M. Wurm and A. Hornung, University of Freiburg) | **Idea only**: three states per cell, free / occupied / unknown; the cells along a sensor ray up to its endpoint are free, nothing beyond it, and unknown is never carved |
| COLMAP PatchMatch stereo and fusion | BSD-3-Clause (`LICENSE` on `main`, © 2016 ETH Zurich and UNC Chapel Hill) | **Idea only**: photometric consistency is the zero-mean NCC of a patch warped by the plane of the point (the plane-induced homography); a point is visible in a view only where that consistency holds, which is what the fused cloud's visibility lists record |
| Open3D `VoxelGrid.carve_depth_map`, `hidden_point_removal` | MIT (`LICENSE` on `main`, © 2018-2026 www.open3d.org) | **Idea only**: carve only in front of a depth map, never behind it. Katz's hidden-point removal needs a viewpoint outside the convex hull, so a z-buffer with back-face culling is used instead |
| scikit-image `feature.match_template` | BSD-3-Clause (`LICENSE.txt` on `main`, © 2009-2022 the scikit-image team) | **Idea only**: zero-mean normalised cross-correlation of two patches |
| geogram (Lévy, CVT remeshing) | BSD-3-Clause (`LICENSE` on `main`, © 2000-2022 Inria) | Researched as a free remesher; same discretisation bound as item 4; not added |
| Instant Meshes (Jakob, Tarini, Panozzo, Sorkine-Hornung 2015) | BSD-3-Clause with an enhancements grant to the authors (`LICENSE.txt` on `master`) | Researched; QuadriFlow, which Blender ships, is its successor and is tested in its place |
| QuadriFlow | BSD-3-Clause with the same enhancements grant (`LICENSE.txt` on `master`) | Run through Blender, as §17; settings and a shrinkwrap step tested |
| QuadWild (Pietroni et al. 2021) | GPL-3.0 (`LICENSE` on `master` of nicopietroni/quadwild) | Researched; would only ever be called as a separately installed program; not added |
| OpenVDB (Blender's voxel remesher) | Apache-2.0 (`LICENSE` on `master`) | Researched: a voxel remesh at voxel v deviates ≤ v/2, but gives triangles at the voxel size, not a coarse quad layout |
| openMVS | AGPL-3.0 (`LICENSE` on `master`) | **Excluded** (AGPL); only the paper it builds on (Labatut et al. 2009) is cited |
| Papers | — | Curless and Levoy 1996 (the space in front of an observed range surface is empty); Labatut, Pons and Keriven 2009 (free space along the line of sight from each camera to each point it saw); Kutulakos and Seitz 2000 (space carving by photo-consistency); Furukawa and Ponce 2010 (NCC photo-consistency, visibility needs texture); Hartley and Zisserman 2004 (plane-induced homography); Rissanen 1978, Grünwald 2007 (MDL; the relative margin) |

Still excluded: SAM of any version, photo-projected texture baking, VLM-supplied metric numbers, nvdiffrast, Kaolin,
2DGS, SuperPoint, GlueStick, LSD and openMVS (AGPL), city / GIS / OSM data.

### 18.3 Method

**Item 1. Rule 3 on the recoded data.** An action replaces the code of a set R of points (and of the view
samples those points' surface makes). Model misfit can only change the bits of the data in R, by at most a
fraction of them, so the relative margin is taken on the data the action recodes:

  −ΔDL ≥ max(30 bits, 0.02 · DL_R),   DL_R = DL of the points in R under the node's current model, with its
  free-space bits.

ΔDL is the full change of the node's DL, every global term included (a cut that raises the tangential bits of
every inlier pays for it). Only the margin is local. R per action:

- recess: the node's points within the cutters' inlier band, sd_cutter(X) ≤ 3σ_i (inside the cutter or within
  3σ of its boundary): the points whose residual can change, because a difference model equals its base outside
  its cutters;
- child: the protrusion's points; the rest keep the node's model;
- split, family, mesh: every point (R = the node), which is the old rule 3;
- `pipeline._absorb_recesses`: the absorbed parts plus the base's points within the cutter's band;
- volumes: unchanged; `volumes.score_volume` already takes 2 % of the raw code of the outline samples the volume
  explains.

The 30-bit floor and the 0.02 constant are §8's. A flat wall and a data hole are still never proposed (the
trigger needs positive evidence behind, §17.1 item 6), so the rule cannot cut them.

**Item 2. Free space from visibility.** Per view, after the hit mask and the sky:

1. **Front-facing z-buffer.** The surface points (≥ 3 neighbours within 2h) whose normal faces the camera,
   n·(C − X) > 0, are splatted to a nearest-depth buffer. A back face can never be the visible surface. A min
   filter over the point footprint (k = ⌈h·f/z⌉ px, the hit-mask closing) fills the gaps between samples with the
   nearer depth, so a far point between near samples never shows through. D(p) is that depth, and its owner
   point.
2. **Visibility by photo-consistency.** A point X owning pixels in view k is *seen* in k only if the 7 × 7 patch
   on X's tangent plane (1 px at X's depth in k, from X's normal) has zero-mean NCC ≥ τ with the same patch in a
   reference view j where X is front-facing and owns its pixel. j is the view with the widest angle to k at X
   among the 4 nearest views that are ≥ 5° and ≤ 60° away (a wider angle separates an occluder in front of X
   more). Both patches must carry texture: patch variance above the noise, var > σ_pix² · χ²₄₈(0.9973) / 48 =
   1.66 σ_pix², with σ_pix from the MAD of pixel differences. A uniform patch is noise and gives no decision.
   τ = 3/√49 = 0.43, the 3σ significance of a correlation over 49 independent samples (the noise of the NCC
   of two unrelated patches is 1/√n). A data hole fails this test: the patch in k shows the wall, not the
   ground behind it.
3. **Free depth.** F(p) = D(p) − tol(D) where the owner of p is seen in k, tol = 3σ̄ + 3 z/f (`render.depth_tol`);
   F = ∞ on sky-free pixels; F = 0 elsewhere (unknown). The free-space tests read F, eroded by a min filter
   over the disc of radius FREE_K σ_px = 2.1 px, which is exactly `free_dist > 3 σ_px` on the sky-only part.
4. **Uses.** `mdl.view_bits`: a surface sample at depth z on pixel p violates free space when z < F_eroded(p)
   (with sky only this is the old test). `repair._free_behind`: a sample lies in free space when z < F(p); it
   is *see-through* only when F(p) is beyond the base's far side on that ray (the model's own back-face depth +
   tol) or the pixel is sky-free. The recess / opening kind is decided by data behind against see-through, so
   the free space in front of a niche floor supports the niche but never makes it an opening.
   `volumes.propose`: a voxel is carved where z < F(p) (OctoMap: free only up to the endpoint).

The observed contour stays the border of sky-free space: a depth step in the free-depth map is no silhouette
of a part, and the silhouette term must not double-count it.

**Item 3. Synthetic photographs with real-world effects** (`render.photograph`, test-only keywords): solid
value-noise texture on world coordinates (the same in every view), a sky that varies with the ray's elevation
plus clouds, cast shadows from a sun shadow map, glass regions that mirror the sky, foliage (a textured crown
with see-through gaps, no points), and an exposure factor per frame. Fix for the failure of §18.1 item 3:

- **A missing volume needs a reason to have no data.** MVS (§18.2, COLMAP / PMVS) reconstructs every static
  surface that shows texture to more than one view. An outline whose pixels are mostly textured, by the same
  patch-variance test as item 2 (var > 1.66 σ_pix²), had texture and still no points: it moves, or is thin or
  transparent (foliage, people, water). It is refused with the reason recorded. "Mostly" is the majority rule
  used elsewhere (recess support, view share): more than half of the outline's interior pixels, the interior
  being the outline eroded by the patch radius so that its own silhouette edge does not count. A textureless
  solid shows texture only along its creases, a band 7 px wide along lines, far less than half of its area
  once it spans more than a few patches (14 px).
- The texture edges are left in the crease term: they cost every candidate the same, and the known-good and
  known-bad cases keep their results with them (§18.5).

**Item 4. Remeshing against the unchanged gate.** The gate stays: kept only if closed, outward and within σ̄ of
the wrap both ways. The study (§18.5) runs QuadriFlow at several targets and sharp settings, and a shrinkwrap
(nearest surface point) of the result onto the wrap, on the dome wrap and on the undecimated level-set wrap.
The remesher script gains `--shrinkwrap` (on by default: it can only lower the remesh-to-wrap distance). If
no setting meets σ̄ both ways, the plain wrap stays, and that is the documented outcome.

**Item 5. Missing volumes in the part families.** Each supported voxel component proposes, besides the oriented
box:

- an upright **cylinder** (`Revolve` with N = 0): centre and radius from the area of the voxel footprint, z range
  from the voxels;
- two **gable prisms** (`Extrusion` of a pentagon along one horizontal box axis, ridge along it): eave and ridge
  heights from the voxel top heights across the width (least squares on a tent).

All three are convex, so their silhouette is the convex hull of their projected vertices (64 rim points per circle
for the cylinder): the same analytic mask as the box. Each is refined by the box's coordinate descent on the
outline XOR (its own parameters, steps halving from the voxel size to max(1 px, σ̄)). MDL then picks among them
with `score_volume` (L_family + L_params + L_sil + L_free + L_crease) and the §6 tie rule (within 30 bits the
fewer parameters win), and the winner goes through the unchanged acceptance: ≥ 3 views pairwise ≥ 30°, the
free-space backstop, rule 3 on the outline samples.

**Item 6. Speed without changing results.** Every change must leave the card identical (byte for byte in the
benchmark):

- `views.splat`: the nearest depth by a sort and a first-of-run pick instead of `np.minimum.at`; the closing and
  the hole fill on the bounding box of the projected samples plus a margin of closing + 1 px (outside it the mask
  is empty and connected to the image border, so both operations give the same pixels);
- `Model.sample` / `creases` memoised per (h, random state): the cached samples are returned and the random
  generator is set to the state it would have after sampling, so every later draw is the same;
- `Difference`: the base samples and the cutter distances are memoised the same way;
- timings with `scripts/udecomp_bench_views.py` (W2 opening, 150 and 300 views at 1024 × 768).

V′ (§6, §17.3) is applied in the pipeline, as a correctness fix (§18.1 item 8): pass 2, the repair tree, the
recess trigger and the scoring of volumes use ≤ 24 views pairwise ≥ 15° (`views.select_views`). The visual-hull
carving and the outline support of the volume search keep every view of the subset, because more views only
tighten the hull, and the ≥ 3 views pairwise ≥ 30° gate already ignores neighbouring views. With ≤ 24 views
pairwise ≥ 15° the cards do not change. Above that they change, and the change is the fix.

**Volumes from unexplained outlines only (§18.1 item 8).** Outline pixels within ATTR_H h (back-projected at the
card's depth) of the rendered card are attributed to the card, as every other observed sample is, so they no
longer support a voxel. They still belong to the outline the box is refined against, so a missing part that
touches the card can grow back to the contact. A proposal whose two largest extents are not both ≥ 10h is refused:
10h is the smallest structure the repair tree adds (§8: recess area (10h)², a protrusion of 30 points ≈ 10h).

**Item 7. Recesses in curved faces.** In the component's plane frame (origin c0, normal n), the cutter starts at
the outermost mouth sample, t_s = max_j (S_j − c0)·n + 3σ̄, and ends at the floor measured along its own axis,
t_f = median over the points behind of (X − c0)·n. Its length is t_s − t_f. For an opening it ends at the base's
exit along −n from c0, plus 3σ̄. On a flat face t_s = 3σ̄ and t_f = −depth, which is the §17.3 cutter.

### 18.4 Tests (known-good and known-bad)

| Test file | Case | Must | Must not |
|---|---|---|---|
| `test_udecomp_recess.py` | W2 wide: the niche in a 6 m wall | one cutter, mouth within 2h + 3σ̄, depth within 3σ̄, need = 2 % of the recoded data | — |
| | flat wall; data hole; data hole with scattered outliers behind | no cutter | a cutter |
| | W3: cylinder r 1.2 m with a niche 1.2 × 1.6 × 0.3 m | one cutter that opens the whole mouth (no skin), floor within 3σ̄ | a skin over the mouth |
| | W3 flat (no niche), W3 data hole | no cutter | a cutter |
| `test_udecomp_freespace.py` (new) | pier opening, no sky in any view (backdrop and ground with points and texture) | free depth through the opening; the wall cut through (repair) | free space on the wall |
| | the same pier with a textureless data hole, ground and back face behind | no free depth on the wall, no cutter | free space through the data hole |
| | a niche seen without sky | free in front of the floor, kind recess | an opening |
| | G1 with sky | the same free pixels as before (sky-only part unchanged) | — |
| `test_udecomp_photo_effects.py` (new) | G1, W2 opening / flat / hole, V1 under texture, gradient sky and clouds, shadows, exposure ±35 %, all together | G1 prism; opening cut; V1 box | free space on the object beyond the silhouette band; a cutter on flat / hole |
| | glass reflecting the sky over a data hole | no free space, no cutter | an opening |
| | foliage crown with no points against the sky | refused: textured outline | a volume |
| `test_udecomp_volumes.py` (+) | V2: G1 + an unpointed cylinder, 12 views | a cylinder (Revolve N = 0), axis and radius within the face bound | a box |
| | V2 in 2 views; 3 views within 20° | refused | a volume |
| | V1 box | still a box | — |
| `test_udecomp_blender.py` (+) | remesh study rows | the gate unchanged; kept only if within σ̄ both ways | an open or distant mesh kept |
| `scripts/udecomp_bench_views.py` | W2 opening, 12 / 150 / 300 views | timings before and after; the same card digest | a changed card |
| `test_udecomp_views_scale.py` (new) | W2 opening, 150 ring views at 3 elevations (known-bad from the benchmark) | the wall and one cutter; MDL on V′ (≤ 24 views) | a mesh wall, a volume |
| | W2 opening at 1024 × 768 (volume search only) | no volume | single-voxel boxes at the card's corners |

## Sources

- LIMAP repository (BSD-3-Clause): https://github.com/cvg/limap
- SOLD2 in Kornia (MIT): https://kornia.readthedocs.io/en/latest/models/sold2.html
- SOLD2 weights (MIT): https://huggingface.co/kornia/sold2
- DeepLSD mirror listing MIT: https://gitee.com/atari/DeepLSD
- DeepLSD paper (feeds a handcrafted detector): https://arxiv.org/abs/2212.07766
- MIT LSD reimplementation noting the original is AGPL: https://github.com/hdkai/line-segment-detector
- GlueStick repository (MIT code, SuperPoint backbone non-commercial): https://github.com/cvg/GlueStick
- SuperPoint licence (non-commercial): https://huggingface.co/magic-leap-community/superpoint/blob/783ea422d2a67422cf70e073134eb49444aab419/LICENSE
- Glue Factory (Apache-2.0, open SuperPoint variant): https://github.com/cvg/glue-factory
- MapAnything Apache-2.0 weights: https://huggingface.co/facebook/map-anything-apache
- MapAnything default weights (CC-BY-NC-4.0): https://huggingface.co/facebook/map-anything
- CGAL Shape Detection reference (GPL): https://doc.cgal.org/6.2/Shape_detection/group__PkgShapeDetectionRef.html
- pyransac3d (Apache 2.0): https://pypi.org/project/pyransac3d
- Rissanen 1978, Modeling by shortest data description, Automatica 14(5)
- Grünwald 2007, The Minimum Description Length Principle, MIT Press
- Touma and Gotsman 1998, Triangle mesh compression, Graphics Interface
- Rossignac 1999, Edgebreaker: connectivity compression for triangle meshes, IEEE TVCG 5(1)
- Mitra, Guibas and Pauly 2006, Partial and approximate symmetry detection for 3D geometry, SIGGRAPH
- Pauly, Mitra, Wallner, Pottmann and Guibas 2008, Discovering structural regularity in 3D geometry, SIGGRAPH
- Comaniciu and Meer 2002, Mean shift: a robust approach toward feature space analysis, IEEE TPAMI 24(5)
- Li, Wu, Chen, Ma, Mitra and Sharf 2011, GlobFit: consistently fitting primitives by discovering global relations, SIGGRAPH
- SuperDec project page (ICCV 2025): https://super-dec.github.io
- SuperDec code, MIT: https://github.com/elisabettafedele/superdec/blob/main/LICENSE
- ShapeNet terms of use (non-commercial research and educational use): https://huggingface.co/datasets/ShapeNet/ShapeNetCore
- COLMAP licence (BSD-3-Clause): https://github.com/colmap/colmap/blob/main/LICENSE
- Open3D licence (MIT): https://github.com/isl-org/Open3D/blob/main/LICENSE
- gsplat licence (Apache-2.0): https://github.com/nerfstudio-project/gsplat/blob/main/LICENSE
- QuadriFlow licence (BSD-3-Clause with enhancements clause): https://github.com/hjwdzh/QuadriFlow/blob/master/LICENSE.txt
- Point2CAD repository (CC-BY-NC 4.0): https://github.com/prs-eth/point2cad
- CAD-Recode dataset (CC-BY-NC-4.0): https://huggingface.co/datasets/filapro/cad-recode-v1.5
- PartField licence via the OmniPart NOTICE: https://huggingface.co/spaces/omnipart/OmniPart/commit/8bdacdcc646be686aa701d4b59a1718868b4e25f
- Rabbani, van den Heuvel and Vosselman 2006, Segmentation of point clouds using smoothness constraint, ISPRS Archives XXXVI-5
- PCL licence (BSD): https://github.com/PointCloudLibrary/pcl/blob/master/LICENSE.txt
- PCL region growing (Rabbani et al.): https://github.com/PointCloudLibrary/pcl/blob/master/segmentation/include/pcl/segmentation/region_growing.h
- PCL LCCP (Stein et al.): https://github.com/PointCloudLibrary/pcl/blob/master/segmentation/include/pcl/segmentation/lccp_segmentation.h
- Stein, Schoeler, Papon and Wörgötter 2014, Object partitioning using local convexity, CVPR
- Schnabel, Wahl and Klein 2007, Efficient RANSAC for point-cloud shape detection, Computer Graphics Forum 26(2)
- Demantké, Mallet, David and Vallet 2011, Dimensionality based scale selection in 3D lidar point clouds, ISPRS Archives XXXVIII-5/W12
- Lafarge and Mallet 2012, Creating large-scale city models from 3D-point clouds: a robust approach with hybrid representation, IJCV 99
- Attene, Falcidieno and Spagnuolo 2006, Hierarchical mesh segmentation based on fitting primitives, The Visual Computer 22
- scikit-learn licence (BSD-3-Clause): https://github.com/scikit-learn/scikit-learn/blob/main/COPYING
- Kinematic surfaces: H. Pottmann, T. Randrup, "Rotational and helical surface approximation for
  reverse engineering", Computing 60 (1998); H. Pottmann et al., "Line geometry for 3D shape
  understanding and reconstruction", ECCV 2004.
- manifold licence (Apache-2.0): https://github.com/elalish/manifold/blob/master/LICENSE
- Clipper2 licence (Boost Software License 1.0): https://github.com/AngusJohnson/Clipper2/blob/main/LICENSE
- python-plyfile licence (GPL-3.0, excluded): https://github.com/dranjan/python-plyfile/blob/master/COPYING
- trimesh licence (MIT): https://github.com/mikedh/trimesh/blob/main/LICENSE.md
- PoissonRecon licence (MIT): https://github.com/mkazhdan/PoissonRecon/blob/master/LICENSE
- CGAL 3D Alpha Wrapping (GPL): https://doc.cgal.org/latest/Manual/packages.html#PkgAlphaWrap3
- glTF 2.0 specification: https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html
- Kazhdan and Hoppe 2013, Screened Poisson surface reconstruction, ACM TOG 32(3)
- Hoppe, DeRose, Duchamp, McDonald and Stuetzle 1992, Surface reconstruction from unorganized points, SIGGRAPH
- Portaneri, Rouxel-Labbé, Hemmer, Cohen-Steiner and Alliez 2022, Alpha wrapping with an offset, ACM TOG 41(4)
- Doi and Koide 1991, An efficient method of triangulating equi-valued surfaces by using tetrahedral cells, IEICE Trans. E74(1)
- PyTorch3D licence (BSD-3-Clause): https://github.com/facebookresearch/pytorch3d/blob/main/LICENSE
- Open3D VoxelGrid (carve_silhouette, carve_depth_map): https://www.open3d.org/docs/release/python_api/open3d.geometry.VoxelGrid.html
- scikit-image licence (BSD-3-Clause): https://github.com/scikit-image/scikit-image/blob/main/LICENSE.txt
- Pillow licence (MIT-CMU): https://github.com/python-pillow/Pillow/blob/main/LICENSE
- Laurentini 1994, The visual hull concept for silhouette-based image understanding, IEEE TPAMI 16(2)
- Huang, Zhou, Nießner, Shewchuk and Guibas 2018, QuadriFlow: a scalable and robust method for quadrangulation, Computer Graphics Forum 37(5)
- Canny 1986, A computational approach to edge detection, IEEE TPAMI 8(6)
- Dempster, Laird and Rubin 1977, Maximum likelihood from incomplete data via the EM algorithm, JRSS B 39(1)
- OctoMap licence (New BSD): https://github.com/OctoMap/octomap/blob/devel/octomap/LICENSE.txt
- Hornung, Wurm, Bennewitz, Stachniss and Burgard 2013, OctoMap: an efficient probabilistic 3D mapping framework based on octrees, Autonomous Robots 34(3)
- COLMAP licence file (BSD-3-Clause): https://github.com/colmap/colmap/blob/main/LICENSE
- Schönberger, Zheng, Pollefeys and Frahm 2016, Pixelwise view selection for unstructured multi-view stereo, ECCV
- scikit-image match_template (NCC): https://scikit-image.org/docs/stable/api/skimage.feature.html#skimage.feature.match_template
- geogram licence (BSD-3-Clause): https://github.com/BrunoLevy/geogram/blob/main/LICENSE
- Instant Meshes licence (BSD-3-Clause with enhancements grant): https://github.com/wjakob/instant-meshes/blob/master/LICENSE.txt
- QuadWild licence (GPL-3.0): https://github.com/nicopietroni/quadwild/blob/master/LICENSE
- OpenVDB licence (Apache-2.0): https://github.com/AcademySoftwareFoundation/openvdb/blob/master/LICENSE
- openMVS licence (AGPL-3.0, excluded): https://github.com/cdcseacave/openMVS/blob/master/LICENSE
- Curless and Levoy 1996, A volumetric method for building complex models from range images, SIGGRAPH
- Labatut, Pons and Keriven 2009, Robust and efficient surface reconstruction from range data, Computer Graphics Forum 28(8)
- Kutulakos and Seitz 2000, A theory of shape by space carving, IJCV 38(3)
- Furukawa and Ponce 2010, Accurate, dense, and robust multiview stereopsis, IEEE TPAMI 32(8)
- Katz, Tal and Basri 2007, Direct visibility of point sets, SIGGRAPH
- Hartley and Zisserman 2004, Multiple View Geometry in Computer Vision, 2nd ed., Cambridge University Press
- Jakob, Tarini, Panozzo and Sorkine-Hornung 2015, Instant field-aligned meshes, SIGGRAPH Asia
- Pietroni, Nuvoli, Alderighi, Cignoni and Tarini 2021, Reliable feature-line driven quad-remeshing, SIGGRAPH
