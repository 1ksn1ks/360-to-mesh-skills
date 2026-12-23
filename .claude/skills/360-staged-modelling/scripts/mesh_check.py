#!/usr/bin/env python3
"""mesh_check.py - game-ready geometry + builder-logic check, run INSIDE Blender:

    blender -b FILE.blend --python mesh_check.py -- [--max-tris 15000] [--collection NAME]
                                                     [--open-prefix card_,leaf,decal,plane_] [--json OUT.json]
                                                     [--building-id b04 --other-ids b01,b02,s04] [--outlier-m 15]
                                                     [--no-logic] [--ground-z Z] [--float-m 0.15] [--touch-m 0.10]
                                                     [--helper-pattern '(^|_)qa(_|$)']
                                                     [--support [--dem PATH] [--bases PATH] [--frames PATH] [--points PATH]
                                                      [--card structure.json] [--fit work/planefit/b01] [--early]
                                                      [--evidence [--openings PATH] [--index PATH]] [--support-tol 0.05]]
                                                     [--ridge-m 0.02 --pitch-deg 1.5 --level-deg 1.0 --overhang-m 0.05
                                                      --peak-m 0.05 --gap-m 0.05 --stretch-m 1.5 --overlap-m 0.05
                                                      --mirror-m 0.05 --pipe-m 0.15]

Which objects count
  * meshes are checked AFTER modifiers (evaluated depsgraph): booleans, arrays, mirrors, bevels count as rendered
  * helpers are ignored everywhere: hide_render objects (cutters), objects in render-hidden or view-layer-excluded
    collections, and temporary QA meshes whose object or collection name matches --helper-pattern (_qa_ground ...)
  * --collection NAME: check only objects in that collection and its child collections (one building of a merged
    scene); without it every renderable mesh in the file is checked

Geometry rules
  * total triangles of the checked objects <= --max-tris (default 15000)
  * solid meshes: zero non-manifold edges (nm 0) and closed
  * open card/plane meshes (name starts with one of --open-prefix, or custom property "open_card" = 1):
    boundary edges are allowed, but no stray (wire) edges, no edges shared by > 2 faces, no loose verts

Scene bleed (one building per file)
  * --other-ids: FAIL if a mesh anywhere in the file is named after ANOTHER building (b02_wall, B02.roof, b02 ... in
    b04's file; the id must be followed by a non-alphanumeric character or the end of the name), also behind this
    building's own prefix (b04_b02_wall: a merged or renamed copy of b02's part)
  * FAIL if the file holds meshes in a scene other than the one being checked: a shared Blender session that kept
    an earlier building's scene saves it into this file, and a merge that takes the first scene takes the wrong one
  * --outlier-m M (0 = off): FAIL if a checked mesh lies entirely more than M metres from the median centre of the
    checked meshes (a part left over from another building or dropped far away); needs >= 3 meshes

Builder logic (skip with --no-logic; deliberately loose, so a FAIL is a real modelling error)
  * floating parts: a mesh whose lowest point is more than --float-m (0.15 m) above the ground (--ground-z, else the
    lowest checked point) and that is not connected, through meshes within --touch-m (0.10 m) of each other, to
    anything that reaches the ground
  * support contact (--support, support.py): a gap or an overlap larger than --support-tol (0.05 m) between a part
    and what holds it up; roof or wall structure in the photos that the silhouette misses; with --evidence, a detail
    seen in fewer than two photos. Base contact runs only when --dem or --bases is passed, photo cover only with
    --frames and --points (.ply or .npz); what did not run is a NOTE line, and the artifact gate reports it.
    Cover fails only when --card or --bases says which points are the object's; else it is a NOTE.
  * .blend against fit (--fit, fit_distance.py): the fitted edges that the photos place must be edges of the .blend.
    --early (a later stage still adds geometry): cover and this rule are NOTE lines.
  * gutters on the wrong edge: an object named *gutter* must hang at the LOW edge (eave) of the sloped roof face
    nearest to it (objects named *roof* or using a *roof* material; faces up to 60 deg steep), not at its top edge
    or ridge. Flat roofs (< 0.3 m rise over the face) are skipped.
  * missing textures: an image used in the file that is an external file, not packed, and not on disk
  * roofs, walls and volumes (roof_logic.py, same switch): ridge (both roof planes end on one ridge line), pitch
    (one pitch per ridge), level (ridges, walls, caps/copings level and plumb), eave (equal overhang beyond the
    outermost support), gable (apex under the ridge, rakes tight under the roof, nothing through it), stretch (no
    part dragged far out of the footprint), overlap (annex volumes do not pass into the main volume), mirror (handed
    _L/_R pairs, mirror_of, and the two gables of a ridge alike), downpipe (reaches the ground and a gutter).
  * inside_out: a closed solid mesh with faces whose normal points inward (compared with Blender's own
    Recalculate Outside on a copy), with the object's name and the count. save_new.py turns them outward on save.
    A deliberate exception is a custom property on the object: logic_exempt = "rule: reason" (printed, never silent).
Exit code 0 = pass, 1 = fail, 2 = usage error (unknown collection). Usable in scripts and CI.
"""
import json
import os
import re
import statistics
import sys

