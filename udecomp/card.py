"""card.json emitter and validator (research note sections 1 and 14.6).

    card = make_card([(part_id, model, score_or_None), ...], sigma_bar)
    errors = validate_card(card)          # [] when valid
    text = dumps(card)                    # strict JSON (no NaN / Infinity)

Joins are the only place parts are combined. Every join names its seam: `union` + `weld` shares one boundary loop
(vertices merged within tolerance_m = sigma_bar) and `locked` keeps later repairs from moving it; `subtract` has
no seam. The `build` block tells stage 6 to run every boolean through manifold3d (Apache-2.0) in build_order and
to fail unless the result is manifold, so the Blender build is watertight by construction (udecomp/build.py,
Spec 014). An optional part `material` holds the measured median sRGB colour and PBR roughness / metallic in
[0, 1] (no textures). numpy only.
"""
import json
import math

import numpy as np

from .models import FAMILIES

SCHEMA = "udecomp.card/1"
JOIN_OPS = ("union", "subtract")
SEAMS = ("weld", "none")
STATUSES = ("proposed", "verified", "low_confidence", "unobserved", "failed")
TOUCH_K = 3.0             # parts touch when >= TOUCH_MIN of one's surface samples lie within 3 sigma_bar ...
TOUCH_MIN = 20            # ... of the other's surface


def jsonable(x):
    """numpy and float values to strict-JSON values (inf -> 'inf', nan -> None)."""
    if isinstance(x, dict):
        return {str(k): jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, np.ndarray):
        return jsonable(x.tolist())
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.floating, float)):
        v = float(x)
        if math.isnan(v):
            return None
        if math.isinf(v):
            return "inf" if v > 0 else "-inf"
        return round(v, 6)
    return x


def part_entry(pid, model, score=None, evidence=("mvs",), n_views=0, status="proposed", repair=None):
    entry = {"id": pid, "family": model.family, "params": jsonable(model.params()),
             "n_params": int(model.n_params()),
             "dl_bits": None if score is None else jsonable(score["total"]),
             "rms_over_sigma": None if score is None else jsonable(score.get("rms_over_sigma")),
             "n_points": None if score is None else int(score.get("n_inliers", 0)),
             "n_views": int(n_views), "evidence": list(evidence), "status": status,
             "unobserved": list(getattr(model, "unobserved", [])),
             "repair_tree": repair or {"depth": 0, "retries": 0, "actions": []}}
    return entry


def touching(ma, mb, sigma_bar, h=None, rng=None):
    """Number of surface samples of either part within TOUCH_K sigma_bar of the other's surface."""
    rng = np.random.default_rng(0) if rng is None else rng
    h = 2 * sigma_bar if h is None else h
    Xa, _ = ma.sample(h, rng)
    Xb, _ = mb.sample(h, rng)
    return int(max((mb.residual(Xa) <= TOUCH_K * sigma_bar).sum(), (ma.residual(Xb) <= TOUCH_K * sigma_bar).sum()))


def _floor(model, rng):
    X, _ = model.sample(0.1, rng)
    return float(np.quantile(X[:, 2], 0.01))


def build_order(ids, models):
    """Ground up: parts sorted by the height of their lowest surface (1 % quantile), larger area first on ties,
    so a part is built before anything resting on or growing out of it."""
    rng = np.random.default_rng(0)
    key = {i: (round(_floor(m, rng), 3), -m.area()) for i, m in zip(ids, models)}
    return sorted(ids, key=lambda i: key[i])


def infer_joins(ids, models, sigma_bar, order=None):
    """Union + weld + locked for every pair of touching parts, the earlier part in build order first."""
    order = build_order(ids, models) if order is None else order
    rank = {i: k for k, i in enumerate(order)}
    by_id = dict(zip(ids, models))
    joins = []
    for x in range(len(ids)):
        for y in range(x + 1, len(ids)):
            a, b = sorted((ids[x], ids[y]), key=lambda i: rank[i])
            if touching(by_id[a], by_id[b], sigma_bar) >= TOUCH_MIN:
                joins.append(make_join(a, b, sigma_bar))
    return joins


def make_join(a, b, sigma_bar, op="union", locked=True):
    seam = "weld" if op == "union" else "none"
    return {"a": a, "b": b, "op": op, "seam": seam, "seam_curve": "auto", "tolerance": "sigma",
            "tolerance_m": jsonable(sigma_bar), "locked": bool(locked and op == "union")}


def make_card(parts, sigma_bar, joins=None, order=None, n_views=0):
    """parts: [(id, model, score or None)]. Joins and build order are inferred when not given."""
    ids = [p[0] for p in parts]
    models = [p[1] for p in parts]
    order = build_order(ids, models) if order is None else list(order)
    joins = infer_joins(ids, models, sigma_bar, order) if joins is None else list(joins)
    entries = []
    for pid, model, score in parts:
        status = "proposed"
        if getattr(model, "unobserved", None):
            status = "unobserved"
        entries.append(part_entry(pid, model, score, n_views=n_views, status=status))
    return {"schema": SCHEMA, "units": "m", "sigma_bar": jsonable(sigma_bar), "parts": entries, "joins": joins,
            "build_order": order,
            "build": {"boolean_engine": "manifold3d", "order": "build_order", "union_all_joins": True,
                      "weld_tolerance_m": jsonable(sigma_bar), "require_manifold": True,
                      "watertight_fallback": "mesh"}}


