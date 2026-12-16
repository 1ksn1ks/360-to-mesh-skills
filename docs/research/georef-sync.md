# Time sync between the extracted frames and the drone's GPS track

Status: implemented on branch `georef-sync` (`--sync auto`, default). CI green at `4d5b66e` (run 205) and `09ae47e` (run 206), all 6 jobs. Not yet confirmed on the real model: the owner's read-only diagnostic and the rerun decide
Fix attempts: 0 (after 2 failed attempts, rewrite section 1 before trying again)

Extends [georef-sparse.md](georef-sparse.md) and [georef-pano.md](georef-pano.md). Those notes made two choices that this note revisits: how each panorama gets its video time, and the 1.58 m bound.

## 1. Root cause

**The failure.** This is the first real run of `georef_sparse.py` from main `2d53e5b`, with `--mode rig --fps count --frames-from <panorama folder>`.
- The model is a `panorama_sfm` rig: 366 of 368 panoramas registered, 12 views each. It looks clean and has no layering.
- The extractor sampled exactly 368 frames evenly over the video length, starting at frame 0.
- There was one DJI SRT. Its span matched the video, so the duration check passed.
- The result was exit 1:
  - scale 25.03 m per unit
  - inliers 120 of 366 (0.33, bound ≥ 0.5)
  - 3D error: inlier median 2.01 m (bound ≤ 1.58), all-frame median 4.61 m, max 12.18 m
  - horizontal error: all-frame median 4.46 m, max 11.76 m
  - vertical error: all-frame median 0.56 m

The pattern: the vertical error is small, the horizontal error is large, and only a third of the panoramas fit.

**What the pattern says.** If a frame is given the wrong video time, its reference sits where the drone was a moment earlier or later. The error then points along the velocity. This flight is almost level: the vertical speed has a median of 0.1 m/s, while the horizontal speed has a median of 8.6 m/s. So a time error shows up almost only horizontally. A similarity cannot absorb it because the error turns with the track. A wrong scale, a wrong datum or a wrong altitude field would hit all three axes, or the vertical axis most.

**Measured on the same flight's telemetry** (11039 cues over 368.3 s, without the model). The track is resampled at the true frame times and at the assumed frame times. One is fitted onto the other with a similarity, and the residuals are compared:

| Assumed frame times | Largest time error | 3D median / max (m) | Horizontal median / max (m) | Vertical median (m) | Within 3 m |
|---|---|---|---|---|---|
| Count, `t_k = k·D/n` (what the run used), when the truth is evenly spread from frame 0 to the last frame | 0.97 s | 3.74 / 13.3 | 3.70 / 12.4 | 0.20 | 0.45 |
| Span, `t_k = k·D/(n−1)` | 0.03 s | 0.06 / 1.3 | 0.05 / 1.2 | 0.01 | 1.00 |
| Constant offset of 0.5 s | 0.50 s | 4.0 / 8.0 | 4.0 | 0.19 | 0.26 |
| Constant offset of 1.0 s | 1.00 s | 8.1 / 16.2 | 8.0 | 0.37 | 0.09 |

Even with no GNSS noise and no SfM noise, the count row reproduces the real run's horizontal median and maximum, its small vertical error, and its low inlier ratio. The real run adds GNSS and SfM noise on top. A constant offset of about 0.5 s gives a similar picture. The diagnostic in section 3 tells the two apart.

**Candidates, with the code that would produce them** (`.claude/skills/360-outline-fit/scripts/georef_sparse.py` at `2d53e5b`):

