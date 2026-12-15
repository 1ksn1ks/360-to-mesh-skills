#!/usr/bin/env python3
"""Judge-card loop: opening grid, worker order, slot priority, re-audit. Synthetic data only.

    python tests/test_judge_gpu.py
"""
import json
import os
import select
import signal
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".claude" / "skills" / "360-build-factory" / "scripts"
GRID = ROOT / ".claude" / "skills" / "360-metric-grid" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(GRID))
import facade_grid as fg  # noqa: E402
import facade_scout as fs  # noqa: E402
import factory_runner as fr  # noqa: E402
import judge_gpu as jg  # noqa: E402
import photo_tag as pt  # noqa: E402
import reaudit  # noqa: E402
import vlm_slot  # noqa: E402
from frame import project  # noqa: E402


def _ok(cond, msg):
    if not cond:
        raise AssertionError(msg)


# ----------------------------------------------------------------------------- geometry
def _wall():
    return {"origin": [0, 0, 0], "u": [1, 0, 0], "v": [0, 0, 1], "width": 10.0, "height": 4.0}


def _cam(x, y, z, width=800, height=600):
    # looks along +Y. Wall normal is -Y, so the camera sits on the face side.
    c2w = np.eye(4)
    c2w[:3, :3] = np.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], float)
    c2w[:3, 3] = (x, y, z)
    return {"name": "c", "file": "c.jpg", "width": width, "height": height,
            "fx": 700.0, "fy": 700.0, "cx": width / 2.0, "cy": height / 2.0, "c2w": c2w}


def _percent_of(frame, world_corners):
    uv, z = project(frame, world_corners)
    _ok(float(z.min()) > 0, z)
    w, h = frame["width"], frame["height"]
    return [float(uv[:, 0].min()) / w * 100, float(uv[:, 1].min()) / h * 100,
            float(uv[:, 0].max()) / w * 100, float(uv[:, 1].max()) / h * 100]


def test_box_roundtrip_on_wall():
    wall = _wall()
    frame = _cam(5, -8, 2)
    # bottom-left (2, 1), size 1.2 x 1.4 on the wall y=0
    corners = [[2, 0, 1], [3.2, 0, 1], [3.2, 0, 2.4], [2, 0, 2.4]]
    hit = fg.box_on_wall(frame, _percent_of(frame, corners), wall)
    _ok(hit is not None, "box missed the wall")
    _ok(abs(hit["u"] - 2) < 0.03 and abs(hit["v"] - 1) < 0.03, hit)
    _ok(abs(hit["width"] - 1.2) < 0.03 and abs(hit["height"] - 1.4) < 0.03, hit)


def test_multiview_snap_one_size_per_type():
    wall = _wall()
    cams = [_cam(5, -8, 2), _cam(4.2, -6.5, 1.7)]
    windows = [([2, 0, 1], [3.0, 0, 2.2]), ([5, 0, 1.05], [6.0, 0, 2.25])]  # same row, two columns
    door = ([8, 0, 0.05], [8.9, 0, 2.1])
    dets = {}
    for i, frame in enumerate(cams):
        rows = []
        for (a, b) in windows:
            corners = [[a[0], 0, a[2]], [b[0], 0, a[2]], [b[0], 0, b[2]], [a[0], 0, b[2]]]
            rows.append({"type": "window", "box": _percent_of(frame, corners), "confidence": 0.9 - 0.1 * i})
        corners = [[door[0][0], 0, door[0][2]], [door[1][0], 0, door[0][2]],
                   [door[1][0], 0, door[1][2]], [door[0][0], 0, door[1][2]]]
        rows.append({"type": "door", "box": _percent_of(frame, corners), "confidence": 0.8})
        dets[f"c{i}.jpg"] = rows
    frames = {f"c{i}": dict(frame, file=f"c{i}.jpg", name=f"c{i}") for i, frame in enumerate(cams)}
    openings, facade = fg.build(dets, frames, {"south": wall})
    wins = [o for o in openings["openings"] if o["type"] == "window"]
    doors = [o for o in openings["openings"] if o["type"] == "door"]
    _ok(len(wins) == 2 and len(doors) == 1, openings["openings"])
    _ok(wins[0]["width"] == wins[1]["width"] and wins[0]["height"] == wins[1]["height"], wins)
    _ok(abs(wins[0]["v"] - wins[1]["v"]) < 1e-6, wins)          # one row
    _ok(abs(wins[0]["width"] - 1.0) < 0.08, wins)
    _ok(doors[0]["part"] == "door" and abs(doors[0]["height"] - 2.05) < 0.15, doors)
    _ok(doors[0]["width"] != wins[0]["width"], "a door must not take the window piece size")
    _ok(facade["walls"]["south"]["cols_u"] == [2.5, 5.5, 8.45] or len(facade["walls"]["south"]["cols_u"]) == 3,
        facade["walls"]["south"])
    _ok(all(o["views"] == 2 for o in wins), wins)


