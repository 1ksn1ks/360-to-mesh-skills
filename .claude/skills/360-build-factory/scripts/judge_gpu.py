#!/usr/bin/env python3
"""judge_gpu.py - keep the judge card busy, in priority order, without ever delaying a gate call.

While the factory runs, one thread feeds the same vision endpoint:

    1. judge     gate calls (they take the slot themselves; this thread only gets out of the way)
    2. scout     facade openings for every still-queued building, in the order workers claim them
    3. photo     part boxes and the best-aligned frames, in that same order
    4. reaudit   saved buildings, oldest .blend first, then rolling

Scout and photo never skip ahead: the first building in the worker order that still needs the tier
is the one that is worked, one original frame at a time, so the building a worker will claim next
is prepared before a later one is started. A live .claim.json is not touched.

    judge_gpu.py --config factory.config.json [--steps N] [--dry-run]
Off unless judge_gpu.enabled is true and a URL is set (judge_gpu.url, else gate.visual_judge_url).
"""
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import facade_scout  # noqa: E402
import photo_tag  # noqa: E402
import reaudit  # noqa: E402
import vlm_slot  # noqa: E402


def settings(cfg):
    block = dict(cfg.get("judge_gpu") or {})
    gate_url = ""
    try:
        import factory_runner
        gate_url = factory_runner.judge_opt(cfg, "visual_judge_url") or ""
    except Exception:
        gate = cfg.get("gate") or {}
        gate_url = gate.get("visual_judge_url") or cfg.get("visual_judge_url") or ""
    url = block.get("url") or gate_url or ""
    enabled = bool(block.get("enabled")) and bool(url)
    root = Path(cfg.get("_root") or ".")
    logs = Path(cfg.get("_logs") or (root / "factory_logs"))
    slot = block.get("slot_dir") or str(logs / "vlm_slot")
    model = block.get("model") or ""
    if not model:
        gate = cfg.get("gate") or {}
        model = gate.get("visual_judge_model") or cfg.get("visual_judge_model") or "qa-judge"
    timeout = block.get("timeout")
    if timeout in (None, ""):
        gate = cfg.get("gate") or {}
        timeout = gate.get("visual_judge_timeout") or cfg.get("visual_judge_timeout") or 120
    ratio = None
    gate = cfg.get("gate") or {}
    if gate.get("visual_judge_max_fail_ratio") not in (None, ""):
        ratio = float(gate["visual_judge_max_fail_ratio"])
    elif cfg.get("visual_judge_max_fail_ratio") not in (None, ""):
        ratio = float(cfg["visual_judge_max_fail_ratio"])
    return {"enabled": enabled, "url": url, "model": model, "timeout": float(timeout),
            "scout": bool(block.get("scout", True)), "photo_tag": bool(block.get("photo_tag", True)),
            "reaudit": bool(block.get("reaudit", True)), "slot_dir": slot if enabled else "",
            "frames": str(root / (block.get("frames_path") or "raw/frames.json")),
            "photo_index": str(root / (block.get("photo_index_path") or "raw/photo_index.json")),
            "max_fail_ratio": ratio, "blender": (cfg.get("gate") or {}).get("blender"),
            "min_frames": int((cfg.get("gate") or {}).get("visual_judge_min_frames") or 3),
            "seed": int((cfg.get("gate") or {}).get("visual_judge_seed") or 0)}


def qualities_of(cfg, override):
    if override:
        return set(override)
    found = set()
    for worker in cfg.get("_workers") or []:
        found |= set(worker.get("qualities") or [])
    return found or set(cfg.get("qualities") or [])


def pending_rows(cfg, rows, qualities, only):
    """Worker claim order for buildings that are still to be built. Live leases are already dropped."""
    import factory_runner
    return factory_runner.order_candidates(rows, cfg, qualities_of(cfg, qualities), set(), False, only)


