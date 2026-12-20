#!/usr/bin/env python3
"""card_check.py - the built model against its locked structure card (structure.json). Run INSIDE Blender:

    blender -b b01_v3.blend --python card_check.py -- --card wiki/b01/structure.json [--stage shell|roof|all]
                                                       [--collection NAME] [--json OUT] [--allow-pending]

Every card part whose kit kit_checkers.py registers for this check is matched to the model by place: walls whose
centre and roof planes whose centroid lie inside the part's roof rectangle (card centre, yaw, length/width +
overhangs, + 0.5 m). Then
  shell: wall footprint length/width within --len-m, yaw within --yaw-deg (mod 90), wall top within --z-m of
         ground_z + wall_h.
  roof : the roof TYPE: sloped planes facing apart = gable 2, hip 4, shed/outshot 1, flat 0 + a level top;
         mean pitch within --pitch-deg; ridge direction within --yaw-deg (gable/hip); ridge top within --z-m of the
         card's measured ridge height (when the card has one).
A part with kit null (needs-review) is reported and never passes. A card still pending review fails unless
--allow-pending. The roof rules (roof_logic.py, run by mesh_check) still apply on top: this check is about WHAT
was built, roof_logic about HOW.
Prints FAIL lines, "card_check passed objects: a, b" (objects of parts that matched everything) and PASS/FAIL.
Exit 0 pass, 1 fail, 2 usage error. Tolerances: settings log entry 74.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_checkers  # noqa: E402
DEFAULTS = {"len_m": 0.6, "yaw_deg": 8.0, "z_m": 0.4, "pitch_deg": 4.0, "pad_m": 0.5}
PREFIX = "card_check passed objects:"
EXPECT_SLOPED = {"building.gable": 2, "building.hip": 4, "building.shed": 1, "building.outshot": 1,
                 "building.flat": 0, "building.pyramid": 4}
APEX = ("building.pyramid", "building.cone", "building.dome")      # geometry from kit_shapes (roof_kit's own lists)


def _shape(cp):
    """kit_shapes result for an apex/cap part (pyramid, cone, dome), or None."""
    if cp.get("kit") not in APEX:
        return None
    import kit_shapes
    kind = kit_shapes.kind_of(cp["kit"])
    return kit_shapes.shapes(kind, kit_shapes.values(kind, cp["params"]))


def _expected_faces(cp, sh):
    """sloped roof faces the kit builds: pyramid 4, N-gon cone one per facet; None = not counted (a round cone's or a
    dome's segments are not separate planes in the photos)."""
    if cp["kit"] in EXPECT_SLOPED:
        return EXPECT_SLOPED[cp["kit"]]
    if cp["kit"] == "building.cone" and not sh["round"]:
        return sum(1 for b in sh["back"] if not b)
    return None


def parse(argv):
    a = {"card": None, "stage": "all", "collection": None, "json": None, "allow_pending": False}
    a.update(DEFAULTS)
    rest = argv[argv.index("--") + 1:] if "--" in argv else []
    i = 0
    while i < len(rest):
        k = rest[i].lstrip("-").replace("-", "_")
        if k == "allow_pending":
            a[k] = True
            i += 1
            continue
        v = rest[i + 1]
        a[k] = float(v) if k in DEFAULTS else v
        i += 2
    return a


def _rect(p, sh=None):
    """part params -> centre, unit axes, half extents of the roof rectangle (apex kits: around their eave outline)."""
    pr = p["params"]
    yaw = math.radians(pr.get("yaw_deg", 0.0))
    ax, ay = (math.cos(yaw), math.sin(yaw)), (-math.sin(yaw), math.cos(yaw))
    if sh is not None:
        return ((pr["cx"], pr["cy"]), ax, ay, max(abs(x) for x, _ in sh["outline"]),
                max(abs(y) for _, y in sh["outline"]))
    ov = pr.get("eave_over", 0.0)
    hl = pr["length"] / 2 + max(ov, pr.get("gable_over", 0.0))
    hw = pr["width"] / 2 + ov
    return (pr["cx"], pr["cy"]), ax, ay, hl, hw


def _local(pt, rect):
    (cx, cy), ax, ay, _hl, _hw = rect
    dx, dy = pt[0] - cx, pt[1] - cy
    return dx * ax[0] + dy * ax[1], dx * ay[0] + dy * ay[1]


def _inside(pt, rect, pad):
    u, v = _local(pt, rect)
    return abs(u) <= rect[3] + pad and abs(v) <= rect[4] + pad


def _angle_diff(a, b, period):
    d = (a - b) % period
    return min(d, period - d)


def check_card(card, parts, stage="all", o=None, allow_pending=False):
    """card dict + roof_logic.Part list -> (failures [str], passed object names, notes [str])."""
    import roof_logic as rl
    o = dict(DEFAULTS, **(o or {}))
    fails, notes, passed = [], [], set()
    if (card.get("review") or {}).get("status") != "approved" and not allow_pending:
        return ["card: structure.json is not approved yet (structure_card.py --approve after the human review)"], [], []
    ground = card.get("ground_z", 0.0)
    roofs = [p for p in parts if p.role in ("roof", "cover")]
    walls = [p for p in parts if p.role in ("wall", "other")]
    for cp in card.get("parts") or []:
        pid, kit = cp["id"], cp.get("kit")
        if not kit:
            notes.append(f"{pid}: needs review ({(cp.get('fit') or {}).get('needs_review', 'no kit')}), not checked")
            continue
        entry = kit_checkers.checker_for(kit)
        if entry is None or entry["card"] != "card_check":
            fails.append(f"{pid}: no card checker registered for kit {kit} (kit_checkers.REGISTRY)")
            continue
        pr = cp["params"]
        try:
            sh = _shape(cp)
        except (KeyError, TypeError, ValueError) as exc:
            fails.append(f"{pid}: card numbers do not make a {kit} ({exc})")
            continue
        rect = _rect(cp, sh)
        if sh is not None:                                   # the kit's own wall outline extents
            want_len = max(x for x, _ in sh["ring"]) - min(x for x, _ in sh["ring"])
            want_wid = max(y for _, y in sh["ring"]) - min(y for _, y in sh["ring"])
        else:
            want_len, want_wid = pr["length"], pr["width"]
        mine = []
        part_fail = []
        if stage in ("shell", "all"):
            ws = [w for w in walls if _inside(((w.lo.x + w.hi.x) / 2, (w.lo.y + w.hi.y) / 2), rect, o["pad_m"])]
            if any(w.role == "wall" for w in ws):          # fences, gates, steps beside the walls are not the footprint
                ws = [w for w in ws if w.role == "wall"]
            if not ws:
                part_fail.append(f"{pid}: no walls inside the card footprint ({kit})")
            else:
                us, vs, top = [], [], max(w.hi.z for w in ws)
                for w in ws:
                    for v in w.verts:
                        u_, v_ = _local((v.x, v.y), rect)
                        us.append(u_)
                        vs.append(v_)
                length, width = max(us) - min(us), max(vs) - min(vs)
                if abs(length - want_len) > o["len_m"] or abs(width - want_wid) > o["len_m"]:
                    if abs(width - want_len) <= o["len_m"] and abs(length - want_wid) <= o["len_m"]:
                        part_fail.append(f"{pid}: walls turned 90 deg against the card (length {length:.2f} along "
                                         f"the card's width)")
                    else:
                        part_fail.append(f"{pid}: wall footprint {length:.2f} x {width:.2f} m, card "
                                         f"{want_len:.2f} x {want_wid:.2f} m (max diff {o['len_m']:g} m)")
                want_top = pr.get("ground_z", ground) + pr["wall_h"]
                if top < want_top - o["z_m"]:
                    part_fail.append(f"{pid}: walls end at z {top:.2f}, card wall plate {want_top:.2f}")
                mine += [w.name for w in ws]
        if stage in ("roof", "all"):
            pls = [pl for r in roofs for pl in rl.planes_of(r, 1.0)
                   if rl.sloped(pl) and _inside(_centroid(pl), rect, o["pad_m"])]
            flat = [pl for r in roofs for pl in rl.planes_of(r, 1.0)
                    if pl.n.z > 0.996 and _inside(_centroid(pl), rect, o["pad_m"])]
            faces = _distinct_faces(pls)
            want = _expected_faces(cp, sh)
            if want is None:                                 # round cone / dome: the cap is there and as high
                mine_r = [r for r in roofs if _inside(((r.lo.x + r.hi.x) / 2, (r.lo.y + r.hi.y) / 2), rect, o["pad_m"])]
                if not mine_r:
                    part_fail.append(f"{pid}: no roof inside the card footprint ({kit})")
                else:
                    top = max(r.hi.z for r in mine_r)
                    want_z = pr.get("ground_z", ground) + sh["top"]
                    if abs(top - want_z) > o["z_m"]:
                        part_fail.append(f"{pid}: roof top at z {top:.2f}, card {kit} top {want_z:.2f} (max diff "
                                         f"{o['z_m']:g})")
                    mine += [r.name for r in mine_r]
            elif len(faces) != want:
                kind = {0: "flat", 1: "mono-pitch", 2: "gable", 4: "hip"}.get(len(faces), f"{len(faces)}-plane")
                part_fail.append(f"{pid}: roof is {kind} ({len(faces)} sloped face(s)), card says {kit} "
                                 f"({want}): " + ", ".join(sorted({pl.part.name for pl in pls})))
            elif want == 0 and not flat:
                part_fail.append(f"{pid}: card says flat roof, no level roof face found")
            elif want == 0 and (cp.get("fit") or {}).get("ridge_z") is not None:
                # the card measured the flat roof's top: the built slab (+ a reviewed parapet) reaches it, no higher
                # (roof-kit-primitives R3: a 0.25 m slab + 0.6 m parapet stood 0.76 m above the card)
                tops = [q.hi.z for q in parts if q.role != "detail"
                        and _inside(((q.lo.x + q.hi.x) / 2, (q.lo.y + q.hi.y) / 2), rect, o["pad_m"])]
                rz = cp["fit"]["ridge_z"]
                if tops and abs(max(tops) - rz) > o["z_m"]:
                    part_fail.append(f"{pid}: flat roof top at z {max(tops):.2f}, card measured {rz:.2f} (max diff "
                                     f"{o['z_m']:g}; slab {pr.get('slab', 0.15):g} m, parapet "
                                     f"{pr.get('parapet_h', 0.0):g} m)")
            if want and faces and (sh is None or len(faces) == want):
                pitch = sum(f.pitch for f in faces) / len(faces)
                card_pitch = (sum(sh["pitch_deg"]) / len(sh["pitch_deg"]) if sh is not None and sh["pitch_deg"]
                              else pr["pitch_deg"])
                if abs(pitch - card_pitch) > o["pitch_deg"]:
                    part_fail.append(f"{pid}: pitch {pitch:.1f} deg, card {card_pitch:.1f} (max diff "
                                     f"{o['pitch_deg']:g})")
                if sh is not None:
                    top = max(f.zmax for f in faces)
                    want_z = pr.get("ground_z", ground) + sh["top"]
                    if abs(top - want_z) > o["z_m"]:
                        part_fail.append(f"{pid}: roof apex at z {top:.2f}, card {kit} apex {want_z:.2f} (max diff "
                                         f"{o['z_m']:g})")
                if kit in ("building.gable", "building.hip") and len(faces) >= 2:
                    big = sorted(faces, key=lambda f: -f.area)[:2]
                    rx = big[0].n.cross(big[1].n)
                    yaw = math.degrees(math.atan2(rx.y, rx.x)) % 180.0
                    if _angle_diff(yaw, pr["yaw_deg"] % 180.0, 180.0) > o["yaw_deg"]:
                        part_fail.append(f"{pid}: ridge runs {yaw:.0f} deg, card {pr['yaw_deg'] % 180:.0f} deg")
                rz = (cp.get("fit") or {}).get("ridge_z")
                if rz is not None:
                    top = max(f.zmax for f in faces)
                    if abs(top - rz) > o["z_m"]:
                        part_fail.append(f"{pid}: roof top at z {top:.2f}, card ridge {rz:.2f} (max diff {o['z_m']:g})")
            mine += sorted({pl.part.name for pl in pls + flat})
        fails += part_fail
        if not part_fail:
            passed.update(mine)
    return fails, sorted(passed), notes


def _centroid(pl):
    pts = [pl.part.verts[i] for i in pl.idx]
    return (sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))