def test_existing_openings_kept():
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        (out / "openings.json").write_text('{"openings":[{"id":"keep"}]}', encoding="utf-8")
        written = fg.write_pair(out, {"openings": []}, {"walls": {}}, force=False)
        _ok(written == [str(out / "facade.json")], written)
        _ok("keep" in (out / "openings.json").read_text(encoding="utf-8"), "overwrote openings.json")
        written = fg.write_pair(out, {"openings": []}, {"walls": {}}, force=True)
        _ok(any(p.endswith("openings.json") for p in written), written)


def test_parse_openings_and_prefix_filter():
    text = '```json\n{"openings":[{"type":"windows","box":[10,20,30,50],"confidence":0.8},{"type":"vent","box":[1,1,2,2],"confidence":0.1}]}\n```'
    rows = fs.parse_openings(text)
    _ok(len(rows) == 1 and rows[0]["type"] == "window" and rows[0]["box"][0] == 10, rows)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        img = root / "f0001.jpg"
        Image.new("RGB", (32, 24), (10, 20, 30)).save(img)   # no EXIF
        other = root / "f0009.jpg"
        Image.new("RGB", (32, 24), (1, 2, 3)).save(other)
        frames = {"frames": [
            {"name": "f0001", "file": "f0001.jpg", "width": 32, "height": 24, "fx": 20, "fy": 20, "cx": 16, "cy": 12,
             "c2w": np.eye(4).tolist()},
            {"name": "f0009", "file": "f0009.jpg", "width": 32, "height": 24, "fx": 20, "fy": 20, "cx": 16, "cy": 12,
             "c2w": np.eye(4).tolist()},
        ]}
        (root / "frames.json").write_text(json.dumps(frames), encoding="utf-8")
        index = {"f0001.jpg": {"b01/walls": [1, 2, 3, 4]}, "f0009.jpg": {"b02/walls": [1, 2, 3, 4]}}
        (root / "photo_index.json").write_text(json.dumps(index), encoding="utf-8")
        got = fs.frames_for_building("b01", root / "frames.json", root / "photo_index.json")
        _ok([r["key"] for r in got] == ["f0001.jpg"], got)


# ----------------------------------------------------------------------------- queue order
def _queue(tmp, body):
    wiki = Path(tmp) / "wiki"
    wiki.mkdir(exist_ok=True)
    path = wiki / "index.md"
    path.write_text(body, encoding="utf-8")
    return wiki, path


def test_worker_order_nearest_next():
    with tempfile.TemporaryDirectory() as tmp:
        wiki, path = _queue(tmp, """
| id | quality | photos | status |
|----|---------|--------|--------|
| b02 | sharp | 3 | todo |
| b01 | sharp | 4 | IN PROGRESS |
| b07 | sharp | 2 | RUNNING (crashed) |
| b03 | sharp | 2 | DONE |
| b04 | sharp | 0 | todo |
| b05 | sharp | 2 | SKIP far |
| b06 | sharp | 2 | NEEDS_REVIEW reaudit |
| b08 | sharp | 2 | NEEDS_REVIEW reaudit |
""")
        (wiki / "b06").mkdir()
        (wiki / "b08").mkdir()
        logs = Path(tmp) / "logs"
        reaudit.write_report(logs / "reaudit_report.json", {"buildings": {
            "b06": {"ok": False, "verdict": "judge_fail", "summary": "walk: floating roof"},
            "b08": {"ok": None, "verdict": "infra", "summary": "judge unreachable"}}})
        cfg = {"_wiki": wiki, "_logs": logs, "locked_ids": []}
        rows = fr.Queue(path).rows()
        order = [r["id"] for r in fr.order_candidates(rows, cfg, {"sharp"}, set(), False, None)]
        _ok(order == ["b01", "b07", "b02"], order)
        # b03 has no folder, so pass2 does not gate-check it. b06 is the reaudit resend (a judge FAIL);
        # b08 has only an infra result, so it is never sent back to the builders.
        again = [r["id"] for r in fr.order_candidates(fr.Queue(path).rows(), cfg, {"sharp"}, set(), True, None)]
        _ok(again == ["b06"], again)
        _ok(again[0] and fr.order_candidates(fr.Queue(path).rows(), cfg, {"sharp"}, set(), True, None)[0]["gate_before"]["missing"],
            "reaudit row needs a resend reason")


