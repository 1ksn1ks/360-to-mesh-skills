#!/usr/bin/env python3
"""bench.py - prefill/generation throughput benchmark for an OpenAI-compatible server.

One fixed prompt of ~8000 tokens (calibrated once against the server's tokenizer),
512 generated tokens, temperature 0, min_p 0.01, presence_penalty 1.5, N runs
(default 3). Prefill and generation tok/s come from the server's `timings` field
when present, else from wall clock (streamed request: time-to-first-chunk = prefill).
GPU0 VRAM is sampled with `nvidia-smi --id=0` before and after every run.

Usage:
    python3 bench.py BASE_URL MODEL [--runs N] [--max-tokens N] [--target-tokens N] [--out FILE]

Writes the JSON result to --out (or prints it). Nothing else is written.
"""
import argparse
import json
import subprocess
import time
import urllib.error
import urllib.request

SENTENCE = "The quick brown fox jumps over the lazy dog beside the quiet river at dusk."


def post(url, payload, timeout):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def gpu0_vram_miB():
    r = subprocess.run(
        ["nvidia-smi", "--id=0", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        capture_output=True, text=True, timeout=30)
    return int(r.stdout.strip())


def build_prompt(target_tokens, tokens_per_rep):
    reps = max(1, round(target_tokens / tokens_per_rep))
    return (SENTENCE + " ") * reps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url", help="OpenAI-compatible base URL, e.g. http://127.0.0.1:8080/v1")
    ap.add_argument("model", help="model name/alias passed in the request")
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--target-tokens", type=int, default=8000)
    ap.add_argument("--timeout", type=int, default=1800, help="per-request timeout, seconds")
    ap.add_argument("--out", help="write the JSON result to this file instead of stdout")
    a = ap.parse_args()

    url = a.base_url.rstrip("/") + "/chat/completions"
    params = {"temperature": 0, "min_p": 0.01, "presence_penalty": 1.5, "max_tokens": a.max_tokens}

    # calibrate: tokens per repetition, measured with two prompt lengths so the
    # chat-template overhead cancels; the fixed prompt then lands near the target size
    def count_tokens(text):
        return post(url, {"model": a.model,
                          "messages": [{"role": "user", "content": text}],
                          "max_tokens": 1, "temperature": 0}, a.timeout)["usage"]["prompt_tokens"]

    tpr = max(1, count_tokens(SENTENCE + " " + SENTENCE) - count_tokens(SENTENCE))
    prompt = build_prompt(a.target_tokens, tpr)

    runs = []
    for i in range(1, a.runs + 1):
        vram_before = gpu0_vram_miB()
        t0 = time.monotonic()
        resp = post(url, {"model": a.model,
                          "messages": [{"role": "user", "content": prompt}], **params}, a.timeout)
        wall_s = time.monotonic() - t0
        vram_after = gpu0_vram_miB()
        usage = resp.get("usage", {})
        timings = resp.get("timings")
        if timings and timings.get("prompt_ms") and timings.get("predicted_ms"):
            source = "server"
            prefill = timings["prompt_n"] / (timings["prompt_ms"] / 1000.0)
            generation = timings["predicted_n"] / (timings["predicted_ms"] / 1000.0)
        else:  # wall-clock fallback: streamed request, time-to-first-chunk = prefill
            source = "wallclock"
            t0 = time.monotonic()
            req = urllib.request.Request(
                url, data=json.dumps({"model": a.model,
                                      "messages": [{"role": "user", "content": prompt}],
                                      "stream": True, **params}).encode(),
                headers={"Content-Type": "application/json"})
            first_tok_t = None
            with urllib.request.urlopen(req, timeout=a.timeout) as r:
                for line in r:
                    if line.startswith(b"data: ") and line[6:16] != b"[DONE]":
                        first_tok_t = time.monotonic()
                        break
            wall_s = time.monotonic() - t0
            prefill = usage.get("prompt_tokens", 0) / max(first_tok_t - t0, 1e-6) if first_tok_t else None
            generation = usage.get("completion_tokens", 0) / max(wall_s - (first_tok_t - t0), 1e-6)
        runs.append({
            "run": i,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "prefill_tok_s": round(prefill, 2) if prefill is not None else None,
            "generation_tok_s": round(generation, 2) if generation is not None else None,
            "timing_source": source,
            "timings": timings,
            "wall_s": round(wall_s, 2),
            "vram_used_miB_before": vram_before,
            "vram_used_miB_after": vram_after,
            "finish_reason": (resp.get("choices") or [{}])[0].get("finish_reason"),
        })

    def mean(key):
        vals = [r[key] for r in runs if r[key] is not None]
        return round(sum(vals) / len(vals), 2) if vals else None

    result = {
        "base_url": a.base_url,
        "model_arg": a.model,
        "model_reported": resp.get("model"),
        "params": {**params, "runs": a.runs, "target_prompt_tokens": a.target_tokens},
        "prompt_tokens_actual": runs[0]["prompt_tokens"] if runs else None,
        "runs": runs,
        "prefill_tok_s_mean": mean("prefill_tok_s"),
        "generation_tok_s_mean": mean("generation_tok_s"),
        "vram_max_miB": max(r["vram_used_miB_before"] for r in runs) if runs else None,
    }
    if runs:
        cold = min(runs, key=lambda r: (r.get("timings") or {}).get("cache_n", 0))
        result["prefill_tok_s_cold"] = cold["prefill_tok_s"]
        if any((r.get("timings") or {}).get("cache_n", 0) > 0 for r in runs):
            result["note"] = ("Later runs reused the server prompt cache (cache_n close to "
                              "prompt_tokens), so their prefill_tok_s covers only the uncached "
                              "tail; prefill_tok_s_cold is the cold-prefill run's rate.")
    text = json.dumps(result, indent=2)
    if a.out:
        with open(a.out, "w") as f:
            f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()