def _distinct_faces(pls):
    """one face per roof plane direction: a slab's parallel top and soffit, or tile rows, count once."""
    out = []
    for pl in sorted(pls, key=lambda p: -p.area):
        if any(pl.n.dot(q.n) > 0.985 and abs(pl.d - q.d) < 0.6 for q in out):
            continue
        out.append(pl)
    return out


def main():
    import bpy
    import roof_logic as rl
    a = parse(sys.argv)
    if not a["card"]:
        print("card_check: --card structure.json is required")
        sys.exit(2)
    card = json.load(open(a["card"], encoding="utf-8"))
    if a["collection"]:
        coll = bpy.data.collections.get(a["collection"])
        if coll is None:
            print(f"card_check: collection '{a['collection']}' not found")
            sys.exit(2)
        objs = list(coll.all_objects)
    else:
        objs = list(bpy.context.scene.objects)
    dg = bpy.context.evaluated_depsgraph_get()
    parts = []
    for ob in objs:
        if ob.type != "MESH" or ob.hide_render:
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ev.matrix_world
        verts = [tuple(mw @ v.co) for v in me.vertices]
        polys = [tuple(p.vertices) for p in me.polygons]
        mats = [s.material.name for s in ob.material_slots if s.material]
        ev.to_mesh_clear()
        props = {k: ob[k] for k in ("logic_exempt", "part_role", "mirror_of") if k in ob.keys()}
        parts.append(rl.Part(ob.name, verts, polys, mats, props))
    fails, passed, notes = check_card(card, parts, a["stage"], {k: a[k] for k in DEFAULTS}, a["allow_pending"])
    for n in notes:
        print("NOTE", n)
    for f in fails:
        print("FAIL", f)
    print(PREFIX + " " + ", ".join(passed))
    print("card_check:", "FAIL" if fails else "PASS")
    if a["json"]:
        with open(a["json"], "w", encoding="utf-8") as fh:
            json.dump({"stage": a["stage"], "failures": fails, "passed_objects": passed, "notes": notes}, fh, indent=1)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
