"""QuadriFlow remesh of a closed wrap inside Blender 4.2 LTS (research note section 8, step 4).

    blender --background --factory-startup --python scripts/udecomp_quadriflow.py -- \
        --in wrap.obj --out remeshed.obj --faces 4000

Reads a triangle OBJ (v / f lines), runs Blender's QuadriFlow remesher (BSD-3-Clause, shipped with Blender) with
a fixed seed, triangulates the quads and writes "o wrap / g wrap / v / f" for udecomp.meshio.read_obj. The caller
(udecomp.build.wrap_part) keeps the result only if it is closed, manifold and within sigma_bar of the wrap.
Runs only inside Blender; nothing here is imported by udecomp.
"""
import argparse
import sys

import bmesh
import bpy


def _args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--faces", type=int, default=4000)
    return ap.parse_args(argv)


def read_obj(path):
    V, F = [], []
    with open(path, encoding="ascii") as fh:
        for ln in fh:
            tok = ln.split()
            if not tok:
                continue
            if tok[0] == "v":
                V.append(tuple(float(x) for x in tok[1:4]))
            elif tok[0] == "f":
                F.append(tuple(int(x.split("/")[0]) - 1 for x in tok[1:]))
    return V, F


def main():
    a = _args()
    V, F = read_obj(a.src)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    me = bpy.data.meshes.new("wrap")
    me.from_pydata(V, [], F)
    me.update()
    ob = bpy.data.objects.new("wrap", me)
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    r = bpy.ops.object.quadriflow_remesh(mode="FACES", target_faces=max(a.faces, 8), use_mesh_symmetry=False,
                                         use_preserve_sharp=True, use_preserve_boundary=False, seed=0)
    if "FINISHED" not in r:
        print(f"quadriflow: {r}", file=sys.stderr)
        sys.exit(2)
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    # QuadriFlow sometimes leaves a small hole: fill boundary loops (the caller still checks closure and distance)
    bnd = [e for e in bm.edges if e.is_boundary]
    if bnd:
        bmesh.ops.holes_fill(bm, edges=bnd, sides=0)
        print(f"quadriflow: filled {len(bnd)} boundary edges")
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.verts.index_update()
    with open(a.out, "w", encoding="ascii") as fh:
        fh.write("o wrap\ng wrap\n")
        for v in bm.verts:
            fh.write(f"v {v.co.x:.9g} {v.co.y:.9g} {v.co.z:.9g}\n")
        for f in bm.faces:
            fh.write("f " + " ".join(str(v.index + 1) for v in f.verts) + "\n")
    bm.free()
    print(f"quadriflow: {len(F)} -> {len(ob.data.polygons)} faces")


if __name__ == "__main__":
    main()
