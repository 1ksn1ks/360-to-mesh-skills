#!/usr/bin/env python3
"""regress.py - every building of a scene under the current rules, one table, tool-produced pass/fail.

    python3 regress.py --model merged.glb --cloud splat.ply [--align world_align.json] --blender B \
                       [--splat-report splat_check.json] [--labels labels.json] [--cards-dir DIR] \
                       --out regress.json [--md regress.md] [--ids A,B]

Per building (objects named <id>_<part>, AGENTS.md):
  rules   roof_logic (ridge, pitch, level, eave, gable, stretch, overlap, mirror, downpipe) and inside_out faces, on
          the merged model (Blender, headless). Exemptions (logic_exempt) are honoured and listed.
  card    a structure card from the cloud inside the building's own box (+ structure_card's pad), then card_check
          of the model against it (pending cards allowed). A card with needs_review flags cannot judge: its
          card_check result is listed but counted as unconfirmed, not as a pass or a fail.
  splat   splat_check's report (run splat_check.py sample + check first; pass --splat-report).
  agree   check_agreement: the form checks vs splat_check; disagreements are listed, never silent.
A building passes when rules, card (when it can judge) and splat pass. With --labels ({id: good|bad}) the summary
counts known-good passing and known-bad failing, and lists every label the tools contradict. --cards-dir writes each
card as <dir>/<id>.json (pending review) so a rebuild can start from it. Exit 0 = table written, 2 = usage error.
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
STAGED = SKILLS / "360-staged-modelling" / "scripts"
OUTLINE = SKILLS / "360-outline-fit" / "scripts"


# ----------------------------------------------------------------------------- inside Blender
def blender_pass(job):
    import bmesh
    import bpy
    sys.path[:0] = [str(HERE), str(STAGED)]
    import mesh_check
    import roof_logic
    import splat_check
    model = job["model"]
    if model.lower().endswith((".glb", ".gltf")):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=model)
    else:
        bpy.ops.wm.open_mainfile(filepath=model)
    want = {i.upper() for i in job.get("ids") or []}
    dg = bpy.context.evaluated_depsgraph_get()
    groups = {}
    for ob in bpy.context.scene.objects:
        if ob.type != "MESH" or ob.hide_render:
            continue
        bid = splat_check.building_id(ob.name)
        if not bid or (want and bid.upper() not in want):
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        mw = ev.matrix_world
        verts = [tuple(mw @ v.co) for v in me.vertices]
        polys = [tuple(p.vertices) for p in me.polygons]
        flipped = 0
        bm = bmesh.new()
        bm.from_mesh(me)
        if bm.faces and all(len(e.link_faces) == 2 for e in bm.edges):
            flipped = mesh_check.inward_faces(bmesh, bm)
        bm.free()
        ev.to_mesh_clear()
        if not polys:
            continue
        props = {k: ob[k] for k in ("logic_exempt", "part_role", "mirror_of") if k in ob.keys()}
        g = groups.setdefault(bid.upper(), {"parts": [], "inside_out": [], "lo": [1e18] * 3, "hi": [-1e18] * 3})
        g["parts"].append(roof_logic.Part(ob.name, verts, polys, [s.material.name for s in ob.material_slots
                                                                  if s.material], props))
        if flipped and "inside_out" not in str(props.get("logic_exempt", "")):
            g["inside_out"].append(f"{ob.name}: {flipped} inward faces")
        for k in range(3):
            g["lo"][k] = min(g["lo"][k], min(v[k] for v in verts))
            g["hi"][k] = max(g["hi"][k], max(v[k] for v in verts))
    out = {}
    cards = job.get("cards") or {}
    if cards:
        import card_check
    for bid, g in sorted(groups.items()):
        fails, exempted, _info = roof_logic.check(g["parts"], {})
        row = {"lo": g["lo"], "hi": g["hi"], "rule_failures": [f"{f['rule']}: {f['msg']}" for f in fails],
               "inside_out": g["inside_out"], "exempted": [f"{e['rule']} {', '.join(e['parts'])}: {e['reason']}"
                                                          for e in exempted]}
        if bid in cards:
            cf, _passed, notes = card_check.check_card(cards[bid], g["parts"], "all", allow_pending=True)
            row.update(card_failures=cf, card_notes=notes)
        out[bid] = row
    with open(job["result"], "w", encoding="utf-8") as fh:
        json.dump(out, fh)


def run_blender(blender, job):
    import tempfile
    with tempfile.TemporaryDirectory() as d:          # job and result through files: cards are too long for a
        jf, rf = Path(d, "job.json"), Path(d, "result.json")    # command line, and Blender logs to stdout
        jf.write_text(json.dumps(dict(job, result=str(rf))), encoding="utf-8")
        r = subprocess.run([blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python",
                            str(Path(__file__).resolve()), "--", str(jf)], capture_output=True, text=True)
        if not rf.is_file():
            raise RuntimeError(f"Blender pass gave no result (exit {r.returncode}): {(r.stderr or r.stdout)[-800:]}")
        return json.loads(rf.read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------- cards from the cloud
def make_cards(rows, cloud_path, align, cards_dir=None):
    import numpy as np
    sys.path[:0] = [str(HERE), str(OUTLINE)]
    import splat_check
    import structure_card as sc
    cloud, _n = splat_check.read_cloud(cloud_path, 0.1)
    M = splat_check.load_align(align)
    if M is not None:
        cloud = cloud @ M[:3, :3].T + M[:3, 3]
    o = dict(sc.DEFAULTS)
    cards = {}
    for bid, r in rows.items():
        lo, hi = np.array(r["lo"][:2]) - o["pad"], np.array(r["hi"][:2]) + o["pad"]
        P = cloud[np.all((cloud[:, :2] >= lo) & (cloud[:, :2] <= hi), axis=1)]
        card = sc.build_card(P, bid, o) if len(P) else {"parts": [], "needs_review": ["no cloud in the box"]}
        cards[bid] = card
        if cards_dir:
            Path(cards_dir).mkdir(parents=True, exist_ok=True)
            Path(cards_dir, f"{bid.lower()}.json").write_text(json.dumps(card, indent=1), encoding="utf-8")
    return cards


# ----------------------------------------------------------------------------- verdicts
def verdicts(rows, cards, splat, labels=None):
    sys.path.insert(0, str(HERE))
    import check_agreement
    sb = {k.upper(): v for k, v in ((splat or {}).get("buildings") or {}).items()}
    table = {}
    for bid, r in sorted(rows.items()):
        card = cards.get(bid) or {}
        rules_ok = not r["rule_failures"] and not r["inside_out"]
        card_can = bool(card.get("parts")) and not card.get("needs_review")
        card_ok = (not r.get("card_failures")) if card_can else None
        s = sb.get(bid)
        splat_ok = s.get("ok") if s else None
        ok = rules_ok and card_ok is not False and splat_ok is not False
        table[bid] = {"ok": ok, "rules_ok": rules_ok, "card_ok": card_ok, "splat_ok": splat_ok,
                      "rule_failures": r["rule_failures"][:6], "inside_out": r["inside_out"], "exempted": r["exempted"],
                      "card_failures": (r.get("card_failures") or [])[:4], "card_flags": card.get("needs_review") or [],
                      "card_kits": [p.get("kit") or "needs-review" for p in card.get("parts") or []],
                      "splat_flags": (s or {}).get("flags") or [], "splat_unconfirmed": (s or {}).get("unconfirmed") or []}
    form = {b: {"ok": t["rules_ok"] and t["card_ok"] is not False,
                "failures": t["rule_failures"] + t["inside_out"] + t["card_failures"]} for b, t in table.items()}
    agree = check_agreement.compare(form, splat or {}, labels) if splat else []
    labels = {k.upper(): v for k, v in (labels or {}).items()}
    lab = {"good": [b for b, v in labels.items() if v == "good" and b in table],
           "bad": [b for b, v in labels.items() if v == "bad" and b in table]}
    summary = {"buildings": len(table), "pass": sum(t["ok"] for t in table.values()),
               "failing": sorted(b for b, t in table.items() if not t["ok"]),
               "known_good_pass": sorted(b for b in lab["good"] if table[b]["ok"]),
               "known_good_fail": sorted(b for b in lab["good"] if not table[b]["ok"]),
               "known_bad_fail": sorted(b for b in lab["bad"] if not table[b]["ok"]),
               "known_bad_pass": sorted(b for b in lab["bad"] if table[b]["ok"]),
               "disagreements": len(agree)}
    return table, agree, summary


def render(table, agree, summary):
    def cell(v):
        return "-" if v is None else ("PASS" if v else "FAIL")
    lines = ["| id | result | rules | card | splat | card kits | why |", "|---|---|---|---|---|---|---|"]
    for b, t in sorted(table.items()):
        why = "; ".join((t["rule_failures"] + t["inside_out"] + t["card_failures"] + t["splat_flags"])[:3])
        if t["card_ok"] is None and t["card_flags"]:
            why = (why + "; " if why else "") + "card unconfirmed: " + t["card_flags"][0][:60]
        lines.append(f"| {b} | {'PASS' if t['ok'] else 'FAIL'} | {cell(t['rules_ok'])} | {cell(t['card_ok'])} | "
                     f"{cell(t['splat_ok'])} | {', '.join(t['card_kits'])} | {why[:220]} |")
    s = summary
    lines += ["", f"buildings {s['buildings']}, pass {s['pass']}, fail {len(s['failing'])}, disagreements {s['disagreements']}"]
    if s["known_good_pass"] or s["known_good_fail"] or s["known_bad_fail"] or s["known_bad_pass"]:
        ng, nb = len(s["known_good_pass"]) + len(s["known_good_fail"]), len(s["known_bad_fail"]) + len(s["known_bad_pass"])
        lines.append(f"known-good passing {len(s['known_good_pass'])}/{ng} (failing: {', '.join(s['known_good_fail']) or 'none'}); "
                     f"known-bad failing {len(s['known_bad_fail'])}/{nb} (passing: {', '.join(s['known_bad_pass']) or 'none'})")
    lines.append("FAILING: " + ",".join(s["failing"]))
    return "\n".join(lines)


def main(argv=None):
    if "--" in sys.argv and argv is None:
        with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as fh:
            blender_pass(json.load(fh))
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True, help="merged .glb/.gltf or .blend with <id>_<part> objects")
    ap.add_argument("--cloud", required=True)
    ap.add_argument("--align", default="")
    ap.add_argument("--blender", default=os.environ.get("BLENDER") or "blender")
    ap.add_argument("--splat-report", default="")
    ap.add_argument("--labels", default="")
    ap.add_argument("--cards-dir", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--md", default="")
    a = ap.parse_args(argv)
    ids = [t for t in a.ids.split(",") if t.strip()]
    rows = run_blender(a.blender, {"model": a.model, "ids": ids})
    if not rows:
        print("regress: no <id>_<part> objects found in the model")
        return 2
    cards = make_cards(rows, a.cloud, a.align or None, a.cards_dir or None)
    with_cards = run_blender(a.blender, {"model": a.model, "ids": list(rows), "cards": cards})
    for bid, r in with_cards.items():
        rows[bid].update(card_failures=r.get("card_failures") or [], card_notes=r.get("card_notes") or [])
    splat = json.load(open(a.splat_report, encoding="utf-8")) if a.splat_report else None
    labels = json.load(open(a.labels, encoding="utf-8")) if a.labels else None
    table, agree, summary = verdicts(rows, cards, splat, labels)
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "buildings": table, "disagreements": agree}, fh, indent=1)
    text = render(table, agree, summary)
    print(text)
    if a.md:
        Path(a.md).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
