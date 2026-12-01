#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Portable red-team tests for citation-manager.

All fixtures, judgments, outputs, logs, and reports go to --out (default: a new
temporary directory). Judgments exercise mechanics only; they are not claims
that any synthetic fixture is genuine scientific evidence.
"""
from __future__ import annotations

import copy
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
SCRIPTS = REPO / "scripts"
OUT = ROOT / "adversarial_out"
CASES = OUT / "cases"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import run_all  # noqa: E402
import scan_manuscript  # noqa: E402

APPLY = SCRIPTS / "apply_judgments.py"
DISCLAIMER = "机制测试：只验证判断到成品的控制流，不主张合成文献提供真实语义支持。"
TASK_GBT = "目标规范：GB/T 7714—2015。编号方式：顺序编码制。\n"
TASK_APA = "目标规范：APA 第 7 版。编号方式：著者-出版年制。\n"

CLAIM_MS = (
    "# 机制测试\n\n"
    "已有研究表明，modular citation alpha beta gamma delta.\n"
)
BIB_SINGLE = """@article{agentalpha,
  author={Lee, Alice},
  title={Modular citation alpha beta gamma delta for scholarly writing},
  journal={Journal of Mechanism Tests}, year={2021},
  abstract={Synthetic mechanism fixture only.}
}
"""
BIB_AMBIG = BIB_SINGLE + """@article{agentbeta,
  author={Park, Bob},
  title={Modular citation alpha beta gamma epsilon for scholarly writing},
  journal={Journal of Mechanism Tests}, year={2022},
  abstract={Synthetic mechanism fixture only.}
}
"""
BIB_WITH_SEED = """@article{smith2020,
  author={Smith, Sara}, title={Foundational citation context},
  journal={Journal of Mechanism Tests}, year={2020}
}
""" + BIB_AMBIG


def dump_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")


def load_json(path: Path):
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def brief(value, limit=1200):
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except Exception:
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…<truncated>"


class TestCase:
    def __init__(self, test_id, description, minimal_fix=None):
        self.id = test_id
        self.entry = {
            "id": test_id,
            "description": description,
            "status": "FAIL",
            "mechanism_only": True,
            "inputs": {},
            "judgments": [],
            "baseline_output": {},
            "final_output": {},
            "commands": [],
            "assertions": [],
            "errors": [],
            "minimal_fix": minimal_fix,
        }

    def check(self, name, condition, expected=True, actual=None, prerequisite=False):
        self.entry["assertions"].append({
            "name": name,
            "passed": bool(condition),
            "prerequisite": bool(prerequisite),
            "expected": brief(expected),
            "actual": brief(actual),
        })
        return bool(condition)

    def finish(self):
        assertions = self.entry["assertions"]
        invalid = any(a["prerequisite"] and not a["passed"] for a in assertions)
        failed = any(not a["passed"] for a in assertions)
        self.entry["status"] = "INVALID" if invalid else ("FAIL" if failed else "PASS")
        self.entry["failed_assertions"] = [a for a in assertions if not a["passed"]]
        return self.entry


def source_hashes():
    paths = [REPO / "SKILL.md"] + sorted((REPO / "scripts").glob("*.py"))
    return {str(p): sha_bytes(p.read_bytes()) for p in paths if p.is_file()}


def make_case(test_id, description, files, task=TASK_GBT, minimal_fix=None):
    t = TestCase(test_id, description, minimal_fix)
    case_dir = CASES / test_id
    # Only delete a direct, verified child of our own cases directory.
    if case_dir.exists():
        if case_dir.parent.resolve() != CASES.resolve():
            raise RuntimeError(f"unsafe cleanup path: {case_dir}")
        shutil.rmtree(case_dir)
    input_dir = case_dir / "input"
    input_dir.mkdir(parents=True)
    t.entry["inputs"] = {"directory": str(input_dir), "files": {}}
    case = {
        "case_id": test_id,
        "output_contract": {
            "revised_manuscript": {"type": "string"},
            "reference_list": {"type": "array"},
            "citations": {"type": "array"},
            "duplicates": {"type": "object"},
            "change_records": {"type": "array"},
            "uncertainties": {"type": "array"},
            "status": {"type": "string"},
        },
    }
    all_files = {"case.json": json.dumps(case, ensure_ascii=False, indent=1),
                 "task.md": task, **files}
    for name, content in all_files.items():
        path = input_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        t.entry["inputs"]["files"][name] = {
            "path": str(path), "sha256": sha_bytes(content.encode("utf-8")),
            "content": content,
        }
    baseline_out = case_dir / "baseline_out"
    baseline_work = case_dir / "baseline_work"
    ctx = run_all.run(str(input_dir), str(baseline_work), str(baseline_out))
    baseline_result = load_json(baseline_out / "result.json")
    dossier = load_json(baseline_out / "claim_dossier.json")
    revised_name = ((baseline_result.get("deliverables") or {})
                    .get("revised_manuscript") or {}).get("path", "revised_manuscript.md")
    baseline_final = (baseline_out / revised_name).read_text(encoding="utf-8") \
        if (baseline_out / revised_name).is_file() else (ctx.get("final_text") or "")
    t.entry["baseline_output"] = {
        "directory": str(baseline_out),
        "result_path": str(baseline_out / "result.json"),
        "dossier_path": str(baseline_out / "claim_dossier.json"),
        "revised_manuscript_path": str(baseline_out / revised_name),
        "revised_manuscript": baseline_final,
        "status": baseline_result.get("status"),
        "gap_insertions": baseline_result.get("insertion", {}).get("inserted") or [],
        "gap_skipped": baseline_result.get("insertion", {}).get("skipped") or [],
        "claims": dossier.get("claims") or [],
    }
    return t, case_dir, ctx, baseline_result, dossier, baseline_final


def uncited_claim(dossier, needle=None):
    for item in dossier.get("claims") or []:
        if item.get("subject_type") != "uncited_claim":
            continue
        if needle is None or needle in (item.get("sentence") or ""):
            return item
    return None


def apply_judgments(t: TestCase, case_dir: Path, judgments, label="apply"):
    judgment_path = case_dir / f"{label}_judgments.jsonl"
    judgment_path.write_text("".join(json.dumps(j, ensure_ascii=False) + "\n"
                                    for j in judgments), encoding="utf-8", newline="\n")
    t.entry["judgments"] = judgments
    t.entry["judgments_path"] = str(judgment_path)
    out = case_dir / f"{label}_out"
    work = case_dir / f"{label}_work"
    cmd = [sys.executable, str(APPLY), "--input", str(case_dir / "input"),
           "--work", str(work), "--out", str(out), "--judgments", str(judgment_path)]
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    proc = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=120)
    (case_dir / f"{label}_stdout.txt").write_text(proc.stdout, encoding="utf-8")
    (case_dir / f"{label}_stderr.txt").write_text(proc.stderr, encoding="utf-8")
    t.entry["commands"].append({"label": label, "argv": cmd, "returncode": proc.returncode,
                                "stdout_path": str(case_dir / f"{label}_stdout.txt"),
                                "stderr_path": str(case_dir / f"{label}_stderr.txt")})
    result = load_json(out / "result.json")
    revised_name = ((result.get("deliverables") or {})
                    .get("revised_manuscript") or {}).get("path", "revised_manuscript.md")
    revised_path = out / revised_name
    final = revised_path.read_text(encoding="utf-8") if revised_path.is_file() else ""
    output = {
        "directory": str(out), "result_path": str(out / "result.json"),
        "revised_manuscript_path": str(revised_path), "revised_manuscript": final,
        "status": result.get("status"),
        "insertion": result.get("insertion") or {},
        "semantic_coverage": result.get("semantic_coverage") or {},
        "claim_source_matches": result.get("claim_source_matches") or [],
        "manual_review": result.get("manual_review") or [],
        "fidelity": result.get("fidelity") or {},
        "stdout": proc.stdout, "stderr": proc.stderr,
    }
    if label == "apply":
        t.entry["final_output"] = output
    else:
        t.entry.setdefault("additional_outputs", {})[label] = output
    return proc, result, final, out


def require_claim(t, claim):
    ok = claim is not None
    t.check("uncited_claim_fixture_detected", ok, "one matching uncited_claim",
            claim, prerequisite=True)
    if claim is not None:
        t.check("candidate_record_available", bool(claim.get("top_candidates")),
                "at least one supplied candidate", claim.get("top_candidates"),
                prerequisite=True)
    return ok and bool(claim.get("top_candidates"))


def agent_insertions(result):
    return [x for x in (result.get("insertion") or {}).get("inserted") or []
            if x.get("selection") == "agent_semantic"]


def test_invalid_record_id():
    fix = ("在 run_all._apply_agent_insertion_decisions 中先校验 support 的 record_id；"
           "非法判断应保留原自动插入决定并仅记录 rejected，不能落入撤销分支。"
           "更稳妥的是在重跑前复用 semantic 的候选/标识符校验。")
    t, d, ctx, base, dossier, base_final = make_case(
        "A01_invalid_record_id_support_is_inert",
        "非法 record_id 的 Agent support 必须被拒绝且不得改变基线稿件",
        {"manuscript.md": CLAIM_MS, "library.bib": BIB_SINGLE}, minimal_fix=fix)
    claim = uncited_claim(dossier)
    if not require_claim(t, claim):
        return t.finish()
    t.check("baseline_auto_insertion_present", bool(ctx.get("gap_insertions")),
            "baseline automatic insertion makes the inertness test discriminating",
            ctx.get("gap_insertions"), prerequisite=True)
    judgment = {"claim_id": claim["claim_id"], "verdict": "support",
                "record_id": "rec9999", "reasoning": DISCLAIMER, "confidence": 0.9}
    proc, result, final, out = apply_judgments(t, d, [judgment])
    rejected = (result.get("semantic_coverage") or {}).get("rejected") or []
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("invalid_record_rejected",
            any(x.get("record_id") == "rec9999" and
                x.get("reason") == "record_not_cited_or_not_a_supplied_candidate"
                for x in rejected), "rejected invalid record", rejected)
    t.check("no_agent_semantic_insertion", not agent_insertions(result), [], agent_insertions(result))
    t.check("manuscript_identical_to_baseline", final == base_final, base_final, final)
    base_body = scan_manuscript.split_body_and_refs(base_final)[0]
    final_body = scan_manuscript.split_body_and_refs(final)[0]
    t.check("baseline_automatic_citation_not_removed", base_body == final_body,
            base_body, final_body)
    return t.finish()


def test_partial_no_auto_insert():
    t, d, ctx, base, dossier, base_final = make_case(
        "A02_partial_never_auto_inserts",
        "partial 必须撤销/阻止自动插入，只保留人工复核建议",
        {"manuscript.md": CLAIM_MS, "library.bib": BIB_SINGLE},
        minimal_fix="保持 partial 与 support 分离；若失败，在首次循环显式移除该候选的自动插入，并写 agent_partial。")
    claim = uncited_claim(dossier)
    if not require_claim(t, claim):
        return t.finish()
    t.check("baseline_auto_insertion_present", bool(ctx.get("gap_insertions")),
            "baseline automatic insertion", ctx.get("gap_insertions"), prerequisite=True)
    rid = claim["top_candidates"][0]["record_id"]
    judgment = {"claim_id": claim["claim_id"], "verdict": "partial", "record_id": rid,
                "reasoning": DISCLAIMER, "confidence": 0.5}
    proc, result, final, out = apply_judgments(t, d, [judgment])
    body = scan_manuscript.split_body_and_refs(final)[0]
    inserted = (result.get("insertion") or {}).get("inserted") or []
    skipped = (result.get("insertion") or {}).get("skipped") or []
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("no_insertion_after_partial", not inserted, [], inserted)
    t.check("no_citation_marker_in_claim_body", not scan_manuscript.scan_markers(body),
            [], scan_manuscript.scan_markers(body))
    t.check("agent_partial_skip_logged",
            any(x.get("cand_id") == claim["claim_id"] and x.get("reason") == "agent_partial"
                for x in skipped), "agent_partial", skipped)
    recommendations = (result.get("insertion") or {}).get("agent_recommendations") or []
    t.check("partial_remains_manual_recommendation",
            any(x.get("claim_id") == claim["claim_id"] and x.get("verdict") == "partial"
                for x in recommendations), "partial recommendation", recommendations)
    return t.finish()


def test_latex_bibliography_agent_support():
    tex = (r"\documentclass{article}" + "\n" + r"\begin{document}" + "\n" +
           r"\section{机制测试}" + "\n" +
           r"Existing context \cite{seed2020}." + "\n" +
           "已有研究表明，modular citation alpha beta gamma delta improves reproducibility.\n" +
           r"\bibliographystyle{plain}" + "\n" + r"\bibliography{refs}" + "\n" +
           r"\end{document}" + "\n")
    bib = BIB_WITH_SEED.replace("@article{smith2020", "@article{seed2020", 1)
    fix = ("让 .tex 重写与 library.bib 导出共用同一 key_map；优先保留输入 BibTeX key，"
           "并在冲突时确定性地消歧。当前 convert_format.to_bibtex 忽略 record.keys，"
           "会生成另一套作者—年份键。")
    t, d, ctx, base, dossier, base_final = make_case(
        "A03_latex_bibliography_agent_support", 
        r"LaTeX \bibliography 稿件：Agent support 使用可解析 \cite 键、不追加 Markdown 文献表、保留 \end{document}",
        {"paper.tex": tex, "refs.bib": bib}, minimal_fix=fix)
    claim = uncited_claim(dossier)
    if not require_claim(t, claim):
        return t.finish()
    t.check("baseline_did_not_auto_insert_target", not ctx.get("gap_insertions"),
            "ambiguous candidates leave insertion to Agent", ctx.get("gap_insertions"),
            prerequisite=True)
    target = next((x for x in claim["top_candidates"] if "delta" in (x.get("title") or "")), None)
    t.check("delta_candidate_found", target is not None, "agentalpha candidate", target,
            prerequisite=True)
    if target is None:
        return t.finish()
    judgment = {"claim_id": claim["claim_id"], "verdict": "support",
                "record_id": target["record_id"], "reasoning": DISCLAIMER, "confidence": 0.9}
    proc, result, final, out = apply_judgments(t, d, [judgment])
    agent = agent_insertions(result)
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("agent_support_recorded", len(agent) == 1, 1, agent)
    t.check("expected_original_cite_key_in_tex", r"\cite{agentalpha}" in final,
            r"\cite{agentalpha}", final)
    t.check("no_numeric_pseudockey", not re.search(r"\\cite[a-zA-Z]*\{\d+(?:,\d+)*\}", final),
            "no numeric pseudo-key", final)
    t.check("no_markdown_reference_heading",
            "## 参考文献" not in final and "## References" not in final,
            "no Markdown reference list", final)
    t.check("bibliography_command_preserved", r"\bibliography{refs}" in final,
            r"\bibliography{refs}", final)
    t.check("end_document_preserved_once", final.count(r"\end{document}") == 1 and
            final.rstrip().endswith(r"\end{document}"), "one terminal end{document}", final)
    bib_path = out / "library.bib"
    bib_out = bib_path.read_text(encoding="utf-8") if bib_path.is_file() else ""
    bib_keys = set(re.findall(r"(?m)^@\w+\{([^,]+),", bib_out))
    cite_keys = {k.strip() for group in re.findall(r"\\cite[a-zA-Z]*(?:\[[^\]]*\])?\{([^{}]+)\}", final)
                 for k in group.split(",")}
    t.entry["final_output"]["library_bib_path"] = str(bib_path)
    t.entry["final_output"]["library_bib"] = bib_out
    t.entry["final_output"]["cite_keys"] = sorted(cite_keys)
    t.entry["final_output"]["library_bib_keys"] = sorted(bib_keys)
    t.check("all_tex_cite_keys_resolve_in_delivered_bib", cite_keys <= bib_keys and bool(cite_keys),
            "every cite key exists in library.bib",
            {"cite_keys": sorted(cite_keys), "bib_keys": sorted(bib_keys),
             "missing": sorted(cite_keys - bib_keys)})
    return t.finish()


def test_apa_author_year_agent_support():
    ms = ("# APA 机制测试\n\nExisting context is summarized (Smith, 2020).\n\n" +
          "已有研究表明，modular citation alpha beta gamma delta improves reproducibility.\n")
    fix = ("在 renumber.render_marker 的 author-year 分支处理 inserted/raw==''："
           "使用 occurrence.author_year（或显式传入记录作者和年份）生成 '(Lee, 2021)'，"
           "而不是返回空 raw；并为新增 author-year 标记增加成品可见性断言。")
    t, d, ctx, base, dossier, base_final = make_case(
        "A04_apa_author_year_agent_support",
        "APA/author-year 稿件 Agent support 后必须出现样式正确且可见的新标记",
        {"manuscript.md": ms, "library.bib": BIB_WITH_SEED}, task=TASK_APA, minimal_fix=fix)
    claim = uncited_claim(dossier)
    if not require_claim(t, claim):
        return t.finish()
    t.check("baseline_did_not_auto_insert_target", not ctx.get("gap_insertions"),
            "ambiguous candidates leave insertion to Agent", ctx.get("gap_insertions"),
            prerequisite=True)
    target = next((x for x in claim["top_candidates"] if "delta" in (x.get("title") or "")), None)
    if target is None:
        t.check("delta_candidate_found", False, "Lee 2021 candidate", claim.get("top_candidates"),
                prerequisite=True)
        return t.finish()
    judgment = {"claim_id": claim["claim_id"], "verdict": "support",
                "record_id": target["record_id"], "reasoning": DISCLAIMER, "confidence": 0.9}
    proc, result, final, out = apply_judgments(t, d, [judgment])
    body = scan_manuscript.split_body_and_refs(final)[0]
    markers = scan_manuscript.scan_markers(body)
    agent = agent_insertions(result)
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("target_style_is_apa", result.get("task", {}).get("target_style") == "apa-7",
            "apa-7", result.get("task", {}))
    t.check("agent_support_recorded", len(agent) == 1, 1, agent)
    t.check("existing_author_year_preserved", "(Smith, 2020)" in body,
            "(Smith, 2020)", body)
    t.check("new_author_year_marker_visible", re.search(r"\(Lee,\s*2021\)", body) is not None,
            "(Lee, 2021)", body)
    t.check("two_author_year_occurrences_after_insert",
            sum(o.get("dialect") == "author-year" for o in markers) == 2,
            2, markers)
    t.check("no_numeric_marker_substitution",
            not any(o.get("dialect", "").startswith("numeric") for o in markers),
            "author-year only", markers)
    return t.finish()


def protected_case(kind):
    if kind == "code":
        test_id = "A05_code_fence_agent_support_protected"
        ms = ("# 代码保护区\n\n```text\n"
              " 已有研究表明，modular citation alpha beta gamma delta improves reproducibility.\n"
              "```\n")
        needle = "modular citation"
        desc = "代码块内即使收到合法 Agent support 也不得插入或改字"
    else:
        test_id = "A06_url_agent_support_protected"
        ms = ("# URL 保护区\n\n"
              "已有研究表明，modular citation alpha beta gamma delta；参见 https://example.com/resource.\n")
        needle = "https://example.com/"
        desc = "URL 内插入点即使收到合法 Agent support 也不得被绕过"
    t, d, ctx, base, dossier, base_final = make_case(
        test_id, desc, {"manuscript.md": ms, "library.bib": BIB_AMBIG},
        minimal_fix="保持二次插入前的 find_protected_spans 检查；若失败，在应用 edits 前再按最终偏移拒绝保护区补丁。")
    claim = uncited_claim(dossier, needle)
    if not require_claim(t, claim):
        return t.finish()
    t.check("baseline_did_not_auto_insert_target", not ctx.get("gap_insertions"),
            "no baseline insertion", ctx.get("gap_insertions"), prerequisite=True)
    rid = claim["top_candidates"][0]["record_id"]
    judgment = {"claim_id": claim["claim_id"], "verdict": "support", "record_id": rid,
                "reasoning": DISCLAIMER, "confidence": 0.9}
    proc, result, final, out = apply_judgments(t, d, [judgment])
    skipped = (result.get("insertion") or {}).get("skipped") or []
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("protected_region_skip_logged",
            any(x.get("cand_id") == claim["claim_id"] and x.get("reason") == "protected_region"
                for x in skipped), "protected_region", skipped)
    t.check("no_agent_insertion", not agent_insertions(result), [], agent_insertions(result))
    t.check("protected_manuscript_byte_identical_to_baseline", final == base_final,
            base_final, final)
    t.check("original_protected_source_retained", ms in final if "## 参考文献" not in ms else True,
            "original protected text remains a prefix", final)
    return t.finish()


def normalized_result(result):
    value = copy.deepcopy(result)
    value.pop("runtime_metrics", None)
    value.pop("artifacts", None)
    return value


def test_apply_twice_deterministic():
    t, d, ctx, base, dossier, base_final = make_case(
        "A07_apply_judgments_twice_key_artifacts_identical",
        "apply_judgments 同一输入与判断运行两次，关键成品和规范化结果一致",
        {"manuscript.md": CLAIM_MS, "library.bib": BIB_AMBIG},
        minimal_fix="answer.md 不应嵌入每次变化的 wall-clock 耗时；将耗时仅留在 runtime_metrics，或对人读成品使用稳定字段。")
    claim = uncited_claim(dossier)
    if not require_claim(t, claim):
        return t.finish()
    rid = claim["top_candidates"][0]["record_id"]
    judgment = {"claim_id": claim["claim_id"], "verdict": "support", "record_id": rid,
                "reasoning": DISCLAIMER, "confidence": 0.9}
    p1, r1, f1, out1 = apply_judgments(t, d, [judgment], "run1")
    # Reuse exactly the same JSONL bytes and input for run2.
    jp = d / "run1_judgments.jsonl"
    out2, work2 = d / "run2_out", d / "run2_work"
    cmd = [sys.executable, str(APPLY), "--input", str(d / "input"), "--work", str(work2),
           "--out", str(out2), "--judgments", str(jp)]
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    p2 = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=120)
    (d / "run2_stdout.txt").write_text(p2.stdout, encoding="utf-8")
    (d / "run2_stderr.txt").write_text(p2.stderr, encoding="utf-8")
    t.entry["commands"].append({"label": "run2", "argv": cmd, "returncode": p2.returncode,
                                "stdout_path": str(d / "run2_stdout.txt"),
                                "stderr_path": str(d / "run2_stderr.txt")})
    r2 = load_json(out2 / "result.json")
    key_files = ["revised_manuscript.md", "reference_list.txt", "library.bib", "library.json",
                 "mapping_table.csv", "change_log.csv", "claim_dossier.json", "insertion_log.json",
                 "answer.md", "report.md"]
    comparisons = {}
    for name in key_files:
        a, b = out1 / name, out2 / name
        comparisons[name] = {
            "run1_path": str(a), "run2_path": str(b),
            "run1_exists": a.is_file(), "run2_exists": b.is_file(),
            "run1_sha256": sha_bytes(a.read_bytes()) if a.is_file() else None,
            "run2_sha256": sha_bytes(b.read_bytes()) if b.is_file() else None,
            "identical": a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes(),
        }
    t.entry["key_artifact_comparisons"] = comparisons
    n1, n2 = normalized_result(r1), normalized_result(r2)
    differing_top_keys = sorted(k for k in set(n1) | set(n2) if n1.get(k) != n2.get(k))
    t.entry["normalized_result_diff_top_keys"] = differing_top_keys
    t.check("both_apply_runs_exit_zero", p1.returncode == 0 and p2.returncode == 0,
            [0, 0], [p1.returncode, p2.returncode])
    t.check("all_key_artifacts_identical", all(x["identical"] for x in comparisons.values()),
            "all byte-identical", comparisons)
    t.check("normalized_result_identical", n1 == n2, [], differing_top_keys)
    return t.finish()


def existing_group_dossier(dossier):
    return next((x for x in dossier.get("claims") or []
                 if x.get("subject_type") == "existing_citation" and
                 len(x.get("cited_record_ids") or []) >= 3), None)


def test_existing_multi_pair_coverage():
    ms = """# 多文献逐对覆盖

