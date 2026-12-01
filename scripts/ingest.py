#!/usr/bin/env python3
"""ingest.py — 多材料摄入：解析每份材料、绑定引用、切句、建立覆盖计划。

产出（全部确定性）：
  mats/<mid>/paper.json|digest.md|full.md|anchors.csv   每份材料的解析结果
  library.json     材料清单 + 角色（target / referenced_work）+ 引用风格 + 覆盖计划
  sentences.json   目标论文的句子索引（带 pid/page/章节角色/绑定的引用点）
  refs.json callouts.json citations.csv citation_audit.csv cite_ledger.md

角色判定（写清依据，不猜）：
  - 只有一份材料 → target。
  - 多份材料 → 与 case.json source.title/source.path 对上的是 target；
    否则"有摘要+参考文献+贡献句的那份"为 target，其余为 referenced_work
    （referenced_work 意味着：该被引工作的原文在手，其 work card 可升级为 primary 证据）。
  - 判定依据写进 library.json.role_basis，复查时可核对。

用法：
  python3 ingest.py --input /input --work /app/work
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import rwlib as L
import cite_ledger as C
import parse_paper as P

# 目标论文里"描述他人工作"的章节角色
RELATED_ROLES = {"related", "intro", "background", "discussion", "conclusion"}


def sentence_index(paper, callouts):
    """把段落切成句子，挂上它包含的引用点与 ref keys。"""
    by_pid = {}
    for c in callouts:
        by_pid.setdefault(c["pid"], []).append(c)
    role_by_sid = {s["sid"]: (s.get("role_effective") or s.get("role") or "other")
                   for s in (paper.get("sections") or [])}
    title_by_sid = {s["sid"]: (s.get("title") or "")
                    for s in (paper.get("sections") or [])}
    items = []
    seen_in_pid = {}
    for p in (paper.get("paragraphs") or []):
        if p.get("kind") not in ("body", "caption"):
            continue
        text = p.get("text") or ""
        if not text.strip():
            continue
        pos = 0
        for s in L.split_sentences(text):
            idx = text.find(s, pos)
            if idx < 0:
                idx = pos
            end = idx + len(s)
            pos = end
            # 版面内核偶尔把同一块并进同段两次：同 pid 内逐字重复的句子只留第一次
            sig = L.norm_ws(s).lower()
            if seen_in_pid.get(p["pid"], set()) and sig in seen_in_pid[p["pid"]]:
                continue
            seen_in_pid.setdefault(p["pid"], set()).add(sig)
            cs = [c for c in by_pid.get(p["pid"], [])
                  if idx <= c["start"] < end or idx <= c["end"] <= end]
            keys = []
            for c in cs:
                for k in c["keys"]:
                    if k not in keys:
                        keys.append(k)
            items.append({
                "sid": f"T{len(items) + 1:04d}",
                "pid": p["pid"], "page": p["page"], "page_end": p.get("page_end", p["page"]),
                "section": p.get("sid"), "role": role_by_sid.get(p.get("sid"), "other"),
                "section_title": title_by_sid.get(p.get("sid"), ""),
                "kind": p.get("kind"),
                "start": idx, "end": end,
                "text": s,
                "callouts": [c["cid"] for c in cs],
                "keys": keys,
                "chars": len(s),
            })
    return items


def score_target_candidate(paper):
    st = paper.get("stats") or {}
    score = 0
    score += 3 if st.get("n_references") else 0
    score += 2 if paper.get("abstract") else 0
    score += 1 if "intro" in (st.get("roles_present") or []) else 0
    score += 1 if "method" in (st.get("roles_present") or []) else 0
    score += 1 if "result" in (st.get("roles_present") or []) else 0
    return score


def pick_target(mats, case):
    """返回 (primary_mid, basis)。mats: [{"mid","paper","path"}...]"""
    if len(mats) == 1:
        return mats[0]["mid"], "只有一份材料，直接作为目标论文"
    src = (case or {}).get("source") or {}
    src = src if isinstance(src, dict) else {}
    want_title = L.norm_ws(str(src.get("title") or "")).lower()
    want_paths = [os.path.basename(str(src.get("path") or ""))] if src.get("path") else []
    want_paths += [os.path.basename(str(m)) for m in (case or {}).get("materials") or []
                   if isinstance(m, str)][:3]
    for m in mats:
        t = L.norm_ws(str((m["paper"].get("meta") or {}).get("title") or "")).lower()
        if want_title and t and (want_title in t or t in want_title):
            return m["mid"], f"case.json source.title 与 M{m['mid']} 标题一致"
    for m in mats:
        bn = os.path.basename(m["path"] or "")
        if bn and bn in want_paths:
            return m["mid"], f"case.json source/materials 点名了 {bn}"
    ranked = sorted(mats, key=lambda m: -score_target_candidate(m["paper"]))
    if ranked[0]["mid"] != ranked[1]["mid"]:
        return ranked[0]["mid"], ("多材料且 case.json 未点名：M{} 具备摘要/参考文献/方法/结果中"
                                  "最多特征（{} 分）").format(
            ranked[0]["mid"], score_target_candidate(ranked[0]["paper"]))
    return ranked[0]["mid"], "多材料且特征分并列，取第一份为 target（复查时请人工确认）"


def build_coverage_plan(case, lib, paper, refs_out):
    """覆盖计划：只以 case.json 声明的范围 + 材料全集为分母，不自造权威名单。"""
    cm = L.case_meta(case)
    plan = {"denominator": {}, "items": []}

    # 1) 四个必备部分（题面固定要求）
    for pid in L.PART_IDS:
        plan["items"].append({"item": L.PART_TITLES[pid], "kind": "part", "id": pid,
                              "source": "题面固定的四部分", "status": "pending",
                              "reason": ""})

    # 2) case.json coverage.scope 里点名的方法路线/章节
    scope = cm["scope"]
    scope_items = []
    if isinstance(scope, dict):
        for k, v in scope.items():
            if isinstance(v, list):
                scope_items += [str(x) for x in v]
            elif isinstance(v, str):
                scope_items.append(v)
    elif isinstance(scope, str) and scope:
        if scope.startswith("sections"):
            for part in re.findall(r"\d+", scope):
                scope_items.append(f"section:{part}")
        elif scope not in ("full_text", "full-text", "all"):
            scope_items += [s.strip() for s in re.split(r"[,;，；]", scope) if s.strip()]
    for it in scope_items:
        plan["items"].append({"item": it, "kind": "scope", "id": None,
                              "source": "case.json coverage.scope",
                              "status": "pending", "reason": ""})

    # 3) 材料全集里的关键工作 / 代表工作 / 近期进展（分母 = 本文参考文献全集）
    refs = refs_out["items"]
    chk = refs_out["checks"]
    years = [r["year"] for r in refs if r.get("year")]
    maxy = max(years) if years else None
    recent_cut = (maxy - 2) if maxy else None
    for r in refs:
        cls = []
        used = chk["used_by"].get(r["key"], [])
        if r["key"] in used:
            # 在目标论文的 intro / related 里被引 → 本文自己认定的关键工作
            cls.append("cited_by_target")
        if r.get("year") and recent_cut and r["year"] >= recent_cut:
            cls.append("recent")
        plan["items"].append({"item": r["key"], "kind": "work", "id": r["key"],
                              "label": L.short(r["title"], 60),
                              "classes": cls,
                              "source": "本文参考文献全集",
                              "status": "pending", "reason": ""})

    # 4) 必要字段（作者/年份/来源）
    for r in refs:
        if r["missing"]:
            plan["items"].append({"item": f"{r['key']} 缺字段: {','.join(r['missing'])}",
                                  "kind": "field", "id": r["key"], "source": "条目解析",
                                  "status": "missing",
                                  "reason": "材料里没有该字段；按诚实原则写 null，不补猜"})
    plan["denominator"] = {
        "parts": len(L.PART_IDS),
        "scope_items": len(scope_items),
        "works_total": len(refs),
        "works_cited_by_target": sum(1 for r in refs if r["key"] in chk["used_by"]),
        "recent_cut_year": recent_cut,
        "field_gaps": sum(1 for r in refs if r["missing"]),
    }
    return plan


def main(argv=None):
    L.reconfigure_stdio()
    ap = argparse.ArgumentParser(description="多材料摄入：解析 + 引用绑定 + 句子索引 + 覆盖计划")
    ap.add_argument("--input", default="/input")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--max-pages", type=int, default=0)
    ap.add_argument("--ocr", default="auto", choices=["auto", "on", "off"])
    args = ap.parse_args(argv)

    w = args.work
    os.makedirs(w, exist_ok=True)
    M = os.path.join(w, "mats")
    os.makedirs(M, exist_ok=True)

    case, task_text, materials = P.discover_inputs(args.input)
    config_notes = []
    if isinstance(case, dict):
        config_notes = [dict(n) for n in case.get("_input_warnings") or []
                        if isinstance(n, dict)]
    if case and not isinstance(case, dict):
        config_notes.append({"kind": "invalid_case_shape",
                             "reason": "case.json 顶层不是对象；已忽略其字段并保留解析材料"})
        case = {}
    else:
        case = case or {}
    if case.get("constraints") and not isinstance(case.get("constraints"), dict):
        config_notes.append({"kind": "invalid_constraints_shape",
                             "reason": "constraints 不是对象；仅读取顶层显式字段"})
    L.save_json(os.path.join(w, "case_seen.json"), case)
    if task_text:
        L.save_text(os.path.join(w, "task_seen.md"), task_text)
    if not materials:
        L.log("输入里没有可解析材料；写诚实失败件", "ingest")
        L.save_json(os.path.join(w, "library.json"),
                    {"schema": "intro-related-work/library/v1", "status": "failed",
                     "status_reason": "未在输入目录找到论文材料（pdf/md/txt/html/docx）",
                     "materials": [], "primary": None, "sentences": [],
                     "coverage_plan": {"items": [], "denominator": {}},
                     "case": case,
                     "uncertainties": config_notes +
                                      [{"kind": "no_material",
                                        "reason": "输入目录没有可解析的论文文件"}]})
        return 2

    mats = []
    for i, path in enumerate(materials, 1):
        mid = f"m{i}"
        outdir = os.path.join(M, mid)
        os.makedirs(outdir, exist_ok=True)
        rc = 0
        try:
            rc = P.main(["--input", args.input, "--out", outdir,
                         "--text", path, "--ocr", args.ocr,
                         "--max-pages", str(args.max_pages)])
        except SystemExit as e:
            rc = int(e.code or 0)
        except Exception as exc:
            L.log(f"解析失败 {os.path.basename(path)}: {exc!r}", "ingest")
            rc = 3
        paper = L.load_json(os.path.join(outdir, "paper.json"), {}) or {}
        mats.append({"mid": mid, "path": os.path.abspath(path), "paper": paper,
                     "dir": outdir, "parse_rc": rc})
        L.log(f"{mid} <- {os.path.basename(path)} status={paper.get('status')} "
              f"paras={(paper.get('stats') or {}).get('n_paragraphs')}", "ingest")

    primary_mid, basis = pick_target(mats, case)
    prim = next(m for m in mats if m["mid"] == primary_mid)
    paper = prim["paper"]

    uncertainties = list(config_notes)
    if paper.get("status") != "ok":
        uncertainties.append({"kind": "target_parse_failed",
                              "reason": f"目标论文解析 status={paper.get('status')}；"
                                        f"{paper.get('status_reason') or ''}",
                              "action": "如为扫描件/加密件，安装 OCR 后端或换有文字层的版本后重跑"})

    # 引用台账（只对目标论文做正文引用点绑定）
    refs_out, callouts = C.ledger_for_paper(paper, w)
    L.save_text(os.path.join(w, "cite_ledger.md"), C.ledger_markdown(refs_out))

    sentences = sentence_index(paper, callouts) if paper.get("status") == "ok" else []
    L.save_json(os.path.join(w, "sentences.json"),
                {"schema": "intro-related-work/sentences/v1",
                 "count": len(sentences), "items": sentences})

    # 材料角色
    others = [m for m in mats if m["mid"] != primary_mid]
    for m in mats:
        if m["mid"] == primary_mid:
            m["role"] = "target"
        else:
            m["role"] = "referenced_work"

    lib = {
        "schema": "intro-related-work/library/v1",
        "status": "ok" if paper.get("status") == "ok" else "partial",
        "case": case, "task": task_text,
        "language": L.case_meta(case)["language"] or "",
        "citation_style": refs_out["style"],
        "primary": primary_mid,
        "role_basis": basis,
        "materials_note": ("材料里的另外几份文件都按 referenced_work 处理：它们的原文在手，"
                           "因此由它们支撑的 work card 可以标 primary 证据；"
                           "只有书目信息的工作只能标 bibliography_only。"
                           if others else
                           "本次只有一份材料，其余被引工作只能依赖目标论文的转述"
                           "（secondary）或仅有书目信息（bibliography_only）。"),
        "materials": [{"mid": m["mid"], "role": m["role"],
                       "path": m["path"],
                       "sha256": L.sha256_file(m["path"]) if os.path.isfile(m["path"]) else None,
                       "kind": (m["paper"].get("source") or {}).get("kind"),
                       "pages": (m["paper"].get("source") or {}).get("pages"),
                       "backend": (m["paper"].get("source") or {}).get("backend"),
                       "status": m["paper"].get("status"),
                       "parse_rc": m["parse_rc"],
                       "title": (m["paper"].get("meta") or {}).get("title"),
                       "year": (m["paper"].get("meta") or {}).get("year"),
                       "doi": (m["paper"].get("meta") or {}).get("doi"),
                       "arxiv": (m["paper"].get("meta") or {}).get("arxiv"),
                       "stats": m["paper"].get("stats"),
                       "dir": os.path.relpath(m["dir"], w).replace("\\", "/")}
                      for m in mats],
        "refs_summary": {k: refs_out["checks"][k] for k in
                         ("n_refs", "n_cited", "n_uncited", "n_dangling", "style",
                          "year_range", "order_ok")},
        "counts": {"sentences": len(sentences), "callouts": len(callouts),
                   "references": refs_out["count"]},
        "uncertainties": uncertainties,
    }
    lib["coverage_plan"] = build_coverage_plan(case, lib, paper, refs_out)
    L.save_json(os.path.join(w, "library.json"), lib)

    summary = {"status": lib["status"], "materials": len(mats), "primary": primary_mid,
               "role_basis": basis, "sentences": len(sentences),
               "references": refs_out["count"], "callouts": len(callouts),
               "style": refs_out["style"],
               "works_total": lib["coverage_plan"]["denominator"].get("works_total")}
    print(json.dumps(summary, ensure_ascii=False))
    L.log(f"ingest done: {summary}", "ingest")
    return 0 if lib["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