LOGIC_OPTS = ("ridge_m", "pitch_deg", "level_deg", "overhang_m", "peak_m", "gap_m", "stretch_m", "overlap_m",
              "mirror_m", "pipe_m")


def parse(argv):
    args = {"max_tris": 15000, "open": ["card_", "leaf", "decal", "plane_"], "collection": None, "json": None,
            "building_id": None, "other_ids": [], "outlier_m": 0.0, "logic": True, "ground_z": None,
            "float_m": 0.15, "touch_m": 0.10, "helper_pattern": r"(^|_)qa(_|$)", "roof": {},
            "support": False, "dem": None, "bases": None, "frames": None, "points": None,
            "openings": None, "index": None, "evidence": False, "support_tol": None, "card": None, "fit": [],
            "early": False}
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
            elif key == "--building-id":
                args["building_id"] = val; i += 2
            elif key == "--other-ids":
                args["other_ids"] = [p.strip() for p in val.split(",") if p.strip()]; i += 2
            elif key == "--outlier-m":
                args["outlier_m"] = float(val); i += 2
            elif key == "--ground-z":
                args["ground_z"] = float(val); i += 2
            elif key == "--float-m":
                args["float_m"] = float(val); i += 2
            elif key == "--touch-m":
                args["touch_m"] = float(val); i += 2
            elif key == "--helper-pattern":
                args["helper_pattern"] = val; i += 2
            elif key == "--no-logic":
                args["logic"] = False; i += 1
            elif key == "--support":
                args["support"] = True; i += 1
            elif key == "--dem":
                args["dem"] = val; i += 2
            elif key == "--bases":
                args["bases"] = val; i += 2
            elif key == "--frames":
                args["frames"] = val; i += 2
            elif key == "--points":
                args["points"] = val; i += 2
            elif key == "--card":
                args["card"] = val; i += 2
            elif key == "--fit":
                args["fit"].append(val); i += 2
            elif key == "--early":
                args["early"] = True; i += 1
            elif key == "--openings":
                args["openings"] = val; i += 2
            elif key == "--index":
                args["index"] = val; i += 2
            elif key == "--evidence":
                args["evidence"] = True; i += 1
            elif key == "--support-tol":
                args["support_tol"] = float(val); i += 2
            elif key.startswith("--") and key[2:].replace("-", "_") in LOGIC_OPTS:
                args["roof"][key[2:].replace("-", "_")] = float(val); i += 2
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


def named_after(name, bid):
    """True if `name` starts with building id `bid` followed by a non-alphanumeric char or the end (b1 != b10_x)."""
    n, b = name.lower(), bid.lower()
    return n.startswith(b) and (len(n) == len(b) or not n[len(b)].isalnum())


def helper_set(bpy, qa_rx):
    """objects that never render or are temporary QA meshes (by object or collection name)."""
    def is_qa(name):
        return bool(qa_rx.search(re.sub(r"\.\d{3}$", "", name)))

    off = set()

    def walk(lc, hidden):
        hidden = hidden or lc.exclude or lc.collection.hide_render or is_qa(lc.collection.name)
        if hidden:
            off.add(lc.collection.name)
        for ch in lc.children:
            walk(ch, hidden)
    sc = bpy.context.scene
    if sc is not None and len(sc.view_layers):
        walk(sc.view_layers[0].layer_collection, False)
    return {ob.name for ob in bpy.data.objects
            if ob.hide_render or is_qa(ob.name) or any(c.name in off for c in ob.users_collection)}