| # | Candidate | Where | Mechanism | Expected signature |
|---|---|---|---|---|
| A | **Fence-post rate.** An extractor that spreads n frames over the whole video, from frame 0 to the last frame (linspace), steps every `(D − 1/f)/(n − 1)`. Count mode assumes `D/n`, the step of the ffmpeg `fps` filter | `main`, lines 635–642: `rate = n / dur` (line 641). `frame_times`, line 175: `(i - first) / rate + start` | Rate error `1/(n−1)` = 0.27 %. The time error grows linearly from 0 to 0.97 s at the last frame | Best rate factor ≈ 1 + 1/(n−1), best offset ≈ 0. The error grows away from the middle of the flight |
| B | **Constant offset** between the SRT clock and the exported video: a trim, a start delay, a first-frame convention, or a frame-index off-by-one | `frame_times`, line 163: `start = t_lo if t0 is None else float(t0)`. `choose_track`, lines 411–418, checks only the lengths, not the alignment | Every frame is shifted by the same τ | Best offset ≠ 0, best rate factor ≈ 1. The error is uniform along the flight and scales with speed |
| C | **Coarse GPS steps.** If the position updated at 1 Hz, interpolating between steps would lag | `fixes_at`, lines 186–191 | Lag up to one GPS interval | Measured instead: positions change every 0.100 s (median, 90th percentile 0.101 s) on this flight's SRT, so C is out |
| D | **Model drift.** A bent or stretched SfM track | Outside the script | No time model fits | No offset or rate brings the median close to the GNSS level. Residuals are structured by position, not by time |
| E | **Rig mapping.** Wrong reference view, a name-to-index off-by-one, or reordered panoramas | `references`, lines 325–343. `frame_index`, lines 116–128. `frame_span`, lines 367–373 | See Q4 | Names, indices and the number of views per frame printed by the diagnostic |
| F | **Too strict a bound** | `GPS_H_ACC_M`, `GPS_V_ACC_M`, lines 55–56. `evaluate`, line 496 | See Q3 | Not the cause: with no noise at all, A or B alone already gives a 3.7–4 m median |

A and B both say the script trusts one fixed frame-time model and never checks it against the data. The time model is the root cause; which of the two forms this flight shows is for the diagnostic to settle. Whichever it is, the fix has to measure the time alignment, not assume it.

## 2. Prior art

| Source | Licence (read from its LICENSE) | What it does | What we take |
|---|---|---|---|
| Kalibr, camera–IMU calibration (Furgale, Rehder, Siegwart, *Unified temporal and spatial calibration for multi-sensor systems*, IROS 2013) | BSD-style, four clauses with the advertising clause (the file names no licence) | Estimates the time offset between sensors jointly with the spatial calibration. It is on by default ("The temporal calibration is turned on by default and can be disabled using --no-time-calibration") | Estimate the offset jointly with the geometry, never assume it. Keep an off switch |
| evo, trajectory evaluation | GPL-3.0-or-later (idea only, no code) | `evo_traj --t_offset` adds a constant time offset and `--t_max_diff` sets the association tolerance. Then a Sim(3) Umeyama alignment (`--align --correct_scale`) | Associate by time with an offset, then fit a similarity and score its residuals |
| Gyroflow, motion-data sync | GPL-3.0, with two section-7 additional terms (idea only) | Optical-flow motion is compared with gyro motion. "It then adds a sync point with the value (time offset) that makes these two motions overlap". Several sync points are interpolated, and "Sometimes the values will be linearly increasing or decreasing", which is a rate drift | Model offset + linear drift (rate), found by making two motion signals agree |
| telemetry-parser | MIT or Apache-2.0 | Reads DJI telemetry ("DJI (Avata, Avata 2, O3/O4 Air Unit, Action 2/4/5/6/Nano, Neo, Neo2)") | A reader for embedded telemetry if a future DJI 360 export carries none in SRT. Not needed now: the SRT is read by `srt` (MIT) |
| OpenDroneMap `opendm/video/srtparser.py` | AGPL-3.0 (idea only) | `get_gps(timestamp)` interpolates the two GPS points around the frame time. It drops zero coordinates ("Coordinates are reported as zero until the GPS acquires a fix") | Same as our `fixes_at` and `read_srt`. ODM has no offset estimate: it trusts the video time |
| mapillary_tools | BSD-2-Clause | `--interpolation_offset_time N` "adds N seconds to image capture times" | The offset is a known, standard knob. There it is set by hand; we estimate it |
| SciPy `Rotation.align_vectors` | BSD-3-Clause | "The rotation is estimated with Kabsch algorithm". It returns the rotation and the rssd | The rotation of each trial similarity. Scale and translation are closed-form glue (Umeyama 1991) |
| FFmpeg `fps` filter docs | LGPL-2.1+/GPL (program, called) | "round: Timestamp (PTS) rounding method … The default is `near`" | Count mode's step D/n is the `fps` filter's step. A linspace extractor is not |
| Rousseeuw and Van Driessen, *Computing LTS regression for large data sets*, 2006 (FAST-LTS) | Paper | The concentration step: refit on the h smallest residuals, which never raises the objective | One concentration step on the better half makes each trial fit robust to bad panoramas without RANSAC |

