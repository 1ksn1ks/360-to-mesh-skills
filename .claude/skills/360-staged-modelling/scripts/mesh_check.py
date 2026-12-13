#!/usr/bin/env python3
"""mesh_check.py - game-ready geometry check, run INSIDE Blender:

    blender -b FILE.blend --python mesh_check.py -- [--max-tris 15000] [--open-prefix card_,leaf,decal,plane_]

Rules
  * total triangles of renderable objects <= --max-tris (default 15000)
  * solid meshes: zero non-manifold edges (nm 0) and closed
  * open card/plane meshes (name starts with one of --open-prefix, or custom property "open_card" = 1):
    boundary edges are allowed, but no stray (wire) edges, no edges shared by > 2 faces, no loose verts
  * objects with hide_render = True (cutters/helpers) are ignored
Exit code 0 = pass, 1 = fail (so it can be used in scripts and CI).
"""
import sys


def parse(argv):
    args = {"max_tris": 15000, "open": ["card_", "leaf", "decal", "plane_"]}
    if "--" in argv:
        rest = argv[argv.index("--") + 1:]
        i = 0
        while i < len(rest):
            if rest[i] == "--max-tris":
                args["max_tris"] = int(rest[i + 1]); i += 2
            elif rest[i] == "--open-prefix":
                args["open"] = [p for p in rest[i + 1].split(",") if p]; i += 2
            else:
                i += 1
    return args


def main():
    import bmesh
    import bpy

    args = parse(sys.argv)
    total_tris = 0
    failures = []
    for ob in bpy.data.objects:
        if ob.type != "MESH" or ob.hide_render:
            continue
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        tris = sum(len(f.verts) - 2 for f in bm.faces)
        total_tris += tris
        is_open = ob.name.lower().startswith(tuple(args["open"])) or bool(ob.get("open_card"))
        stray = [e for e in bm.edges if len(e.link_faces) == 0]
        over = [e for e in bm.edges if len(e.link_faces) > 2]
        boundary = [e for e in bm.edges if len(e.link_faces) == 1]
        loose = [v for v in bm.verts if not v.link_edges]
        if is_open:
            if stray or over or loose:
                failures.append(f"{ob.name}: open card has stray={len(stray)} >2-face={len(over)} loose_verts={len(loose)}")
        else:
            nm = len(stray) + len(over) + len(boundary)
            if nm or loose:
                failures.append(f"{ob.name}: solid mesh nm={nm} (stray={len(stray)} boundary={len(boundary)} >2-face={len(over)}) loose_verts={len(loose)}")
        bm.free()
    print(f"mesh_check: triangles={total_tris} (max {args['max_tris']})")
    if total_tris > args["max_tris"]:
        failures.append(f"triangle budget exceeded: {total_tris} > {args['max_tris']}")
    for f in failures:
        print("FAIL", f)
    print("mesh_check:", "FAIL" if failures else "PASS")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