def test_reaudit_oldest_first():
    with tempfile.TemporaryDirectory() as tmp:
        wiki, path = _queue(tmp, """
| id | quality | photos | status |
|----|---------|--------|--------|
| bnew | sharp | 2 | DONE |
| bold | sharp | 2 | DONE |
| brun | sharp | 2 | RUNNING |
""")
        cfg = {"_wiki": wiki, "locked_ids": []}
        for bid, age in (("bnew", 10), ("bold", 1000), ("brun", 5000)):
            d = wiki / bid
            d.mkdir()
            blend = d / f"{bid}.blend"
            blend.write_bytes(b"BLENDER-fake")
            os.utime(blend, (time.time() - age, time.time() - age))
        rows = fr.Queue(path).rows()
        order = [r["id"] for r in jg.saved_rows(cfg, rows)]
        _ok(order == ["bold", "bnew"], order)                   # RUNNING is not re-audited; oldest save first


def test_tiers_can_be_disabled_and_judge_yields():
    with tempfile.TemporaryDirectory() as tmp:
        wiki, path = _queue(tmp, """
| id | quality | photos | status |
|----|---------|--------|--------|
| b01 | sharp | 2 | todo |
""")
        cfg = {"_wiki": wiki, "_root": tmp, "_logs": str(Path(tmp) / "logs"), "locked_ids": [],
               "gate": {"visual_judge_url": "http://127.0.0.1:9/v1/chat/completions"},
               "judge_gpu": {"enabled": True, "scout": False, "photo_tag": False, "reaudit": False},
               "_workers": [{"qualities": ["sharp"]}]}
        opt = jg.settings(cfg)
        _ok(opt["enabled"] and not opt["scout"] and opt["url"].startswith("http://127.0.0.1:9"), opt)
        loop = jg.Loop(cfg, fr.Queue(path), None, None)
        loop.opt["slot_dir"] = ""
        _ok(loop.step() == "idle", "disabled tiers must not call the endpoint")
        slot = Path(tmp) / "slot"
        (slot / "tickets").mkdir(parents=True)
        (slot / "tickets" / "ticket.json").write_text(json.dumps(
            {"priority": 0, "pid": os.getpid(), "host": vlm_slot._hostname(), "token": "judge"}), encoding="utf-8")
        loop.opt.update(scout=True, slot_dir=str(slot))
        _ok(loop.step() == "yield", "a waiting judge ticket must stop scout before any request")


