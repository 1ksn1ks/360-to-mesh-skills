"""render_cams.py - render the model from EXACT photo cameras (for sbs.py) or from a views.py rig (walk-around,
close-ups). Runs INSIDE Blender, headless or live:

    blender -b b01_v3.blend --python render_cams.py -- --frames frames.json --frame f0042 [--frame f0043 ...] --out-dir qa/renders
    blender -b b01_v3.blend --python render_cams.py -- --rig walk_rig.json --out-dir qa/walk --prefix walk_ [--res 960x600]
    blender_client.py render_cams.py -- (same arguments)            # live, through the bridge

Photo cameras (--frames): frames.json of the toolkit (fx, fy, cx, cy, width, height, c2w = camera->world, OpenCV x right,
y down, z forward) or a nerfstudio transforms.json (OpenGL c2w, fl_x ...). The Blender camera gets the same
resolution, focal length (sensor 36 mm, horizontal fit), principal point (lens shift) and pose, so the render lines up
pixel for pixel with the original photo: feed both to sbs.py. Renders are RGBA with a transparent background (sbs.py
crops to the alpha box), one PNG per frame named <prefix><frame>.png. --scale 0.5 renders at half size (sbs.py
needs the SAME size as the photo, so keep 1.0 for sbs). No lens distortion: undistort the photos first (COLMAP
image_undistorter) or the edges will disagree.
Rig cameras (--rig): {"cameras":[{"name","location","target","lens_mm"}]} from views.py; --res WxH (default 960x600),
opaque world background unless --transparent.

Options: --collection NAME renders only that collection (others hidden for the render, restored after);
--engine workbench|eevee|cycles (default workbench: fast, deterministic, no GPU needed); --samples N (eevee/cycles).
Prints one line per image. Exit 0 ok, 2 usage error. bpy + numpy (bundled with Blender) only.
"""
import json
import os
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

# QA stills use color_mgmt (sRGB -> linear materials, view transform Standard). AgX, the Blender 4.x
# default, tone-maps measured paint and roof colours toward grey.
_STAGED = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "..", "..", "360-staged-modelling", "scripts"))
if _STAGED not in sys.path:
    sys.path.insert(0, _STAGED)
import color_mgmt  # noqa: E402


def parse(argv):
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    a = {"frames": None, "frame": [], "rig": None, "only": [], "out_dir": "renders", "prefix": "", "scale": 1.0,
         "res": "960x600", "collection": None, "engine": "workbench", "samples": 16, "transparent": None}
    i = 0
    while i < len(rest):
        k = rest[i].lstrip("-").replace("-", "_")
        if k in ("frame", "only"):
            a[k].append(rest[i + 1]); i += 2
        elif k == "transparent":
            a["transparent"] = True; i += 1
        elif k == "opaque":
            a["transparent"] = False; i += 1
        elif k in a:
            a[k] = rest[i + 1]; i += 2
        else:
            print(f"render_cams: unknown option {rest[i]}"); sys.exit(2)
    a["scale"] = float(a["scale"]); a["samples"] = int(a["samples"])
    return a


# ----------------------------------------------------------------------------- cameras
def load_frames(path):
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}
    for fr in data["frames"]:
        g = lambda k: fr.get(k, data.get(k))
        name = fr.get("name") or os.path.splitext(os.path.basename(fr.get("file") or fr.get("file_path", "")))[0]
        w = int(g("width") or g("w")); h = int(g("height") or g("h"))
        fx = float(g("fx") or g("fl_x")); fy = float(g("fy") or g("fl_y") or fx)
        cx = float(g("cx") if g("cx") is not None else w / 2); cy = float(g("cy") if g("cy") is not None else h / 2)
        if "c2w" in fr:
            c2w = np.array(fr["c2w"], float)
        else:                                   # nerfstudio / OpenGL -> OpenCV
            c2w = np.array(fr["transform_matrix"], float); c2w[:3, 1:3] *= -1
        out[name] = dict(name=name, w=w, h=h, fx=fx, fy=fy, cx=cx, cy=cy, c2w=c2w)
    return out


def setup_photo_camera(cam, f, scale):
    """Exact pinhole match. Blender: sensor 36 mm horizontal fit, lens = fx * 36 / W, shift in units of max(W, H)."""
    sc = bpy.context.scene
    W, H = f["w"], f["h"]
    sc.render.resolution_x, sc.render.resolution_y = max(1, round(W * scale)), max(1, round(H * scale))
    sc.render.resolution_percentage = 100
    sc.render.pixel_aspect_x = 1.0
    sc.render.pixel_aspect_y = 1.0
    if abs(f["fx"] - f["fy"]) > 0.01 * f["fx"]:     # non-square pixels: stretch through the pixel aspect
        if f["fx"] > f["fy"]:
            sc.render.pixel_aspect_y = f["fx"] / f["fy"]
        else:
            sc.render.pixel_aspect_x = f["fy"] / f["fx"]
    cd = cam.data
    cd.type = "PERSP"
    cd.sensor_fit = "HORIZONTAL"
    cd.sensor_width = 36.0
    cd.lens = f["fx"] * 36.0 / W
    m = float(max(W, H))
    cd.shift_x = -(f["cx"] - W / 2.0) / m
    cd.shift_y = (f["cy"] - H / 2.0) / m
    cd.clip_start, cd.clip_end = 0.05, 10000.0
    R = f["c2w"][:3, :3] @ np.diag([1.0, -1.0, -1.0])   # OpenCV camera axes -> Blender camera axes
    M = np.eye(4); M[:3, :3] = R; M[:3, 3] = f["c2w"][:3, 3]
    cam.matrix_world = Matrix(M.tolist())