def validate_card(card):
    """Schema and consistency checks; returns a list of errors (empty when valid)."""
    err = []
    try:
        json.dumps(card, allow_nan=False)
    except (TypeError, ValueError) as e:
        err.append(f"not strict JSON: {e}")
    if card.get("schema") != SCHEMA:
        err.append(f"schema must be {SCHEMA}")
    sb = card.get("sigma_bar")
    if not isinstance(sb, (int, float)) or not sb > 0:
        err.append("sigma_bar must be a positive number")
    parts = card.get("parts")
    if not isinstance(parts, list) or not parts:
        return err + ["parts must be a non-empty list"]
    ids = [p.get("id") for p in parts]
    if len(set(ids)) != len(ids) or not all(isinstance(i, str) and i for i in ids):
        err.append("part ids must be unique non-empty strings")
    for p in parts:
        pid = p.get("id")
        if p.get("family") not in FAMILIES:
            err.append(f"{pid}: unknown family {p.get('family')!r}")
        if not isinstance(p.get("params"), dict):
            err.append(f"{pid}: params must be an object")
        if p.get("status") not in STATUSES:
            err.append(f"{pid}: status {p.get('status')!r} not in {STATUSES}")
        mat = p.get("material")
        if mat is not None:
            c = mat.get("base_color_srgb") if isinstance(mat, dict) else None
            if not (isinstance(c, list) and len(c) == 3 and all(isinstance(x, (int, float)) and 0 <= x <= 1 for x in c)):
                err.append(f"{pid}: material base_color_srgb must be 3 numbers in [0, 1]")
            for k in ("roughness", "metallic"):
                v = mat.get(k, 0.0) if isinstance(mat, dict) else None
                if not (isinstance(v, (int, float)) and 0 <= v <= 1):
                    err.append(f"{pid}: material {k} must be a number in [0, 1]")
        if p.get("family") == "array":
            q = p.get("params", {})
            cnt = q.get("count")
            if not isinstance(cnt, int) or cnt < 1:
                err.append(f"{pid}: array count must be a positive integer")
            elif any((not isinstance(m, int)) or m < 0 or m >= cnt for m in q.get("missing", [])):
                err.append(f"{pid}: missing members must be indices in [0, count)")
            if q.get("base", {}).get("family") in (None, "array", "mesh"):
                err.append(f"{pid}: array base must be an analytic family")
    known = set(ids)
    order = card.get("build_order")
    if not isinstance(order, list) or sorted(map(str, order)) != sorted(map(str, ids)):
        err.append("build_order must list every part exactly once")
        rank = {}
    else:
        rank = {i: k for k, i in enumerate(order)}
    for j in card.get("joins", []):
        a, b = j.get("a"), j.get("b")
        tag = f"join {a}-{b}"
        if a not in known or b not in known or a == b:
            err.append(f"{tag}: must join two different existing parts")
            continue
        if j.get("op") not in JOIN_OPS:
            err.append(f"{tag}: op must be one of {JOIN_OPS}")
        if j.get("seam") not in SEAMS:
            err.append(f"{tag}: seam must be one of {SEAMS}")
        if j.get("seam") == "weld":
            if j.get("op") != "union":
                err.append(f"{tag}: a welded seam needs op union")
            if j.get("tolerance") != "sigma" or not (isinstance(j.get("tolerance_m"), (int, float))
                                                     and j["tolerance_m"] > 0):
                err.append(f"{tag}: a welded seam needs tolerance 'sigma' and tolerance_m > 0")
            if j.get("seam_curve") is None:
                err.append(f"{tag}: a welded seam needs seam_curve ('auto' or a curve)")
        if j.get("op") == "subtract" and j.get("seam") != "none":
            err.append(f"{tag}: subtract has no seam")
        if not isinstance(j.get("locked"), bool):
            err.append(f"{tag}: locked must be true or false")
        elif j["locked"] and j.get("seam") != "weld":
            err.append(f"{tag}: only a welded seam can be locked")
        if rank and rank.get(a, -1) > rank.get(b, -1):
            err.append(f"{tag}: a must come before b in build_order (parents first)")
    b = card.get("build", {})
    if b.get("boolean_engine") != "manifold3d" or b.get("require_manifold") is not True:
        err.append("build must use manifold3d with require_manifold true (watertight joins)")
    return err


def dumps(card, indent=1):
    return json.dumps(card, indent=indent, allow_nan=False)


def loads(text):
    return json.loads(text)