# ----------------------------------------------------------------------------- slot: judge cuts off an in-flight scout
class _Slow(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        self.rfile.read(n)
        self.server.started.append(time.time())
        self.server.n = getattr(self.server, "n", 0) + 1
        if self.server.n == 1:                              # the scout: block until the client drops
            for _ in range(80):
                time.sleep(0.05)
                try:
                    ready, _, _ = select.select([self.connection], [], [], 0)
                    if ready:
                        peek = self.connection.recv(1, socket.MSG_PEEK)
                        if peek == b"":
                            self.server.aborted += 1
                            return
                except OSError:
                    self.server.aborted += 1
                    return
        body = b'{"choices":[{"message":{"content":"{}"}}]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_judge_preempts_inflight_scout():
    srv = HTTPServer(("127.0.0.1", 0), _Slow)
    srv.started, srv.aborted = [], 0
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
    body = b'{"model":"qa-judge"}'
    headers = {"Content-Type": "application/json", "Content-Length": str(len(body))}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            outcome = []

            def scout():
                try:
                    vlm_slot.post(tmp, vlm_slot.SCOUT, url, body, headers, 8)
                    outcome.append("finished")
                except vlm_slot.Preempted:
                    outcome.append("preempted")
                except Exception as exc:  # noqa: BLE001
                    outcome.append(type(exc).__name__ + " " + str(exc)[:200])

            threading.Thread(target=scout, daemon=True).start()
            for _ in range(50):
                if srv.started:
                    break
                time.sleep(0.05)
            _ok(bool(srv.started), "scout request never reached the server")
            t0 = time.time()
            raw = vlm_slot.post(tmp, vlm_slot.JUDGE, url, body, headers, 8)
            elapsed = time.time() - t0
            for _ in range(40):
                if outcome:
                    break
                time.sleep(0.05)
            _ok(outcome == ["preempted"], outcome)
            _ok(elapsed < 1.5, f"judge waited {elapsed:.2f}s behind scout")
            _ok(b"choices" in raw, raw[:80])
            _ok(srv.aborted >= 1, "server did not see the scout disconnect")
    finally:
        srv.shutdown()


# ----------------------------------------------------------------------------- scout writes derived files only
class _ScoutHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(n).decode("utf-8")
        self.server.bodies.append(raw)
        reply = json.dumps({"openings": [{"type": "door", "box": [10, 20, 18, 70], "confidence": 0.91}]})
        body = json.dumps({"choices": [{"message": {"content": reply}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_scout_one_original_frame_not_raw():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _ScoutHandler)
    srv.bodies = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions"
    try:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "raw").mkdir()
            bdir = root / "wiki" / "b01"
            (bdir / "scripts").mkdir(parents=True)
            img = root / "shot.jpg"
            Image.new("RGB", (40, 30), (8, 8, 8)).save(img)
            secret = "BUILDER-EXCUSE-should-not-be-sent"
            (bdir / "HANDOFF.md").write_text(secret, encoding="utf-8")
            try:
                openings = fs.scout_frame(url, "qa-judge", img, 10, slot_dir="")
            except Exception as exc:  # noqa: BLE001
                raise AssertionError(f"scout request failed: {exc}")
            _ok(openings and openings[0]["type"] == "door", openings)
            _ok(len(srv.bodies) == 1, len(srv.bodies))
            _ok(secret not in srv.bodies[0] and "HANDOFF" not in srv.bodies[0], "builder text reached the model")
            _ok("left, top, right, bottom" in srv.bodies[0], "scout prompt missing")
            _ok(srv.bodies[0].count('"type": "image_url"') == 1, "more than one image")
            dets = bdir / "scripts" / "opening_dets.json"
            fs.record_frame(dets, "b01", "shot.jpg", openings, None)
            try:
                fs.record_frame(root / "raw" / "opening_dets.json", "b01", "shot.jpg", openings, None)
                raise AssertionError("wrote under raw/")
            except RuntimeError as exc:
                _ok("raw" in str(exc), exc)
    finally:
        srv.shutdown()


def test_walk_rig_is_24_and_resend_mark():
    ext = reaudit.walk_cameras("exterior", [0, 0, 0], 12, 6)
    inn = reaudit.walk_cameras("interior", [0, 0, 0], 4, 3)
    _ok(len(ext) == 24 and len({c["name"] for c in ext}) == 24, len(ext))
    _ok(len(inn) == 24 and all(c["name"].startswith("room_") for c in inn), [c["name"] for c in inn])
    _ok("room_ceiling" not in {c["name"] for c in inn}, inn)
    with tempfile.TemporaryDirectory() as tmp:
        wiki = Path(tmp) / "wiki"
        bdir = wiki / "b01"
        bdir.mkdir(parents=True)
        queue_path = wiki / "index.md"
        queue_path.write_text("| id | photos | status |\n|----|--------|--------|\n| b01 | 2 | DONE |\n", encoding="utf-8")
        cfg = {"_wiki": wiki, "_logs": str(Path(tmp) / "logs"), "locked_ids": []}
        q = fr.Queue(queue_path)
        loop = jg.Loop(cfg, q, {"sharp"}, None)
        for kind in ("infra", "skip", None):
            loop._mark_queue(q.rows()[0], kind)
            _ok("| DONE |" in queue_path.read_text(encoding="utf-8"), (kind, queue_path.read_text(encoding="utf-8")))
        row = q.rows()[0]
        loop._mark_queue(row, "judge_fail")
        text = queue_path.read_text(encoding="utf-8")
        _ok("NEEDS_REVIEW reaudit" in text, text)
        row2 = q.rows()[0]
        loop._mark_queue(row2, "infra")
        _ok("NEEDS_REVIEW reaudit" in queue_path.read_text(encoding="utf-8"), "infra must not promote either")
        loop._mark_queue(q.rows()[0], "pass")
        _ok("DONE" in queue_path.read_text(encoding="utf-8") and "reaudit" not in queue_path.read_text(encoding="utf-8").split("b01")[-1],
            queue_path.read_text(encoding="utf-8"))


def _frames(*spec):
    return [{"frame": f"f{i}", "ok": ok, "reason": why} for i, (ok, why) in enumerate(spec)]


def test_reaudit_verdict_kinds():
    r = 0.34
    fail2 = {"ok": False, "error": None, "max_fail_ratio": r,
             "frames": _frames((False, "roof is grey, photo red"), (False, "misaligned: offset"), (True, ""), (True, ""))}
    _ok(reaudit.set_verdict(fail2, r) == "judge_fail", fail2)
    sanity = {"ok": False, "error": None,
              "frames": _frames((False, "building covers 0.0% of the frame (< 4%: speck or empty render)"),
                                (False, "building covers 1.8% of the frame (< 4%: speck or empty render)"), (True, ""))}
    _ok(reaudit.set_verdict(sanity, r) == "infra", "sanity-only fails are not a judge verdict")
    errors = {"ok": False, "error": None, "frames": _frames((False, "judge error: HTTP 500"),
                                                             (False, "no PASS/FAIL verdict in the reply ({})"), (True, ""))}
    _ok(reaudit.set_verdict(errors, r) == "infra", "broken replies are not a judge verdict")
    mixed = {"ok": False, "error": None, "frames": _frames((False, "judge error: timeout"), (False, "walls hole"), (True, ""))}
    _ok(reaudit.set_verdict(mixed, r) == "infra", "1 real FAIL of 3 stays under 0.34")
    unreachable = {"ok": False, "error": "unreachable: refused", "frames": []}
    _ok(reaudit.set_verdict(unreachable, r) == "infra", unreachable)
    # the old (pre-skip) report entry for a building with no outline-fit metrics
    legacy = {"ok": False, "summary": "visual judge: no outline-fit metrics for e01",
              "sbs": {"ok": False, "error": "no outline-fit metrics for e01 (looked under work/)", "frames": []},
              "walk": {"ok": True, "frames": _frames((True, ""), (True, ""))}}
    _ok(reaudit.verdict_of(legacy, r) == "infra", legacy)
    gate_exc = {"ok": False, "summary": "reaudit gate error: boom", "fails": 1, "total": 1}
    _ok(reaudit.verdict_of({"ok": False, "sbs": gate_exc, "walk": None}, r) == "infra", "gate exception is infra")
    _ok(reaudit.verdict_of({"ok": False, "sbs": fail2, "walk": None}, r) == "judge_fail", "real fail")
    _ok(reaudit.verdict_of({"ok": None, "skipped": True}, r) == "skip", "skip")
    _ok(reaudit.verdict_of({"ok": True}, r) == "pass", "pass")
    # a judge model that did not load (docs/research/model-load-infra-error.md): infra_error, never a demotion;
    # a real judge FAIL in the other judged set still counts
    not_loaded = {"ok": False, "error": "unreachable: HTTP 503 from the judge: Loading model", "frames": [],
                  "infra_error": "visual judge model not available (HTTP 503 from the judge: Loading model)"}
    _ok(reaudit.set_verdict(not_loaded, r) == "infra_error", not_loaded)
    _ok(reaudit.verdict_of({"ok": False, "sbs": not_loaded, "walk": None}, r) == "infra_error", "not loaded")
    _ok(reaudit.verdict_of({"ok": False, "sbs": not_loaded, "walk": fail2}, r) == "judge_fail", "real fail wins")
    with tempfile.TemporaryDirectory() as tmp:
        q = Path(tmp) / "reaudit_queue.md"
        reaudit.write_resend_queue(q, {"buildings": {"e01": {"verdict": "infra_error", "summary": "model did not load"}}})
        _ok("| e01 |  | INFRA_ERROR | model did not load |" in q.read_text(encoding="utf-8"), q.read_text())


def test_restore_unverdicted_rows():
    with tempfile.TemporaryDirectory() as tmp:
        wiki, path = _queue(tmp, """
| id | quality | photos | status |
|----|---------|--------|--------|
| a1 | sharp | 2 | NEEDS_REVIEW reaudit |
| a2 | sharp | 2 | NEEDS_REVIEW reaudit |
| a3 | sharp | 2 | NEEDS_REVIEW reaudit |
| a4 | sharp | 2 | NEEDS_REVIEW needs-human (W0, 40m) |
| a5 | sharp | 2 | DONE |
""")
        logs = Path(tmp) / "factory_logs"
        report = logs / "reaudit_report.json"
        legacy = {"ok": False, "summary": "visual judge: no outline-fit metrics for a1",
                  "sbs": {"ok": False, "error": "no outline-fit metrics for a1", "frames": []}, "walk": None}
        real = {"ok": False, "verdict": "judge_fail", "summary": "walk: hole in roof"}
        reaudit.write_report(report, {"buildings": {"a1": legacy, "a2": real}})
        q = fr.Queue(path)
        before = path.read_text(encoding="utf-8")
        dry = reaudit.restore_unverdicted(q, report, 0.34, dry=True)
        _ok(sorted(b for b, _ in dry) == ["a1", "a3"], dry)
        _ok(path.read_text(encoding="utf-8") == before, "dry run must not write")
        cfg_path = Path(tmp) / "factory.config.json"
        cfg_path.write_text("{}", encoding="utf-8")
        _ok(fr.main(["--config", str(cfg_path), "--restore-reaudit"]) == 0, "restore exit code")
        st = {r["id"]: r["status"] for r in q.rows()}
        _ok(st["a1"] == "DONE" and st["a3"] == "DONE", st)
        _ok(st["a2"] == "NEEDS_REVIEW reaudit", st)
        _ok(st["a4"].startswith("NEEDS_REVIEW needs-human") and st["a5"] == "DONE", st)
        cfg = {"_wiki": wiki, "_logs": logs, "locked_ids": []}
        for bid in ("a1", "a2", "a3"):
            (wiki / bid).mkdir()
        orig = fr.gate_check
        fr.gate_check = lambda cfg, bdir: {"ok": True, "missing": []}
        try:
            again = [r["id"] for r in fr.order_candidates(q.rows(), cfg, {"sharp"}, set(), True, None)]
        finally:
            fr.gate_check = orig
        _ok(again == ["a2"], again)


def test_resend_table_and_best_frames_names():
    with tempfile.TemporaryDirectory() as tmp:
        report = {"buildings": {"b01": {"ok": False, "audited_at": "t", "summary": "walk sheet floating"},
                                "b02": {"ok": True, "audited_at": "t", "summary": "ok"}}}
        path = Path(tmp) / "reaudit_queue.md"
        reaudit.write_resend_queue(path, report)
        text = path.read_text(encoding="utf-8")
        _ok("| b01 |" in text and "b02" not in text, text)
        best = Path(tmp) / "best.json"
        best.write_text(json.dumps({"parts": {"wall": [{"frame": "f0001", "file": "f0001.jpg"}]}}), encoding="utf-8")
        names = pt.listed_frames(best)
        _ok("f0001" in names and "f0001.jpg" in names, names)


def _loop(tmp, body, **gpu):
    wiki, path = _queue(tmp, body)
    block = {"enabled": True, "url": "http://127.0.0.1:9/v1/chat/completions"}
    block.update(gpu)
    cfg = {"_wiki": wiki, "_root": tmp, "_logs": str(Path(tmp) / "logs"), "locked_ids": [],
           "gate": {}, "judge_gpu": block, "_workers": [{"qualities": ["sharp"]}]}
    lines = []
    return jg.Loop(cfg, fr.Queue(path), None, None, log=lines.append), lines, wiki, path


def test_reaudit_without_camera_is_no_edge_overlay():
    """No outline-fit model is missing evidence (infra): recorded, never a demotion or a rebuild."""
    with tempfile.TemporaryDirectory() as tmp:
        wiki = Path(tmp) / "wiki"
        bdir = wiki / "e01"
        bdir.mkdir(parents=True)
        (bdir / "e01.blend").write_bytes(b"BLENDER")
        (wiki / "index.md").write_text(
            "| id | quality | photos | status |\n|----|---------|--------|--------|\n| e01 | sharp | 2 | DONE |\n",
            encoding="utf-8")
        loop, lines, wiki, path = _loop(tmp, (wiki / "index.md").read_text(), scout=False, photo_tag=False, reaudit=True)
        loop._skip_tier("reaudit", "e01", "recorded skip")
        _ok("NEEDS_REVIEW" not in path.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))
        _ok("| SKIP |" in (wiki / "reaudit_queue.md").read_text(encoding="utf-8"), "skip should be recorded")
        loop._skip["reaudit"].clear()
        calls = []
        import visual_judge
        real = visual_judge.judge_building
        visual_judge.judge_building = lambda *a, **k: calls.append(1) or {"ok": False, "summary": "should not run"}
        try:
            kinds = [loop.step() for _ in range(4)]
        finally:
            visual_judge.judge_building = real
        text = "\n".join(lines)
        _ok(calls == [], calls)
        _ok(text.count("no edge overlay") >= 1, text)
        _ok(kinds[0] == "reaudit" and all(k == "idle" for k in kinds[1:]), kinds)
        queue = (wiki / "reaudit_queue.md").read_text(encoding="utf-8")
        _ok("| e01 |" in queue and "| INFRA |" in queue and "| FAIL |" not in queue, queue)
        _ok("NEEDS_REVIEW" not in path.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))
        orig = fr.gate_check
        fr.gate_check = lambda cfg, bdir: {"ok": True, "missing": []}
        try:
            again = [r["id"] for r in fr.order_candidates(fr.Queue(path).rows(), loop.cfg, {"sharp"}, set(), True, None)]
        finally:
            fr.gate_check = orig
        _ok("e01" not in again, "infra must not be resent by --pass2")


def _fit_building(tmp, status="DONE"):
    """A saved building with an outline-fit model file and a scene frames.json (contents are not read)."""
    wiki = Path(tmp) / "wiki"
    bdir = wiki / "e01"
    (bdir / "scripts" / "planefit").mkdir(parents=True)
    (bdir / "scripts" / "planefit" / "model.py").write_text("# model\n", encoding="utf-8")
    (bdir / "e01.blend").write_bytes(b"BLENDER")
    (Path(tmp) / "raw").mkdir()
    (Path(tmp) / "raw" / "frames.json").write_text("{}", encoding="utf-8")
    body = ("| id | quality | photos | status |\n|----|---------|--------|--------|\n"
            f"| e01 | sharp | 2 | {status} |\n")
    return body


def _with_audit(report, fn):
    scripts = Path(jg.__file__).resolve().parents[2] / "360-outline-fit" / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    import line_edges
    real = line_edges.audit_building
    line_edges.audit_building = report if callable(report) else (lambda *a, **k: dict(report))
    try:
        return fn()
    finally:
        line_edges.audit_building = real


def test_reaudit_missing_overlay_with_a_model_is_a_judge_fail():
    """Model and cameras exist but a view has no overlay: the owner's hard error, so the row is demoted."""
    with tempfile.TemporaryDirectory() as tmp:
        loop, lines, wiki, path = _loop(tmp, _fit_building(tmp), scout=False, photo_tag=False, reaudit=True)
        kind = _with_audit({"overlay_ok": False, "lines_ok": False, "messages": ["no edge overlay"],
                            "dem": None, "mode": "warn"}, loop.step)
        _ok(kind == "reaudit", kind)
        _ok("| FAIL |" in (wiki / "reaudit_queue.md").read_text(encoding="utf-8"), "missing overlay should FAIL")
        _ok("NEEDS_REVIEW reaudit" in path.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))


