# Strata MTP vs DFlash2 on GPU2 (report only)

Same model files (Swift Qwen4-35B-A3B GSQ-RCO IQ3_S in ~/models/swift-qwen4-gsq-rco), Strata on GPU2 (RTX 3090), port 8090,
the 380bc15 launch line. dflash2 = --drafting dflash2 --set spec=6 --set spec-min-p=0.35; mtp = --drafting mtp with Strata defaults
for the draft window (the two --set spec keys are DFlash2 settings). Both keep --context 262144 --kv k8v4 --set prefill=4096.

MTP weights: the in-file blk.40 layer. Local shard 1 sha256 b1e11fac9c155611f1815ef5e7c1e5fc375a7864184326e544e711fa6b310de3 (published SHA256SUMS b1e11fac...; the ukisai repo, uploaded 2026-12-11, says every build
carries the base model's updated 2026-12-07 MTP layer). After the test: unchanged. Licence Apache-2.0, repo not gated; nothing was downloaded for MTP.

| drafting | prefill tok/s (cold) | generation tok/s (mean of 3) | GPU2 VRAM max MiB (sampler) | drafts accepted per run | gate session |
|---|---|---|---|---|---|
| dflash2 | 3510.39 | 235.41 | 19337 | 312/483, 312/483, 312/483 | task_rc=0 wall_s=28 |
| mtp | 3513.16 | 239.62 | 19355 | 219/317, 295/421, 295/420 | task_rc=0 wall_s=27 |

Bench: bench.py from strata-3090-test unchanged (8k prompt, 512 tokens, 3 runs). Its own vram fields sample GPU0 and are not used here;
GPU2 VRAM comes from a 0.5 s nvidia-smi sampler (vram_gpu2_*.txt). Gate session: task.txt from strata-3090-test (example scene + gate negatives)
on a clean b070e57 checkout, BL_PORT=9876; the agent report is task_*.log. Reference (380bc15, GPU0): llama-server 140.96 tok/s gen, Strata DFlash2 231.83.