def saved_rows(cfg, rows):
    """Saved buildings the workers are not building, oldest .blend first, queue order on a tie."""
    import factory_runner
    wiki = Path(cfg["_wiki"])
    ranked = []
    for row in rows:
        status = (row.get("status") or "").upper()
        if status.startswith(("SKIP", "RUNNING", "PASS2")) or status == "TODO" or status.startswith("IN PROGRESS"):
            continue
        if (row.get("status") or "").lower() == "todo":
            continue
        bdir = wiki / row["id"].lower()
        blends = [p for p in bdir.glob("*.blend") if p.is_file()]
        if not blends:
            continue
        if factory_runner.claim_state(bdir)[1] == "live":
            continue
        oldest = min(p.stat().st_mtime for p in blends)
        ranked.append((oldest, row.get("_idx", 0), row))
    ranked.sort(key=lambda t: (t[0], t[1]))
    return [t[2] for t in ranked]


def _claimed(bdir):
    import factory_runner
    return factory_runner.claim_state(Path(bdir))[1] == "live"


def _scene_kind(row):
    sys.path.insert(0, str(HERE.parents[1] / "360-scene-classify" / "scripts"))
    import scene_route
    return scene_route.route_type(scene_route.cell(row))


class Loop:
    def __init__(self, cfg, queue, qualities, only, log=None):
        self.cfg, self.queue, self.qualities, self.only = cfg, queue, qualities, only
        self.log = log or (lambda *_a, **_k: None)
        self.stop = threading.Event()
        self.opt = settings(cfg)
        self.backoff = 1.0
        self._photo_partial = {}                    # building id -> {key: parts}

    def _rows(self):
        return self.queue.rows()

    def _bdir(self, row):
        return Path(self.cfg["_wiki"]) / row["id"].lower()

    def step(self):
        """One unit of work. 'yield' = a judge is waiting; 'scout'/'photo'/'reaudit' = did that;
        'idle' = nothing queued; 'backoff' = the endpoint could not be reached."""
        if not self.opt["enabled"]:
            return "idle"
        if self.opt["slot_dir"] and vlm_slot.higher_waiting(self.opt["slot_dir"], vlm_slot.SCOUT):
            return "yield"
        if self.opt["scout"]:
            did = self._scout_one()
            if did:
                return did
        if self.opt["slot_dir"] and vlm_slot.higher_waiting(self.opt["slot_dir"], vlm_slot.PHOTO):
            return "yield"
        if self.opt["photo_tag"]:
            did = self._photo_one()
            if did:
                return did
        if self.opt["slot_dir"] and vlm_slot.higher_waiting(self.opt["slot_dir"], vlm_slot.REAUDIT):
            return "yield"
        if self.opt["reaudit"]:
            did = self._reaudit_one()
            if did:
                return did
        return "idle"

    def _scout_one(self):
        frames_path = self.opt["frames"]
        if not Path(frames_path).is_file():
            return None
        index = self.opt["photo_index"]
        for row in pending_rows(self.cfg, self._rows(), self.qualities, self.only):
            bdir = self._bdir(row)
            if _claimed(bdir):
                continue
            dets = bdir / "scripts" / "opening_dets.json"
            rows = facade_scout.frames_for_building(row["id"], frames_path, index if Path(index).is_file() else None)
            if not rows:
                if not dets.is_file():
                    facade_scout.record_frame(dets, row["id"], "_none", [], "no original frames in the photo index")
                    facade_scout.finish_building(dets, bdir / "opening_index.json", frames_path, None)
                continue
            nxt = facade_scout.pending_frame(dets, rows)
            if nxt is None:
                doc = facade_scout._load_dets(dets)
                if not doc.get("complete"):
                    walls = bdir / "scripts" / "walls"
                    facade_scout.finish_building(dets, bdir / "opening_index.json", frames_path,
                                                walls if walls.exists() else None)
                    self.log(f"judge gpu: scout {row['id']} complete")
                    return "scout"
                continue
            if _claimed(bdir):
                continue
            try:
                openings = facade_scout.scout_frame(self.opt["url"], self.opt["model"], nxt["file"],
                                                    self.opt["timeout"], self.opt["slot_dir"])
                err = None
                self.backoff = 1.0
            except vlm_slot.Preempted:
                return "yield"
            except Exception as exc:  # noqa: BLE001 — a down endpoint must not kill the factory thread
                import visual_judge
                self.log(f"judge gpu: scout {row['id']} {nxt['key']}: {exc}")
                if isinstance(exc, visual_judge.Unreachable):
                    return "backoff"                    # same frame is retried; it is not stored as "no openings"
                facade_scout.record_frame(dets, row["id"], nxt["key"], [], str(exc))
                return "scout"
            facade_scout.record_frame(dets, row["id"], nxt["key"], openings, err)
            self.log(f"judge gpu: scout {row['id']} {nxt['key']} ({len(openings)} openings)")
            return "scout"
        return None

    def _photo_one(self):
        frames_path = self.opt["frames"]
        if not Path(frames_path).is_file():
            return None
        for row in pending_rows(self.cfg, self._rows(), self.qualities, self.only):
            bdir = self._bdir(row)
            if _claimed(bdir):
                continue
            marker = bdir / "scripts" / "photo_tag.json"
            if marker.is_file():
                try:
                    if json.loads(marker.read_text(encoding="utf-8")).get("complete"):
                        continue
                except ValueError:
                    pass
            model, params = photo_tag.find_outline(bdir)
            if model is not None:
                path, err = photo_tag.tag_geometric(bdir, frames_path, model, params, row["id"] + "/")
                if path is None:
                    self.log(f"judge gpu: photo-tag {row['id']} failed: {err}")
                    photo_tag.write_result(bdir, "failed", {}, {}, f"geometric photo_index failed: {err}")
                else:
                    self.log(f"judge gpu: photo-tag {row['id']} from the outline model")
                return "photo"
            rows = facade_scout.frames_for_building(row["id"], frames_path,
                                                   self.opt["photo_index"] if Path(self.opt["photo_index"]).is_file() else None)
            partial = self._photo_partial.setdefault(row["id"], {})
            nxt = next((r for r in rows if r["key"] not in partial), None)
            if nxt is None:
                index = {}
                for key, parts in partial.items():
                    counts, boxes = {}, {}
                    for part in parts:
                        counts[part["part"]] = counts.get(part["part"], 0) + 1
                        boxes[f"{part['part']}_{counts[part['part']]}"] = part["box"]
                    if boxes:
                        index[key] = boxes
                note = ("VLM percent boxes until an outline model exists. Top 5 by confidence times area. "
                        "Not a measurement in metres, and no colour was sampled.")
                photo_tag.write_result(bdir, "vlm", index, photo_tag.rank_vlm(partial), note)
                self.log(f"judge gpu: photo-tag {row['id']} from the judge model ({len(rows)} frame(s))")
                return "photo"
            if _claimed(bdir):
                continue
            try:
                parts = photo_tag.tag_vlm_frame(self.opt["url"], self.opt["model"], nxt["file"],
                                               self.opt["timeout"], self.opt["slot_dir"])
                self.backoff = 1.0
            except vlm_slot.Preempted:
                return "yield"
            except Exception as exc:  # noqa: BLE001
                import visual_judge
                self.log(f"judge gpu: photo-tag {row['id']} {nxt['key']}: {exc}")
                if isinstance(exc, visual_judge.Unreachable):
                    return "backoff"
                partial[nxt["key"]] = []
                return "photo"
            partial[nxt["key"]] = parts
            self.log(f"judge gpu: photo-tag {row['id']} {nxt['key']} ({len(parts)} part(s))")
            return "photo"
        return None

    def _reaudit_one(self):
        import visual_judge
        rows = saved_rows(self.cfg, self._rows())
        if not rows:
            return None
        state_path = Path(self.cfg["_logs"]) / "reaudit_state.json"
        try:
            stamps = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
        except (OSError, ValueError):
            stamps = {}
        if not isinstance(stamps, dict):
            stamps = {}

        def sort_key(pair):
            n, row = pair
            stamp = stamps.get(row["id"])
            if not stamp:
                return (0, n)
            return (1, stamp, n)

        row = min(enumerate(rows), key=sort_key)[1]
        bdir = self._bdir(row)
        if _claimed(bdir):
            return None
        ratio = self.opt["max_fail_ratio"]
        if ratio is None:
            ratio = visual_judge.DEFAULT_FAIL_RATIO
        sbs = self._rejudge_gate(bdir, ratio)
        if sbs == "yield":
            return "yield"
        walk, note = self._walk(row, bdir)
        if walk == "yield":
            return "yield"
        result = reaudit.combine(sbs, walk, note)
        import factory_runner
        audited = factory_runner.now_iso()
        report_path = Path(self.cfg["_logs"]) / "reaudit_report.json"
        report = reaudit.load_report(report_path)
        report["buildings"][row["id"]] = {"audited_at": audited, "ok": result["ok"], "summary": result["summary"],
                                          "render": result["render"], "sbs": result["sbs"], "walk": result["walk"]}
        reaudit.write_report(report_path, report)
        reaudit.write_resend_queue(Path(self.cfg["_wiki"]) / "reaudit_queue.md", report)
        self._mark_queue(row, result["ok"])
        stamps[row["id"]] = audited
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(stamps, indent=1) + "\n", encoding="utf-8")
        self.log(f"judge gpu: reaudit {row['id']} -> {result['summary']}")
        return "reaudit"

    def _rejudge_gate(self, bdir, ratio):
        """Current gate rules: render gate_judge/ when Blender can, else re-judge the sheets it already wrote."""
        import visual_judge
        blender = reaudit._blender_bin(self.opt["blender"])
        manifest = bdir / "gate_judge" / "manifest.json"
        blend_newer = False
        blends = list(bdir.glob("*.blend"))
        if blends and manifest.is_file():
            blend_newer = max(p.stat().st_mtime for p in blends) > manifest.stat().st_mtime
        try:
            if blender and (blend_newer or not manifest.is_file()) and blends:
                return visual_judge.judge_building(
                    bdir, self.opt["url"], self.opt["model"], ratio, self.opt["timeout"],
                    blender=blender, seed=self.opt["seed"], slot_dir=self.opt["slot_dir"], priority=vlm_slot.REAUDIT)
            sheets = _sheets_from_manifest(manifest)
            if sheets:
                return visual_judge.judge_sheets(
                    self.opt["url"], sheets, self.opt["model"], ratio, self.opt["timeout"], self.opt["seed"],
                    min_frames=self.opt["min_frames"], slot_dir=self.opt["slot_dir"], priority=vlm_slot.REAUDIT)
        except vlm_slot.Preempted:
            return "yield"
        except Exception as exc:  # noqa: BLE001
            self.log(f"judge gpu: reaudit gate sheets: {exc}")
            return {"ok": False, "summary": f"reaudit gate error: {exc}", "fails": 1, "total": 1}
        return None

    def _walk(self, row, bdir):
        import facade_grid
        dest = Path(self.cfg["_logs"]) / "reaudit" / row["id"].lower()
        existing = sorted(dest.glob("walk24_*.jpg")) if dest.is_dir() else []
        blends = list(bdir.glob("*.blend"))
        stale = bool(blends) and bool(existing) and max(p.stat().st_mtime for p in blends) > min(p.stat().st_mtime for p in existing)
        reused = bool(existing) and not stale
        walls_dir = bdir / "scripts" / "walls"
        if not existing or stale:
            blender = reaudit._blender_bin(self.opt["blender"])
            if not blender or not blends or not walls_dir.is_dir():
                return None, "24-view sheets not rendered (need Blender, a .blend and wall_*.json)"
            try:
                walls = facade_grid.load_walls(walls_dir)
                center = reaudit.building_center(walls)
                if center is None:
                    return None, "24-view sheets not rendered (no wall planes)"
                radius = max(8.0, max(float(w["width"]) for w in walls.values()) )
                height = max(float(w["height"]) for w in walls.values())
                cams = reaudit.walk_cameras(_scene_kind(row), center, radius, height)
                if len(cams) != 24:
                    return None, f"walk rig has {len(cams)} cameras, expected 24"
                existing = reaudit.render_walk(blender, max(blends, key=lambda p: p.stat().st_mtime), cams, dest)
            except Exception as exc:  # noqa: BLE001
                return None, f"24-view render failed: {exc}"
        ratio = self.opt["max_fail_ratio"]
        if ratio is None:
            import visual_judge
            ratio = visual_judge.DEFAULT_FAIL_RATIO
        try:
            judged = reaudit.judge_walk_sheets(self.opt["url"], existing, self.opt["model"], ratio,
                                              self.opt["timeout"], self.opt["slot_dir"], self.opt["seed"])
        except vlm_slot.Preempted:
            return "yield", ""
        return judged, "reused" if reused else "rendered"

    def _mark_queue(self, row, ok):
        if ok is None or _claimed(self._bdir(row)):
            return
        status = row.get("status") or ""
        upper = status.upper()
        if upper.startswith(("RUNNING", "PASS2")):
            return
        if ok is False and (upper.startswith("DONE") or upper.startswith("NEEDS_REVIEW REAUDIT")):
            self.queue.set_status(row["id"], "NEEDS_REVIEW reaudit")
        elif ok is True and upper.startswith("NEEDS_REVIEW REAUDIT"):
            self.queue.set_status(row["id"], "DONE")