def test_reaudit_line_edges_crash_is_infra():
    with tempfile.TemporaryDirectory() as tmp:
        loop, lines, wiki, path = _loop(tmp, _fit_building(tmp), scout=False, photo_tag=False, reaudit=True)

        def boom(*a, **k):
            raise ValueError("bad model")
        _ok(_with_audit(boom, loop.step) == "reaudit", "crash should be recorded")
        _ok("| INFRA |" in (wiki / "reaudit_queue.md").read_text(encoding="utf-8"), "crash should be INFRA")
        _ok("NEEDS_REVIEW" not in path.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))


def test_reaudit_overlay_alone_does_not_promote():
    """No metrics to judge: a drawn overlay is a skip, so a NEEDS_REVIEW REAUDIT row is not set to DONE."""
    with tempfile.TemporaryDirectory() as tmp:
        loop, lines, wiki, path = _loop(tmp, _fit_building(tmp, "NEEDS_REVIEW REAUDIT"),
                                        scout=False, photo_tag=False, reaudit=True)
        _with_audit({"overlay_ok": True, "lines_ok": False, "messages": ["unexplained line"],
                     "dem": "roof step 0.8 m missing", "mode": "warn"}, loop.step)
        text = path.read_text(encoding="utf-8")
        _ok("NEEDS_REVIEW REAUDIT" in text and "| DONE |" not in text, text)
        report = json.loads((Path(loop.cfg["_logs"]) / "reaudit_report.json").read_text(encoding="utf-8"))
        _ok(report["buildings"]["e01"]["verdict"] == "skip", report)


