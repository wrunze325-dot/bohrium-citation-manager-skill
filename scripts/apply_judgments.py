#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_judgments.py — 用 Agent 语义判断驱动二次改稿，再合并审计证据。

与只写审计字段的 merge_judgments.py 不同，本入口会把缺引论断的 support 判断
转成真实引用插入，并撤销被明确否定的自动插入；随后重算编号、文献表、DOCX、
预览与保真检查。最后把同一批判断合并回最终结果。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import run_all
import semantic


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--judgments", required=True)
    args = ap.parse_args(argv)

    judgments = semantic.read_judgments(args.judgments)
    if not judgments:
        print(json.dumps({"error": "判断文件为空或无法解析", "path": args.judgments},
                         ensure_ascii=False))
        return 1
    ctx = run_all.run(args.input, args.work, args.out, agent_judgments=judgments)
    merged = semantic.merge_claim_judgments(args.work, args.out, judgments)
    if merged.get("error"):
        print(json.dumps(merged, ensure_ascii=False))
        return 1
    result_path = os.path.join(args.out, "result.json")
    with open(result_path, encoding="utf-8") as fh:
        result = json.load(fh)
    print(json.dumps({
        "status": result.get("status"),
        "case_id": result.get("case_id"),
        "agent_insertions": sum(1 for x in ctx.get("gap_insertions") or []
                                if x.get("selection") == "agent_semantic"),
        "insertions_total": len(ctx.get("gap_insertions") or []),
        "semantic_coverage": merged.get("semantic_coverage"),
        "by_verdict": merged.get("by_verdict"),
        "out": os.path.abspath(args.out),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
