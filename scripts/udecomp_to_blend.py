#!/usr/bin/env python3
"""udecomp_to_blend.py - Blender 4.2 LTS bridge for udecomp builds (docs/research/universal-decomposition.md, 16.3).

    blender --background --factory-startup --python scripts/udecomp_to_blend.py -- \
        --obj OUT/model.obj --build OUT/build.json --out OUT/model.blend

Runs INSIDE Blender, over files only: reads the watertight solids written by udecomp.build (model.obj, one object
per solid, one group per part) and build.json (materials, part ids). It writes a clean scene:
  * one mesh object per solid; Blender stores vertices and locations as float32, so the scene's integer-metre
    origin is kept as a float64 scene property udecomp_origin and objects sit at small offsets from it;
  * one Principled BSDF material per part: measured median colour (linear), roughness, metallic; no textures;
  * custom properties udecomp_parts (object) and udecomp_part / colour_source / pbr_source (material).
Checks before saving, with bmesh: every edge has exactly two faces, the signed volume is positive, and Blender's
Recalculate Outside turns no face (outward normals). Exit 0 saved and passed, 1 a check failed, 2 bad arguments.
MIT; Blender itself (GPL) is an external binary. No numpy needed.
"""
import argparse
import json
import math
import sys


def parse_obj(path):
    """Our own OBJ: [(name, vertices, faces, face_part_names)]."""
    verts, solids, cur, part = [], [], None, None
    with open(path, encoding="ascii") as fh:
        for ln in fh:
            tok = ln.split()
            if not tok:
                continue
            if tok[0] == "o":
                cur = {"name": tok[1], "faces": [], "parts": []}
                solids.append(cur)
            elif tok[0] == "v":
                verts.append(tuple(float(x) for x in tok[1:4]))
            elif tok[0] == "g":
                part = tok[1]
            elif tok[0] == "f":
                cur["faces"].append(tuple(int(x.split("/")[0]) - 1 for x in tok[1:4]))
                cur["parts"].append(part)
    out = []
    for s in solids:
        used = sorted({i for f in s["faces"] for i in f})
        remap = {g: k for k, g in enumerate(used)}
        V = [verts[i] for i in used]
        F = [tuple(remap[i] for i in f) for f in s["faces"]]
        out.append((s["name"], V, F, s["parts"]))
    return out


def srgb_to_linear(c):
    c = min(max(float(c), 0.0), 1.0)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def make_material(bpy, pid, mat):
    m = bpy.data.materials.new(pid)
    lin = mat.get("base_color_linear") or [srgb_to_linear(x) for x in mat.get("base_color_srgb", [0.8] * 3)]
    rgba = (float(lin[0]), float(lin[1]), float(lin[2]), 1.0)
    if getattr(m, "node_tree", None) is None:            # Blender 4.2 needs it; 5.x always has a node tree
        m.use_nodes = True
    bsdf = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        bsdf = m.node_tree.nodes.new("ShaderNodeBsdfPrincipled")
        outn = next((n for n in m.node_tree.nodes if n.type == "OUTPUT_MATERIAL"), None) or \
            m.node_tree.nodes.new("ShaderNodeOutputMaterial")
        m.node_tree.links.new(bsdf.outputs[0], outn.inputs["Surface"])
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Roughness"].default_value = float(mat.get("roughness", 0.5))
    bsdf.inputs["Metallic"].default_value = float(mat.get("metallic", 0.0))
    m.diffuse_color = rgba
    m.roughness = float(mat.get("roughness", 0.5))
    m.metallic = float(mat.get("metallic", 0.0))
    m["udecomp_part"] = pid
    m["colour_source"] = str(mat.get("colour_source", "none"))
    m["pbr_source"] = str(mat.get("pbr_source", "default, not measured"))
    return m


def check(bmesh, ob):
    """(ok, message): closed 2-manifold, positive volume, no face turned by Recalculate Outside."""
    bm = bmesh.new()
    try:
        bm.from_mesh(ob.data)
        bad_edges = sum(1 for e in bm.edges if len(e.link_faces) != 2)
        vol = bm.calc_volume(signed=True)
        ref = bm.copy()
        try:
            bmesh.ops.recalc_face_normals(ref, faces=ref.faces)
            bm.faces.ensure_lookup_table()
            ref.faces.ensure_lookup_table()
            flips = sum(1 for a, b in zip(bm.faces, ref.faces) if a.normal.dot(b.normal) < 0)
        finally:
            ref.free()
        ok = bad_edges == 0 and vol > 0 and flips == 0 and len(bm.faces) > 0
        return ok, f"faces {len(bm.faces)}, open/non-manifold edges {bad_edges}, volume {vol:.4f} m3, inward {flips}"
    finally:
        bm.free()


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="udecomp_to_blend.py")
    ap.add_argument("--obj", required=True)
    ap.add_argument("--build", required=True, help="build.json written by udecomp.build.export")
    ap.add_argument("--out", required=True, help="output .blend")
    try:
        a = ap.parse_args(argv)
    except SystemExit:
        sys.exit(2)
    import bmesh
    import bpy

    rep = json.load(open(a.build, encoding="utf-8"))
    mats = rep.get("materials", {})
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.data.collections.new("udecomp")
    bpy.context.scene.collection.children.link(coll)
    materials = {pid: make_material(bpy, pid, mats.get(pid, {})) for pid in rep.get("part_names", [])}
    fails = 0
    solids = parse_obj(a.obj)
    origin = [math.floor(min(v[i] for s in solids for v in s[1])) for i in range(3)] if solids else [0, 0, 0]
    bpy.context.scene["udecomp_origin"] = [float(x) for x in origin]
    for name, V, F, parts in solids:
        o = [math.floor(min(v[i] for v in V)) for i in range(3)]
        me = bpy.data.meshes.new(name)
        me.from_pydata([(v[0] - o[0], v[1] - o[1], v[2] - o[2]) for v in V], [], F)
        changed = me.validate(verbose=False)
        order = []
        for pid in parts:
            if pid not in order:
                order.append(pid)
        for pid in order:
            me.materials.append(materials.get(pid) or make_material(bpy, pid, {}))
        slot = {pid: k for k, pid in enumerate(order)}
        me.polygons.foreach_set("material_index", [slot[p] for p in parts])
        me.update()
        ob = bpy.data.objects.new(name, me)
        ob.location = [o[i] - origin[i] for i in range(3)]
        ob["udecomp_parts"] = ",".join(order)
        coll.objects.link(ob)
        ok, msg = check(bmesh, ob)
        if changed:
            ok, msg = False, msg + ", mesh.validate() had to repair it"
        fails += 0 if ok else 1
        print(f"udecomp_to_blend: {name} [{', '.join(order)}] {'ok' if ok else 'FAIL'}: {msg}")
    bpy.context.scene["udecomp_build"] = json.dumps({"ok": rep.get("ok"), "joins_ok": rep.get("joins_ok"),
                                                     "sigma_bar": rep.get("sigma_bar")})
    bpy.ops.wm.save_as_mainfile(filepath=a.out)
    print(f"udecomp_to_blend: saved {a.out}; {'PASS' if not fails else f'FAIL ({fails} solid(s))'}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
