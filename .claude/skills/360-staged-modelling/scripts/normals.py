#!/usr/bin/env python3
"""normals.py - every closed mesh faces outward. Run inside Blender.

    import normals; normals.recalc_outward()            # all closed meshes in the file (save_new.save calls this)
    blender -b b01_v3.blend --python normals.py         # report and fix, then save with save_new.py

Blender's own "Recalculate Outside" (bmesh.ops.recalc_face_normals) on each closed, manifold mesh datablock, once per
datablock (linked duplicates share one). Open cards and planes (no closed volume, so no inside) are left alone.
mesh_check.py reports any closed mesh that still has inward faces as inside_out, with the object's name.
"""


def closed(bm):
    return all(len(e.link_faces) == 2 for e in bm.edges) and len(bm.faces) > 0


def recalc_outward(objects=None):
    """-> {mesh datablock name: faces flipped} for the closed meshes that changed."""
    import bmesh
    import bpy
    objs = objects if objects is not None else list(bpy.data.objects)
    done, changed = set(), {}
    for ob in objs:
        if ob.type != "MESH" or ob.data is None or ob.data.name in done or ob.data.library is not None:
            continue
        done.add(ob.data.name)
        bm = bmesh.new()
        try:
            bm.from_mesh(ob.data)
            if not closed(bm):
                continue
            before = [f.normal.copy() for f in bm.faces]
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.normal_update()
            n = sum(1 for a, f in zip(before, bm.faces) if a.dot(f.normal) < 0)
            if n:
                bm.to_mesh(ob.data)
                ob.data.update()
                changed[ob.data.name] = n
        finally:
            bm.free()
    return changed


if __name__ == "__main__":
    fixed = recalc_outward()
    for name, n in sorted(fixed.items()):
        print(f"normals: {name}: {n} face(s) turned outward")
    print(f"normals: {len(fixed)} mesh(es) changed")
