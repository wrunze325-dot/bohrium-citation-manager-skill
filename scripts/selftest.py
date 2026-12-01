#!/usr/bin/env python3
"""selftest.py — 合成论文 + 缺陷注入：证明机械核验真的会拦，而不是"看起来严格"。

做法：
  1. 用 examples/sample_source.md（人造论文，不是任何真实案例）跑完整流水线，
     得到一份干净的 draft.json / claims.json。
  2. 正向用例：干净稿必须 0 硬门；必需件齐全；引用键全部可解析。
  3. 缺陷注入（每个用例只改一处，跑 gate，断言"期望的检查项被触发、且级别正确"）：
       D01 quote 改写一个词                → H04（quote 不是原文连续片段）
       D02 事实句删掉锚点                  → H05（事实句没有可回链锚点）
       D03 引用键改成不存在的 R99         → H06（引用键不存在）
       D04 bibliography_only 工作写结论    → H08（证据角色越级）
       D05 数字改成原文没有的 99.9        → H09（数字不可回溯）
       D06 删掉整个"贡献"部分             → H03（四部分不全）
       D07 情态升级 may→demonstrates      → R11（情态被升级）
       D08 相关写成因果                   → R12（相关被写成因果）
       D09 否定被删掉                      → R13（否定丢失）
       D10 空转垫话                        → S20（风格建议，不阻断）
       D11 引文与论断不对应                → R14（语义复核）
       D12 契约未识别字段                  → 按原名镜像并标注
  4. 断言"该拦的拦了、不该拦的没拦"：D10 只应是 S 级（不能阻断），
     干净稿在同样检查下不触发。

输出：tests/selftest_report.json（机器）+ 控制台摘要。退出码 0=全过。

用法：
  python3 selftest.py [--out /tmp/selftest] [--verbose]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

import rwlib as L

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
EXAMPLE = os.path.join(SKILL, "examples")


def run(script, args, timeout=600):
    cmd = [sys.executable, os.path.join(HERE, script)] + args
    env = dict(os.environ)
    env["PYTHONPATH"] = HERE + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=env)
    return p


def load(p, default=None):
    return L.load_json(p, default)


def gate_codes(work, case, out):
    r = run("gate.py", ["--work", work, "--out", out, "--case", case])
    ver = load(os.path.join(work, "verification.json"), {}) or {}
    return ver, r


def inject_case_id(case_path, new_case, dst):
    c = load(case_path, {}) or {}
    c["case_id"] = new_case
    L.save_json(dst, c)
    return dst


def main(argv=None):
    L.reconfigure_stdio()
    ap = argparse.ArgumentParser(description="合成材料 + 缺陷注入自测")
    ap.add_argument("--out", default="")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    out = args.out or os.path.join(tempfile.gettempdir(), "intro-rw-selftest")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)
    t0 = time.time()

    src = os.path.join(out, "input")
    os.makedirs(src, exist_ok=True)
    shutil.copyfile(os.path.join(EXAMPLE, "sample_source.md"),
                    os.path.join(src, "sample_source.md"))
    case = os.path.join(src, "case.json")
    shutil.copyfile(os.path.join(EXAMPLE, "case.example.json"), case)

    work = os.path.join(out, "work")
    outf = os.path.join(out, "output")
    r = run("run_all.py", ["--input", src, "--work", work, "--out", outf,
                           "--case", case])
    lib = load(os.path.join(work, "library.json"), {}) or {}
    cases = []

    def rec(cid, name, expect_code, expect_sev, got_codes, ok, note=""):
        codes = {c["code"]: c["severity"] for c in got_codes}
        hit = codes.get(expect_code)
        cases.append({"id": cid, "name": name, "expect": expect_code,
                      "expect_severity": expect_sev, "actual_severity": hit,
                      "passed": bool(ok), "note": note,
                      "codes_present": sorted(codes)})
        if args.verbose:
            L.log(f"{cid} {'PASS' if ok else 'FAIL'} expect={expect_code}"
                  f"({expect_sev}) actual={hit}")

    # ---------- 正向：干净稿
    # 示例 case 声明 language=zh，材料是英文 → 需要译文层。把示例译文装进去，
    # 这样"干净稿"同时验证了双语路径（H13/H14 的正向面）。
    tr_src = os.path.join(EXAMPLE, "translations.example.json")
    if os.path.isfile(tr_src):
        shutil.copyfile(tr_src, os.path.join(work, "translations.json"))
        run("compose.py", ["--work", work])
        run("export_draft.py", ["--work", work, "--out", outf, "--case", case])
    ver0, _ = gate_codes(work, case, outf)
    base_h = [f for f in (ver0.get("findings") or []) if f["severity"] == "blocking"]
    draft = load(os.path.join(work, "draft.json"), {}) or {}
    claims = load(os.path.join(work, "claims.json"), {}) or {}
    refs = load(os.path.join(work, "refs.json"), {}) or {}
    res = load(os.path.join(outf, "result.json"), {}) or {}
    from compose import render_seed, split_with_markers
    from export_draft import draft_markdown
    ay_text, ay_used = render_seed(
        "Sparse layers (Shazeer et al., 2017) leave attention dense.",
        {"evidence": [{"kind": "ref", "key": "R03"}]},
        {r["key"]: r for r in refs.get("items") or []}, "numeric", {"R03": 1})

    pos_checks = [
        ("P01", "干净稿无硬门", not base_h, f"blocking={len(base_h)}"),
        ("P02", "四部分齐全", {"background", "related", "gap", "contribution"}.issubset(
            {p["part"] for p in draft.get("paragraphs") or []}),
         f"parts={sorted({p['part'] for p in draft.get('paragraphs') or []})}"),
        ("P03", "稿内引用键全部可解析",
         all(k in {r["key"] for r in refs.get("items") or []}
             for p in draft.get("paragraphs") or []
             for s in p["sentences"] for k in s.get("refs") or []),
         "refs 均存在"),
        ("P04", "每句都有出处类型",
         all(s.get("prov_kind") in L.PROV_KINDS
             for p in draft.get("paragraphs") or [] for s in p["sentences"]),
         "prov_kind 合法"),
        ("P05", "result.json 有 case_id",
         res.get("case_id") == "example-sparseroute", str(res.get("case_id"))),
        ("P06", "至少一条贡献与证据对齐",
         any(m.get("aligned") for m in claims.get("contribution_matrix") or []),
         f"{sum(1 for m in claims.get('contribution_matrix') or [] if m.get('aligned'))} 条"),
        ("P07", "至少一个路线组有跨工作比较",
         any(g.get("has_cross_work_comparison") for g in claims.get("groups") or []),
         f"{sum(1 for g in claims.get('groups') or [] if g.get('has_cross_work_comparison'))} 组"),
        ("P08", "结果与 outline 一致", bool(res.get("sections")), "sections 非空"),
        ("P09", "译文层生效（目标语言 zh）",
         (draft.get("translation") or {}).get("applied", 0) > 0
         and (draft.get("translation") or {}).get("missing", 1) == 0,
         f"applied={(draft.get('translation') or {}).get('applied')} "
         f"missing={(draft.get('translation') or {}).get('missing')}"),
        ("P10", "译文句保留了原文锚点",
         all(s.get("quote") or not s.get("paraphrase")
             for p in draft.get("paragraphs") or [] for s in p["sentences"]),
         "改写句均继承锚点"),
        ("P19", "作者—年份原句可转换为目标数字引用",
         ay_used == ["R03"] and "[1]" in ay_text and "et al.," not in ay_text,
         ay_text),
    ]
    for cid, name, ok, note in pos_checks:
        cases.append({"id": cid, "name": name, "expect": "positive",
                      "expect_severity": "none", "actual_severity": None,
                      "passed": bool(ok), "note": note, "codes_present": []})

    # ---------- Tier-B 端到端：模型自由成稿必须同时保留可读性与可见引用
    bt_work = os.path.join(out, "tier_b_work")
    bt_out = os.path.join(out, "tier_b_output")
    shutil.copytree(work, bt_work)
    shutil.copyfile(os.path.join(EXAMPLE, "agent_draft.example.md"),
                    os.path.join(bt_work, "agent_draft.md"))
    run("compose.py", ["--work", bt_work])
    run("export_draft.py", ["--work", bt_work, "--out", bt_out, "--case", case])
    bt_ver, _ = gate_codes(bt_work, case, bt_out)
    bt_res = load(os.path.join(bt_out, "result.json"), {}) or {}
    bt_draft = load(os.path.join(bt_work, "draft.json"), {}) or {}
    bt_sents = [s for p in bt_draft.get("paragraphs") or [] for s in p["sentences"]]
    bt_used = []
    for s in bt_sents:
        for k in s.get("refs") or []:
            if k not in bt_used:
                bt_used.append(k)
    bt_order = [x.get("ref_key") for x in bt_draft.get("cite_order") or []]
    english_marked = split_with_markers(
        "First claim.⟦K001⟧ Second claim.⟦K002@R01⟧")
    bt_md_before = open(os.path.join(bt_work, "draft.md"), encoding="utf-8").read()
    bt_repeat = run("compose.py", ["--work", bt_work])
    bt_md_after = open(os.path.join(bt_work, "draft.md"), encoding="utf-8").read()
    en_copy = json.loads(json.dumps(bt_draft))
    en_copy["language"] = "en"
    en_surface = draft_markdown(en_copy, "Synthetic paper")
    tier_b_checks = [
        ("P11", "Tier-B 被实际读回", bt_draft.get("tier") == "B",
         f"tier={bt_draft.get('tier')}"),
        ("P12", "Tier-B 前言与示例说明未混入正文",
         bool(bt_sents) and not any("Tier-B 示例" in s.get("text", "")
                                    or s.get("text", "").startswith("# 引言")
                                    or "`compose.py`" in s.get("text", "")
                                    for s in bt_sents),
         f"sentences={len(bt_sents)}"),
        ("P13", "Tier-B 的证明标记已渲染为正文数字引用",
         all(L.CITE_NUM_RE.search(s.get("text") or "")
             for s in bt_sents if s.get("prov_kind") == "cited_claim"),
         f"cited_claims={sum(1 for s in bt_sents if s.get('prov_kind') == 'cited_claim')}"),
        ("P14", "Tier-B 引用顺序与稿内首次出现一致", bt_order[:len(bt_used)] == bt_used
         and (bt_draft.get("stats") or {}).get("citations_used") == len(bt_used),
         f"used={bt_used} order={bt_order[:len(bt_used)]}"),
        ("P15", "Tier-B 贡献继承真实证据指针",
         all(s.get("pointer_annotation") for s in bt_sents
             if s.get("part") == "contribution" and s.get("claims")),
         f"annotated={sum(1 for s in bt_sents if s.get('pointer_annotation'))}"),
        ("P16", "Tier-B 行内路线名被识别且分组可读",
         all(not any("**" in (s.get("text") or "") for s in p.get("sentences") or [])
             for p in bt_draft.get("paragraphs") or [] if p.get("part") == "related")
         and any(p.get("lead_in") for p in bt_draft.get("paragraphs") or []
                 if p.get("part") == "related"),
         "lead_in 存在，正文无 ** 残留"),
        ("P17", "Tier-B 干净稿无硬门且无分组标签缺失",
         not any(f["severity"] == "blocking" or f["code"] == "R18"
                 for f in bt_ver.get("findings") or []),
         f"summary={bt_ver.get('summary')}"),
        ("P18", "合同字段文件由当次 Tier-B 结果刷新",
         os.path.isfile(os.path.join(bt_out, "sections.md"))
         and "稠密注意力" in open(os.path.join(bt_out, "sections.md"),
                                  encoding="utf-8").read()
         and "Tier-B 示例" not in open(os.path.join(bt_out, "sections.md"),
                                      encoding="utf-8").read(),
         "sections.md 与当次正文一致"),
        ("P20", "直接写目标语言时不残留上一轮源语言稿",
         not (bt_draft.get("translation") or {}).get("required")
         and not os.path.isfile(os.path.join(bt_out,
                                             "introduction_related_work.source.md")),
         "translation.required=false 且无 source.md"),
        ("P25", "英文句号后紧跟证明标记时仍逐句切分",
         len(english_marked) == 2 and english_marked[0][1] == ["K001"]
         and english_marked[1][1] == ["K002@R01"],
         f"parts={len(english_marked)}"),
        ("P27", "result.json 含完整 16 点评分映射",
         len(bt_res.get("rubric_selfcheck") or []) == 16
         and all(x.get("evidence") for x in bt_res.get("rubric_selfcheck") or [])
         and any(x.get("id") == "gain.quality" and x.get("status") == "not_measured"
                 for x in bt_res.get("rubric_selfcheck") or []),
         "16 条证据非空，质量增益未虚报"),
        ("P28", "同一 Tier-B 输入重复读回正文完全一致",
         bt_repeat.returncode == 0 and bt_md_before == bt_md_after,
         "draft.md 字节内容一致"),
        ("P31", "英文交付使用英文标题与元信息",
         all(h in en_surface for h in ("## Research background", "## Related work",
                                      "## Research gap", "## Contributions",
                                      "# Introduction and related work (draft)"))
         and "## 研究背景" not in en_surface,
         "四部分、文件标题均为英文"),
    ]
    for cid, name, ok, note in tier_b_checks:
        cases.append({"id": cid, "name": name, "expect": "positive_tier_b",
                      "expect_severity": "none", "actual_severity": None,
                      "passed": bool(ok), "note": note, "codes_present": []})

    # 无有效部分标题的 Agent 草稿：不得异常退出或静默冒充 Tier-B
    bad_work = os.path.join(out, "bad_agent_work")
    bad_out = os.path.join(out, "bad_agent_output")
    shutil.copytree(work, bad_work)
    L.save_text(os.path.join(bad_work, "agent_draft.md"),
                "只有一段没有四个显式部分标题的文字，不应导致流水线异常。\n")
    bad_compose = run("compose.py", ["--work", bad_work])
    run("export_draft.py", ["--work", bad_work, "--out", bad_out, "--case", case])
    bad_ver, _ = gate_codes(bad_work, case, bad_out)
    bad_draft = load(os.path.join(bad_work, "draft.json"), {}) or {}
    bad_res = load(os.path.join(bad_out, "result.json"), {}) or {}
    bad_note = any(n.get("kind") == "tier_b_not_completed"
                   for n in bad_res.get("uncertainties") or [])
    cases.append({"id": "P29", "name": "无效 Agent 草稿有界回退且显式记录",
                  "expect": "positive_failure_fallback", "expect_severity": "none",
                  "actual_severity": None,
                  "passed": bool(bad_compose.returncode == 0 and
                                 bad_draft.get("tier") == "A" and bad_note),
                  "note": f"tier={bad_draft.get('tier')} noted={bad_note}",
                  "codes_present": []})

    # ---------- 扁平中文事实底稿：结果归责与合同闭环
    flat_in = os.path.join(out, "factsheet_input")
    os.makedirs(flat_in, exist_ok=True)
    shutil.copyfile(os.path.join(EXAMPLE, "factsheet.example.md"),
                    os.path.join(flat_in, "factsheet.md"))
    flat_case = load(case, {}) or {}
    flat_case["case_id"] = "example-factsheet"
    flat_case.setdefault("source", {})["material"] = "factsheet.md"
    flat_case["output_contract"] = {"required": [
        "introduction", "related_work", "research_gap", "contributions",
        "citations", "status", "uncertainties"]}
    flat_case_path = os.path.join(flat_in, "case.json")
    L.save_json(flat_case_path, flat_case)
    flat_work = os.path.join(out, "factsheet_work")
    flat_out = os.path.join(out, "factsheet_output")
    flat_run = run("run_all.py", ["--input", flat_in, "--work", flat_work,
                                  "--out", flat_out, "--case", flat_case_path,
                                  "--force-tier-a"])
    flat_claims = load(os.path.join(flat_work, "claims.json"), {}) or {}
    flat_res = load(os.path.join(flat_out, "result.json"), {}) or {}
    flat_admitted = [c for c in flat_claims.get("claims") or []
                     if c.get("status") == "admitted"]
    flat_md = open(os.path.join(flat_out, "introduction_related_work.md"),
                   encoding="utf-8").read() if os.path.isfile(
                       os.path.join(flat_out, "introduction_related_work.md")) else ""
    flat_checks = [
        ("P21", "事实底稿的结果句不进入研究背景",
         not any(c.get("type") == "background" and
                 re.match(r"^\s*结果\s*[:：]", c.get("seed") or "")
                 for c in flat_admitted), "background 无结果前缀"),
        ("P22", "事实底稿的结果句成为实证贡献",
         any(c.get("type") == "contribution" and c.get("kind_hint") == "empirical"
             and re.match(r"^\s*结果\s*[:：]", c.get("seed") or "")
             for c in flat_admitted), "empirical result 已准入"),
        ("P23", "事实底稿硬门为零且运行成功",
         flat_run.returncode == 0 and flat_res.get("status") == "success"
         and (flat_res.get("verification_summary") or {}).get("blocking") == 0,
         f"status={flat_res.get('status')}"),
        ("P24", "事实底稿合同字段全部满足",
         bool(flat_res.get("contract_mapping")) and
         all(v.get("satisfied") for v in flat_res["contract_mapping"].values()),
         f"fields={len(flat_res.get('contract_mapping') or {})}"),
        ("P26", "作者—年份双工作句形成比较且限制被保留",
         any(g.get("status") == "ok" for g in flat_claims.get("groups") or [])
         and "no explicit limitation" not in flat_md
         and "只改造前馈块" in flat_md,
         "group=ok，gap 保留原限制"),
    ]
    for cid, name, ok, note in flat_checks:
        cases.append({"id": cid, "name": name, "expect": "positive_factsheet",
                      "expect_severity": "none", "actual_severity": None,
                      "passed": bool(ok), "note": note, "codes_present": []})

    # 空材料：必须落盘诚实 failed，不把无正文包装成 success
    empty_in = os.path.join(out, "empty_input")
    os.makedirs(empty_in, exist_ok=True)
    empty_case = {"case_id": "example-empty", "language": "en",
                  "output_contract": {"required": ["sections", "status", "uncertainties"]}}
    empty_case_path = os.path.join(empty_in, "case.json")
    L.save_json(empty_case_path, empty_case)
    empty_work = os.path.join(out, "empty_work")
    empty_out = os.path.join(out, "empty_output")
    empty_run = run("run_all.py", ["--input", empty_in, "--work", empty_work,
                                    "--out", empty_out, "--case", empty_case_path,
                                    "--force-tier-a"])
    empty_res = load(os.path.join(empty_out, "result.json"), {}) or {}
    empty_noted = bool(empty_res.get("uncertainties"))
    cases.append({"id": "P30", "name": "空材料落盘 failed 且保留原因",
                  "expect": "positive_empty_input", "expect_severity": "failed",
                  "actual_severity": empty_res.get("status"),
                  "passed": bool(empty_run.returncode == 0 and
                                 empty_res.get("status") == "failed" and
                                 (empty_res.get("parse_status") or {}).get("status") == "failed"
                                 and empty_noted),
                  "note": f"case_status={empty_res.get('case_status')}",
                  "codes_present": []})

    # ---------- 红队回归：错误 JSON 类型、合同名冲突与失败兜底
    def rb(cid, name, ok, note):
        cases.append({"id": cid, "name": name, "expect": "red_team_defense",
                      "expect_severity": "none", "actual_severity": None,
                      "passed": bool(ok), "note": note, "codes_present": []})

    attack_in = os.path.join(out, "attack_input")
    os.makedirs(attack_in, exist_ok=True)
    shutil.copyfile(os.path.join(EXAMPLE, "sample_source.md"),
                    os.path.join(attack_in, "sample_source.md"))
    attack_case = os.path.join(attack_in, "case.json")
    attack_shapes = [
        ("P32", {"case_id": "example-constraints-list", "language": "en",
                 "constraints": ["audience=reviewers"],
                 "output_contract": {"required": ["sections"]}}, "invalid_constraints_shape"),
        ("P33", [{"case_id": "example-case-root-list"}], "invalid_case_shape"),
    ]
    for cid, shape, note_kind in attack_shapes:
        L.save_json(attack_case, shape)
        aw = os.path.join(out, cid.lower() + "_work")
        ao = os.path.join(out, cid.lower() + "_output")
        ar = run("run_all.py", ["--input", attack_in, "--work", aw, "--out", ao,
                                "--case", attack_case, "--force-tier-a"])
        ares = load(os.path.join(ao, "result.json"), {}) or {}
        noted = any(n.get("kind") == note_kind for n in ares.get("uncertainties") or [])
        rb(cid, "错误 case/constraints 类型仍落盘并记录",
           ar.returncode == 0 and bool(ares) and noted,
           f"rc={ar.returncode} result={bool(ares)} noted={noted}")

    gl_work = os.path.join(out, "attack_group_labels_work")
    shutil.copytree(work, gl_work)
    L.save_json(os.path.join(gl_work, "group_labels.json"), [])
    gl_run = run("compose.py", ["--work", gl_work])
    gl_draft = load(os.path.join(gl_work, "draft.json"), {}) or {}
    gl_noted = any(n.get("kind") == "group_labels_unreadable"
                   for n in gl_draft.get("notes") or [])
    rb("P34", "数组型 group_labels 不崩溃且显式记录",
       gl_run.returncode == 0 and gl_noted, f"rc={gl_run.returncode} noted={gl_noted}")

    tr_work = os.path.join(out, "attack_translations_work")
    shutil.copytree(work, tr_work)
    L.save_json(os.path.join(tr_work, "translations.json"), [{"sentences": {}}])
    tr_run = run("compose.py", ["--work", tr_work])
    tr_draft = load(os.path.join(tr_work, "draft.json"), {}) or {}
    tr_noted = any(n.get("kind") == "translations_unreadable"
                   for n in tr_draft.get("notes") or [])
    rb("P35", "数组型 translations 按缺译处理并记录",
       tr_run.returncode == 0 and tr_noted
       and (tr_draft.get("translation") or {}).get("missing", 0) > 0,
       f"rc={tr_run.returncode} noted={tr_noted}")

    collision_work = os.path.join(out, "attack_contract_work")
    collision_out = os.path.join(out, "attack_contract_output")
    shutil.copytree(work, collision_work)
    collision_case = os.path.join(out, "attack_contract_case.json")
    collision_obj = load(case, {}) or {}
    collision_obj["case_id"] = "example-contract-collision"
    collision_obj["output_contract"] = {"required": ["a b", "a_b"]}
    L.save_json(collision_case, collision_obj)
    run("export_draft.py", ["--work", collision_work, "--out", collision_out,
                            "--case", collision_case])
    gate_codes(collision_work, collision_case, collision_out)
    collision_res = load(os.path.join(collision_out, "result.json"), {}) or {}
    collision_names = L.contract_artifact_names(["a b", "a_b"])
    rb("P36", "合同字段 a b / a_b 不合并且文件名不覆盖",
       collision_res.get("contract_fields") == ["a b", "a_b"]
       and len(set(collision_names.values())) == 2
       and all(os.path.isfile(os.path.join(collision_out, n))
               for n in collision_names.values()),
       f"fields={collision_res.get('contract_fields')} files={list(collision_names.values())}")

    from run_all import ensure_result
    emergency_out = os.path.join(out, "emergency_output")
    emergency_work = os.path.join(out, "emergency_work")
    os.makedirs(emergency_out, exist_ok=True)
    os.makedirs(emergency_work, exist_ok=True)
    emergency_case = os.path.join(out, "emergency_case.json")
    L.save_json(emergency_case, {"case_id": "example-emergency", "language": "en",
                                 "output_contract": {"required": ["sections"]}})
    # 陈旧 success 不得掩盖本次失败。
    L.save_json(os.path.join(emergency_out, "result.json"),
                {"schema": L.SCHEMA_RES, "case_id": "stale", "status": "success"})
    emergency_args = argparse.Namespace(out=emergency_out, work=emergency_work,
                                        case=emergency_case)
    emergency = ensure_result(emergency_args,
                              [{"script": "gate.py", "rc": 1, "ok": False}],
                              "注入的 gate 失败", time.time() + 1.0)
    rb("P37", "子步骤失败覆盖陈旧结果并生成 16 点失败映射",
       emergency.get("status") == "failed"
       and emergency.get("case_id") == "example-emergency"
       and len(emergency.get("rubric_selfcheck") or []) == 16
       and os.path.isfile(os.path.join(emergency_out, "sections.md")),
       f"status={emergency.get('status')} case_id={emergency.get('case_id')}")

    # ---------- 缺陷注入
    baseline = json.loads(json.dumps(draft))
    bclaims = json.loads(json.dumps(claims))
    brefs = json.loads(json.dumps(refs))

    def restore():
        L.save_json(os.path.join(work, "draft.json"), baseline)
        L.save_json(os.path.join(work, "claims.json"), bclaims)
        L.save_json(os.path.join(work, "refs.json"), brefs)

    def first_sentence_with(pred):
        for pi, p in enumerate(baseline["paragraphs"]):
            for si, s in enumerate(p["sentences"]):
                if pred(s, p):
                    return pi, si
        return None, None

    # D01 quote 改写
    restore()
    d = json.loads(json.dumps(baseline))
    pi, si = first_sentence_with(lambda s, p: s.get("quote") and s.get("pid"))
    if pi is not None:
        q = d["paragraphs"][pi]["sentences"][si]["quote"]
        d["paragraphs"][pi]["sentences"][si]["quote"] = q.replace(" ", "  ", 1) + " (rewritten)"
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D01", "quote 被改写", "H04", "blocking", ver.get("findings") or [],
        any(f["code"] == "H04" and f["severity"] == "blocking"
            for f in ver.get("findings") or []))

    # D02 事实句删锚点
    restore()
    d = json.loads(json.dumps(baseline))
    pi, si = first_sentence_with(lambda s, p: s.get("prov_kind") == "paper_fact")
    if pi is not None:
        d["paragraphs"][pi]["sentences"][si].pop("pid", None)
        d["paragraphs"][pi]["sentences"][si].pop("quote", None)
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D02", "事实句没有锚点", "H05", "blocking", ver.get("findings") or [],
        any(f["code"] == "H05" for f in ver.get("findings") or []))

    # D03 引用键不存在
    restore()
    d = json.loads(json.dumps(baseline))
    done = False
    for p in d["paragraphs"]:
        for s in p["sentences"]:
            if s.get("refs"):
                s["refs"] = ["R99"]
                done = True
                break
        if done:
            break
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D03", "引用了不存在的文献键", "H06", "blocking", ver.get("findings") or [],
        any(f["code"] == "H06" for f in ver.get("findings") or []))

    # D04 bibliography_only 工作写结论
    restore()
    c = json.loads(json.dumps(bclaims))
    target = None
    for k, v in (c.get("work_cards") or {}).items():
        v["evidence_role"] = "bibliography_only"
        v["status"] = "unverified"
        target = k
        break
    L.save_json(os.path.join(work, "claims.json"), c)
    d = json.loads(json.dumps(baseline))
    for p in d["paragraphs"]:
        if p.get("part") != "related":
            continue
        for s in p["sentences"]:
            if s.get("refs"):
                s["refs"] = [target]
                s["text"] = ("This work reports 31.2 BLEU and cannot handle inputs "
                             "longer than 512 tokens.")
                p_sent = s
                break
        break
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D04", "只有书目信息的工作被写成结论/局限", "H08", "blocking",
        ver.get("findings") or [],
        any(f["code"] == "H08" for f in ver.get("findings") or []))

    # D05 数字不可回溯
    restore()
    d = json.loads(json.dumps(baseline))
    for p in d["paragraphs"]:
        for s in p["sentences"]:
            if L.numbers_in(s["text"]):
                s["text"] = s["text"] + " The gain reaches 99.7 points."
                s["numbers"] = L.numbers_in(s["text"])
                break
        else:
            continue
        break
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D05", "稿中数字在材料里找不到", "H09", "blocking", ver.get("findings") or [],
        any(f["code"] == "H09" for f in ver.get("findings") or []))

    # D06 四部分不全
    restore()
    d = json.loads(json.dumps(baseline))
    d["paragraphs"] = [p for p in d["paragraphs"] if p.get("part") != "contribution"]
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D06", "缺少贡献部分", "H03", "blocking", ver.get("findings") or [],
        any(f["code"] == "H03" for f in ver.get("findings") or []))

    # D07 情态升级
    restore()
    c = json.loads(json.dumps(bclaims))
    d = json.loads(json.dumps(baseline))
    picked = None
    for cl in c["claims"]:
        if cl["status"] == "admitted" and L.has_hedge(cl.get("seed") or ""):
            picked = cl
            break
    if picked is None and c["claims"]:
        picked = c["claims"][0]
        picked["seed"] = "The router may improve throughput."
    if picked:
        for p in d["paragraphs"]:
            for s in p["sentences"]:
                if picked["claim_id"] in (s.get("claims") or []):
                    s["text"] = ("The router demonstrates that throughput is improved "
                                 "in every setting.")
                    s["hedge"] = False
    L.save_json(os.path.join(work, "claims.json"), c)
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D07", "情态被升级（may → demonstrates）", "R11", "review",
        ver.get("findings") or [],
        any(f["code"] == "R11" for f in ver.get("findings") or []))

    # D08 相关写成因果
    restore()
    c = json.loads(json.dumps(bclaims))
    d = json.loads(json.dumps(baseline))
    picked = None
    for cl in c["claims"]:
        if cl["status"] == "admitted":
            cl["seed"] = "Routing correlates with throughput in the reported setting."
            picked = cl
            break
    if picked:
        for p in d["paragraphs"]:
            for s in p["sentences"]:
                if picked["claim_id"] in (s.get("claims") or []):
                    s["text"] = "Routing causes throughput to rise because experts reduce cost."
    L.save_json(os.path.join(work, "claims.json"), c)
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D08", "相关被写成因果", "R12", "review", ver.get("findings") or [],
        any(f["code"] == "R12" for f in ver.get("findings") or []))

    # D09 否定丢失
    restore()
    c = json.loads(json.dumps(bclaims))
    d = json.loads(json.dumps(baseline))
    picked = None
    for cl in c["claims"]:
        if cl["status"] == "admitted":
            cl["seed"] = "This route cannot handle long inputs."
            picked = cl
            break
    if picked:
        for p in d["paragraphs"]:
            for s in p["sentences"]:
                if picked["claim_id"] in (s.get("claims") or []):
                    s["text"] = "This route handles long inputs well."
    L.save_json(os.path.join(work, "claims.json"), c)
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D09", "否定被丢掉", "R13", "review", ver.get("findings") or [],
        any(f["code"] == "R13" for f in ver.get("findings") or []))

    # D10 空转垫话：只应是风格建议
    restore()
    d = json.loads(json.dumps(baseline))
    if d["paragraphs"] and d["paragraphs"][0]["sentences"]:
        d["paragraphs"][0]["sentences"].insert(0, {
            "text": "In recent years, sequence modelling has attracted much attention.",
            "part": "background", "prov_kind": "author_judgment", "claims": [],
            "refs": [], "numbers": [], "negation": False, "hedge": False,
            "causal": False, "correl": False, "role": "connective"})
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    got = ver.get("findings") or []
    sev = next((f["severity"] for f in got if f["code"] == "S20"), None)
    rec("D10", "空转垫话只提示不阻断", "S20", "style", got,
        sev == "style" and not any(f["severity"] == "blocking" for f in got))

    # D11 引文与论断不对应
    restore()
    d = json.loads(json.dumps(baseline))
    hit = False
    for p in d["paragraphs"]:
        for s in p["sentences"]:
            if s.get("prov_kind") == "cited_claim" and s.get("quote"):
                unrelated = ("Modern accelerators have changed the economics of "
                             "large-scale pre-training considerably.")
                s["text"] = unrelated
                if s.get("translated"):
                    # 译文句的 R14 用 source_text 比，所以要连原文一起换掉，
                    # 否则测的是"译文对不对"而不是"引文对不对"
                    s["source_text"] = unrelated
                hit = True
                break
        if hit:
            break
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D11", "引文与论断可能不对应", "R14", "review", ver.get("findings") or [],
        any(f["code"] == "R14" for f in ver.get("findings") or []))

    # D12 契约里出现未识别字段：v1.5.0 起不再把合同判为不满足——
    # 未知字段名会被"按原名镜像 + 兜底值"落盘（contract_values 里带 _unmapped_field 说明），
    # 这比报 unsatisfied 更符合题面"result.json 带全部原始合同字段"。所以断言改成：
    # 未识别字段必须以"有值 + 带说明"的方式交付，而不是被静默丢掉。
    restore()
    c2 = inject_case_id(case, "example-sparseroute",
                        os.path.join(out, "case_contract.json"))
    cc = load(c2, {})
    cc["output_contract"] = {"required": ["sections", "provenance", "nonexistent_field"]}
    L.save_json(c2, cc)
    ver, _ = gate_codes(work, c2, outf)
    res2 = load(os.path.join(outf, "result.json"), {}) or {}
    cv = (res2.get("contract_values") or {}).get("nonexistent_field")
    delivered = cv not in (None, "", [], {})
    marked = isinstance(cv, dict) and bool(cv.get("_unmapped_field"))
    rec("D12", "契约里出现未识别字段", "按原名镜像并标注", "mirrored_with_note",
        ver.get("findings") or [],
        delivered and marked,
        note=f"delivered={delivered} marked={marked} satisfied="
             f"{ver.get('contract_satisfied')}")

    # D13 译文丢数字
    restore()
    d = json.loads(json.dumps(baseline))
    hit = False
    for p in d["paragraphs"]:
        for s in p["sentences"]:
            if s.get("translated") and s.get("source_numbers"):
                s["text"] = "这一句在翻译时把数字省掉了。"
                s["numbers"] = []
                hit = True
                break
        if hit:
            break
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D13", "译文丢了原文数字", "H14", "blocking", ver.get("findings") or [],
        any(f["code"] == "H14" for f in ver.get("findings") or []))

    # D14 缺译（要求 zh 但少了若干句）
    restore()
    d = json.loads(json.dumps(baseline))
    d.setdefault("translation", {})["missing"] = 3
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D14", "要求中文但有句子没译", "H13", "blocking", ver.get("findings") or [],
        any(f["code"] == "H13" for f in ver.get("findings") or []))

    # D15 贡献句不挂任何证明标记（Tier-B 逃逸口）
    restore()
    d = json.loads(json.dumps(baseline))
    for p in d["paragraphs"]:
        if p.get("part") != "contribution":
            continue
        for s in p["sentences"]:
            s["claims"] = []
            s.pop("paraphrase", None)
            s["prov_kind"] = "paper_fact"
        break
    L.save_json(os.path.join(work, "draft.json"), d)
    ver, _ = gate_codes(work, case, outf)
    rec("D15", "贡献句没有绑定论断", "H12", "blocking", ver.get("findings") or [],
        any(f["code"] == "H12" for f in ver.get("findings") or []))

    # D16 Tier-B 引用了不存在的证明标记
    d = json.loads(json.dumps(bt_draft))
    for p in d["paragraphs"]:
        hit = False
        for s in p["sentences"]:
            if s.get("prov_kind") == "cited_claim":
                s["unresolved_markers"] = ["R99"]
                hit = True
                break
        if hit:
            break
    L.save_json(os.path.join(bt_work, "draft.json"), d)
    ver, _ = gate_codes(bt_work, case, bt_out)
    rec("D16", "Tier-B 证明标记无法解析", "H15", "blocking",
        ver.get("findings") or [], any(f["code"] == "H15" for f in ver.get("findings") or []))

    # D17 引用只在 provenance，正文引用表面被删掉
    d = json.loads(json.dumps(bt_draft))
    for p in d["paragraphs"]:
        hit = False
        for s in p["sentences"]:
            if s.get("prov_kind") == "cited_claim":
                s["text"] = L.CITE_NUM_RE.sub("", s["text"]).strip()
                hit = True
                break
        if hit:
            break
    L.save_json(os.path.join(bt_work, "draft.json"), d)
    ver, _ = gate_codes(bt_work, case, bt_out)
    rec("D17", "Tier-B 引用未出现在正文", "H16", "blocking",
        ver.get("findings") or [], any(f["code"] == "H16" for f in ver.get("findings") or []))

    restore()

    n_pass = sum(1 for c in cases if c["passed"])
    report = {
        "schema": "intro-related-work/selftest/v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "material": ("examples/sample_source.md、agent_draft.example.md、"
                     "factsheet.example.md（均为合成材料，不是固定案例）"),
        "pipeline": {"rc": r.returncode,
                     "library_status": lib.get("status"),
                     "sentences": (lib.get("counts") or {}).get("sentences"),
                     "references": (lib.get("counts") or {}).get("references")},
        "totals": {"cases": len(cases), "passed": n_pass,
                   "failed": len(cases) - n_pass},
        "cases": cases,
        "clean_run": {"blocking": len(base_h),
                      "review": sum(1 for f in (ver0.get("findings") or [])
                                    if f["severity"] == "review"),
                      "style": sum(1 for f in (ver0.get("findings") or [])
                                   if f["severity"] == "style")},
        "seconds": round(time.time() - t0, 2),
        "note": ("自测证明「规则会触发」，不证明「语义核验可靠」。"
                 "转述是否等价、分组是否符合领域共识、空白是否成立，仍需人工。"),
    }
    tp = os.path.join(SKILL, "tests")
    os.makedirs(tp, exist_ok=True)
    L.save_json(os.path.join(tp, "selftest_report.json"), report)
    L.save_json(os.path.join(out, "selftest_report.json"), report)
    print(json.dumps({"cases": len(cases), "passed": n_pass,
                      "failed": len(cases) - n_pass,
                      "seconds": report["seconds"],
                      "clean": report["clean_run"]}, ensure_ascii=False))
    for c in cases:
        if not c["passed"]:
            print(f"  FAIL {c['id']} {c['name']} expect={c['expect']} "
                  f"actual={c['actual_severity']} codes={c['codes_present']}")
    return 0 if n_pass == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
