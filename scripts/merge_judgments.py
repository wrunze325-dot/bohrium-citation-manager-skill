#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""merge_judgments.py — 把 Agent 写的"论断—文献语义匹配"判断合并进 result.json。

用法（Agent 在跑完 run_all.py 之后调用）：

    python3 scripts/merge_judgments.py \
        --work /app/work --out /app/output \
        --judgments /app/work/claim_judgments.jsonl

判断文件是 JSONL（每行一条），schema：

    {"claim_id": "CC0001", "verdict": "support|partial|no_support|insufficient_evidence",
     "record_id": "rec0003", "reasoning": "该句主张……，此文献的摘要/关键词确实涉及……",
     "confidence": 0.9}

本脚本只做机械合并（把判断写回 result.json 的 claim_source_matches），
不改动 Agent 的判断内容，也不做语义校验。
"""
from __future__ import annotations

import argparse
import json
import sys

import semantic


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--judgments", required=True)
    args = ap.parse_args(argv)

    judgments = semantic.read_judgments(args.judgments)
    if not judgments:
        print(json.dumps({"error": "判断文件为空或无法解析", "path": args.judgments},
                         ensure_ascii=False))
        return 1
    rep = semantic.merge_claim_judgments(args.work, args.out, judgments)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
