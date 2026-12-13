---
name: 360-scene-classify
description: Tag every original frame interior, exterior or mixed before any building is routed. Use at ingest, when a queue has no scene_type yet, or when a frame might be a room, an outdoor orbit or a doorway. Low confidence is mixed/needs-review, never a silent guess.
---

# 360-scene-classify

The pipeline used to assume every frame was an exterior drone orbit. This step looks at the original photo and writes a label so the later skills can branch. It does not build geometry.

## Run
```bash
S=.claude/skills/360-scene-classify/scripts
python3 $S/classify_scene.py --scene <scene_dir>
python3 $S/classify_scene.py --frames raw/frames.json --out wiki/frame_scene.json --backend vlm \
        --vlm-url "$CLASSIFY_URL" --vlm-model scene-classifier
python3 $S/scene_route.py --row interior
```
`--scene` reads `raw/frames.json` and `raw/photo_index.json`, writes `wiki/frame_scene.json`, and fills the queue's `scene_type` column from the frames that show each building. It never writes under `raw/`.

`wiki/frame_scene.json` is a `frames.json` superset (same camera records, plus `scene_type`, `confidence`, `label`, `needs_review`, `guess`, `method`, `reason`) and a `buildings` object. `photo_index.json` stays a map of part boxes; do not stuff a scene object into those boxes.

## Labels
| label | meaning |
|---|---|
| `exterior` | outdoors, the building seen from outside |
| `interior` | inside a room |
| `mixed` | doorway, open gate, or a window where both sides are clearly visible, and the confidence is high |
| `mixed/needs-review` | confidence below `--min-confidence` (0.70), an unreadable reply, or a missing file. `guess` keeps what the model preferred. Do not relabel it by hand to make the queue look tidy |

A building label is the unanimous confident vote of its frames (photo-index prefix `<id>/`). Both interior and exterior confident frames → `mixed`. Fewer than half the frames confident → `mixed/needs-review`. An empty queue cell still means **exterior**, so older queues keep the old path.

## Backends
- **vlm** (preferred when you have a vision endpoint). `POST` to an OpenAI-compatible `/v1/chat/completions` URL, one image per request, the same shape as `360-build-factory/scripts/visual_judge.py`. Any server that speaks that API can answer, including an InternVL server ([OpenGVLab/InternVL](https://github.com/OpenGVLab/InternVL) code is MIT). `SCENE_CLASSIFY_API_KEY` is sent as a Bearer token and never printed. If the endpoint is down the command exits 1 and does **not** fall back to cues.
- **cues** (default local fallback, what CI runs). A small sky-versus-ceiling check on the original pixels. Strong blue sky band → exterior. Ceiling plus a sky-coloured opening → mixed. A bright neutral top over a darker floor is **never routed interior by cues**: an overcast sky looks the same, and a false interior drops the GPS exterior path. It abstains (`mixed/needs-review`, `guess: interior`); confirm with vlm or clip. A blue-painted ceiling can still read as sky. This is not Places365 and not CLIP. The script prints that it is on the cue backend.
- **clip** (optional, not used in CI). OpenCLIP zero-shot, the `create_model_and_transforms` snippet in the [open_clip README](https://github.com/mlfoundations/open_clip/blob/main/README.md). Downloads weights. A model name containing `siglip` uses sigmoid scores; others use the README's softmax. Needs `open_clip` and torch, which this repo does not install.

`auto` uses vlm when `--vlm-url` is set, otherwise cues. Clip runs only with `--backend clip`.

Why these and not a bundled Places365 or HorizonNet head: [references/sources.md](references/sources.md).

## Frame quality
Every frame also gets `sharpness` (variance of the Laplacian), `luma` and `quality` flags: `blurry` below `--blur-ratio` (0.35) of this batch's median sharpness, `dark` below `--dark-luma` (40). Sharpness only compares within one clip. Flags do not change the label; a flagged frame is not evidence for colours, grids or overlays, and is the first to drop before SfM.

## After it runs
Update the building `HANDOFF.md` if any frame is `mixed/needs-review` (field 4: which frames, and that they were not guessed). Then follow [scene_route.py](scripts/scene_route.py):

- **exterior** → `360-outline-fit` (GPS scale, outer walls, roof). Unchanged.
- **interior** → `360-interior` (recorded scale, inward shell). Do not run the GPS outline fit on room photos.
- **mixed** → both, and join the rooms to the shell through the doorways.
