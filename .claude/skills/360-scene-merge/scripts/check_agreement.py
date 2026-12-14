#!/usr/bin/env python3
"""check_agreement.py - two checks that disagree about one building must not pass silently.

    python3 check_agreement.py --rules rules.json --splat splat_report.json [--labels labels.json] --out agree.json

rules.json: {building id: {"ok": bool, "failures": [str]}} from the form checks (mesh_check + roof_logic, card_check;
regress.py writes it). splat_report.json: splat_check.py check --out. Each building where one says pass and the other
fail is listed:
  rules_pass_splat_fail  the form is consistent but the surface is far from the cloud: placement or size wrong (the
                         form rules cannot see it), or splat_check reads a surface the capture never saw
  rules_fail_splat_pass  the building sits on the cloud but its form breaks a rule: a form error at the right place
                         (splat_check cannot see a missing roof step), or a rule firing on a real shape
With --labels ({id: "good"|"bad"}, the test set): a check that fails a known-good building is WRONG there (fix
that check; the case is its test: known-good must pass, known-bad must still fail); a known-bad building caught by
one check only is listed with the check that caught it and the one that does not cover that kind of defect.
Exit 0 = no disagreement, 1 = at least one (listed), 2 = usage error.
"""
import argparse
import json
import sys


def compare(rules, splat, labels=None):
    labels = {k.upper(): v for k, v in (labels or {}).items()}
    sb = {k.upper(): v for k, v in (splat.get("buildings") or {}).items()}
    rows = []
    for bid, r in sorted((k.upper(), v) for k, v in rules.items()):
        s = sb.get(bid)
        if s is None or r.get("ok") is None or s.get("ok") is None or bool(r["ok"]) == bool(s["ok"]):
            continue
        kind = "rules_pass_splat_fail" if r["ok"] else "rules_fail_splat_pass"
        row = {"id": bid, "kind": kind, "rule_failures": (r.get("failures") or [])[:6],
               "splat_flags": s.get("flags") or [], "splat_median_m": s.get("median_m"),
               "worst_parts": (s.get("worst_parts") or [])[:3]}
        row["splat_unconfirmed"] = s.get("unconfirmed") or []
        lab = labels.get(bid)
        failing = "splat_check" if kind == "rules_pass_splat_fail" else "rules"
        other = "rules" if failing == "splat_check" else "splat_check"
        if lab == "good":                     # a check failed a known-good building: that check is wrong
            row.update(label=lab, wrong_check=failing)
        elif lab == "bad":                    # caught by one check; the other does not cover this kind of defect
            row.update(label=lab, caught_by=failing, blind=other)
        rows.append(row)
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rules", required=True)
    ap.add_argument("--splat", required=True)
    ap.add_argument("--labels", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    try:
        rules = json.load(open(a.rules, encoding="utf-8"))
        splat = json.load(open(a.splat, encoding="utf-8"))
        labels = json.load(open(a.labels, encoding="utf-8")) if a.labels else None
    except (OSError, ValueError) as exc:
        print(f"check_agreement: {exc}")
        return 2
    rows = compare(rules, splat, labels)
    for r in rows:
        who = ""
        if r.get("wrong_check"):
            who = f" label good: {r['wrong_check']} is WRONG here (fix it; this case is its test)"
        elif r.get("caught_by"):
            who = f" label bad: caught by {r['caught_by']} ({r['blind']} does not cover this defect)"
        print(f"DISAGREE {r['id']} {r['kind']}{who} | rules: {'; '.join(r['rule_failures'][:2]) or 'pass'} | "
              f"splat: {'; '.join(r['splat_flags'][:2]) or 'pass'}")
    wrong = [r["id"] for r in rows if r.get("wrong_check")]
    print(f"check_agreement: {len(rows)} disagreement(s) of {len(rules)} building(s); "
          f"known-good failed by a check: {', '.join(wrong) or 'none'}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump({"disagreements": rows}, fh, indent=1)
    return 1 if rows else 0


if __name__ == "__main__":
    sys.exit(main())
