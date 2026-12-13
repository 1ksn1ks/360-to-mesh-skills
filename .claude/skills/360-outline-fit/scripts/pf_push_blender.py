"""pf_push_blender.py - show a plane-fit model (faces.json from pf_fit.py) in the open Blender. Runs INSIDE Blender:

    blender_client.py pf_push_blender.py -- --faces work/planefit/b01/faces.json [--collection planefit] [--alpha 0.5]
    blender -b scene.blend --python pf_push_blender.py -- --faces ...       (headless, e.g. to save a check file)

One mesh object per part ("PF_<id>_<part>"), in collection --collection (created if missing), semi-transparent so the
splat/cloud stays visible. Objects of a previous push for the same id are replaced; nothing else is touched.
Never saves the .blend. bpy only.
"""
import json
import sys

import bpy


def args():
    rest = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    a = {"faces": None, "collection": "planefit", "alpha": 0.5}
    for i, t in enumerate(rest):
        if t.startswith("--") and t[2:] in a and i + 1 < len(rest):
            a[t[2:]] = rest[i + 1]
    if not a["faces"]:
        print("pf_push_blender: --faces FILE is required")
        sys.exit(2)
    return a


def material(part, alpha):
    name = f"PF_{part}"
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    h = (sum(map(ord, part)) * 0.137) % 1.0
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h, 0.55, 0.95)
    m.diffuse_color = (r, g, b, float(alpha))
    if hasattr(m, "blend_method"):
        m.blend_method = "BLEND"
    return m


def main():
    a = args()
    with open(a["faces"], "r", encoding="utf-8") as fh:
        data = json.load(fh)
    bid = data.get("id", "bld")
    coll = bpy.data.collections.get(a["collection"])
    if coll is None:
        coll = bpy.data.collections.new(a["collection"])
        bpy.context.scene.collection.children.link(coll)
    for ob in [o for o in bpy.data.objects if o.name.startswith(f"PF_{bid}_")]:
        me = ob.data
        bpy.data.objects.remove(ob, do_unlink=True)
        if me and me.users == 0:
            bpy.data.meshes.remove(me)
    parts = {}
    for name, part, verts in data["faces"]:
        parts.setdefault(part, []).append(verts)
    for part, faces in parts.items():
        V, Fi = [], []
        for f in faces:
            Fi.append(list(range(len(V), len(V) + len(f))))
            V += [tuple(p) for p in f]
        me = bpy.data.meshes.new(f"PF_{bid}_{part}")
        me.from_pydata(V, [], Fi)
        me.update()
        me.materials.append(material(part, a["alpha"]))
        ob = bpy.data.objects.new(f"PF_{bid}_{part}", me)
        ob.display_type = "SOLID"
        ob.show_transparent = True
        coll.objects.link(ob)
    print(f"pf_push_blender: {bid}: {len(parts)} part object(s), {sum(len(f) for f in parts.values())} faces -> {coll.name}")


main()