def _sheets_from_manifest(path):
    if not path.is_file():
        return []
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for row in doc.get("sheets") or []:
        rel = row.get("file") or ""
        full = path.parent.parent / rel if rel else None
        if full and full.is_file():
            out.append({"frame": rel, "path": full, "sanity_ok": row.get("sanity_ok", True),
                        "sanity": row.get("sanity") or "", "sha256": row.get("sha256")})
    return out


def plan_lines(cfg, queue, qualities, only):
    opt = settings(cfg)
    if not opt["enabled"]:
        return ["judge gpu: off"]
    rows = queue.rows()
    pending = [r["id"] for r in pending_rows(cfg, rows, qualities, only)]
    saved = [r["id"] for r in saved_rows(cfg, rows)]
    flags = f"scout={opt['scout']} photo_tag={opt['photo_tag']} reaudit={opt['reaudit']}"
    return [f"judge gpu: on  {flags}",
            "  scout/photo order (worker order, nearest next first): " + (", ".join(pending) or "(none)"),
            "  reaudit oldest-first: " + (", ".join(saved) or "(none)")]


def start(cfg, queue, qualities, only, log):
    """Start the daemon thread, or return None when the loop is off. The slot dir is created either way
    the loop is on, so gate processes can take priority before the first scout request."""
    opt = settings(cfg)
    if not opt["enabled"]:
        return None
    Path(opt["slot_dir"]).mkdir(parents=True, exist_ok=True)
    loop = Loop(cfg, queue, qualities, only, log)
    thread = threading.Thread(target=_run, args=(loop,), name="judge-gpu", daemon=True)
    thread.start()
    log(f"judge gpu: {opt['url']} slot={opt['slot_dir']} scout={opt['scout']} photo_tag={opt['photo_tag']} reaudit={opt['reaudit']}")
    return loop


def _run(loop):
    while not loop.stop.is_set():
        try:
            kind = loop.step()
        except Exception as exc:  # noqa: BLE001
            loop.log(f"judge gpu: {exc}")
            kind = "backoff"
        if kind == "yield":
            loop.stop.wait(0.05)
        elif kind == "backoff":
            loop.stop.wait(min(30.0, loop.backoff))
            loop.backoff = min(30.0, loop.backoff * 2)
        elif kind == "idle":
            loop.stop.wait(0.4)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Run the judge-card work loop for a few steps (the factory starts it itself).")
    ap.add_argument("--config", required=True)
    ap.add_argument("--steps", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, str(HERE))
    import factory_runner
    cfg = factory_runner.load_config(a.config)
    queue = factory_runner.Queue(cfg["_queue"])
    if a.dry_run:
        print("\n".join(plan_lines(cfg, queue, None, None)))
        return 0
    loop = Loop(cfg, queue, None, None, factory_runner.log)
    if not loop.opt["enabled"]:
        print("judge gpu: off")
        return 0
    for _ in range(max(1, a.steps)):
        print(loop.step())
    return 0


if __name__ == "__main__":
    sys.exit(main())