已有研究联合报告了甲、乙、丙三类独立结果[1,2,3]。

## 参考文献

[1] Alpha, A. Mechanism fixture alpha[J]. Journal, 2020, 1(1): 1-2.
[2] Beta, B. Mechanism fixture beta[J]. Journal, 2021, 2(1): 3-4.
[3] Gamma, C. Mechanism fixture gamma[J]. Journal, 2022, 3(1): 5-6.
"""
    t, d, ctx, base, dossier, base_final = make_case(
        "A08_existing_multi_reference_pairwise_coverage",
        "一个已有引用点含三条文献时，必须形成并合并三个独立 citation-record 判断",
        {"manuscript.md": ms},
        minimal_fix="保持 review_required 按 cited_record_ids 展开，并以 (claim_id, record_id) 作为 accepted/missing 键。")
    item = existing_group_dossier(dossier)
    t.check("three_record_existing_citation_fixture", item is not None,
            "existing citation with three cited_record_ids", dossier.get("claims"), prerequisite=True)
    if item is None:
        return t.finish()
    ids = item["cited_record_ids"]
    verdicts = ["support", "partial", "no_support"]
    judgments = [{"claim_id": item["claim_id"], "record_id": rid, "verdict": verdict,
                  "reasoning": DISCLAIMER, "confidence": 0.5}
                 for rid, verdict in zip(ids, verdicts)]
    proc, result, final, out = apply_judgments(t, d, judgments)
    matches = result.get("claim_source_matches") or []
    got = {(x.get("claim_id"), x.get("record_id")): x.get("verdict") for x in matches}
    expected = {(item["claim_id"], rid): verdict for rid, verdict in zip(ids, verdicts)}
    coverage = result.get("semantic_coverage") or {}
    markers = scan_manuscript.scan_markers(scan_manuscript.split_body_and_refs(final)[0])
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("dossier_review_required_has_three_pairs", len(item.get("review_required") or []) == 3,
            3, item.get("review_required"))
    t.check("all_three_pair_judgments_merged", got == expected, expected, got)
    t.check("semantic_coverage_complete_three_of_three",
            coverage.get("required") == 3 and coverage.get("judged") == 3 and
            coverage.get("complete") is True and not coverage.get("missing") and
            not coverage.get("rejected"), "3/3 complete", coverage)
    t.check("grouped_existing_citation_still_present",
            any(set(o.get("numbers") or []) == {1, 2, 3} for o in markers),
            "expanded numbers {1,2,3}", markers)
    return t.finish()


def test_no_support_preserves_existing():
    ms = """# 已有引用否定判断