def test_building_frames_json_is_found_and_missing_is_logged_once():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bdir = root / "wiki" / "b01"
        bdir.mkdir(parents=True)
        Image.new("RGB", (8, 8), (1, 2, 3)).save(bdir / "shot.jpg")
        (bdir / "frames.json").write_text(json.dumps({"frames": [{
            "name": "shot", "file": str(bdir / "shot.jpg"), "width": 8, "height": 8,
            "fx": 4, "fy": 4, "cx": 4, "cy": 4, "c2w": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 1], [0, 0, 0, 1]]}]}),
            encoding="utf-8")
        found, stats, _tried = jg.first_usable_frames(jg.frame_candidates(root, bdir, ""))
        _ok(found == bdir / "frames.json" and stats["poses"] == 1, (found, stats))
        _ok(jg.first_usable_frames(jg.frame_candidates(root, None, ""))[0] is None, "scene-level file should be absent")
        (root / "wiki" / "index.md").write_text(
            "| id | quality | photos | status |\n|----|---------|--------|--------|\n| b01 | sharp | 1 | todo |\n",
            encoding="utf-8")
        loop, lines, _wiki, _path = _loop(tmp, (root / "wiki" / "index.md").read_text(), scout=True, photo_tag=False, reaudit=False)
        kinds = [loop.step() for _ in range(4)]
        text = "\n".join(lines)
        _ok("no scene-level frames.json" in text, text)
        _ok(text.count("unreachable") == 1, text)          # the building file was found; the endpoint is down, once
        _ok("skip b01: no frames.json" not in text, text)
        _ok(kinds[0] == "backoff" and all(k == "backoff" for k in kinds), kinds)
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "wiki").mkdir()
        (Path(tmp) / "wiki" / "index.md").write_text(
            "| id | quality | photos | status |\n|----|---------|--------|--------|\n| b01 | sharp | 1 | todo |\n",
            encoding="utf-8")
        (Path(tmp) / "wiki" / "b01").mkdir()
        loop, lines, _w, _p = _loop(tmp, (Path(tmp) / "wiki" / "index.md").read_text(), scout=True, photo_tag=True, reaudit=False)
        kinds = [loop.step() for _ in range(5)]
        text = "\n".join(lines)
        _ok(text.count("no frames.json with camera poses") == 2, text)   # scout and photo, each once
        _ok(all(k == "idle" for k in kinds), kinds)
        _ok(jg.idle_wait(1) < jg.idle_wait(3) < jg.idle_wait(8) == 30.0, (jg.idle_wait(1), jg.idle_wait(8)))


