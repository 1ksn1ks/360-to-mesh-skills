---
name: 360-scene-classify
description: Classification is not a factory step. One queue row is one session in factory_runner, for any object. The runner does not read scene_type.
---

# 360-scene-classify

The factory does not label a frame and then pick a pipeline. One row is one session in `360-build-factory`: model freely in `bpy`, render one photo-versus-render sheet, run the geometric checks, and on a mismatch do it again.

`scene_type` may still sit on a queue row. The runner does not read it. Scale comes from `wiki/<id>/scale.json` when that file exists, and from the drone's GPS otherwise. Never city or GIS data. Sparse points only (`points.ply`). Procedural PBR, no photo bake.

Interior geometry, when the photos are indoors, is `360-interior` (a recorded tape, an inward shell). The runner does not choose that skill from a label.