def missing_images(bpy):
    out = []
    for img in bpy.data.images:
        if img.users == 0 or img.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED"):
            continue
        if img.packed_file is not None or len(getattr(img, "packed_files", [])):
            continue
        raw = img.filepath_raw or img.filepath
        if not raw:
            continue
        path = bpy.path.abspath(raw, library=img.library).replace("<UDIM>", "1001").replace("<UVTILE>", "u1_v1")
        if not os.path.exists(os.path.normpath(path)):
            out.append((img.name, raw))
    return out


class Geo:
    """world-space triangles of one evaluated mesh object."""

    def __init__(self, name, verts, tris):
        from mathutils.bvhtree import BVHTree
        self.name, self.verts, self.tris = name, verts, tris
        self.lo = [min(v[k] for v in verts) for k in range(3)]
        self.hi = [max(v[k] for v in verts) for k in range(3)]
        self.tree = BVHTree.FromPolygons(verts, tris, epsilon=0.0)

    def center(self):
        return [(a + b) / 2 for a, b in zip(self.lo, self.hi)]

    def gap(self, other):
        """distance between the two bounding boxes (0 if they overlap)."""
        d = [max(0.0, other.lo[k] - self.hi[k], self.lo[k] - other.hi[k]) for k in range(3)]
        return sum(x * x for x in d) ** 0.5