def test_sighup_is_ignored():
    if not hasattr(signal, "SIGHUP"):
        return
    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}

    def handler(signum, frame):
        return None

    try:
        fr.install_stop_signals(handler)
        _ok(signal.getsignal(signal.SIGHUP) == signal.SIG_IGN, signal.getsignal(signal.SIGHUP))
        _ok(signal.getsignal(signal.SIGINT) is handler, "SIGINT should stop the runner")
        _ok(signal.getsignal(signal.SIGTERM) is handler, "SIGTERM should stop the runner")
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)


def test_gate_cmd_gains_slot_only_when_enabled():
    cfg = {"min_blends": 3, "min_qa_images": 12, "_queue": "q.md", "_vlm_slot": "",
           "gate": {"visual_judge_url": "http://127.0.0.1:9/v1/chat/completions", "visual_judge_model": "qa-judge",
                    "visual_judge_mode": "block"}}
    cmd = fr.gate_cmd(cfg, "wiki/b01")
    _ok("--vlm-slot-dir" not in cmd and "--visual-judge-url" in cmd, cmd)
    _ok("--visual-judge-max-fail-ratio" not in cmd, cmd)
    cfg["_vlm_slot"] = "/tmp/slot"
    cmd = fr.gate_cmd(cfg, "wiki/b01")
    _ok('--vlm-slot-dir "/tmp/slot"' in cmd, cmd)
    _ok("--visual-judge-max-fail-ratio" not in cmd, cmd)    # unset ratio must stay the gate's own default


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    fails = 0
    for t in tests:
        try:
            t()
            print(f"  ok    {t.__name__}", flush=True)
        except Exception as exc:  # noqa: BLE001
            fails += 1
            print(f"  FAIL  {t.__name__}: {exc.__class__.__name__}: {str(exc)[:1500]}", flush=True)
    print(f"\n{'FAILED: ' + str(fails) if fails else 'ALL PASSED'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
