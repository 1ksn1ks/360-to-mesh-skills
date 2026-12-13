# What we checked before adding a classifier

Links below were opened while writing this skill. Weights are not vendored.

## Indoor / outdoor, per frame

The stack already talks to a vision model through an OpenAI-compatible `POST /v1/chat/completions` (see `360-build-factory/scripts/visual_judge.py`: one image, JSON reply, no builder text). The same request shape answers "interior, exterior or mixed" if the operator points `--vlm-url` at any such server. [OpenGVLab/InternVL](https://github.com/OpenGVLab/InternVL) `LICENSE` is MIT, so an InternVL server is a valid endpoint. This repo does not download InternVL weights.

[Places365](https://github.com/CSAILVision/places365) (Zhou et al.) is the classical supervised scene classifier. The repo `LICENSE` is MIT. `run_placesCNN_unified.py` votes indoor/outdoor from the top-10 categories using `IO_places365.txt` (`labels_IO[idx[:10]]` averaged; below 0.5 indoor, else outdoor). The README says the **pretrained** places-CNN models are Creative Commons Attribution (CC BY), and the PyTorch weights it documents were trained for PyTorch 0.2. We did not vendor them.

[OpenCLIP](https://github.com/mlfoundations/open_clip) `LICENSE` is MIT. Its README shows zero-shot classification with `create_model_and_transforms` and a softmax over text prompts. SigLIP weights are Apache-2.0 per [docs/PRETRAINED.md](https://github.com/mlfoundations/open_clip/blob/main/docs/PRETRAINED.md) (Zhai et al., arXiv:2303.15343). `--backend clip` is that glue. It is optional: CI does not install torch, and `auto` will not download weights. The default local path is the cue fallback, which abstains unless the sky or ceiling cue is strong.

## Room layout from a panorama

[HorizonNet](https://github.com/sunset1995/HorizonNet) (Sun et al., CVPR 2019) estimates a room from one equirectangular panorama. `LICENSE` is MIT. The README's own update log ends at 2021-11-04, and `README_ZInD.md` says the post-processing fails on Zillow Indoor. It needs a panorama and pretrained weights.

[LGT-Net](https://github.com/zhigangjiang/LGT-Net) (Jiang et al., CVPR 2022) is the same task with a transformer. `LICENSE` is MIT. The README's last functional note is the 2023-05-18 post-processing update.

Neither is a dependency. This pipeline's interior frames are perspective crops plus a dense cloud, not a single panorama. Use HorizonNet or LGT-Net only when the shot really is one equirectangular room and you accept their weight licences; do not replace the plane fit with them by default.

## Planes, floor plan, scale without GPS

Image-only SfM is only recovered up to a similarity. COLMAP's maintainers say to measure a real distance and scale the model (and the cameras) by that ratio: [colmap#2687](https://github.com/colmap/colmap/issues/2687) (closed 2026-02-19) and [colmap#2228](https://github.com/colmap/colmap/issues/2228). GPS / `model_aligner` stays the exterior path. Interior scale is `nominal_m / measured_units` from `wiki/<id>/scale.json` (`scale_ref.py`). A stock door height with `"assumed": true` is refused.

[Open3D](https://github.com/isl-org/Open3D) `LICENSE` is MIT (copyright 2018–2026). `PointCloud.segment_plane` is RANSAC ([docs](https://www.open3d.org/html/python_api/open3d.geometry.PointCloud.html)). `room_planes.py` is the numpy fallback of that fit so CI does not need Open3D: repeated RANSAC, normals flipped toward the cloud centroid (into the room), wall lines intersected to a 2D floor polygon. Call Open3D's `segment_plane` instead when it is installed; keep the same inward-normal and floor-polygon checks.

No city or GIS data, and no photo-projected textures, on either branch.
