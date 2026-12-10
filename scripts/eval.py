#!/usr/bin/env python3
"""Đánh giá bản dịch bằng chrF (chỉ stdlib).

Dùng: EVAL_URL=http://127.0.0.1:8000 API_KEY=... python scripts/eval.py
Reference trong eval_set.jsonl là seed do máy viết; người phải kiểm tra lại trước khi tin con số.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

BASE = os.environ.get("EVAL_URL", "http://127.0.0.1:8000").rstrip("/")
KEY = os.environ.get("API_KEY", "")
SET = Path(__file__).with_name("eval_set.jsonl")


def chrf(hyp: str, ref: str, max_n: int = 6, beta: float = 2.0) -> float:
    h, r = re.sub(r"\s+", "", hyp), re.sub(r"\s+", "", ref)
    precs, recs = [], []
    for n in range(1, max_n + 1):
        hg = Counter(h[i:i + n] for i in range(len(h) - n + 1))
        rg = Counter(r[i:i + n] for i in range(len(r) - n + 1))
        if not hg or not rg:  # bỏ bậc n không tồn tại
            continue
        overlap = sum((hg & rg).values())
        precs.append(overlap / sum(hg.values()))
        recs.append(overlap / sum(rg.values()))
    if not precs:
        return 0.0
    p, rc = sum(precs) / len(precs), sum(recs) / len(recs)
    if p == 0 and rc == 0:
        return 0.0
    return (1 + beta ** 2) * p * rc / (beta ** 2 * p + rc)


def translate(row: dict) -> str:
    body = json.dumps({"text": row["text"], "target_lang": row["target_lang"]}).encode()
    headers = {"content-type": "application/json"}
    if KEY:
        headers["X-API-Key"] = KEY
    while True:
        req = urllib.request.Request(f"{BASE}/v1/translate", data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                return json.load(resp)["translation"]
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(float(e.headers.get("Retry-After", "10")))


def main():
    rows = [json.loads(line) for line in SET.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        sys.exit(f"{SET} trống")
    scores = []
    for row in rows:
        score = chrf(translate(row), row["reference"])
        scores.append(score)
        print(f"{score:.4f}  {row['target_lang']}  {row['text'][:40]}")
    print(f"mean chrF: {sum(scores) / len(scores):.4f} over {len(scores)} sentences")


if __name__ == "__main__":
    main()
