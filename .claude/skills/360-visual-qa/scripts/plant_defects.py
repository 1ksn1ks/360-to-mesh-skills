"""plant_defects.py - copies of a .blend with ONE planted defect each (360-visual-qa check 4). Runs INSIDE Blender:

    blender -b obj_v5.blend --python plant_defects.py -- --inventory inventory.json
    blender -b obj_v5.blend --python plant_defects.py -- --apply defects.json

--inventory writes {"objects": {name: {"min": [x,y,z], "max": [x,y,z], "arrays": [{"modifier", "count"}]}}} for every
mesh object that renders (world box after modifiers; fixed-count Array modifiers that render).
--apply reads [{"out": path, "delete": [names], "scale": {"objects", "factor", "centre"}, "move": {"object", "offset"},
"array": {"object", "modifier", "count"}}, ...]: for each entry the original file is opened again, that one change is
made, and the result is saved as a copy (save_as_mainfile copy=True) at "out". The original is never written.
Planning (which part, how far) is review_common.py planted, in plain Python. docs/research/planted-defects-blind-naming.md.
Exit 0 ok, 2 usage error. bpy + mathutils only.
"""
import json
import sys

import bpy
from mathutils import Matrix, Vector


def parse(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    a = {"inventory": None, "apply": None}
    i = 0
    while i < len(rest):
        k = rest[i].lstrip("-")
        if k in a and i + 1 < len(rest):
            a[k] = rest[i + 1]
            i += 2
        else:
            print(f"plant_defects: unknown option {rest[i]}")
            sys.exit(2)
    if not a["inventory"] and not a["apply"]:
        print("plant_defects: give --inventory OUT.json or --apply DEFECTS.json")
        sys.exit(2)
    return a


def renders(ob):
    return ob.type == "MESH" and not ob.hide_render


def world_box(ob):
    dg = bpy.context.evaluated_depsgraph_get()
    ev = ob.evaluated_get(dg)
    pts = [ev.matrix_world @ Vector(c) for c in ev.bound_box]
    return [min(p[k] for p in pts) for k in range(3)], [max(p[k] for p in pts) for k in range(3)]


def inventory(path):
    out = {}
    for ob in sorted(bpy.context.scene.objects, key=lambda o: o.name):
        if not renders(ob):
            continue
        lo, hi = world_box(ob)
        arrays = [{"modifier": m.name, "count": int(m.count)} for m in ob.modifiers
                  if m.type == "ARRAY" and m.show_render and getattr(m, "fit_type", "") == "FIXED_COUNT"]
        out[ob.name] = {"min": [round(v, 5) for v in lo], "max": [round(v, 5) for v in hi], "arrays": arrays}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"objects": out}, fh, indent=1, sort_keys=True)
    print(f"plant_defects: inventory of {len(out)} object(s) -> {path}")


def _obj(name):
    ob = bpy.data.objects.get(name)
    if ob is None:
        raise SystemExit(f"plant_defects: object {name!r} not found")
    return ob


def apply_one(d):
    for name in d.get("delete") or []:
        bpy.data.objects.remove(_obj(name), do_unlink=True)
    sc = d.get("scale")
    if sc:
        c = Vector(sc["centre"])
        f = float(sc["factor"])
        M = Matrix.Translation(c) @ Matrix.Scale(f, 4) @ Matrix.Translation(-c)
        for name in sc["objects"]:
            ob = _obj(name)
            if ob.parent is not None and ob.parent.name in sc["objects"]:
                continue                                   # moves with its parent
            ob.matrix_world = M @ ob.matrix_world
    mv = d.get("move")
    if mv:
        ob = _obj(mv["object"])
        ob.matrix_world = Matrix.Translation(Vector(mv["offset"])) @ ob.matrix_world
    ar = d.get("array")
    if ar:
        mod = _obj(ar["object"]).modifiers.get(ar["modifier"])
        if mod is None:
            raise SystemExit(f"plant_defects: modifier {ar['modifier']!r} not on {ar['object']!r}")
        mod.count = int(ar["count"])


def apply_all(path):
    with open(path, "r", encoding="utf-8") as fh:
        defects = json.load(fh)
    original = bpy.data.filepath
    for d in defects:
        bpy.ops.wm.open_mainfile(filepath=original, load_ui=False)
        apply_one(d)
        bpy.context.view_layer.update()
        bpy.ops.wm.save_as_mainfile(filepath=d["out"], copy=True)
        print(f"plant_defects: wrote {d['out']}")
    bpy.ops.wm.open_mainfile(filepath=original, load_ui=False)


def main():
    a = parse(sys.argv)
    if a["inventory"]:
        inventory(a["inventory"])
    if a["apply"]:
        apply_all(a["apply"])


if __name__ == "__main__":
    main()
