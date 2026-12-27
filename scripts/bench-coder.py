#!/usr/bin/env python3
"""Stream a fixed set of prompts at an OpenAI endpoint and print speed and power.

Usage: scripts/bench-coder.py LABEL [base-url]   (default http://127.0.0.1:8002)

Times are taken on the client, so llama.cpp and gufo are measured the same way.
Every prompt starts with a random id, so no prompt cache can answer it.
"""
import glob
import json
import sys
import threading
import time
import urllib.request
import uuid

LABEL = sys.argv[1]
BASE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8002"
POWER = glob.glob("/sys/class/drm/card*/device/hwmon/*/power1_average")

LOG = "\n".join(
    f"2026-12-{i % 28 + 1:02d} worker-{i % 7} job {i * 7919 % 100003} finished "
    f"in {i * 31 % 977} ms with status {('ok', 'retry', 'ok', 'failed')[i % 4]}"
    for i in range(800)
)
CASES = {
    "code": "Write a Python LRU cache class with TTL support, thread safety, "
            "type hints and a full pytest suite.",
    "prosa_de": "Erkläre ausführlich auf Deutsch, wie ein Linux-System bootet, "
                "von der Firmware bis zum Login.",
    "summary_long": f"{LOG}\n\nSummarize this log: which workers fail most, and "
                    "what patterns do you see? Answer in detail.",
}


def watts():
    return int(open(POWER[0]).read()) / 1e6 if POWER else 0.0


def run(prompt, out, thinking=False):
    body = {
        "model": "llama-coder",
        "messages": [{"role": "user", "content": f"[{uuid.uuid4()}]\n{prompt}"}],
        "max_tokens": 600,
        "stream": True,
        "stream_options": {"include_usage": True},
        "cache_prompt": False,
        "chat_template_kwargs": {"enable_thinking": thinking},
    }
    req = urllib.request.Request(
        BASE + "/v1/chat/completions", json.dumps(body).encode(),
        {"Content-Type": "application/json"})
    start = time.monotonic()
    first = last = None
    usage = {}
    with urllib.request.urlopen(req, timeout=600) as resp:
        for line in resp:
            if not line.startswith(b"data: {"):
                continue
            chunk = json.loads(line[6:])
            usage = chunk.get("usage") or usage
            delta = (chunk.get("choices") or [{}])[0].get("delta", {})
            if delta.get("content") or delta.get("reasoning_content"):
                last = time.monotonic()
                first = first or last
    out.append((start, first, last, usage["prompt_tokens"], usage["completion_tokens"]))


def measure(name, prompt, streams):
    out, samples, done = [], [], threading.Event()

    def sample():
        while not done.wait(0.5):
            samples.append(watts())

    sampler = threading.Thread(target=sample)
    sampler.start()
    threads = [threading.Thread(target=run, args=(prompt, out)) for _ in range(streams)]
    begin = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.monotonic() - begin
    done.set()
    sampler.join()
    if len(out) != streams:
        sys.exit(f"{name}: request failed")
    prompt_tokens = out[0][3]
    ttft = sum(f - s for s, f, *_ in out) / streams
    decode = sum((c - 1) / (l - f) for _, f, l, _, c in out) / streams
    total = sum(c for *_, c in out)
    power = sum(samples) / len(samples) if samples else 0.0
    aggregate = total / (max(o[2] for o in out) - min(o[1] for o in out))
    print(f"{LABEL:8} {name:14} n={streams} prompt={prompt_tokens:6} out={total:5} "
          f"ttft={ttft:6.2f}s prefill~{prompt_tokens / ttft:6.0f} decode={decode:6.1f} "
          f"aggregate={aggregate:6.1f} wall={wall:6.1f}s watt={power:5.1f}", flush=True)


run("Say hello.", [])  # warm-up, not reported
for name, prompt in CASES.items():
    measure(name, prompt, 1)
measure("code_x2", CASES["code"], 2)
