#!/usr/bin/env python3
"""merge_scene.py - Stage 7: merge every DONE building of a scene into one village .blend (+ .glb).

    python3 merge_scene.py --scene my_scene --blender /path/to/blender [--glb] [--status DONE] [--only b01,b05]
                           [--queue my_scene/wiki/index.md] [--buildings-dir my_scene/wiki] [--prefer-handoff]
                           [--out-dir my_scene/export] [--name village] [--no-gate] [--partial-ok]
                           [--allow-intersections] [--max-tris-total N] [--site-collections Site,Terrain,Ground]
                           [--helper-pattern '(^|_)qa(_|$)']

What it does
  1. Reads the queue (--queue, default <scene>/wiki/index.md) and takes every row whose status starts with --status
     (default DONE). Building folders are <buildings-dir>/<id> (default <scene>/wiki; <id> lower-case, as written,
     or upper-case), so a scene that keeps QUEUE.md and <id>/ directly under <scene> needs no symlinks.
  2. Re-runs artifact_gate.py on each building (skip with --no-gate): a building that no longer passes is left out
     and named in the report (exit 1 unless --partial-ok).
  3. Picks each building's .blend: the highest <id>_vN.blend on disk, or the file named in HANDOFF.md field 1 when
     that is at least as new (a higher N wins; an unversioned name is compared by file time). A HANDOFF.md that lags
     behind disk is a warning. --prefer-handoff restores the old rule (field 1 first, whatever is on disk).
  4. Inside Blender (headless, started by this script) appends each file's scene named after the building (B04, b04,
     B04_main ...), else its only scene, else the one scene whose meshes carry the building's id. A file with
     several scenes and no clear one, or whose scene holds meshes named after ANOTHER building of the merge
     (b02_wall, or b04_b02_wall), is left out and named in the report (scene bleed from a shared Blender session):
       * its other scenes, and objects only they use, are not merged
       * renderable geometry (mesh / curve / surface / text not hidden from render) -> collection <ID>
       * everything else (hide_render helpers and cutters, empties, objects in excluded or render-hidden
         collections, the per-building site ground in --site-collections, and temporary QA meshes whose object or
         collection name matches --helper-pattern, e.g. _qa_ground or wall_qa_probe) -> collection <ID>_helpers,
         render- and viewport-hidden, so boolean cutters and modifier targets keep working but are never rendered,
         exported or tested for intersections
       * cameras and lights are dropped; one QA sun (az 248, el 16) is added
       * object and mesh names get the building id as prefix; children of dropped parents keep their world pose
       * every material's viewport colour (diffuse_color, metallic, roughness) is set from its Principled BSDF when
         those inputs are not linked, so Solid shading shows the real colours too
       * same-named materials that are identical (colour, metallic, roughness) are merged into one; same name but
         different values on the geometry of two buildings = drift -> warning in the report (fix it in
         wiki/materials.md). Materials used only by <ID>_helpers objects never count as drift.
       * external image files that are neither packed nor on disk -> warning + "missing_images" in the report
  5. Checks: triangles per building and in total (after modifiers), and intersections BETWEEN buildings (BVH
     overlap of their renderable meshes; touching coplanar walls count, as they z-fight) -> exit 1 unless
     --allow-intersections.
  6. Saves <out-dir>/<name>_vN.blend (never overwrites; N = next free version), optional <name>_vN.glb (Y up,
     modifiers applied, renderable objects only) and <name>_vN.json (the report).

Python 3.8+ stdlib outside Blender; Blender 4.2 LTS or 5.x inside.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
GEOM_TYPES = ("MESH", "CURVE", "SURFACE", "FONT", "META")
DROP_TYPES = ("CAMERA", "LIGHT", "LIGHT_PROBE", "SPEAKER")


# ============================================================================= outside Blender
def parse_queue(path):
    sys.path.insert(0, str(SKILLS / "360-build-factory" / "scripts"))
    import factory_runner
    return factory_runner.Queue(path).rows()


def building_dir(root, bid):
    """<root>/<id> as lower-case, as written in the queue, or upper-case (first that exists; default lower-case)."""
    for name in (bid.lower(), bid, bid.upper()):
        if (root / name).is_dir():
            return root / name
    return root / bid.lower()


def pick_blend(bdir, bid, prefer_handoff=False):
    """-> (path or None, how it was picked, warning or None).

    Default: the highest <id>_vN.blend on disk (top level or blends/), unless HANDOFF.md field 1 names a file that is
    at least as new (higher or equal N; an unversioned name is compared by modification time). Workers often save a
    newer version and forget field 1, so a lagging HANDOFF.md is a warning, not the answer. prefer_handoff=True:
    field 1 wins whenever it names an existing file (the old rule)."""
    sys.path.insert(0, str(SKILLS / "360-build-factory" / "scripts"))
    from artifact_gate import handoff_fields
    hand = bdir / "HANDOFF.md"
    named, handoff = [], None
    if hand.exists():
        named = re.findall(r"[\w.\-]+\.blend\b", handoff_fields(hand).get("current_blend", ""))
        for n in reversed(named):                           # the last name wins, as in artifact_gate.py
            handoff = next((c for c in (bdir / n, bdir / "blends" / n) if c.is_file()), None)
            if handoff:
                break
    rx = re.compile(rf"^{re.escape(bid.lower())}_v(\d+)\.blend$", re.I)
    cands = list(bdir.glob("*.blend")) + list(bdir.glob("blends/*.blend"))
    vers = sorted((int(m.group(1)), p.stat().st_mtime, p) for p in cands for m in [rx.match(p.name)] if m)
    highest = vers[-1][2] if vers else None
    if handoff is not None:
        if prefer_handoff or highest is None or highest.resolve() == handoff.resolve():
            return handoff, "HANDOFF.md field 1", None
        hv = rx.match(handoff.name)
        lags = int(hv.group(1)) < vers[-1][0] if hv else handoff.stat().st_mtime < vers[-1][1]
        if not lags:
            return handoff, "HANDOFF.md field 1", None
        return highest, "highest version", (f"{bid}: HANDOFF.md field 1 names {handoff.name} but {highest.name} is "
                                            f"newer on disk; merging {highest.name} (update HANDOFF.md field 1, or "
                                            f"pass --prefer-handoff)")
    warn = (f"{bid}: HANDOFF.md field 1 names {named[-1]}, which is not on disk" if named else None)
    if highest is not None:
        return highest, "highest version", warn
    sys.path.insert(0, str(SKILLS / "360-staged-modelling" / "scripts"))
    import newest_blend
    newest = newest_blend.pick(cands)
    return (newest, "newest file", warn) if newest else (None, "no .blend", warn)


def next_out(out_dir, name):
    sys.path.insert(0, str(SKILLS / "360-staged-modelling" / "scripts"))
    from save_new import next_version_path
    return next_version_path(out_dir, name)


def outer(argv=None):
    ap = argparse.ArgumentParser(description="Merge every DONE building into one village .blend / .glb")
    ap.add_argument("--scene", required=True, help="scene root (holds wiki/index.md; default home of export/)")
    ap.add_argument("--queue", help="queue file (default <scene>/wiki/index.md), e.g. <scene>/QUEUE.md")
    ap.add_argument("--buildings-dir", help="folder holding the <id>/ building folders (default <scene>/wiki)")
    ap.add_argument("--prefer-handoff", action="store_true",
                    help="use the .blend named in HANDOFF.md field 1 even when a higher <id>_vN.blend is on disk")
    ap.add_argument("--blender", default=os.environ.get("BLENDER", "blender"), help="Blender executable")
    ap.add_argument("--status", default="DONE", help="take rows whose status starts with this (case-insensitive)")
    ap.add_argument("--only", help="comma-separated building ids (still need the status)")
    ap.add_argument("--out-dir", help="output folder (default <scene>/export)")
    ap.add_argument("--name", default="village", help="output file stem; versions _v1, _v2 ... are never overwritten")
    ap.add_argument("--glb", action="store_true", help="also export <name>_vN.glb")
    ap.add_argument("--no-gate", action="store_true", help="do not re-run artifact_gate.py on each building")
    ap.add_argument("--min-blends", type=int, default=3)
    ap.add_argument("--min-qa", type=int, default=12)
    ap.add_argument("--partial-ok", action="store_true", help="exit 0 even if some buildings were left out")
    ap.add_argument("--allow-intersections", action="store_true", help="report building-building overlaps, don't fail")
    ap.add_argument("--max-tris-total", type=int, default=0, help="fail if the village has more triangles (0 = no cap)")
    ap.add_argument("--site-collections", default="Site,Terrain,Ground",
                    help="collections holding each file's local ground/site, kept out of the village (comma-separated)")
    ap.add_argument("--helper-pattern", default=r"(^|_)qa(_|$)",
                    help="regex (case-insensitive) on object/collection names of temporary QA meshes kept as helpers")
    ap.add_argument("--timeout", type=int, default=3600)
    a = ap.parse_args(argv)

    scene = Path(a.scene).resolve()
    queue = Path(a.queue).resolve() if a.queue else scene / "wiki" / "index.md"
    broot = Path(a.buildings_dir).resolve() if a.buildings_dir else scene / "wiki"
    try:
        re.compile(a.helper_pattern)
    except re.error as e:
        print(f"error: bad --helper-pattern: {e}", file=sys.stderr)
        return 2
    if not queue.exists():
        print(f"error: no queue at {queue}", file=sys.stderr)
        return 2
    only = {s.strip().lower() for s in a.only.split(",")} if a.only else None
    sys.path.insert(0, str(SKILLS / "360-build-factory" / "scripts"))
    from artifact_gate import check_building

    plan, left_out, warnings = [], [], []
    for r in parse_queue(queue):
        bid = r.get("id", "")
        if not r.get("status", "").upper().startswith(a.status.upper()):
            continue
        if only and bid.lower() not in only:
            continue
        bdir = building_dir(broot, bid)
        if not a.no_gate:
            g = check_building(bdir, a.min_blends, a.min_qa)
            if not g["ok"]:
                left_out.append({"id": bid, "why": "gate fails: " + "; ".join(g["missing"][:4])})
                continue
        blend, how, warn = pick_blend(bdir, bid, a.prefer_handoff)
        if warn:
            warnings.append(warn)
        if blend is None:
            left_out.append({"id": bid, "why": "no .blend in " + str(bdir)})
            continue
        plan.append({"id": bid.upper(), "blend": str(blend), "picked_by": how})
    for lo in left_out:
        print(f"  LEFT OUT {lo['id']}: {lo['why']}")
    for w in warnings:
        print(f"  WARNING {w}")
    if not plan:
        print(f"error: no building with status '{a.status}' passed; nothing to merge", file=sys.stderr)
        return 1
    out_dir = Path(a.out_dir).resolve() if a.out_dir else scene / "export"
    out_blend = next_out(out_dir, a.name)
    job = {"buildings": plan, "out_blend": str(out_blend), "out_glb": str(out_blend.with_suffix(".glb")) if a.glb else None,
           "report": str(out_blend.with_suffix(".json")), "left_out": left_out,
           "site": [c.strip().lower() for c in a.site_collections.split(",") if c.strip()],
           "helper_pattern": a.helper_pattern, "warnings": warnings}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(job, fh)
        job_path = fh.name
    print(f"merging {len(plan)} building(s) -> {out_blend}")
    for p in plan:
        print(f"  {p['id']:<8} {p['blend']} ({p['picked_by']})")
    try:
        proc = subprocess.run([a.blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(Path(__file__).resolve()), "--",
                               "--job", job_path], capture_output=True, text=True, timeout=a.timeout)
    finally:
        os.unlink(job_path)
    for line in proc.stdout.splitlines():
        if line.startswith("[merge]"):
            print(line)
    rep_path = Path(job["report"])
    if proc.returncode != 0 or not rep_path.exists():
        print(proc.stdout[-3000:] + proc.stderr[-3000:], file=sys.stderr)
        print(f"error: Blender merge failed (exit {proc.returncode})", file=sys.stderr)
        return 1
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    left_out = rep.get("left_out", left_out)              # Blender adds buildings whose file holds the wrong scene
    bad = []
    if rep["intersections"] and not a.allow_intersections:
        bad.append(f"{len(rep['intersections'])} intersecting building pair(s)")
    if a.max_tris_total and rep["tris_total"] > a.max_tris_total:
        bad.append(f"{rep['tris_total']} triangles > --max-tris-total {a.max_tris_total}")
    if left_out and not a.partial_ok:
        bad.append(f"{len(left_out)} building(s) left out")
    print(f"village: {len(rep['buildings'])} buildings, {rep['tris_total']} triangles, "
          f"{len(rep['intersections'])} intersecting pair(s), {len(rep['material_drift'])} material drift warning(s), "
          f"{len(rep['missing_images'])} missing image(s), {len(rep['warnings'])} warning(s)")
    print(f"  blend: {rep['out_blend']}" + (f"\n  glb:   {rep['out_glb']}" if rep.get("out_glb") else "") + f"\n  report: {rep_path}")
    if bad:
        print("FAIL: " + "; ".join(bad))
        return 1
    print("PASS")
    return 0


# ============================================================================= inside Blender
def inner(job_path):
    import bpy
    import mathutils
    from mathutils.bvhtree import BVHTree

    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    root = bpy.data.collections.new("village")
    scene.collection.children.link(root)
    report = {"buildings": [], "out_blend": job["out_blend"], "out_glb": job.get("out_glb"), "left_out": job["left_out"],
              "intersections": [], "material_drift": [], "missing_images": [], "warnings": list(job.get("warnings", [])),
              "viewport_colours_synced": 0, "tris_total": 0}
    qa_rx = re.compile(job.get("helper_pattern") or r"(^|_)qa(_|$)", re.I)

    def is_qa(name):
        return bool(qa_rx.search(re.sub(r"\.\d{3}$", "", name)))

    def image_problem(img, src_blend):
        """None if the image is packed, generated or found on disk (relative paths are made absolute against the
        source .blend, so the save re-relativises them to the village file); else the raw path."""
        if img.source not in ("FILE", "SEQUENCE", "MOVIE", "TILED"):
            return None
        if img.packed_file is not None or len(getattr(img, "packed_files", [])):
            return None
        raw = img.filepath_raw or img.filepath
        if not raw:
            return None
        cands = []
        if raw.startswith("//"):
            cands.append(os.path.normpath(os.path.join(os.path.dirname(src_blend), raw[2:])))
        cands.append(os.path.normpath(bpy.path.abspath(raw)))
        for c in cands:
            if os.path.exists(c.replace("<UDIM>", "1001").replace("<UVTILE>", "u1_v1")):
                if raw.startswith("//") and c != cands[-1]:
                    img.filepath_raw = c
                return None
        return raw

    def hidden_colls(src_scene):
        """names of collections whose objects never render: excluded in the view layer or hide_render."""
        out = set()

        def walk(lc, off):
            off = (off or lc.exclude or lc.collection.hide_render or lc.collection.name.lower() in job.get("site", [])
                   or is_qa(lc.collection.name))
            if off:
                out.add(lc.collection.name)
            for ch in lc.children:
                walk(ch, off)
        walk(src_scene.view_layers[0].layer_collection, False)
        return out

    all_ids = [x["id"] for x in job["buildings"]] + [x["id"] for x in job["left_out"]]

    def named_after(name, i):
        low, i = re.sub(r"\.\d{3}$", "", name).casefold(), i.casefold()
        return low.startswith(i) and (len(low) == len(i) or not low[len(i)].isalnum())

    def foreign_id(name, bid):
        """the other building a mesh is named after (b04_wall, or b02_wall behind the own prefix), else None."""
        rest = name
        if named_after(name, bid):
            rest = name[len(bid):].lstrip("_.- ")
        return next((i for i in all_ids if i.casefold() != bid.casefold() and named_after(rest, i)), None)

    def drop_scenes(scs):
        """remove appended scenes we do not merge, and the objects only they used."""
        objs = {o for s in scs for o in s.collection.all_objects}
        cols = {c for s in scs for c in s.collection.children_recursive}
        for s in scs:
            bpy.data.scenes.remove(s)
        keep = {c for s in bpy.data.scenes for c in s.collection.children_recursive}
        for c in cols - keep:                               # left behind, they would rename the next file's
            bpy.data.collections.remove(c)                  # collections (Site -> Site.001)
        for o in objs:
            if not o.users_scene:
                bpy.data.objects.remove(o, do_unlink=True)

    colls = {}                                              # building id -> its geometry collection
    for b in job["buildings"]:
        bid = b["id"]
        before_scenes = set(bpy.data.scenes)
        before_imgs = set(bpy.data.images)
        with bpy.data.libraries.load(b["blend"], link=False) as (src, dst):
            names = list(src.scenes)
            own = [n for n in names if named_after(n, bid)]
            dst.scenes = own[:1] if own else names              # a scene named after the building wins
        new = [s for s in bpy.data.scenes if s not in before_scenes]
        if not new:
            raise SystemExit(f"merge: {b['blend']} has no scene")
        ss, why = new[0], None
        if len(new) > 1:                                    # several scenes, none named after it: the one whose
            score = {s: sum(1 for o in s.collection.all_objects  # meshes carry its id, if exactly one does
                            if o.type in GEOM_TYPES and named_after(o.name, bid)) for s in new}
            best = sorted(new, key=lambda s: -score[s])
            ss = best[0]
            if score[ss] == 0 or score[best[1]] == score[ss]:
                why = (f"the file holds {len(new)} scenes ({', '.join(s.name for s in new)}) and none is clearly "
                       f"{bid}'s: name the building's scene {bid} and delete the others")
        if why is None:
            foreign = sorted({i for o in ss.collection.all_objects if o.type in GEOM_TYPES
                              for i in [foreign_id(o.name, bid)] if i})
            if foreign:
                why = (f"its scene '{ss.name}' holds meshes of {', '.join(foreign)} (scene bleed from a shared "
                       f"session): rebuild or clean the file")
        drop_scenes([s for s in new if s is not ss or why])
        if why:
            report["left_out"].append({"id": bid, "why": why})
            print(f"[merge] LEFT OUT {bid}: {why}")
            continue
        off = hidden_colls(ss)
        geo = bpy.data.collections.new(f"__{bid}_geo")      # renamed once the file's own collections are gone
        hlp = bpy.data.collections.new(f"__{bid}_hlp")
        root.children.link(geo)
        root.children.link(hlp)
        hlp.hide_render = True
        hlp.hide_viewport = True
        kept, helpers, dropped = [], [], []
        objs = list(ss.collection.all_objects)
        world = {o: o.matrix_world.copy() for o in objs}
        for o in objs:
            in_off = any(c.name in off for c in o.users_collection)
            if o.type in DROP_TYPES:
                dropped.append(o)
            elif o.type in GEOM_TYPES and not o.hide_render and not in_off and not is_qa(o.name):
                kept.append(o)
            else:
                helpers.append(o)
        for o in kept + helpers:
            for c in list(o.users_collection):
                c.objects.unlink(o)
            (geo if o in kept else hlp).objects.link(o)
            if not o.name.upper().startswith(bid):
                o.name = f"{bid}_{o.name}"
            if o.data is not None and hasattr(o.data, "name") and not o.data.name.upper().startswith(bid) and o.data.users == 1:
                o.data.name = f"{bid}_{o.data.name}"
        for o in kept + helpers:                            # a dropped parent must not move its children
            if o.parent is not None and o.parent in dropped:
                o.parent = None
                o.matrix_world = world[o]
        for o in dropped:
            bpy.data.objects.remove(o, do_unlink=True)
        src_colls = []
        stack = list(ss.collection.children)
        while stack:
            c = stack.pop()
            src_colls.append(c)
            stack.extend(c.children)
        bpy.data.scenes.remove(ss)
        for c in src_colls:                                 # the file's own collections (often named like the id)
            if c not in (geo, hlp) and c.name in bpy.data.collections:
                bpy.data.collections.remove(c)
        geo.name, hlp.name = bid, f"{bid}_helpers"
        if geo.name != bid:
            raise SystemExit(f"merge: collection name {bid} is taken twice; are building ids unique?")
        colls[bid] = geo
        for img in [i for i in bpy.data.images if i not in before_imgs]:
            raw = image_problem(img, b["blend"])
            if raw:
                report["missing_images"].append({"building": bid, "image": img.name, "filepath": raw})
                print(f"[merge] WARNING {bid}: image '{img.name}' is not packed and not on disk ({raw})")
        report["buildings"].append({"id": bid, "blend": b["blend"], "picked_by": b["picked_by"], "objects": len(kept),
                                    "helpers": len(helpers), "dropped": len(dropped)})
        print(f"[merge] {bid}: {len(kept)} objects, {len(helpers)} helpers, {len(dropped)} cameras/lights dropped")

    # ---- materials: viewport colours from the shader, merge identical duplicates, report drift
    def principled(m):
        """the Principled BSDF that feeds the active material output (else the first one), or None."""
        nt = m.node_tree if getattr(m, "use_nodes", True) else None
        if nt is None:
            return None
        for n in nt.nodes:
            if n.type == "OUTPUT_MATERIAL" and n.is_active_output and n.inputs["Surface"].is_linked:
                src = n.inputs["Surface"].links[0].from_node
                if src.type == "BSDF_PRINCIPLED":
                    return src
        return next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)

    for m in bpy.data.materials:                            # Solid shading shows diffuse_color, not the shader
        b = principled(m)
        if b is None:
            continue
        bc = b.inputs.get("Base Color")
        before = (tuple(m.diffuse_color), m.metallic, m.roughness)
        if bc is not None and not bc.is_linked:
            m.diffuse_color = tuple(bc.default_value[:3]) + (m.diffuse_color[3],)
        for k in ("Metallic", "Roughness"):
            inp = b.inputs.get(k)
            if inp is not None and not inp.is_linked:
                setattr(m, k.lower(), float(inp.default_value))
        if (tuple(m.diffuse_color), m.metallic, m.roughness) != before:
            report["viewport_colours_synced"] += 1

    def sig(m):
        vals = list(m.diffuse_color) + [m.metallic, m.roughness]
        b = principled(m)
        if b:
            for k in ("Base Color", "Metallic", "Roughness", "Alpha"):
                if k in b.inputs:
                    v = b.inputs[k].default_value
                    vals += list(v) if hasattr(v, "__len__") else [v]
        return [round(float(x), 4) for x in vals]

    def users_of(mat):
        for o in bpy.data.objects:
            for s in o.material_slots:
                if s.material == mat:
                    yield s
        for me in bpy.data.meshes:
            for i, mm in enumerate(me.materials):
                if mm == mat:
                    yield (me, i)

    geo_of = {o: bid for bid, c in colls.items() for o in c.all_objects}

    def geo_owners(mat):
        """building ids whose renderable geometry uses mat (helpers never count)."""
        return {geo_of[o] for o in bpy.data.objects if o in geo_of for s in o.material_slots if s.material == mat}

    for m in sorted(bpy.data.materials, key=lambda m: m.name):
        mo = re.match(r"^(.*)\.\d{3}$", m.name)
        base = bpy.data.materials.get(mo.group(1)) if mo else None
        if base is None or base == m:
            continue
        if sig(m) == sig(base):
            for u in list(users_of(m)):
                if isinstance(u, tuple):
                    u[0].materials[u[1]] = base
                else:
                    u.material = base
            bpy.data.materials.remove(m)
        else:
            om, ob = geo_owners(m), geo_owners(base)
            if not om or not ob:                            # one side lives only on helpers / QA meshes
                continue
            owners = sorted(om | ob)
            report["material_drift"].append({"material": base.name, "variant": m.name, "buildings": owners})
            print(f"[merge] WARNING material drift: '{base.name}' differs between {owners}")

    # ---- triangles and building-building intersections (evaluated, renderable geometry only)
    dg = bpy.context.evaluated_depsgraph_get()
    trees = {}
    for b in report["buildings"]:
        verts, polys, tris = [], [], 0
        for o in colls[b["id"]].all_objects:
            oe = o.evaluated_get(dg)
            try:
                me = oe.to_mesh()
            except RuntimeError:
                continue
            if me is None:
                continue
            me.calc_loop_triangles()
            mw = oe.matrix_world
            base_i = len(verts)
            verts += [mw @ v.co for v in me.vertices]
            polys += [tuple(base_i + i for i in t.vertices) for t in me.loop_triangles]
            tris += len(me.loop_triangles)
            oe.to_mesh_clear()
        b["tris"] = tris
        report["tris_total"] += tris
        trees[b["id"]] = BVHTree.FromPolygons(verts, polys, epsilon=0.0) if polys else None
        lo = [min(v[k] for v in verts) for k in range(3)] if verts else [0, 0, 0]
        hi = [max(v[k] for v in verts) for k in range(3)] if verts else [0, 0, 0]
        b["bbox"] = [[round(x, 3) for x in lo], [round(x, 3) for x in hi]]
    ids = [b["id"] for b in report["buildings"]]
    for i, p in enumerate(ids):
        for q in ids[i + 1:]:
            if trees[p] is None or trees[q] is None:
                continue
            n = len(trees[p].overlap(trees[q]))
            if n:
                report["intersections"].append({"a": p, "b": q, "triangle_pairs": n})
                print(f"[merge] WARNING {p} and {q} intersect ({n} triangle pairs)")

    # ---- QA sun, save, export
    sun = bpy.data.objects.new("village_sun", bpy.data.lights.new("village_sun", "SUN"))
    sun.data.energy = 3.0
    import math
    az, el = math.radians(248.0), math.radians(16.0)
    d = mathutils.Vector((math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)))  # towards the sun
    sun.rotation_euler = (-d).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(sun)
    bpy.data.orphans_purge(do_recursive=True)
    Path(job["out_blend"]).parent.mkdir(parents=True, exist_ok=True)
    if Path(job["out_blend"]).exists():
        raise SystemExit(f"merge: {job['out_blend']} exists; refusing to overwrite")
    bpy.ops.wm.save_as_mainfile(filepath=job["out_blend"], compress=True)
    print(f"[merge] saved {job['out_blend']}")
    if job.get("out_glb"):
        geo_objs = {o for b in report["buildings"] for o in colls[b["id"]].all_objects}
        for o in scene.objects:                             # export exactly the renderable building geometry
            o.select_set(o in geo_objs)
        bpy.ops.export_scene.gltf(filepath=job["out_glb"], export_format="GLB", export_yup=True, export_apply=True,
                                  use_selection=True)
        print(f"[merge] exported {job['out_glb']}")
    Path(job["report"]).write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if "--job" in sys.argv:
        inner(sys.argv[sys.argv.index("--job") + 1])
    else:
        sys.exit(outer())
