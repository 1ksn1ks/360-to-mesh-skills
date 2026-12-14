#!/usr/bin/env python3
"""terrain_attach.py - TERRAIN stage step 7: put the terrain into the village. Run in Blender.

    blender -b --python terrain_attach.py -- --village export/village_v1.blend
            --terrain terrain/terrain_v2.blend [--out export/village_with_terrain.blend]
            [--collection Terrain]

merge_scene.py keeps each building file's Site/Terrain/Ground collections out of the village (the
terrain is not per-building), so the terrain stage outputs it as its own file (collection "Terrain").
This opens the village .blend, appends that collection from the terrain .blend, and saves a NEW
versioned file - nothing is overwritten. Prints the appended object/triangle count. bpy only.
"""
import os
import re
import sys

import bpy


def versioned(path):
    """never overwrite: bump the trailing _vN, or add _v1."""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    m = re.search(r"_v(\d+)$", root)
    base, n = (root[:m.start()], int(m.group(1)) + 1) if m else (root, 1)
    while os.path.exists(f"{base}_v{n}{ext}"):
        n += 1
    return f"{base}_v{n}{ext}"


def main(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else argv[1:]
    a = {"village": None, "terrain": None, "out": "", "collection": "Terrain"}
    i = 0
    while i < len(rest):
        k = rest[i].lstrip("-").replace("-", "_")
        if k not in a:
            print(f"terrain_attach: unknown option {rest[i]}")
            return 2
        a[k] = rest[i + 1]
        i += 2
    if not a["village"] or not a["terrain"]:
        print("terrain_attach: --village and --terrain required")
        return 2
    out = versioned(a["out"] or os.path.join(os.path.dirname(a["village"]),
                                             os.path.splitext(os.path.basename(a["village"]))[0] + "_with_terrain.blend"))

    bpy.ops.wm.open_mainfile(filepath=os.path.abspath(a["village"]))
    with bpy.data.libraries.load(os.path.abspath(a["terrain"]), link=False) as (src, dst):
        if a["collection"] not in src.collections:
            print(f"terrain_attach: collection {a['collection']!r} not in {a['terrain']} "
                  f"(has {list(src.collections)})")
            return 2
        dst.collections = [a["collection"]]
    coll = dst.collections[0]
    bpy.context.scene.collection.children.link(coll)

    tris = 0
    for ob in coll.all_objects:
        if ob.type == "MESH":
            ob.data.calc_loop_triangles()
            tris += len(ob.data.loop_triangles)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=out, compress=True)
    print(f"terrain_attach: appended collection {a['collection']!r} "
          f"({len(coll.all_objects)} objects, {tris} triangles) -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))