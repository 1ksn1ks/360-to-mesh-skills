#!/usr/bin/env python3
"""terrain_materials_lib.py - the ground material library: materials.json -> Blender materials (+ optional
grass cards), saved as a new version, with an optional sun+sky swatch preview.

    # through the worker's Blender bridge (its own port), after `blender_client.py --reset`:
    blender_client.py terrain_materials_lib.py --port $BL_PORT -- materials.json --out-dir DIR [--preview P.png]
        [--cards-on OBJECT] [--card-density 4] [--bump-scale 1] [--report R.json]
    # headless: blender -b --python terrain_materials_lib.py -- <same args>

Per class of materials.json: one material `tm_<class>` - Principled BSDF, measured sRGB applied through
color_mgmt.apply_measured_color (IEC 61966-2-1, never a photo texture), the class roughness/metallic, and
a procedural Noise -> Bump so flat ground is not plasticky (strengths below are generic, --bump-scale
multiplies them). No image texture is ever created, projected or baked.

--cards-on OBJECT --card-density D scatters grass cross-cards (two crossed quads = 4 triangles each) over
the object's surface, area-weighted, joined into one `tm_grass_cards` object - the game-ready grass budget
(terrain meshes stay low; cards carry the close-up detail). Print the triangle count.

--preview P.png renders one swatch plane per material under a Sun lamp + Nishita sky (sun+sky light, the
QA rule), view transform Standard via color_mgmt.apply_qa_view, restored afterwards.

Save goes through save_new.save(dir, "terrain_materials") - a new version, never an overwrite, and the
bridge refuses it if another building's scene holds meshes. bpy + color_mgmt/save_new only.
"""
import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
STAGED = os.path.normpath(os.path.join(HERE, "..", "..", "360-staged-modelling", "scripts"))
sys.path.insert(0, STAGED)

import color_mgmt  # noqa: E402
import save_new    # noqa: E402

BUMP_STRENGTH = {"grass": 0.05, "gravel": 0.4, "asphalt": 0.15, "concrete": 0.1, "soil": 0.4,
                 "paving": 0.2, "unclassified": 0.15}
NOISE_SCALE = {"grass": 4.0, "gravel": 90.0, "asphalt": 45.0, "concrete": 20.0, "soil": 60.0,
               "paving": 35.0, "unclassified": 30.0}


def build_material(name, entry, bump_scale):
    import bpy
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    cls = name[3:] if name.startswith("tm_") else name
    color_mgmt.apply_measured_color(mat, entry["srgb"], entry.get("metallic", 0.0),
                                    entry.get("roughness", 0.9))
    strength = BUMP_STRENGTH.get(cls, 0.15) * bump_scale
    if strength > 0:
        nt = mat.node_tree
        bsdf = next(n for n in nt.nodes if getattr(n, "type", None) == "BSDF_PRINCIPLED")
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = NOISE_SCALE.get(cls, 30.0)
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = strength
        bump.inputs["Distance"].default_value = 0.02
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def scatter_cards(obj, density, seed=0, size=0.3):
    """Area-weighted random points on obj's triangles -> one joined cross-card object (4 tris each)."""
    import bpy
    import numpy as np
    rng = np.random.default_rng(seed)
    me = obj.data
    me.calc_loop_triangles()
    tris = np.array([[me.vertices[t.vertices[0]].co, me.vertices[t.vertices[1]].co,
                      me.vertices[t.vertices[2]].co] for t in me.loop_triangles])
    if not len(tris):
        return None
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    areas = 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)
    n = max(1, int(round(density * areas.sum())))
    pick = rng.choice(len(tris), n, p=areas / areas.sum())
    t = tris[pick]
    u = rng.random(n)
    v = rng.random(n)
    too = u + v > 1.0
    u[too], v[too] = 1.0 - u[too], 1.0 - v[too]
    pts = t[:, 0] + (t[:, 1] - t[:, 0]) * u[:, None] + (t[:, 2] - t[:, 0]) * v[:, None]
    nrm = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
    verts, faces = [], []
    half = size / 2.0
    for p, nvec in zip(pts, nrm):
        up = np.array([0.0, 0.0, 1.0]) if abs(nvec[2]) < 0.99 else np.array([1.0, 0.0, 0.0])
        ex = np.cross(nvec, up)
        ex /= np.linalg.norm(ex) + 1e-12
        ey = np.cross(nvec, ex)
        yaw = rng.random() * math.pi
        dx = math.cos(yaw) * ex + math.sin(yaw) * ey
        dy = -math.sin(yaw) * ex + math.cos(yaw) * ey
        base = len(verts)
        for d in (dx, dy):                       # two crossed quads standing on the surface
            a = p - d * half
            b = p + d * half
            c = b + nvec * size
            e = a + nvec * size
            verts += [tuple(a), tuple(b), tuple(c), tuple(e)]
            faces += [(base, base + 1, base + 2, base + 3)]
            base += 4
    mesh = bpy.data.meshes.new("tm_grass_cards")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    ob = bpy.data.objects.new("tm_grass_cards", mesh)
    bpy.context.scene.collection.objects.link(ob)
    return ob, n


