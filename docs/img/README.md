# docs/img/before_after.png

One side-by-side, 1600 x 800 px PNG:

- **Left, "Drone frame":** one original cut perspective frame, uncropped and only scaled down.
- **Right, "Mesh":** the finished game-ready mesh, rendered in Blender from the **same solved camera pose** (COLMAP, drone GPS scale). Clean procedural PBR materials only (measured median colour, metallic, roughness). Sun + sky light, with the sun direction fitted to the photo. Standard view transform. The plain grey ground plane is not part of the mesh.

Nothing from the photo is projected onto the mesh. Final texturing belongs in Unreal Engine or a similar engine.

The file carries no metadata (no EXIF, GPS or text chunks). If you replace it, use a real frame and a real mesh from this pipeline, strip all metadata, and keep place names out of the image and the file name.
