# Strata (Phase B) vs llama-server (Phase A) on this box

Both runs: same `bench.py` (8k-token prompt, 512 generated tokens, temperature 0, min_p 0.01,
presence_penalty 1.5, 3 runs), same `task.txt` session (example-scene run + gate-negatives in
`~/st3090-ex` at checkout b070e57, BL_PORT=9876). Phase A data: `llama_bench.json`,
`llama_task.json`, `llama_task.log`. Phase B data: `strata_bench.json`, `strata_task.json`,
`strata_task.log`.

| metric | llama-server (Phase A, ora_8080) | Strata (Phase B, UkisAI-GSQ-RCO-IQ3_S) |
| --- | --- | --- |
| prefill tok/s (cold run) | 3219.01 | **4215.75** |
| prefill tok/s (mean of 3 runs, later runs cached) | 1137.98 | 1572.99 |
| generation tok/s (mean of 3 runs) | 140.96 | **231.83** |
| VRAM max (nvidia-smi GPU0, MiB) | 22662 | **19578** |
| task wall time (s) | 36 | **28** (27.6 measured) |
| example-scene artifact gate | PASS (9 checks) | PASS (9 checks) |
| gate-negatives correctly rejected | 5/5 | 5/5 |
| tool errors in session | 0 | 0 |

Notes:

- Speculative decoding: Strata DFlash2 accepted 312/483 drafts per run (runs 2-3); llama-server
  accepted 226-227 of 334-380. Strata's generation mean benefits from both the drafter and the
  k8v4 KV format; the cached-tail prefill means are not comparable across servers (different
  cache behaviour), the cold numbers are.
- Strata served model id `qwen4-35b-a3b-ukisai-gsq-rco-iq3_s`, context 262144, `--kv k8v4`,
  vision on, on GPU0 (RTX 3090) at http://127.0.0.1:8090. Setup warned the box has 30 GB RAM
  against the ~64 GB this build "runs best with" ("may be slow") — it was not slow in practice.

## Versions and licence

- Strata: **0.2.31** (`strata 0.2.31 (build 0.1.80; python 3.12.15)`), installed by the terminal
  installer (terminal 0.1.80, 92 MB, checksum + signature verified; `/tmp/st3090_install.log`).
- Strata licence: **MIT** ("MIT License, Copyright (c) 2026 Niko1221 and the Strata contributors",
  LICENSE of https://github.com/Niko1221/Strata).
- Engine: **0.1.79** linux-x86_64-cuda-cuda13 (780 MB), downloaded during launch from Strata's
  signed update feed; Ampere (sm_86) is a "compiled" level card row in `qwen4_fit.ENGINE_PICK`
  (supported, informational warning only).
- Model: UkisAI-GSQ-RCO-IQ3_S (Swift fine-tune of Qwen4-35B-A3B, ISTA-DASLab GSQ-RCO allocation,
  Apache-2.0 per the UkisAI repo), own files in `~/models/swift-qwen4-gsq-rco` (plan accepted it,
  `own_files: true`, `/tmp/st3090_plan.json`).
- qwen CLI: 0.29.7.

## Exact launch line used

```sh
CUDA_DEVICE_ORDER=PCI_BUS_ID strata launch --family qwen4-35b-a3b --model UkisAI-GSQ-RCO-IQ3_S \
  --model-path ~/models/swift-qwen4-gsq-rco --gpu 0 --port 8090 --context 262144 --kv k8v4 \
  --drafting dflash2 --set spec=6 --set spec-min-p=0.35 --set prefill=4096 --yes --no-tui
```

(no flag was changed; `--model-path` was written with the absolute path
`/home/iksniks/models/swift-qwen4-gsq-rco`). The engine argv confirms the `--set` keys landed:
`--spec 6 --prefill 4096 --draft dflash2 --draft-conf 0.35 --kv k8v4 --max-context 262144
--kv-resident 32768 --vision`.

## Refusals, fallbacks and what was downloaded

- **No flag or `--set` key was refused.** DFlash2 did not refuse: the drafter loaded (399 MiB VRAM,
  Q4_0 weights, 106299-token draft head, Q4_0 selector codebooks); no MTP fallback occurred.
- **First launch attempt failed at model verification**: setup demanded
  `Qwen4-35B-A3B-UD-Q6_K_XL-00002-of-00002.gguf` (the pinned Q8_0 PLE-table name) in the model
  folder, while the folder holds the shard under its published name
  `Swift-Qwen4-35B-A3B-GSQ-RCO-IQ3_S-00002-of-00002.gguf`. `strata scan --verify sha` confirmed the
  folder's shard 2 is byte-identical to the pinned BF16 PLE table (40,960,917,696 bytes, SHA-256
  `7acac59c...`, the repo's own SHA256SUMS agrees). `--gguf-file ROLE=PATH` (setup's content
  mapping) is refused by `strata launch` ("not a strata launch option"). Fix: one symlink in the
  model folder, `Qwen4-35B-A3B-ngram-BF16.gguf -> Swift-...-00002-of-00002.gguf` (the pinned BF16
  name setup's own-file lookup accepts); setup adopted the file with its documented own-file
  tolerance (size/SHA differ from the Q8_0 pin -> warning, complete GGUF used as it is) and the
  engine read the BF16 table ("PLE on, table 160003584 rows"). No existing file was touched.
- **Downloads needed** (all free, ungated): engine 0.1.79 (780 MB, signed Strata feed) and the
  DFlash2 drafter (**0.79 GB**, plan estimated 1.2 GB; HF `RadixArk/Qwen4-35B-A3B-Dflash2` @
  `e2d57346`, public). The picture reader (mmproj, 0.9 GB) and the PLE table were already local;
  nothing was downloaded for them.

## Session results (both servers)

Identical: example-scene run exit 0 / PASS (ground, pick_sides, grid, pf_fit 3/3 with edge
med-of-med 0.00 px max 1.00 px, IoU min 0.966; wiki_lint 0/0; artifact gate PASS, blends=3,
qa_images=16, invalid=0) with the same single non-fatal warning (HANDOFF.md field 1 names
b01_v3.blend, newest is b01_v1.blend); gate-negatives exit 0 with all 5 broken copies rejected;
no tool-call errors. `~/st3090-ex` was reset to clean b070e57 afterwards, and Strata was stopped
with `strata launch --stop` (port 8090 free, GPU0 VRAM back to 377 MiB).