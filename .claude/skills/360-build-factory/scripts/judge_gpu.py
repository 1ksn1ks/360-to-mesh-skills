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
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
_STAGED = HERE.parents[1] / "360-staged-modelling" / "scripts"
for _p in (_STAGED, HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import facade_scout  # noqa: E402
import newest_blend  # noqa: E402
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
            "reaudit": bool(block.get("reaudit", False)), "slot_dir": slot if enabled else "",
            "frames": str(root / (block.get("frames_path") or "raw/frames.json")),
            "photo_index": str(root / (block.get("photo_index_path") or "raw/photo_index.json")),
            "frames_rel": block.get("frames_path") or "",
            "index_rel": block.get("photo_index_path") or "",
            "max_fail_ratio": ratio, "blender": (cfg.get("gate") or {}).get("blender"),
            "min_frames": int((cfg.get("gate") or {}).get("visual_judge_min_frames") or 3),
            "seed": int((cfg.get("gate") or {}).get("visual_judge_seed") or 0)}


REAUDIT_AGAIN_SEC = 60.0
PERMANENT_MARKERS = (
    "no outline-fit metrics",
    "evidence error",
    "does not read qa/",
    "no raw/frames.json",
    "original photo missing",
    "aligned frame(s)",
    "no .blend",
)


def idle_wait(streak):
    """Seconds to sleep when a step found nothing. Grows so an idle tier does not busy-spin."""
    streak = max(1, int(streak))
    return min(30.0, 0.5 * (2 ** min(streak - 1, 6)))


def permanent_reason(text):
    """A judge/scout error that will not change until the scene changes. None if it might be transient."""
    low = (text or "").lower()
    for marker in PERMANENT_MARKERS:
        if marker in low:
            return text
    return None


def _dedupe_paths(paths):
    out, seen = [], set()
    for p in paths:
        p = Path(p)
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def frame_candidates(root, bdir=None, configured=""):
    """Config path first, then the scene layouts this repo already reads, then the building folder."""
    root = Path(root)
    paths = []
    if configured:
        c = Path(configured)
        paths.append(c if c.is_absolute() else root / c)
    paths.extend([
        root / "raw" / "frames.json",
        root / "frames.json",
        root / "raw" / "transforms.json",
        root / "transforms.json",
        root / "raw" / "reconstruction" / "transforms.json",
        root / "raw" / "reconstruction" / "frames.json",
    ])
    if bdir is not None:
        bdir = Path(bdir)
        name = bdir.name
        paths.extend([
            bdir / "frames.json",
            bdir / "frames_metric.json",
            bdir / "scripts" / "frames.json",
            bdir / "fit" / "frames.json",
            root / "work" / name / "frames.json",
            root / "work" / "planefit" / name / "frames.json",
        ])
        scripts = bdir / "scripts"
        if scripts.is_dir():
            paths.extend(sorted(scripts.glob("**/frames.json")))
            paths.extend(sorted(scripts.glob("**/transforms.json")))
    return _dedupe_paths(paths)


def index_candidates(root, bdir=None, configured="", frames_path=None):
    root = Path(root)
    paths = []
    if configured:
        c = Path(configured)
        paths.append(c if c.is_absolute() else root / c)
    paths.extend([
        root / "raw" / "photo_index.json",
        root / "photo_index.json",
        root / "wiki" / "photo_index.json",
    ])
    if frames_path:
        paths.append(Path(frames_path).parent / "photo_index.json")
    if bdir is not None:
        bdir = Path(bdir)
        paths.extend([bdir / "photo_index.json", bdir / "scripts" / "photo_index.json"])
    return _dedupe_paths(paths)