def touching(a, b, tol, cap=4000):
    if a.gap(b) > tol:
        return False
    if a.tree.overlap(b.tree):
        return True
    for p, q in ((a, b), (b, a)):
        step = max(1, len(p.verts) // cap)
        for v in p.verts[::step]:
            hit = q.tree.find_nearest(v, tol)
            if hit[0] is not None:
                return True
    return False


def floating_parts(geos, ground, float_m, touch_m, touch=None):
    """names of meshes that are neither near the ground nor connected (via touching meshes) to one that is.

    A contact graph rooted at the grounded parts: contact on any side counts (a frame seated sideways into a
    pocket reveal joins through its wall), a part with no path of contacts to the ground floats. `touch(a, b, tol)`
    defaults to the BVH test `touching`; tests pass a numpy one (docs/research/shell-fit-and-infill-support.md)."""
    touching_fn = touch or touching
    grounded = [g for g in geos if g.lo[2] <= ground + float_m]
    reached = {g.name for g in grounded}
    todo = list(grounded)
    rest = [g for g in geos if g.name not in reached]
    while todo and rest:
        cur = todo.pop()
        nxt = []
        for g in rest:
            if touching_fn(cur, g, touch_m):
                reached.add(g.name)
                todo.append(g)
            else:
                nxt.append(g)
        rest = nxt
    return [(g.name, g.lo[2] - ground) for g in rest]


def roof_region(roof, tri_index, max_angle_deg=10.0):
    """z-range of the planar region (normals within max_angle) around one upward-facing roof triangle."""
    import math
    from mathutils import Vector
    vs, ts = roof.verts, roof.up_tris
    normals = [(Vector(vs[t[1]]) - Vector(vs[t[0]])).cross(Vector(vs[t[2]]) - Vector(vs[t[0]])).normalized() for t in ts]
    edge_map = {}
    for i, t in enumerate(ts):
        for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edge_map.setdefault(tuple(sorted(e)), []).append(i)
    cos_max = math.cos(math.radians(max_angle_deg))
    seen, stack = {tri_index}, [tri_index]
    while stack:
        i = stack.pop()
        t = ts[i]
        for e in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            for j in edge_map.get(tuple(sorted(e)), []):
                if j not in seen and normals[j].dot(normals[tri_index]) >= cos_max:
                    seen.add(j)
                    stack.append(j)
    zs = [vs[k][2] for i in seen for k in ts[i]]
    return min(zs), max(zs)


def gutter_problems(bpy, geos):
    """gutters that sit nearer the top edge of their roof face than its low (eave) edge."""
    from mathutils.bvhtree import BVHTree
    from mathutils import Vector
    roofs = []
    for g in geos:
        ob = bpy.data.objects[g.name]
        mats = " ".join(s.material.name for s in ob.material_slots if s.material).lower()
        if "roof" in g.name.lower() or "roof" in mats:
            up = []
            for t in g.tris:
                n = (Vector(g.verts[t[1]]) - Vector(g.verts[t[0]])).cross(Vector(g.verts[t[2]]) - Vector(g.verts[t[0]]))
                if n.length > 1e-12 and n.normalized().z > 0.5:       # roof surface (slope <= 60 deg), not the
                    up.append(t)                                       # near-vertical edge faces of a thick slab
            if up:
                g.up_tris = up
                g.up_tree = BVHTree.FromPolygons(g.verts, up, epsilon=0.0)
                roofs.append(g)
    out = []
    for g in geos:
        if "gutter" not in g.name.lower() or g in roofs or not roofs:
            continue
        c = Vector(g.center())
        best = None
        for r in roofs:
            loc, _n, idx, dist = r.up_tree.find_nearest(c)
            if loc is not None and (best is None or dist < best[2]):
                best = (r, idx, dist)
        if best is None or best[2] > 3.0:
            continue
        zlo, zhi = roof_region(best[0], best[1])
        if zhi - zlo < 0.3:                                   # flat roof: no "low edge" to test
            continue
        if abs(c.z - zhi) < abs(c.z - zlo):
            out.append(f"{g.name}: gutter at z {c.z:.2f} sits at the TOP edge of roof face '{best[0].name}' "
                       f"(face rises {zlo:.2f} -> {zhi:.2f}); gutters hang at the low eave edge")
    return out


def inward_faces(bmesh, bm):
    """faces of a closed mesh whose normal disagrees with the outward orientation Blender computes for it."""
    ref = bm.copy()
    try:
        bmesh.ops.recalc_face_normals(ref, faces=ref.faces)
        ref.faces.ensure_lookup_table()
        bm.faces.ensure_lookup_table()
        return sum(1 for a, b in zip(bm.faces, ref.faces) if a.normal.dot(b.normal) < 0)
    finally:
        ref.free()


def instance_count(modifiers):
    """Copies one object renders, for the PARTS.md count (360-visual-qa check 6): each render-enabled fixed-count
    Array multiplies by its count, a Mirror by 2 per mirrored axis. None = an Array that is not fixed-count: its count
    is not locked (docs/research/gate-checks-universal-method.md)."""
    n = 1
    for m in modifiers:
        if not getattr(m, "show_render", True):
            continue
        if m.type == "ARRAY":
            if getattr(m, "fit_type", "FIXED_COUNT") != "FIXED_COUNT":
                return None
            n *= max(1, int(m.count))
        elif m.type == "MIRROR":
            n *= 2 ** sum(1 for a in getattr(m, "use_axis", (True, False, False)) if a)
    return n


def passed_objects(names, failures):
    """objects this check verified and no failure names. A failure that names no checked object (the
    triangle budget, a missing texture) could be any of them, so then nothing is named as passing."""
    named = set()
    for f in failures:
        hit = {n for n in names if re.search(r"(?<![\w.])" + re.escape(n) + r"(?![\w.])", f)}
        if not hit:
            return []
        named |= hit
    return [n for n in names if n not in named]


def main():
    import bmesh
    import bpy

    args = parse(sys.argv)
    qa_rx = re.compile(args["helper_pattern"], re.I)
    helpers = helper_set(bpy, qa_rx)
    if args["collection"]:
        coll = bpy.data.collections.get(args["collection"])
        if coll is None:
            print(f"mesh_check: collection '{args['collection']}' not found; have: {[c.name for c in bpy.data.collections][:20]}")
            sys.exit(2)
        objs = objects_in(coll)
    else:
        objs = list(bpy.data.objects)
    dg = bpy.context.evaluated_depsgraph_get()
    total_tris, failures, per, geos, parts = 0, [], {}, [], []
    for ob in objs:
        if ob.type != "MESH" or ob.name in helpers:
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        bm = bmesh.new()
        bm.from_mesh(me)
        me.calc_loop_triangles()
        mw = ev.matrix_world
        verts = [tuple(mw @ v.co) for v in me.vertices]
        tris = [tuple(t.vertices) for t in me.loop_triangles]
        polys = [tuple(p.vertices) for p in me.polygons]
        ev.to_mesh_clear()
        if polys:
            parts.append((ob.name, verts, polys, [s.material.name for s in ob.material_slots if s.material],
                          {k: ob[k] for k in ("logic_exempt", "part_role", "mirror_of", "support") if k in ob.keys()}))
        if tris:
            geos.append(Geo(ob.name, verts, tris))
        tris_n = sum(len(f.verts) - 2 for f in bm.faces)
        total_tris += tris_n
        is_open = ob.name.lower().startswith(tuple(args["open"])) or bool(ob.get("open_card"))
        stray = [e for e in bm.edges if len(e.link_faces) == 0]
        over = [e for e in bm.edges if len(e.link_faces) > 2]
        boundary = [e for e in bm.edges if len(e.link_faces) == 1]
        loose = [v for v in bm.verts if not v.link_edges]
        rec = {"tris": tris_n, "open_card": is_open, "stray": len(stray), "over2": len(over), "boundary": len(boundary), "loose": len(loose),
               "instances": instance_count(ob.modifiers)}
        if is_open:
            if stray or over or loose:
                failures.append(f"{ob.name}: open card has stray={len(stray)} >2-face={len(over)} loose_verts={len(loose)}")
        else:
            nm = len(stray) + len(over) + len(boundary)
            if nm or loose:
                failures.append(f"{ob.name}: solid mesh nm={nm} (stray={len(stray)} boundary={len(boundary)} >2-face={len(over)}) loose_verts={len(loose)}")
            elif bm.faces:
                flipped = inward_faces(bmesh, bm)
                rec["inward_faces"] = flipped
                exempt_io = re.search(r"(?:^|;)\s*inside_out\s*:\s*([^;]*)", str(ob.get("logic_exempt", "")))
                if flipped and exempt_io:
                    print(f"EXEMPT inside_out {ob.name}: {exempt_io.group(1).strip()} (would fail: {flipped} inward faces)")
                elif flipped:
                    failures.append(f"inside_out: '{ob.name}' has {flipped} of {len(bm.faces)} faces pointing inward "
                                    f"(recalculate normals outward: normals.recalc_outward, or Mesh > Normals > "
                                    f"Recalculate Outside)")
        per[ob.name] = rec
        bm.free()
    scope = f"collection '{args['collection']}'" if args["collection"] else "whole file"
    print(f"mesh_check: {scope}, {len(per)} meshes, triangles={total_tris} (max {args['max_tris']}, after modifiers)")
    if total_tris > args["max_tris"]:
        failures.append(f"triangle budget exceeded: {total_tris} > {args['max_tris']}")

    # ---- scene bleed: another building's objects (whole file), outliers (checked meshes)
    own = (args["building_id"] or "").lower()
    others = [i for i in args["other_ids"] if i.lower() != own]
    bleed = []
    for ob in bpy.data.objects:
        if ob.type != "MESH" or ob.name in helpers:
            continue
        rest = ob.name
        if own and named_after(ob.name, own):
            rest = ob.name[len(own):].lstrip("_.- ")                 # b04_b02_wall: b02's part behind our prefix
            if not rest or not any(named_after(rest, i) for i in others):
                continue
        hit = next((i for i in others if named_after(rest, i)), None)
        if hit:
            bleed.append(ob.name)
            failures.append(f"scene bleed: '{ob.name}' is named after building {hit}, not {args['building_id'] or 'this one'}"
                            f" (left over from another building's session?)")
    here = bpy.context.scene
    extra = {}
    for sc in bpy.data.scenes:
        if sc == here:
            continue
        n = [o.name for o in sc.collection.all_objects if o.type == "MESH" and here not in o.users_scene]
        if n:
            extra[sc.name] = n
    for name, objs_ in extra.items():
        bleed.extend(objs_)
        failures.append(f"scene bleed: the file also holds scene '{name}' with {len(objs_)} mesh(es) ({', '.join(objs_[:4])}"
                        f"{' ...' if len(objs_) > 4 else ''}); a kept session scene from another building. Delete it "
                        f"before saving (one building, one scene)")
    outliers = []
    if args["outlier_m"] > 0 and len(geos) >= 3:
        med = [statistics.median(g.center()[k] for g in geos) for k in range(3)]
        for g in geos:
            d = [max(0.0, g.lo[k] - med[k], med[k] - g.hi[k]) for k in range(3)]
            dist = sum(x * x for x in d) ** 0.5
            if dist > args["outlier_m"]:
                outliers.append(g.name)
                failures.append(f"outlier: '{g.name}' lies {dist:.1f} m from the building's median centre "
                                f"(> --outlier-m {args['outlier_m']:g}): another building's part, or dropped far away?")

    # ---- builder logic
    logic = {"floating": [], "gutters": [], "missing_images": [], "roof_logic": [], "exempted": [], "roof_info": {}}
    if args["logic"] and geos:
        ground = args["ground_z"] if args["ground_z"] is not None else min(g.lo[2] for g in geos)
        for name, h in floating_parts(geos, ground, args["float_m"], args["touch_m"]):
            logic["floating"].append(name)
            failures.append(f"floating: '{name}' starts {h:.2f} m above the ground (z {ground:.2f}) and touches nothing "
                            f"that reaches the ground (within {args['touch_m']:g} m)")
        for msg in gutter_problems(bpy, geos):
            logic["gutters"].append(msg.split(":", 1)[0])
            failures.append("gutter: " + msg)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import roof_logic
        in_scope = {g.name for g in geos}
        rparts = [roof_logic.Part(n, v, p, m, pr) for n, v, p, m, pr in parts if n in in_scope]
        rfails, rex, rinfo = roof_logic.check(rparts, args["roof"])
        seen = set()
        for f in rfails:
            if f["msg"] in seen:
                continue
            seen.add(f["msg"])
            logic["roof_logic"].append(f)
            failures.append(f"{f['rule']}: {f['msg']}")
        logic["exempted"], logic["roof_info"] = rex, rinfo
        for e in rex:
            print(f"EXEMPT {e['rule']} {', '.join(e['parts'])}: {e['reason']} (would fail: {e['would_fail']})")
        if args["support"]:
            import support
            sparts = [{"name": n, "verts": v, "polys": p, "props": pr}
                      for n, v, p, _m, pr in parts if n in in_scope]
            terrain = support.load_terrain(args["dem"], args["bases"]) if (args["dem"] or args["bases"]) else None
            frames = support.load_frames(args["frames"]) if args["frames"] else None
            points = None
            if args["points"]:
                try:
                    points = support.load_points(args["points"])
                except Exception as exc:  # noqa: BLE001  a cut-off file fails in many ways, by format
                    failures.append(f"{support.COVER_NOT_RUN}: {args['points']} cannot be read ({exc})")
            region = support.card_region(args["card"]) if args["card"] else None
            footprint = support.footprint_box(terrain, args["building_id"])
            openings = support.load_openings(args["openings"]) if args["openings"] else None
            photo_index = support.load_index(args["index"]) if args["index"] else None
            kw = {"tol": args["support_tol"]} if args["support_tol"] is not None else {}
            fails, exempted, notes = support.check_mesh(
                sparts, terrain=terrain, frames=frames, points=points, openings=openings,
                photo_index=photo_index, building_id=args["building_id"], evidence=bool(args["evidence"]),
                footprint=footprint, region=region,
                cover_note=("the model is not finished" if args["early"] else
                            "not decided: no structure.json or terrain/bases.json says which points are the object's"
                            if region is None and footprint is None else None), **kw)
            logic["support"] = fails
            for e in exempted:
                print("EXEMPT support {}: {} (applied, not a failure: contact test skipped; cover and evidence "
                      "still checked)".format(e["name"], e["reason"]))
            for note in notes:
                print("NOTE " + note)
            failures.extend(fails)
            import fit_distance
            meshes = {g.name: support.np.array(g.verts, float)[support.np.array(g.tris, int)] for g in geos}
            off, lines = fit_distance.report(args["fit"], meshes, args["early"])
            logic["fit_distance"] = off
            failures.extend(off)
            print("\n".join(lines))
    for name, raw in missing_images(bpy):
        logic["missing_images"].append({"image": name, "filepath": raw})
        failures.append(f"missing texture: image '{name}' is not packed and not on disk ({raw})")

    for f in failures:
        print("FAIL", f)
    passed = passed_objects(sorted(per), failures)
    print("mesh_check passed objects: " + ", ".join(passed))
    print("mesh_check:", "FAIL" if failures else "PASS")
    if args["json"]:
        with open(args["json"], "w", encoding="utf-8") as fh:
            json.dump({"scope": scope, "triangles": total_tris, "max_tris": args["max_tris"], "failures": failures,
                       "scene_bleed": bleed, "outliers": outliers, "logic": logic, "helpers": sorted(helpers),
                       "objects": per, "passed_objects": passed}, fh, indent=1)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
