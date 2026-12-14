# Synthetic site fixture

The first piece of the site-objects method: a scene with known truth, so every later step (perception, lift,
site card, fits, kits, checks) is built and scored against numbers that are already known. It is evidence only —
no building queue row, no `.blend`; the site kit code comes later.

```
scene/                     the good variant (committed)
variants/shifted-road/     one injected error each (committed)
variants/missing-curb/
variants/wrong-tree-height/
  raw/
    frames/f0001-5.jpg       5 "drone" photos from known cameras (Cycles, 960x640)
    frames.json              toolkit camera format: fx, fy, cx, cy, width, height, c2w (OpenCV, camera -> world)
    masks/f0001-5.png        per-frame object-ID masks (flat emission palette, 1-sample Cycles)
    masks/index.json         palette RGB -> {id, kit, class, object}; black = none
    reconstruction/points.npz  150k surface points, splat-like: +0.16 m along the surface normal + 3 cm noise
    truth.json               schema site-truth/1, domain site: every object's kit and numbers (INTENDED, world m)
```

The scene (local metres, ground z = 0, world = local + (10, -4)): an asphalt road with one 40-degree bend and a
T junction with a side road; a chamfered curb along both road edges with a gap at the junction; lawn; two trees
(round broadleaf 7.2 m, conical conifer 9.5 m); a hedge; a post-and-rail fence; a tapered utility pole with a
crossarm. Measured-style sRGB colours live in `truth.json` (`materials`), the same numbers the photos are
rendered with, so a later colour check can be calibrated here.

## Regenerate

The generator runs inside Blender (bridge or headless); paths are arguments, nothing outside `--out` is written:

```bash
python3 ../../.claude/skills/360-staged-modelling/scripts/blender_client.py make_site.py --port 9877 -- \
  --out /abs/path/to/scene --variant good --samples 32
# or: blender -b --factory-startup --python make_site.py -- --out DIR --variant good
```

Variants inject exactly one error into the built geometry, the photos, the masks and the cloud; `truth.json`
always carries the intended numbers, so the mismatch is the error a later check must catch:

| variant | injected error | what must fail on it |
|---|---|---|
| `good` | nothing | nothing |
| `shifted-road` | road ribbon +0.8 m in y | the road fit / road check |
| `missing-curb` | curb not built, truth still lists it | a builder following truth (no photo shows the curb) |
| `wrong-tree-height` | tree_2 built 12.5 m, truth 9.5 m | the tree height check |

## What the CI test proves

`tests/test_synthetic_site.py` (numpy + Pillow, no Blender) loads all four and checks: every kit present with
consistent numbers (curb step in 0.06-0.30 m, road bends 40 deg); 5 photos at the declared size; a dense cloud
whose lawn median sits at the 0.16 m splat offset; every object visible in every mask; road and curb masks on
the truth ribbon and curb lines; cloud tops at truth heights + offset. Each variant then carries exactly its
injected error (road mask off the truth ribbon; zero curb pixels while truth lists the curb; tree_2 cloud top
3 m off truth) and nothing else moves.

## Licences

numpy (BSD-3-Clause) and Pillow (MIT-CMU), both already pinned in `requirements.txt`, read from the installed
packages' own licence texts. Blender is a GPL tool; its outputs (photos, masks, cloud, truth) are not GPL. No
third-party code, weights or assets are added by this fixture.