**Reinventing check.**
- The rotation fit is SciPy's.
- The final alignment stays COLMAP `model_aligner` with its RANSAC.
- The grid over (offset, rate) is glue. No free tool estimates a video-to-GPS-track offset and rate for SfM output:
  - Kalibr needs an IMU model and B-splines.
  - Gyroflow syncs gyro data to optical flow, not positions.
  - evo takes the offset as an input.
- The new code is the grid, the window bounds and the gates.

## 3. Answers and method

**Q1. Offset and rate between video time and SRT time.**
- A DJI SRT has one cue per video frame. The cue times are on the video timeline. This flight: 11039 cues, 29.97 Hz, `DiffTime` 33 or 34 ms, plus a wall-clock stamp per cue. So the SRT and the recorded clip share their start and rate.
- The 360 export (a stitched `.mp4` from the camera's own file) can still differ:
  - It can be trimmed, but the duration check (`choose_track`, tolerance one extraction interval) bounds a trim to less than 1/R.
  - It can be retimed to another frame rate. That changes nothing as long as the duration is kept, because count and span modes use seconds.
- The extractor's own convention matters as much as the video: linspace versus `fps` (candidate A).
- The standard method is to estimate the offset, and the drift or rate, jointly with the geometry: Kalibr, Gyroflow's interpolated sync points, evo's `--t_offset` with a Sim(3) fit.
- Chosen: a grid over offset τ and rate factor ρ. Each trial gets a similarity fit, scored by a robust residual (method below).

**Q2. What the SRT stores, how often and how precisely.**
- `[latitude: …] [longitude: …]` in degrees with 6 decimals. That is 0.11 m north and 0.08 m east at mid latitudes, well below the GNSS error.
- `rel_alt` is the height above takeoff. `abs_alt` was negative on this flight (−54 m), so it is not usable as a height above sea level. `rel_alt` stays the default.
- The fields are matched by name, not by order, and the misspelling `longtitude` is accepted (`_LAT`, `_LON`, lines 76–77).
- Positions change every 0.100 s: a 10 Hz navigation solution. That is inside the 10 Hz concurrent-GNSS update rate of the u-blox M8 datasheet, so candidate C is out.
- DJI does not document whether the stored position is the raw GNSS fix or the flight controller's fused estimate. Either way it is the drone's own telemetry, the only source allowed.

**Q3. Expected horizontal accuracy and the 1.58 m bound.**
- u-blox MAX-M10S datasheet: position accuracy 1.5 m CEP (CEP, 50 %, 24 hours static, −130 dBm, > 6 SVs).
- u-blox NEO-M8 product summary: 2.5 m CEP.
- DJI's "Hovering accuracy range … with GNSS positioning": ±1.5 m horizontal, ±0.5 m vertical.
- CEP is the median horizontal radius, so a median error can be compared directly with it.
- Most of the GNSS error is a slowly varying bias. The similarity absorbs the common part, so after-fit residuals of a well-timed track sit at or below the CEP.
- So 1.58 m = √(1.5² + 0.5²) on the median inlier error stays, with the M10 CEP as a second source for the horizontal 1.5 m. Section 1 shows the bound is not why this run failed.
- The bound is not widened. A receiver of the M8 class (2.5 m CEP) would justify 2.55 m, but which receiver DJI uses is not published, and both DJI's own figure and the M10 figure say 1.5 m.

**Q4. Rig handling.**
- Reference view. All 12 `panorama_sfm` views share one centre (zero `cam_from_rig` translation, georef-pano.md Q1). Whichever view is the reference, the position is the same. The diagnostic prints the largest view-to-reference offset (`max_view_offset_model_units`), which must be about 0.
- Order. A reference is matched to its time through its own file name (`frame_index` of the panorama name), never through a list position. Reordering cannot shift a time.
- Off-by-one. 1-based names make the first index 1, which is mapped to the track start, so it does no harm. A true one-frame shift would be a constant offset of one interval (candidate B), which the offset search finds.
- Gaps. If the names carry video frame numbers rather than 0..n−1, count mode uses `last − first + 1` and gets the video frame rate, which is correct. The diagnostic prints the first and last names and indices.

**How the diagnostic tells the candidates apart.** It is read-only and goes to the owner in chat; it prints:
- From the video (ffprobe): duration, `r_frame_rate` against `avg_frame_rate`, `nb_frames`, and the spread of the packet time steps (VFR or CFR).
- From the SRT: first and last cue, number of cues, cue rate, GPS update interval, and the first parsed rows.
- Every panorama's time under both models (count and span), and the gap between them.
- For the registered references (from the converted model text that the failed run left in its output folder): the median residual and inlier share for each offset, from −3 s to +3 s, under both models. Then the best (offset, rate) pair, and the residuals per tenth of the flight before and after the fix.

| Outcome | Points to |
|---|---|
| Best rate factor ≈ 1 + 1/(n−1), offset ≈ 0, median residual near the GNSS level | A (span is right) |
| Rate ≈ 1, offset ≠ 0 | B |
| Nothing below about 2 m, with residuals that depend on position, not on time | D, and this note's root cause is wrong |
| Names or view offsets look wrong | E |

**Method (the fix; applied only if the diagnostic supports A or B).**
- Frame times become `t'_i = t_c + τ + ρ·(t_i − t_c)`:
  - `t_i` is the nominal time from the chosen model (count, a number, span or a time map).
  - `t_c` is the middle of the nominal times.
  - τ is the offset at the middle; ρ is the rate factor.
- Windows come from what each mechanism can do, not from this run:
  - τ ∈ ±2h, where h is the nominal frame interval. One interval covers a frame-index off-by-one. Another covers the trim that the duration check allows (< 1/R). The `fps` filter's nearest-frame rounding (half a video frame) is far below h.
  - ρ ∈ 1 ± 2/(m−1), where m is the number of extracted frames. The count-to-linspace ambiguity is exactly 1/(m−1); doubling it keeps that value inside the window, with room on both sides to tell an inner minimum from one pushed against the edge. A 25 % rate error stays far outside the window and still fails.
- Scoring:
  - Use the same set of frames for every trial: those whose times stay inside the track at every corner of the window. Nothing is clamped.
  - Each trial fits a similarity: rotation by SciPy's Kabsch, scale and translation in closed form. One FAST-LTS concentration step refits on the half with the smallest residuals. The score is the median 3D residual.
  - Search a coarse grid first, with steps that move the end frames by h/10. Then search a fine grid around the best point, with the track's cue interval as the step.
- New gates in the report:
  - The minimum is not on the window edge. An edge minimum means the truth may lie outside, so the run is refused, not extended.
  - The sync is determined. Take every trial whose score is within one standard error of the median of the best (√(π/2)·σ/√k, with σ = the GNSS radius 1.58 m and k the frame count). Those time alignments fit equally well, so the georeference must not depend on which one is right. Applied to the model centres, their similarities must:
    - move the centres by at most 1.58 m (median over the frames, largest over the trials), the GNSS radius;
    - change the scale by at most 1 %, the scale tolerance already used.
  - First design, replaced before any real run: bound the offset range times the track's top speed by 1.58 m, and the rate range by 1 %. On a circling flight that rejected a good input: the existing orbit test, 150 s at 2 m/s, gave an offset range of 0.8 s times 3.4 m/s, which is 2.7 m. On a circle a time shift is mostly absorbed by a rotation about the circle's axis, so the speed bound overstates what the shift does to the georeference. Measuring the effect directly gives 0.86–1.29 m on the orbit (determined) and 18–31 m on a straight line flown at constant speed (not determined).
- The chosen times feed `refs_enu.txt`. `model_aligner` and every existing check run unchanged on them. A frame whose synced time falls outside the track is dropped and counted, not clamped.
- `--sync auto|off`, default `auto`. `off` keeps the old behaviour, and the report says which was used. The report gains `time.sync`:
  - τ at the middle and at the first frame;
  - ρ, and the nearest named model (count or span);
  - the score before and after;
  - the windows and the uncertainty ranges.

## 4. Tests

`tests/test_georef_sparse.py`. Synthetic data only.
- The pure parts run in the main CI job, which has SciPy from `requirements.txt`: the sync search on generated centres, the window bounds and the gates.
- The `model_aligner` cases run in the COLMAP 4.2.1 job.
- The synthetic flight is fast like the real one: a figure-of-eight at about 8 m/s horizontal with little climb, so a time error shows up as it did on the real run.

Known-good (must pass):
- Linspace extraction, tool in count mode, sync on: the rate factor comes back as 1 + 1/(n−1) to within the fine step. The scale is within 1 % of the truth and the median is within the bound.
- An injected constant offset of 0.6 s: τ comes back within one cue interval, and the run passes.
- No offset and the right model: the sync stays at about 0 and 1, and the results match `--sync off`.

Known-bad (must fail):
- The recorded real failure, rebuilt from generated data: linspace extraction, count mode, `--sync off`, fast level flight. It must fail, with an all-frame horizontal median more than 3 times the vertical one. Indexed in `tests/known_bad/README.md`.
- Shuffled GPS fails even with sync.
- A rate 25 % off fails, as before: the residuals are far above the bound, and the window cannot reach the true rate.
- An offset of 5 s (outside ±2h) fails: the minimum sits on the edge.
- A straight line flown at constant speed fails, through the line check and because the sync is not determined.
- Too few frames (fewer than 6 inside the track): the search does not run, and the "time sync" check fails.

Tolerances in the tests:
- An offset is recovered to within one GPS update interval (0.1 s). Positions change only every 0.1 s, so the telemetry cannot resolve time more finely.
- A rate is recovered to within two fine steps.

**Local evidence before CI.** Pure search on the synthetic cases:

| Case | Rate | Offset at first frame | Median before → after | Edge | Determined |
|---|---|---|---|---|---|
| Figure-of-eight, 368 frames, linspace read as count | +0.93/(m−1) (truth 1) | 0.066 s (truth 0) | 3.72 → 0.40 m | no | yes |
| Figure-of-eight, 368 frames, offset +0.6 s | −0.07/(m−1) | 0.666 s | 4.41 → 0.41 m | no | yes |
| Figure-of-eight, 368 frames, offset +5 s | — | — | 35.0 → 21.5 m | yes | — |
| Figure-of-eight, shuffled | — | — | 132 → 128 m | yes | — |
| Straight line, constant speed | — | — | — | — | no |

**CI at `4d5b66e`, run 205.** All six jobs green. Notices:
- Pure, fence-post: rate 0.934/(m−1) (truth 1), offset 0.066 s (truth 0), median 3.90 → 0.43 m.
- Pure, offset: 0.666 s (truth 0.6), median 4.45 → 0.41 m.
- Unchanged known-good cases with sync on:
  - single frames (COLMAP 3.9.1): scale error 0.011 %, 239/239 inliers, median 0.36 m;
  - rig (COLMAP 4.2.1): scale error 0.108 %, 150/150, median 0.37 m.
- Known-bad cases now also fail the new checks where they apply:
  - a rate 25 % too high: also "time sync minimum inside the search window";
  - shuffled GPS and a straight track: also "time sync determined";
  - 2 images: also "time sync".

GitHub keeps 10 notices per step, so the rig time-sync notices were cut off in run 205; the job still passing showed that their checks held. From `09ae47e` the known-bad outcomes go into one notice. Run 206, COLMAP 4.2.1:
- Rig, linspace frames read as count, sync on: scale 7.29920 m/unit (truth 7.29927, error 0.001 %), 149/149 inliers (one end frame dropped outside the track), median 0.40 m, rate 1.0/(m−1), offset 0.033 s.
- The same input with `--sync off` (the recorded real failure): exit 1, failing "median 3D error of the inliers (m)".
- Offset 5 s: exit 1, failing "time sync minimum inside the search window", the inlier ratio and the median error.
- Rig shuffled GPS: exit 1, failing the edge and determination checks as well as the old ones.
- Rig rate 25 % too high, straight track, 2 panoramas, video longer than the telemetry: exit 1, as before.

The diagnostic was run on a model rebuilt from this flight's own SRT at linspace times. It found the span model (+0.9/(m−1), first-frame offset 0.05 s), with the residual per tenth of the flight growing from 0.9 to 8.7 m without sync and flat at 0.1 m with sync.

Heavy run: the real panorama model is aligned on Ubuntu with the command given to the owner. The pass rule is exit 0. The result goes into the settings log.