已有研究记录了机制测试结果[1]。

## 参考文献

[1] Alpha, A. Mechanism fixture alpha[J]. Journal, 2020, 1(1): 1-2.
"""
    t, d, ctx, base, dossier, base_final = make_case(
        "A09_no_support_does_not_delete_existing_citation",
        "已有引用的 no_support 只进入人工复核，不得删除正文引用或文献条目",
        {"manuscript.md": ms},
        minimal_fix="已有引用判断不得进入缺引撤销逻辑；保留 occurrence/binding，并只写 semantic_citation_review。")
    item = next((x for x in dossier.get("claims") or []
                 if x.get("subject_type") == "existing_citation"), None)
    t.check("existing_citation_fixture_detected", item is not None and
            len(item.get("cited_record_ids") or []) == 1,
            "one existing citation-record pair", dossier.get("claims"), prerequisite=True)
    if item is None:
        return t.finish()
    rid = item["cited_record_ids"][0]
    judgment = {"claim_id": item["claim_id"], "record_id": rid, "verdict": "no_support",
                "reasoning": DISCLAIMER, "confidence": 0.8}
    proc, result, final, out = apply_judgments(t, d, [judgment])
    body = scan_manuscript.split_body_and_refs(final)[0]
    markers = scan_manuscript.scan_markers(body)
    matches = result.get("claim_source_matches") or []
    reviews = result.get("manual_review") or []
    refs = result.get("references") or []
    t.check("apply_exit_zero", proc.returncode == 0, 0, proc.returncode)
    t.check("existing_marker_retained", any(1 in (o.get("numbers") or []) for o in markers),
            "citation number 1 remains", markers)
    t.check("existing_reference_entry_retained",
            any(x.get("record_id") == rid for x in refs), rid, refs)
    t.check("no_support_judgment_recorded",
            any(x.get("claim_id") == item["claim_id"] and x.get("record_id") == rid and
                x.get("verdict") == "no_support" for x in matches), "no_support match", matches)
    t.check("manual_review_created_without_deletion",
            any(x.get("kind") == "semantic_citation_review" and x.get("record_id") == rid
                for x in reviews), "semantic_citation_review", reviews)
    return t.finish()


def main():
    global OUT, CASES
    parser = argparse.ArgumentParser(description="citation-manager 独立红蓝对抗回归")
    parser.add_argument("--out", default=None, help="隔离输出目录；默认创建新的临时目录")
    args = parser.parse_args()
    OUT = Path(args.out).resolve() if args.out else Path(tempfile.mkdtemp(prefix="citation_adversarial_"))
    CASES = OUT / "cases"
    CASES.mkdir(parents=True, exist_ok=True)
    before = source_hashes()
    tests = [
        test_invalid_record_id,
        test_partial_no_auto_insert,
        test_latex_bibliography_agent_support,
        test_apa_author_year_agent_support,
        lambda: protected_case("code"),
        lambda: protected_case("url"),
        test_apply_twice_deterministic,
        test_existing_multi_pair_coverage,
        test_no_support_preserves_existing,
    ]
    entries = []
    for fn in tests:
        try:
            entries.append(fn())
        except Exception as exc:
            test_id = getattr(fn, "__name__", "unknown")
            error_path = CASES / f"{test_id}_harness_error.txt"
            error_path.parent.mkdir(parents=True, exist_ok=True)
            error_path.write_text(traceback.format_exc(), encoding="utf-8")
            entries.append({"id": test_id, "status": "FAIL",
                            "errors": [f"{type(exc).__name__}: {exc}"],
                            "traceback_path": str(error_path), "assertions": []})
    after = source_hashes()
    source_integrity = {"all_unchanged": before == after, "before": before, "after": after,
                        "changed_paths": sorted(k for k in set(before) | set(after)
                                                if before.get(k) != after.get(k))}
    dump_json(OUT / "source_hashes.json", source_integrity)
    counts = {s: sum(e.get("status") == s for e in entries)
              for s in ("PASS", "FAIL", "INVALID")}
    failures = [{"id": e["id"], "failed_assertions": e.get("failed_assertions") or [],
                 "errors": e.get("errors") or [], "minimal_fix": e.get("minimal_fix")}
                for e in entries if e.get("status") == "FAIL"]
    report = {
        "schema": "citation/adversarial-red-test/v1",
        "target": str(REPO),
        "script": str(Path(__file__).resolve()),
        "report_path": str(OUT / "report.json"),
        "overall_status": "FAIL" if counts["FAIL"] else ("INVALID" if counts["INVALID"] else "PASS"),
        "total": len(entries), **counts,
        "mechanism_test_disclaimer": DISCLAIMER,
        "source_integrity": {"all_unchanged": source_integrity["all_unchanged"],
                             "changed_paths": source_integrity["changed_paths"],
                             "manifest_path": str(OUT / "source_hashes.json")},
        "failures": failures,
        "tests": entries,
    }
    dump_json(OUT / "report.json", report)
    print(json.dumps({"overall_status": report["overall_status"], "total": len(entries),
                      **counts, "report": str(OUT / "report.json")}, ensure_ascii=False))
    for e in entries:
        print(f"[{e.get('status')}] {e.get('id')}")
        for a in e.get("failed_assertions") or []:
            print(f"  - {a.get('name')}: expected={a.get('expected')} actual={a.get('actual')}")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