def setup_rig_camera(cam, c, res):
    sc = bpy.context.scene
    w, h = [int(t) for t in res.lower().split("x")]
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = w, h, 100
    sc.render.pixel_aspect_x = sc.render.pixel_aspect_y = 1.0
    cd = cam.data
    cd.type, cd.sensor_fit, cd.sensor_width = "PERSP", "HORIZONTAL", 36.0
    cd.lens = float(c.get("lens_mm", 35)); cd.shift_x = cd.shift_y = 0.0
    cd.clip_start, cd.clip_end = 0.05, 10000.0
    loc, tgt = Vector(c["location"]), Vector(c["target"])
    d = tgt - loc
    if d.length < 1e-6:
        d = Vector((0, 1, 0))
    up = "Y" if abs(d.normalized().z) < 0.999 else "Z"     # straight down: avoid a degenerate up vector
    cam.location = loc
    cam.rotation_mode = "QUATERNION"
    cam.rotation_quaternion = d.to_track_quat("-Z", up)


# ----------------------------------------------------------------------------- scene
def engine_id(name):
    """Engine identifier valid in THIS Blender (the enum is dynamic: probe by assignment, restore after)."""
    want = {"workbench": ["BLENDER_WORKBENCH"], "eevee": ["BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"], "cycles": ["CYCLES"]}[name]
    r = bpy.context.scene.render
    old = r.engine
    try:
        for e in want:
            try:
                r.engine = e
                return e
            except TypeError:
                continue
    finally:
        r.engine = old
    raise SystemExit(f"render_cams: engine {name} not available in Blender {bpy.app.version_string}")


def objects_in(coll):
    seen, stack = set(), [coll]
    while stack:
        c = stack.pop()
        seen.update(o.name for o in c.objects)
        stack.extend(c.children)
    return seen


def main():
    a = parse(sys.argv)
    if not a["frames"] and not a["rig"]:
        print("render_cams: give --frames FILE (with --frame NAME ...) or --rig FILE"); sys.exit(2)
    sc = bpy.context.scene
    sc.render.engine = engine_id(a["engine"])
    if a["engine"] == "workbench":
        sh = sc.display.shading
        sh.light, sh.color_type = "STUDIO", "MATERIAL"
        sh.show_shadows, sh.show_cavity = True, True
    elif a["engine"] == "cycles":
        sc.cycles.samples = a["samples"]
    else:
        with_attr = getattr(sc, "eevee", None)
        if with_attr is not None and hasattr(with_attr, "taa_render_samples"):
            with_attr.taa_render_samples = a["samples"]
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    hidden = []
    if a["collection"]:
        coll = bpy.data.collections.get(a["collection"])
        if coll is None:
            print(f"render_cams: collection {a['collection']!r} not found"); sys.exit(2)
        keep = objects_in(coll)
        for ob in sc.objects:
            if ob.name not in keep and not ob.hide_render and ob.type != "LIGHT":
                ob.hide_render = True; hidden.append(ob)
    jobs = []
    if a["frames"]:
        fr = load_frames(a["frames"])
        names = a["frame"] or sorted(fr)
        missing = [n for n in names if n not in fr]
        if missing:
            print(f"render_cams: frames not in {a['frames']}: {missing}"); sys.exit(2)
        jobs = [("photo", fr[n]) for n in names]
        transparent = True if a["transparent"] is None else a["transparent"]
    else:
        with open(a["rig"], "r", encoding="utf-8") as fh:
            cams = json.load(fh)["cameras"]
        jobs = [("rig", c) for c in cams if not a["only"] or c["name"] in a["only"]]
        transparent = bool(a["transparent"])
    cam = bpy.data.objects.new("_render_cams_cam", bpy.data.cameras.new("_render_cams_cam"))
    sc.collection.objects.link(cam)
    old_cam, old_film = sc.camera, sc.render.film_transparent
    sc.camera = cam
    os.makedirs(a["out_dir"], exist_ok=True)
    view_before = color_mgmt.snapshot_view(sc)
    color_mgmt.apply_qa_view(sc)          # Standard, not AgX: measured colours stay measured
    sc.render.film_transparent = transparent
    try:
        for kind, j in jobs:
            if kind == "photo":
                setup_photo_camera(cam, j, a["scale"]); name = j["name"]
            else:
                setup_rig_camera(cam, j, a["res"]); name = j["name"]
            path = os.path.abspath(os.path.join(a["out_dir"], f"{a['prefix']}{name}.png"))
            sc.render.filepath = path
            bpy.ops.render.render(write_still=True)
            print(f"render_cams: {path} ({sc.render.resolution_x}x{sc.render.resolution_y})")
    finally:
        color_mgmt.restore_view(sc, view_before)
        sc.camera, sc.render.film_transparent = old_cam, old_film
        bpy.data.objects.remove(cam, do_unlink=True)
        for ob in hidden:
            ob.hide_render = False


if __name__ == "__main__":
    main()