def frame_stats(path):
    """How many frames, and how many carry a camera pose (c2w or transform_matrix)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"error": str(exc), "n": 0, "poses": 0}
    frames = data.get("frames") if isinstance(data, dict) else None
    if not isinstance(frames, list):
        return {"error": "no frames list", "n": 0, "poses": 0}
    poses = sum(1 for fr in frames if isinstance(fr, dict)
                and (fr.get("c2w") is not None or fr.get("transform_matrix") is not None))
    return {"error": None, "n": len(frames), "poses": poses}


def first_usable_frames(candidates):
    """First file that exists and has at least one posed camera. Tried paths come back for the log."""
    tried = []
    for p in candidates:
        if not p.is_file():
            tried.append(str(p))
            continue
        stats = frame_stats(p)
        if stats["error"] or stats["poses"] <= 0:
            why = stats["error"] or f"{stats['n']} frames, 0 poses"
            tried.append(f"{p} ({why})")
            continue
        tried.append(str(p))
        return p, stats, tried
    return None, None, tried


def first_file(candidates):
    tried = [str(p) for p in candidates]
    for p in candidates:
        if p.is_file():
            return p, tried
    return None, tried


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
        self.idle_streak = 0
        self._photo_partial = {}                    # building id -> {key: parts}
        self._skip = {"scout": set(), "photo": set(), "reaudit": set()}
        self._said = set()
        self._announced = False
        self._scene_frames = None
        self._scene_index = None
        self._reaudit_at = {}

    def _rows(self):
        return self.queue.rows()

    def _bdir(self, row):
        return Path(self.cfg["_wiki"]) / row["id"].lower()

    def _say(self, key, msg):
        """Log a line once per run. Repeated idle and skip reasons must not flood the log."""
        if key in self._said:
            return
        self._said.add(key)
        self.log(msg)

    def _announce(self):
        if self._announced:
            return
        self._announced = True
        root = Path(self.cfg.get("_root") or ".")
        rows = self._rows()
        pending = pending_rows(self.cfg, rows, self.qualities, self.only)
        import factory_runner
        wiki = Path(self.cfg["_wiki"])
        claimed = sum(1 for r in rows if factory_runner.claim_state(wiki / r["id"].lower())[1] == "live")
        frames, stats, tried = first_usable_frames(frame_candidates(root, None, self.opt.get("frames_rel") or ""))
        index, index_tried = first_file(index_candidates(root, None, self.opt.get("index_rel") or "", frames))
        self._scene_frames = frames
        self._scene_index = index
        ids = ", ".join(r["id"] for r in pending) or "none"
        self._say("eligible",
                  f"judge gpu: scout/photo eligible={len(pending)} [{ids}], claimed={claimed} "
                  "(a live claim is not touched)")
        if frames:
            self._say("frames",
                      f"judge gpu: frames={frames} ({stats['n']} frames, {stats['poses']} poses), "
                      f"photo_index={index or 'none'}")
            if index is None:
                self._say("no-index",
                          "judge gpu: photo_index.json not found; each pending building is shown every frame. Tried: "
                          + "; ".join(index_tried[:8]))
        else:
            self._say("no-scene-frames",
                      "judge gpu: no scene-level frames.json with camera poses; each building folder is checked next. Tried: "
                      + "; ".join(tried[:8]))

    def _frames_for(self, bdir):
        """(frames.json or None, photo_index or None, tried paths). Scene file wins; else the building folder."""
        if self._scene_frames:
            return self._scene_frames, self._scene_index, [str(self._scene_frames)]
        root = Path(self.cfg.get("_root") or ".")
        frames, _stats, tried = first_usable_frames(frame_candidates(root, bdir, ""))
        if frames is None:
            return None, None, tried
        index, _ = first_file(index_candidates(root, bdir, self.opt.get("index_rel") or "", frames))
        return frames, index, tried

    def _skip_tier(self, tier, bid, reason):
        self._skip[tier].add(bid)
        self._say(f"{tier}:{bid}", f"judge gpu: {tier} skip {bid}: {reason}")
        if tier != "reaudit":
            return
        import factory_runner
        audited = factory_runner.now_iso()
        report_path = Path(self.cfg["_logs"]) / "reaudit_report.json"
        report = reaudit.load_report(report_path)
        report["buildings"][bid] = {"audited_at": audited, "ok": None, "skipped": True, "verdict": "skip",
                                    "summary": reason, "render": "skipped", "sbs": None, "walk": None}
        reaudit.write_report(report_path, report)
        reaudit.write_resend_queue(Path(self.cfg["_wiki"]) / "reaudit_queue.md", report, self._ratio())

    def step(self):
        """One unit of work. 'yield' = a judge is waiting; 'scout'/'photo'/'reaudit' = did that;
        'idle' = nothing queued; 'backoff' = the endpoint could not be reached."""
        if not self.opt["enabled"]:
            return "idle"
        self._announce()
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
        seen = False
        for row in pending_rows(self.cfg, self._rows(), self.qualities, self.only):
            seen = True
            if row["id"] in self._skip["scout"]:
                continue
            bdir = self._bdir(row)
            if _claimed(bdir):
                continue
            frames_path, index, tried = self._frames_for(bdir)
            if frames_path is None:
                self._skip_tier("scout", row["id"], "no frames.json with camera poses. Tried: " + "; ".join(tried[:8]))
                continue
            index_path = index if index and Path(index).is_file() else None
            dets = bdir / "scripts" / "opening_dets.json"
            rows = facade_scout.frames_for_building(row["id"], frames_path, index_path)
            if not rows:
                if not dets.is_file():
                    facade_scout.record_frame(dets, row["id"], "_none", [], "no original frames for this building")
                    facade_scout.finish_building(dets, bdir / "opening_index.json", frames_path, None)
                self._skip_tier("scout", row["id"], f"no original frames in {frames_path}"
                                + (f" / {index_path}" if index_path else " (no photo index for this building)"))
                continue
            nxt = facade_scout.pending_frame(dets, rows)
            if nxt is None:
                doc = facade_scout._load_dets(dets)
                if not doc.get("complete"):
                    walls = bdir / "scripts" / "walls"
                    facade_scout.finish_building(dets, bdir / "opening_index.json", frames_path,
                                                walls if walls.exists() else None)
                    self._say(f"scout-done:{row['id']}", f"judge gpu: scout {row['id']} complete ({len(rows)} frames)")
                    return "scout"
                self._skip["scout"].add(row["id"])
                continue
            if _claimed(bdir):
                continue
            done = len((facade_scout._load_dets(dets).get("frames") or {}))
            try:
                openings = facade_scout.scout_frame(self.opt["url"], self.opt["model"], nxt["file"],
                                                    self.opt["timeout"], self.opt["slot_dir"])
                err = None
                self.backoff = 1.0
            except vlm_slot.Preempted:
                return "yield"
            except Exception as exc:  # noqa: BLE001 — a down endpoint must not kill the factory thread
                import visual_judge
                if isinstance(exc, visual_judge.Unreachable):
                    self._say(f"scout-down:{row['id']}", f"judge gpu: scout {row['id']} unreachable ({exc}); will retry")
                    return "backoff"
                if permanent_reason(str(exc)):
                    self._skip_tier("scout", row["id"], str(exc))
                    return None
                facade_scout.record_frame(dets, row["id"], nxt["key"], [], str(exc))
                self._say(f"scout-err:{row['id']}:{nxt['key']}", f"judge gpu: scout {row['id']} {nxt['key']}: {exc}")
                return "scout"
            facade_scout.record_frame(dets, row["id"], nxt["key"], openings, err)
            self.log(f"judge gpu: scout {row['id']} {done + 1}/{len(rows)} {nxt['key']} ({len(openings)} openings)")
            return "scout"
        if not seen:
            self._say("scout-none", "judge gpu: scout idle: no eligible building (none queued, or all claimed)")
        return None

    def _photo_one(self):
        seen = False
        for row in pending_rows(self.cfg, self._rows(), self.qualities, self.only):
            seen = True
            if row["id"] in self._skip["photo"]:
                continue
            bdir = self._bdir(row)
            if _claimed(bdir):
                continue
            frames_path, index_path, tried = self._frames_for(bdir)
            if frames_path is None:
                self._skip_tier("photo", row["id"], "no frames.json with camera poses. Tried: " + "; ".join(tried[:8]))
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
                    photo_tag.write_result(bdir, "failed", {}, {}, f"geometric photo_index failed: {err}")
                    self._skip_tier("photo", row["id"], f"geometric photo_index failed: {err}")
                else:
                    self._skip["photo"].add(row["id"])
                    self._say(f"photo-done:{row['id']}", f"judge gpu: photo-tag {row['id']} from the outline model")
                return "photo"
            index_ok = index_path if index_path and Path(index_path).is_file() else None
            rows = facade_scout.frames_for_building(row["id"], frames_path, index_ok)
            if not rows:
                self._skip_tier("photo", row["id"], f"no original frames in {frames_path}")
                continue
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
                self._skip["photo"].add(row["id"])
                self._say(f"photo-done:{row['id']}",
                          f"judge gpu: photo-tag {row['id']} from the judge model ({len(rows)} frame(s))")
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
                if isinstance(exc, visual_judge.Unreachable):
                    self._say(f"photo-down:{row['id']}", f"judge gpu: photo-tag {row['id']} unreachable ({exc}); will retry")
                    return "backoff"
                if permanent_reason(str(exc)):
                    self._skip_tier("photo", row["id"], str(exc))
                    return None
                partial[nxt["key"]] = []
                self._say(f"photo-err:{row['id']}:{nxt['key']}", f"judge gpu: photo-tag {row['id']} {nxt['key']}: {exc}")
                return "photo"
            partial[nxt["key"]] = parts
            done = len(partial)
            self.log(f"judge gpu: photo-tag {row['id']} {done}/{len(rows)} {nxt['key']} ({len(parts)} part(s))")
            return "photo"
        if not seen:
            self._say("photo-none", "judge gpu: photo-tag idle: no eligible building (none queued, or all claimed)")
        return None

    def _edge_overlay(self, bdir):
        scripts = HERE.parents[1] / "360-outline-fit" / "scripts"
        if str(scripts) not in sys.path:
            sys.path.insert(0, str(scripts))
        import line_edges
        g = self.cfg.get("gate") or {}
        mode = g.get("edge_gate_mode") or self.cfg.get("edge_gate_mode") or "warn"
        if mode not in ("warn", "block"):
            mode = "warn"
        # No outline-fit model or no solved cameras: there is nothing to draw on. That is missing
        # evidence (infra), not a judged defect, so it must not demote a DONE row or queue a rebuild.
        if not line_edges.find_model(str(bdir)):
            return {"overlay_ok": False, "infra": "no edge overlay: no outline-fit model", "mode": mode}
        if not line_edges.find_frames(str(bdir)):
            return {"overlay_ok": False, "infra": "no edge overlay: no solved cameras", "mode": mode}
        try:
            report = line_edges.audit_building(bdir, mode, log=self.log)
        except Exception as exc:  # noqa: BLE001
            self.log(f"line_edges: {exc.__class__.__name__}")
            return {"overlay_ok": False, "infra": f"no edge overlay: line_edges {exc.__class__.__name__}",
                    "mode": mode}
        if report.get(line_edges.INFRA_ERROR):
            # the outline-fit model did not load: infrastructure, never a verdict on the building
            return {"overlay_ok": False, "infra_error": report[line_edges.INFRA_ERROR], "mode": mode}
        return report

    def _record_reaudit(self, row, verdict, summary):
        """pass and judge_fail update the queue. skip is recorded and leaves the cell alone.

        A missing edge overlay on a building that has an outline-fit model and cameras is a
        judge_fail: the building goes back for repair. No model, no cameras or a line_edges crash
        is infra: recorded, never a demotion. A model that does not load (the outline-fit model or the
        judge's own) is infra_error: recorded with the reason, never a demotion, never repair, and the
        building is not re-audited again this run (docs/research/model-load-infra-error.md).
        """
        self._skip["reaudit"].add(row["id"])
        import factory_runner
        audited = factory_runner.now_iso()
        report_path = Path(self.cfg["_logs"]) / "reaudit_report.json"
        report = reaudit.load_report(report_path)
        report["buildings"][row["id"]] = {
            "audited_at": audited,
            "ok": True if verdict == "pass" else False if verdict == "judge_fail" else None,
            "skipped": verdict == "skip", "verdict": verdict, "summary": summary,
            "render": "skipped" if verdict == "skip" else "", "sbs": None, "walk": None}
        reaudit.write_report(report_path, report)
        reaudit.write_resend_queue(Path(self.cfg["_wiki"]) / "reaudit_queue.md", report, self._ratio())
        if verdict != "skip":
            self._mark_queue(row, verdict)
        self._reaudit_at[row["id"]] = time.time()

    def _reaudit_blocked(self, bdir, bid):
        """No outline-fit metrics and no gate sheets: nothing to re-judge. Skip for this run."""
        import judge_evidence
        _source, records = judge_evidence.find_alignment(bdir)
        if records:
            return None
        if _sheets_from_manifest(bdir / "gate_judge" / "manifest.json"):
            return None
        return (f"no outline-fit metrics for {bid}; re-audit skipped "
                "(looked under work/ and the building fit/ folder). The judge does not read qa/sbs_*.")

    def _ratio(self):
        ratio = self.opt["max_fail_ratio"]
        if ratio is None:
            import visual_judge
            ratio = visual_judge.DEFAULT_FAIL_RATIO
        return ratio

    def _reaudit_one(self):
        now = time.time()
        rows = [r for r in saved_rows(self.cfg, self._rows())
                if r["id"] not in self._skip["reaudit"]
                and now - self._reaudit_at.get(r["id"], 0) >= REAUDIT_AGAIN_SEC]
        if not rows:
            self._say("reaudit-idle", "judge gpu: reaudit idle: no saved building left to judge this run")
            return None
        ratio = self._ratio()
        for row in rows:
            bdir = self._bdir(row)
            if _claimed(bdir):
                continue
            edge = self._edge_overlay(bdir)
            if edge.get("infra_error"):
                self._record_reaudit(row, "infra_error", edge["infra_error"])
                self._say(f"reaudit:{row['id']}:infra_error:{edge['infra_error']}",
                          f"judge gpu: reaudit {row['id']} -> infra_error: {edge['infra_error']} "
                          "(status unchanged, retried next run)")
                return "reaudit"
            if edge.get("infra"):
                self._record_reaudit(row, "infra", edge["infra"])
                self._say(f"reaudit:{row['id']}:{edge['infra']}",
                          f"judge gpu: reaudit {row['id']} -> {edge['infra']} (infra, status unchanged)")
                return "reaudit"
            if not edge.get("overlay_ok"):
                self._record_reaudit(row, "judge_fail", "no edge overlay")
                self._say(f"reaudit:{row['id']}:no edge overlay",
                          f"judge gpu: reaudit {row['id']} -> no edge overlay")
                return "reaudit"
            if edge.get("mode") == "block" and (not edge.get("lines_ok") or edge.get("dem")):
                summary = " | ".join(edge.get("messages") or [])
                if edge.get("dem") and edge["dem"] not in summary:
                    summary = (summary + " | " + edge["dem"]).strip(" |")
                self._record_reaudit(row, "judge_fail", summary or "line-edge")
                self._say(f"reaudit:{row['id']}:{summary}", f"judge gpu: reaudit {row['id']} -> {summary}")
                return "reaudit"
            blocked = self._reaudit_blocked(bdir, row["id"])
            if blocked:
                # An overlay alone is not a judgement: record a skip, so the row is neither promoted
                # nor demoted. The restore step decides a NEEDS_REVIEW REAUDIT row.
                self._record_reaudit(row, "skip", "edge overlay drawn; " + blocked)
                self._say(f"reaudit:{row['id']}:overlay",
                          f"judge gpu: reaudit {row['id']} -> edge overlay drawn ({blocked})")
                return "reaudit"
            sbs = self._rejudge_gate(bdir, ratio)
            if sbs == "yield":
                return "yield"
            why = permanent_reason((sbs or {}).get("summary") or (sbs or {}).get("error") or "")
            if why:
                self._skip_tier("reaudit", row["id"], why)
                continue
            walk, note = self._walk(row, bdir)
            if walk == "yield":
                return "yield"
            result = reaudit.combine(sbs, walk, note)
            why = permanent_reason(result.get("summary") or "")
            if result.get("ok") is None and why:
                self._skip_tier("reaudit", row["id"], why)
                continue
            import factory_runner
            audited = factory_runner.now_iso()
            verdict = reaudit.verdict_of(result, ratio)
            report_path = Path(self.cfg["_logs"]) / "reaudit_report.json"
            report = reaudit.load_report(report_path)
            report["buildings"][row["id"]] = {"audited_at": audited, "ok": result["ok"], "skipped": False,
                                              "verdict": verdict, "summary": result["summary"],
                                              "render": result["render"], "sbs": result["sbs"], "walk": result["walk"]}
            warn = [m for m in (edge.get("messages") or []) if m] + ([edge["dem"]] if edge.get("dem") else [])
            if warn:
                # warn mode: unexplained lines and a missing roof step are recorded, not a verdict
                report["buildings"][row["id"]]["edge_warn"] = warn[:9]
            reaudit.write_report(report_path, report)
            reaudit.write_resend_queue(Path(self.cfg["_wiki"]) / "reaudit_queue.md", report, ratio)
            self._mark_queue(row, verdict)
            self._reaudit_at[row["id"]] = time.time()
            if verdict == "infra_error":                    # the judge model did not load: retry next run
                self._skip["reaudit"].add(row["id"])
            self._say(f"reaudit:{row['id']}:{result['summary']}",
                      f"judge gpu: reaudit {row['id']} -> {result['summary']}")
            return "reaudit"
        self._say("reaudit-idle", "judge gpu: reaudit idle: no saved building left to judge this run")
        return None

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
            self._say(f"reaudit-exc:{bdir.name}", f"judge gpu: reaudit {bdir.name} gate error: {exc}")
            return {"ok": False, "error": f"reaudit gate error: {exc}", "summary": f"reaudit gate error: {exc}",
                    "frames": [], "fails": 0, "total": 0}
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
                existing = reaudit.render_walk(blender, newest_blend.pick(blends), cams, dest)
            except Exception as exc:  # noqa: BLE001
                return None, f"24-view render failed: {exc}"
        ratio = self._ratio()
        try:
            judged = reaudit.judge_walk_sheets(self.opt["url"], existing, self.opt["model"], ratio,
                                              self.opt["timeout"], self.opt["slot_dir"], self.opt["seed"])
        except vlm_slot.Preempted:
            return "yield", ""
        return judged, "reused" if reused else "rendered"

    def _mark_queue(self, row, verdict):
        """Only a judge_fail demotes, and only a pass promotes back. infra, infra_error and skip leave the cell alone."""
        if verdict not in ("pass", "judge_fail") or _claimed(self._bdir(row)):
            return
        status = row.get("status") or ""
        upper = status.upper()
        if upper.startswith(("RUNNING", "PASS2")):
            return
        if verdict == "judge_fail" and (upper.startswith("DONE") or upper.startswith(reaudit.REAUDIT_MARK)):
            self.queue.set_status(row["id"], "NEEDS_REVIEW reaudit")
        elif verdict == "pass" and upper.startswith(reaudit.REAUDIT_MARK):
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
            loop._say(f"loop-exc:{exc}", f"judge gpu: {exc}")
            kind = "backoff"
        if kind == "yield":
            loop.idle_streak = 0
            loop.stop.wait(0.05)
        elif kind == "backoff":
            loop.stop.wait(min(30.0, loop.backoff))
            loop.backoff = min(30.0, max(1.0, loop.backoff) * 2)
        elif kind == "idle":
            loop.idle_streak += 1
            loop.stop.wait(idle_wait(loop.idle_streak))
        else:
            loop.idle_streak = 0
            loop.backoff = 1.0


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