def swatch_preview(mats, path, res=(1600, 420)):
    """Sun + Nishita sky, one labelled swatch per material, Standard view transform (QA rule)."""
    import bpy
    scene = bpy.context.scene
    made = []
    for i, (name, mat) in enumerate(mats.items()):
        bpy.ops.mesh.primitive_plane_add(size=0.5, location=(i * 0.7, 0, 0.25))
        ob = bpy.context.active_object
        ob.name = f"swatch_{name}"
        ob.rotation_euler = (math.pi / 2, 0, 0)     # stand up, facing the camera at -Y
        ob.data.materials.append(mat)
        made.append(ob.name)
    sun_data = bpy.data.lights.new("sun", "SUN")
    sun_data.energy = 3.5
    sun_data.angle = math.radians(0.53)
    sun = bpy.data.objects.new("sun", sun_data)
    sun.rotation_euler = (math.radians(50), 0, math.radians(30))
    scene.collection.objects.link(sun)
    world = scene.world or bpy.data.worlds.new("world")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    sky = nt.nodes.new("ShaderNodeTexSky")
    try:
        sky.sky_type = "NISHITA"
        sky.sun_elevation = math.radians(45)
    except (TypeError, AttributeError):
        pass
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 0.2   # Nishita is physically bright; at 1.0 the Standard
    # transform washes the swatches out - swatch fidelity beats a pretty sky here
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(sky.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    cam_data = bpy.data.cameras.new("cam")
    cam_data.lens = 35.0
    cam = bpy.data.objects.new("cam", cam_data)
    n_sw = len(mats)
    cam.location = ((n_sw - 1) * 0.7 / 2.0, -6.0, 2.0)
    scene.collection.objects.link(cam)
    scene.camera = cam
    import mathutils
    direction = mathutils.Vector(((n_sw - 1) * 0.7 / 2.0, 0, 0.25)) - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x, scene.render.resolution_y = res
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = path
    hidden = [ob for ob in scene.objects if ob.type == "MESH" and ob.name not in made]
    for ob in hidden:
        ob.hide_render = True
    snap = color_mgmt.snapshot_view(scene)
    color_mgmt.apply_qa_view(scene)
    bpy.ops.render.render(write_still=True)
    color_mgmt.restore_view(scene, snap)
    for ob in hidden:
        ob.hide_render = False
    return made


def main(argv=None):
    argv = list(sys.argv[sys.argv.index("--") + 1:]) if "--" in sys.argv else list(sys.argv[1:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("materials", help="materials.json from terrain_materials_measure.py")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--preview", default="", help="render the sun+sky swatch sheet here")
    ap.add_argument("--cards-on", default="", help="object name to scatter grass cards on")
    ap.add_argument("--card-density", type=float, default=4.0, help="grass cards per m2")
    ap.add_argument("--bump-scale", type=float, default=1.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--report", default="")
    a = ap.parse_args(argv)
    import bpy

    mats = json.loads(open(a.materials, encoding="utf-8").read())
    built = {f"tm_{cls}": build_material(f"tm_{cls}", e, a.bump_scale) for cls, e in mats.items()}
    objs = []
    if a.preview:                       # before the cards: cards would stand between camera and swatches
        objs += swatch_preview(built, os.path.abspath(a.preview))
    if a.cards_on:
        ob = bpy.data.objects.get(a.cards_on)
        if ob is None:
            raise SystemExit(f"terrain_materials_lib: no object {a.cards_on!r} in the scene")
        cards = scatter_cards(ob, a.card_density, a.seed)
        if cards:
            card_ob, n_cards = cards
            card_ob.data.materials.append(built.get("tm_grass", next(iter(built.values()))))
            objs.append(card_ob.name)
            print(f"terrain_materials_lib: {n_cards} grass cards = {n_cards * 4} triangles")
    path = save_new.save(a.out_dir, "terrain_materials", expect_objects=objs)
    report = {"path": path,
              "materials": {k: {"hex": v["hex"], "roughness": v.get("roughness"), "metallic": v.get("metallic"),
                                "source": v.get("source")} for k, v in mats.items()},
              "objects": objs}
    if a.report:
        with open(a.report, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=1)
    print(f"terrain_materials_lib: {len(built)} materials -> {path}")
    return 0


if __name__ == "__main__":
    rc = main()
    if rc:
        sys.exit(rc)