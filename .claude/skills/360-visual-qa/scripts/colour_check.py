#!/usr/bin/env python3
"""colour_check.py - deterministic colour check: each material's shader Base Color against the colour
sample_materials.py measured (median of whole-area averages over the 5 best close original photos).

    python3 colour_check.py --materials wiki/b01/qa/materials_b01.json [--blend wiki/b01/b01_v4.blend --blender B]
                            [--max-de 13] [--max-mad 12] [--min-n 5] [--json OUT]

Per material, CIEDE2000 (Sharma, Wu, Dalal 2005) between the measured sRGB and the shader's Base Color:
  * FAIL       measured with >= --min-n frames, frame spread MAD <= --max-mad, and dE > --max-de
  * unconfirmed  too few frames or MAD above --max-mad (shadow and sun mixed): listed, never a FAIL, never a PASS
  * no-colour  Base Color driven by a texture or an attribute (no single colour to compare): listed
With --blend the shader colours are read again from that .blend (a JSON older than the model cannot hide a
change); without it the JSON's model_linear is used.
Defaults come from the test set (settings log entry 73): split-half re-measurement of the same surface stays
within dE 12.9 for 95 % of confidently measured materials, so 13 passes a correct colour and catches gross
misses (grey roof vs red tiles is dE > 30). A small GPU is not needed: this runs on the CPU in a second.
Exit 0 = no FAIL, 1 = FAIL, 2 = unusable input. numpy only (+ Blender for --blend).
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import sample_materials as sm  # noqa: E402

DEFAULT_MAX_DE = 13.0
DEFAULT_MAX_MAD = 12.0
DEFAULT_MIN_N = 5


def shader_colours(blend, blender, collection=None):
    """material name -> linear Base Color (or None) read from the .blend through sample_materials --dump."""
    import numpy as np
    fd, out = tempfile.mkstemp(suffix=".npz")
    os.close(fd)
    try:
        cmd = [blender, "-b", str(blend), "--python-exit-code", "1", "--python", str(HERE / "sample_materials.py"),
               "--", "--dump", out] + (["--collection", collection] if collection else [])
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or os.path.getsize(out) == 0:
            raise RuntimeError("Blender dump failed: " + (r.stdout + r.stderr)[-500:])
        with np.load(out) as d:
            base = d["base"] if "base" in d.files else np.full((len(d["names"]), 3), np.nan)
            return {str(n): (None if np.isnan(base[i]).any() else [float(v) for v in base[i]])
                    for i, n in enumerate(d["names"])}
    finally:
        os.unlink(out)


def check(measured, shaders=None, max_de=DEFAULT_MAX_DE, max_mad=DEFAULT_MAX_MAD, min_n=DEFAULT_MIN_N):
    """measured = sample_materials JSON; shaders = {material: linear rgb or None} (None -> use the JSON)."""
    import numpy as np
    res = {"max_de": max_de, "max_mad": max_mad, "min_n": min_n, "materials": {}, "fails": [], "ok": True}
    for m, r in (measured or {}).items():
        model = (shaders or {}).get(m, r.get("model_linear")) if shaders is not None else r.get("model_linear")
        if shaders is not None and m not in shaders:
            row = {"status": "gone", "why": "material not in the model any more"}
        elif "error" in r:
            row = {"status": "unconfirmed", "why": r["error"]}
        elif model is None:
            row = {"status": "no-colour", "why": "Base Color is driven by a texture or attribute"}
        else:
            ms = sm.lin_to_srgb(np.asarray(model, float))
            de = round(sm.delta_e2000(r["srgb"], ms), 1)
            row = {"de": de, "measured": r.get("hex"), "shader": "#" + "".join(f"{int(round(v)):02x}" for v in ms),
                   "n": r.get("n"), "mad": r.get("mad_srgb")}
            if (r.get("n") or 0) < min_n or (r.get("mad_srgb") or 0) > max_mad:
                row.update(status="unconfirmed", why=f"n {r.get('n')} / MAD {r.get('mad_srgb')}: measurement not "
                                                     f"confident (rule: {min_n} frames, MAD <= {max_mad:g})")
            elif de > max_de:
                row["status"] = "FAIL"
                res["fails"].append(f"{m}: shader {row['shader']} vs measured {row['measured']} "
                                    f"(dE2000 {de} > {max_de:g}, {r.get('n')} photos, MAD {r.get('mad_srgb')})")
            else:
                row["status"] = "pass"
        res["materials"][m] = row
    res["ok"] = not res["fails"]
    return res


def report_line(res):
    if res["ok"]:
        n = sum(1 for r in res["materials"].values() if r["status"] == "pass")
        u = sum(1 for r in res["materials"].values() if r["status"] == "unconfirmed")
        return f"colour_check: PASS ({n} material(s) within dE {res['max_de']:g}, {u} unconfirmed)"
    return "colour_check: " + "; ".join(res["fails"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--materials", required=True, help="sample_materials.py --json output")
    ap.add_argument("--blend", help="re-read shader colours from this .blend")
    ap.add_argument("--blender", default=os.environ.get("BLENDER", "blender"))
    ap.add_argument("--collection")
    ap.add_argument("--max-de", type=float, default=DEFAULT_MAX_DE)
    ap.add_argument("--max-mad", type=float, default=DEFAULT_MAX_MAD)
    ap.add_argument("--min-n", type=int, default=DEFAULT_MIN_N)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    try:
        measured = json.loads(Path(a.materials).read_text(encoding="utf-8"))
        shaders = shader_colours(a.blend, a.blender, a.collection) if a.blend else None
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"colour_check: {exc}")
        return 2
    res = check(measured, shaders, a.max_de, a.max_mad, a.min_n)
    for m, r in res["materials"].items():
        print(f"  {r['status']:<12} {m:<28} {r.get('shader', ''):>8} vs {r.get('measured') or '':>8}  "
              f"dE {r.get('de', '-')}  {r.get('why', '')}")
    print(report_line(res))
    if a.json:
        Path(a.json).write_text(json.dumps(res, indent=1), encoding="utf-8")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
