#!/usr/bin/env python3
"""mesh_check.py - game-ready geometry check, run INSIDE Blender:

    blender -b FILE.blend --python mesh_check.py -- [--max-tris 15000] [--collection NAME]
                                                     [--open-prefix card_,leaf,decal,plane_] [--json OUT.json]

Rules
  * meshes are checked AFTER modifiers (evaluated depsgraph): booleans, arrays, mirrors, bevels count as rendered
  * total triangles of the checked objects <= --max-tris (default 15000)
  * solid meshes: zero non-manifold edges (nm 0) and closed
  * open card/plane meshes (name starts with one of --open-prefix, or custom property "open_card" = 1):
    boundary edges are allowed, but no stray (wire) edges, no edges shared by > 2 faces, no loose verts
  * objects with hide_render = True (cutters/helpers) are ignored
  * --collection NAME: check only objects in that collection and its child collections (one building of a merged
    scene); without it every renderable mesh in the file is checked
Exit code 0 = pass, 1 = fail, 2 = usage error (unknown collection). Usable in scripts and CI.
"""
import json
import sys


def parse(argv):
    args = {"max_tris": 15000, "open": ["card_", "leaf", "decal", "plane_"], "collection": None, "json": None}
    if "--" in argv:
        rest = argv[argv.index("--") + 1:]
        i = 0
        while i < len(rest):
            key = rest[i]
            val = rest[i + 1] if i + 1 < len(rest) else None
            if key == "--max-tris":
                args["max_tris"] = int(val); i += 2
            elif key == "--open-prefix":
                args["open"] = [p for p in val.split(",") if p]; i += 2
            elif key == "--collection":
                args["collection"] = val; i += 2
            elif key == "--json":
                args["json"] = val; i += 2
            else:
                i += 1
    return args


def objects_in(coll):
    seen, out = set(), []
    stack = [coll]
    while stack:
        c = stack.pop()
        for ob in c.objects:
            if ob.name not in seen:
                seen.add(ob.name); out.append(ob)
        stack.extend(c.children)
    return out


def main():
    import bmesh
    import bpy

    args = parse(sys.argv)
    if args["collection"]:
        coll = bpy.data.collections.get(args["collection"])
        if coll is None:
            print(f"mesh_check: collection '{args['collection']}' not found; have: {[c.name for c in bpy.data.collections][:20]}")
            sys.exit(2)
        objs = objects_in(coll)
    else:
        objs = list(bpy.data.objects)
    dg = bpy.context.evaluated_depsgraph_get()
    total_tris, failures, per = 0, [], {}
    for ob in objs:
        if ob.type != "MESH" or ob.hide_render:
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        bm = bmesh.new()
        bm.from_mesh(me)
        ev.to_mesh_clear()
        tris = sum(len(f.verts) - 2 for f in bm.faces)
        total_tris += tris
        is_open = ob.name.lower().startswith(tuple(args["open"])) or bool(ob.get("open_card"))
        stray = [e for e in bm.edges if len(e.link_faces) == 0]
        over = [e for e in bm.edges if len(e.link_faces) > 2]
        boundary = [e for e in bm.edges if len(e.link_faces) == 1]
        loose = [v for v in bm.verts if not v.link_edges]
        rec = {"tris": tris, "open_card": is_open, "stray": len(stray), "over2": len(over), "boundary": len(boundary), "loose": len(loose)}
        if is_open:
            if stray or over or loose:
                failures.append(f"{ob.name}: open card has stray={len(stray)} >2-face={len(over)} loose_verts={len(loose)}")
        else:
            nm = len(stray) + len(over) + len(boundary)
            if nm or loose:
                failures.append(f"{ob.name}: solid mesh nm={nm} (stray={len(stray)} boundary={len(boundary)} >2-face={len(over)}) loose_verts={len(loose)}")
        per[ob.name] = rec
        bm.free()
    scope = f"collection '{args['collection']}'" if args["collection"] else "whole file"
    print(f"mesh_check: {scope}, {len(per)} meshes, triangles={total_tris} (max {args['max_tris']}, after modifiers)")
    if total_tris > args["max_tris"]:
        failures.append(f"triangle budget exceeded: {total_tris} > {args['max_tris']}")
    for f in failures:
        print("FAIL", f)
    print("mesh_check:", "FAIL" if failures else "PASS")
    if args["json"]:
        with open(args["json"], "w", encoding="utf-8") as fh:
            json.dump({"scope": scope, "triangles": total_tris, "max_tris": args["max_tris"], "failures": failures, "objects": per}, fh, indent=1)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
