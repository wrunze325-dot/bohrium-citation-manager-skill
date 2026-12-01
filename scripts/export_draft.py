#!/usr/bin/env python3
"""export_draft.py — 把稿与台账导出成可编辑、可核对、可交付的文件。

产物（都写到 --out，也就是 /app/output）：
  introduction_related_work.md    可编辑稿（Markdown，引用已渲染并重编号）
  introduction_related_work.tex   LaTeX 片段（\\cite{} + \\paragraph{} 路线小标题）
  references.bib                  BibTeX（缺字段的条目如实留空并写 % MISSING 注释）
  reference_list.md               按稿内编号排列的参考文献表（人读）
  sentence_map.csv                逐句溯源表（句子→出处类型→claim/ref→页码→quote）
  citation_audit.csv              引用审计表（条目→被引于→覆盖分类→缺字段）
  group_matrix.md                 分组比较矩阵（组×成员×维度×跨工作比较）
  gap_map.md                      空白推导表（前提→操作→回应贡献）
  contribution_map.csv            贡献×证据对照表
  coverage.csv                    覆盖闭环表
  change_log.json                 修改记录 / 人工确认项 / 拒绝的论断
  report.md                       人读总报告
  *.docx（可选）                  装了 python-docx 才生成，否则在 report 里说明原因

用法：
  python3 export_draft.py --work /app/work --out /app/output [--case /input/case.json]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import sys

import rwlib as L


def w_csv(path, rows, fields):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: "" if r.get(k) is None else r.get(k) for k in fields})


def draft_markdown(draft, title):
    lang = draft.get("language") or ""
    english = str(lang).lower().startswith("en")
    md = [("# Introduction and related work (draft)" if english
           else "# 引言与相关工作（草稿）"), "",
          (f"> Target paper: {title or '(title unavailable)'} · Citation style: "
           f"{draft.get('citation_style')} · Generation tier: Tier-{draft.get('tier')}"
           if english else
           f"> 目标论文：{title or '（标题未取到）'}　·　引用风格："
           f"{draft.get('citation_style')}　·　生成层级：Tier-{draft.get('tier')}"), ""]
    for part in L.PART_IDS:
        paras = [p for p in draft.get("paragraphs") or [] if p.get("part") == part]
        heading = L.part_title(part, lang)
        if not paras:
            md += [f"## {heading}", "",
                   ("_No admissible evidence was available for this part; see the "
                    "uncertainties and rejected claims in report.md._" if english else
                    "_（本部分没有可准入的证据，未生成内容；原因见 report.md 的"
                    "不确定性与被拒论断）_"), ""]
            continue
        md += [f"## {heading}", ""]
        for p in paras:
            lead = p.get("lead_in")
            lead_sep = "。" if lead and L.is_cjk(lead) else "."
            body = " ".join(s["text"] + (s.get("pointer_annotation") or "")
                            for s in p["sentences"])
            md.append((f"**{lead.capitalize()}{lead_sep}** " + body).strip()
                      if lead else body.strip())
            md.append("")
    return "\n".join(md) + "\n"


def draft_tex(draft, cite_style):
    out = ["% 由 intro-related-work skill 生成：LaTeX 片段",
           "% \\cite 的 key 与 references.bib 一致（key = refs.json 的 ref key）",
           ""]
    for part in L.PART_IDS:
        paras = [p for p in draft.get("paragraphs") or [] if p.get("part") == part]
        if not paras:
            continue
        out.append(f"\\section*{{{L.part_title(part, draft.get('language'))}}}")
        for p in paras:
            lead = p.get("lead_in")
            if lead:
                out.append(f"\\paragraph{{{lead.capitalize()}.}}")
            body = " ".join(s["text"] + (s.get("pointer_annotation") or "")
                            for s in p["sentences"])
            body = body.replace("%", "\\%").replace("&", "\\&").replace("#", "\\#")
            out.append(body)
            out.append("")
    return "\n".join(out) + "\n"


def bibtex(refs_out, order, used_only=True):
    by_key = {r["key"]: r for r in refs_out.get("items") or []}
    lines = ["% 由 intro-related-work skill 生成；key 与稿内 \\cite{} 一致",
             "% 缺字段的条目保留空值并写 % MISSING 注释——不补猜，人工补齐后再投稿",
             ""]
    for item in order:
        k = item["ref_key"]
        r = by_key.get(k)
        if not r:
            continue
        typ = {"journal": "article", "conference": "inproceedings",
               "preprint": "misc", "book": "book", "book_chapter": "incollection",
               "thesis": "phdthesis", "report": "techreport"}.get(r.get("type"), "misc")
        if r.get("missing"):
            lines.append(f"% MISSING {k}: {', '.join(r['missing'])} "
                         f"(raw: {L.short(r.get('raw'), 160)})")
        fam = r.get("first_family") or ""
        yr = r.get("year") or ""
        author = r.get("authors_raw") or fam or "UNKNOWN"
        title = (r.get("title") or "").replace("{", "").replace("}", "")
        venue = (r.get("venue") or "").replace("{", "").replace("}", "")
        lines.append(f"@{typ}{{{k.lower()},")
        if author:
            lines.append(f"  author  = {{{author}}},")
        if title:
            lines.append(f"  title   = {{{title}}},")
        if venue:
            lines.append(f"  {'journal' if typ == 'article' else 'booktitle'} = {{{venue}}},")
        if yr:
            lines.append(f"  year    = {{{yr}}},")
        if r.get("doi"):
            lines.append(f"  doi     = {{{r['doi']}}},")
        if r.get("arxiv"):
            lines.append(f"  eprint  = {{{r['arxiv']}}},")
            lines.append(f"  archivePrefix = {{arXiv}},")
        if r.get("url"):
            lines.append(f"  url     = {{{r['url']}}},")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def reference_list(refs_out, order, style, language=""):
    by_key = {r["key"]: r for r in refs_out.get("items") or []}
    heading = ("# References (in order of first appearance)"
               if str(language).lower().startswith("en")
               else "# 参考文献（按稿内首次出现顺序）")
    out = [heading, ""]
    for item in order:
        r = by_key.get(item["ref_key"])
        if not r:
            continue
        n = item["number"]
        if style == "numeric":
            label = f"[{n}]"
        else:
            from compose import format_ay
            label = format_ay(r)
        miss = f"　<!-- 缺字段：{','.join(r['missing'])} -->" if r.get("missing") else ""
        out.append(f"{label} {r.get('raw') or r.get('title')}{miss}")
        out.append("")
    return "\n".join(out) + "\n"


def group_matrix_md(claims_doc):
    groups = claims_doc.get("groups") or []
    cards = claims_doc.get("work_cards") or {}
    out = ["# 相关工作分组矩阵", "",
           "同一行 = 一个路线组；同一列 = 一个比较维度。"
           "「原文描述」列为空说明材料里没有对该工作的描述，该格不补。", ""]
    out += ["| 组 | 路线名 | 维度 | 成员 | 有描述 | 跨工作比较句 | 状态 |",
            "|---|---|---|---|---|---|---|"]
    for g in groups:
        out.append(f"| {g['group_id']} | {g['label']} | {g['dimension']} | "
                   f"{', '.join(g['member_keys'])} | "
                   f"{g['n_with_description']}/{g['n_members']} | "
                   f"{len(g.get('cross_work_sentences') or [])} | {g['status']} |")
    out.append("")
    for g in groups:
        out += [f"## {g['group_id']} — {g['label']}", "",
                f"- 比较维度：{g['dimension']}", f"- 状态：{g['status']}"]
        if g.get("label_candidates"):
            out.append(f"- 其他候选名称：{', '.join(g['label_candidates'][:4])}")
        out.append("")
        out += ["| 工作 | 年 | 证据角色 | 材料里的描述 | 材料里的局限 |",
                "|---|---|---|---|---|"]
        for m in g["members"]:
            c = cards.get(m["ref_key"]) or {}
            desc = (c.get("described_as") or [{}])[0].get("quote") or ""
            lim = (c.get("limitations") or {}).get("quote") or ""
            out.append(f"| {m['ref_key']} {m.get('label') or ''} | "
                       f"{(c.get('metadata') or {}).get('year') or ''} | "
                       f"{c.get('evidence_role')} | {L.short(desc, 120) or '—'} | "
                       f"{L.short(lim, 100) or '—'} |")
        out.append("")
    ung = claims_doc.get("ungrouped") or []
    if ung:
        out += ["## 未进入路线分组的被引工作", "",
                "- " + ", ".join(ung), "",
                "这些工作在目标论文正文里被引用，但没有进入任何路线描述句；"
                "因此不放进「相关工作」，覆盖表里标为 covered/excluded 并写原因。", ""]
    return "\n".join(out) + "\n"


def gap_map_md(claims_doc):
    out = ["# 研究空白推导表", "",
           "每条空白都必须给出：已引文献的限制（前提）→ 推理操作 → 本文哪条贡献回应它。",
           ""]
    for g in claims_doc.get("gap_chains") or []:
        out += [f"## {g['gap_id']} · {g.get('operation_label')} · {g['status']}", ""]
        out.append(f"- 空白表述：{g.get('statement')}")
        if g.get("group_id"):
            out.append(f"- 来源路线组：{g['group_id']}")
        if g.get("needs_scope_bound"):
            out.append("- 注意：这是**首创声明**（据我们所知/首次），"
                       "必须带范围限定（「在本文所引文献范围内」），不能写成学界从未研究")
        out.append(f"- 前提 {g['n_premises']} 条，其中 {g['n_premises_with_limitation']} 条"
                   f"有明确局限句：")
        for p in g["premises"]:
            lim = (p.get("limitation") or {}).get("quote") or ""
            out.append(f"  - {p['ref_key']} {p.get('work_label') or ''}："
                       f"{L.short(lim, 160) if lim else '（材料里没有该工作的局限描述）'}")
        for c in g.get("route_limitation_sentences") or []:
            out.append(f"  - 路线级限制（{c['pid']} p.{c['page']}）：{L.short(c['quote'], 160)}")
        out.append(f"- 回应贡献：{', '.join(g.get('response_contribution_ids') or []) or '（未匹配）'}")
        out.append("")
    return "\n".join(out) + "\n"


def contribution_map_csv(claims_doc):
    rows = []
    for m in claims_doc.get("contribution_matrix") or []:
        ptrs = [f"{p.get('kind')}:{p.get('target') or p.get('value')}"
                for p in (m.get("pointers") or []) if p.get("resolved")]
        rows.append({
            "claim_id": m["claim_id"], "kind": m.get("kind_hint"),
            "needs": ",".join(m.get("needs") or []),
            "statement": L.short(m.get("statement"), 240),
            "pointers": "; ".join(ptrs),
            "result_sentences": "; ".join(
                f"{r['sid']}@p{r['page']}:{L.short(r['quote'], 90)}"
                for r in (m.get("result_sentences") or [])),
            "satisfied_kinds": ",".join(m.get("satisfied_kinds") or []),
            "aligned": m.get("aligned"), "status": m.get("status"),
        })
    return rows


def document_structure_md(res):
    ds = (res or {}).get("document_structure") or {}
    if not ds:
        return ""
    L_ = ["# 原文结构清点（document structure）", "",
          "每个条目都带页码，用于核对材料里到底有什么（完整性）。", ""]
    L_.append(f"- 标题：{ds.get('title') or '—'}")
    authors = ds.get("authors") or []
    L_.append(f"- 作者：{', '.join(authors) if authors else '（未从材料中识别）'}")
    L_.append(f"- 年份 / venue：{ds.get('year') or '—'} / {ds.get('venue') or '—'}")
    L_.append(f"- 页数：{ds.get('pages')}　后端：{ds.get('backend')}　栏数：{ds.get('layout_columns')}")
    ab = ds.get("abstract") or {}
    L_.append(f"- 摘要：{'第 ' + str(ab.get('page')) + ' 页，' + str(ab.get('chars')) + ' 字符' if ab else '（未识别）'}")
    ref = ds.get("references") or {}
    L_.append(f"- 参考文献：{ref.get('count')} 条"
              f"（页码 {ref.get('page_range')}，切分方式 {ref.get('splitter')}）")
    L_.append("")
    c = ds.get("counts") or {}
    L_ += ["## 计数", "",
           f"| 章节 | 图 | 表 | 公式（带编号） | 参考文献 | 段落 |",
           "|---|---|---|---|---|---|",
           f"| {c.get('sections')} | {c.get('figures')} | {c.get('tables')} | "
           f"{c.get('numbered_equations')}/{c.get('equations')} | {c.get('references')} | "
           f"{c.get('paragraphs')} |", ""]
    secs = ds.get("sections") or []
    if secs:
        L_ += ["## 章节树", "", "| sid | 标题 | 角色 | 层级 | 页码 | 段落数 |", "|---|---|---|---|---|---|"]
        for s in secs:
            ps, pe = s.get("page_start"), s.get("page_end")
            pg = f"{ps}" if ps == pe else f"{ps}–{pe}"
            L_.append(f"| {s.get('sid')} | {L.short(s.get('title'), 60)} | {s.get('role')} | "
                      f"{s.get('level')} | {pg} | {s.get('n_paragraphs')} |")
        L_.append("")
    figs = ds.get("figures") or []
    if figs:
        L_ += ["## 图", "", "| id | 页码 | 题注 |", "|---|---|---|"]
        for f in figs:
            L_.append(f"| {f.get('aid')} | {f.get('page')} | {L.short(f.get('caption'), 140)} |")
        L_.append("")
    tabs = ds.get("tables") or []
    if tabs:
        L_ += ["## 表", "", "| id | 页码 | 题注 |", "|---|---|---|"]
        for t in tabs:
            L_.append(f"| {t.get('aid')} | {t.get('page')} | {L.short(t.get('caption'), 140)} |")
        L_.append("")
    eqs = ds.get("equations") or []
    if eqs:
        L_ += ["## 公式", "", "| id | 页码 | 有编号 |", "|---|---|---|"]
        for e in eqs:
            L_.append(f"| {e.get('aid')} | {e.get('page')} | "
                      f"{'是' if e.get('numbered') else '否'} |")
        L_.append("")
    return "\n".join(L_) + "\n"


def main(argv=None):
    L.reconfigure_stdio()
    ap = argparse.ArgumentParser(description="导出稿与全部核对件")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--case", default="/input/case.json")
    args = ap.parse_args(argv)
    w, out = args.work, args.out
    os.makedirs(out, exist_ok=True)

    draft = L.load_json(os.path.join(w, "draft.json"), {}) or {}
    claims_doc = L.load_json(os.path.join(w, "claims.json"), {}) or {}
    refs_out = L.load_json(os.path.join(w, "refs.json"), {}) or {}
    lib = L.load_json(os.path.join(w, "library.json"), {}) or {}
    order = L.load_json(os.path.join(w, "cite_order.json"), {}).get("order") or []
    cm = L.case_meta(L.load_json(args.case, {}) or
                     L.load_json(os.path.join(w, "case_seen.json"), {}) or {})
    meta = claims_doc.get("meta") or {}
    style = draft.get("citation_style") or refs_out.get("style") or "numeric"

    # 按合同字段名各出一份产物（评审按名字找文件时也能命中）
    try:
        _case = L.load_json(args.case, {}) or L.load_json(os.path.join(w, "case_seen.json"), {}) or {}
        _res = L.load_json(os.path.join(out, "result.json"), {}) or {}
        _vals = _res.get("contract_values") or {}
        if not _vals:
            # export 在 gate 之前跑：直接从 draft 组一份最小映射
            _sections = {}
            for p in (draft.get("paragraphs") or []):
                t = " ".join(x["text"] + (x.get("pointer_annotation") or "")
                             for x in p["sentences"])
                _sections.setdefault(p.get("part"), []).append(t)
            _vals = {k: "\n\n".join(v) for k, v in _sections.items()}
        _fields = L.contract_fields(_case) or []
        _names = L.contract_artifact_names(_fields)
        for _f in _fields:
            _filename = _names.get(str(_f))
            if not _filename:
                continue
            _v = _vals.get(str(_f))
            if _v is None:
                for _k, _vv in _vals.items():
                    if _k.lower() == str(_f).lower():
                        _v = _vv
                        break
            if _v is None:
                continue
            _path = os.path.join(out, _filename)
            if isinstance(_v, str):
                L.save_text(_path, _v if _v.endswith("\n") else _v + "\n")
            else:
                L.save_text(_path, "```json\n" +
                            json.dumps(_v, ensure_ascii=False, indent=1) + "\n```\n")
    except Exception:
        pass

    L.save_text(os.path.join(out, "introduction_related_work.md"),
                draft_markdown(draft, meta.get("title")))
    # 译文层启用时另存原文语言版本，供人工核对语义等价
    src_md = os.path.join(w, "draft.source.md")
    src_out = os.path.join(out, "introduction_related_work.source.md")
    if (draft.get("translation") or {}).get("required") and os.path.isfile(src_md):
        shutil.copyfile(src_md, src_out)
    elif os.path.isfile(src_out):
        # 同一工作区先跑 Tier-A 译文层、再直接写目标语言 Tier-B 时，
        # 不应把上一轮的源语言稿作为本轮产物保留。
        os.remove(src_out)
    L.save_text(os.path.join(out, "introduction_related_work.tex"),
                draft_tex(draft, style))
    L.save_text(os.path.join(out, "references.bib"), bibtex(refs_out, order))
    L.save_text(os.path.join(out, "reference_list.md"),
                reference_list(refs_out, order, style, draft.get("language")))

    # 逐句溯源表
    srows = []
    for pi, p in enumerate(draft.get("paragraphs") or [], 1):
        for si, s in enumerate(p["sentences"], 1):
            srows.append({
                "para": pi, "sent": si, "part": p.get("part"),
                "role": p.get("role"), "group": p.get("group_id"),
                "prov_kind": s["prov_kind"],
                "claims": ",".join(s.get("claims") or []),
                "refs": ",".join(s.get("refs") or []),
                "pid": s.get("pid"), "page": s.get("page"),
                "numbers": ",".join(s.get("numbers") or []),
                "sentence": s["text"],
                "translated": "yes" if s.get("translated") else "",
                "source_sentence": ((s.get("source_text") or "")
                                    if s.get("translated") else ""),
                "quote": s.get("quote") or "",
            })
    w_csv(os.path.join(out, "sentence_map.csv"), srows,
          ["para", "sent", "part", "role", "group", "prov_kind", "claims", "refs",
           "pid", "page", "numbers", "sentence", "translated",
           "source_sentence", "quote"])

    # 引用审计
    used = {}
    for s in srows:
        for k in (s["refs"] or "").split(","):
            if k:
                used.setdefault(k, 0)
                used[k] += 1
    arows = []
    for r in refs_out.get("items") or []:
        cls = []
        if r["key"] in used:
            cls.append("used_in_draft")
        chk = refs_out.get("checks") or {}
        if r["key"] in (chk.get("used_by") or {}):
            cls.append("cited_by_target")
        arows.append({
            "key": r["key"], "idx": r["idx"], "number_in_draft": next(
                (o["number"] for o in order if o["ref_key"] == r["key"]), ""),
            "year": r["year"], "type": r["type"], "first_family": r["first_family"],
            "title": r["title"], "venue": L.short(r.get("venue"), 120),
            "doi": r["doi"], "arxiv": r["arxiv"],
            "in_draft": "yes" if r["key"] in used else "no",
            "draft_uses": used.get(r["key"], 0),
            "classes": ",".join(cls),
            "missing": ",".join(r["missing"]), "confidence": r["confidence"],
        })
    w_csv(os.path.join(out, "citation_audit.csv"), arows,
          ["key", "idx", "number_in_draft", "year", "type", "first_family", "title",
           "venue", "doi", "arxiv", "in_draft", "draft_uses", "classes", "missing",
           "confidence"])

    L.save_text(os.path.join(out, "group_matrix.md"), group_matrix_md(claims_doc))
    # document_structure.md：直接由 paper.json 算（export 在 gate 之前跑，
    # 不能依赖 result.json 已经写出来）
    try:
        import gate as _gate
        _mid = (lib or {}).get("primary")
        _paper = (L.load_json(os.path.join(w, "mats", _mid, "paper.json"), {})
                  if _mid else {}) or {}
        if _paper:
            _ds = _gate.build_document_structure(_paper, refs_out, lib)
            _md = document_structure_md({"document_structure": _ds})
            if _md:
                L.save_text(os.path.join(out, "document_structure.md"), _md)
    except Exception:
        pass
    L.save_text(os.path.join(out, "gap_map.md"), gap_map_md(claims_doc))
    w_csv(os.path.join(out, "contribution_map.csv"),
          contribution_map_csv(claims_doc),
          ["claim_id", "kind", "needs", "statement", "pointers", "result_sentences",
           "satisfied_kinds", "aligned", "status"])

    cov = claims_doc.get("coverage") or {}
    w_csv(os.path.join(out, "coverage.csv"),
          [{"item": it.get("item"), "kind": it.get("kind"), "id": it.get("id"),
            "source": it.get("source"), "status": it.get("status"),
            "reason": it.get("reason")} for it in (cov.get("items") or [])],
          ["item", "kind", "id", "source", "status", "reason"])

    # 修改记录 / 拒绝 / 人工确认
    change = {
        "schema": "intro-related-work/change_log/v1",
        "case_id": cm.get("case_id"),
        "tier": draft.get("tier"),
        "citation_style": style,
        "citation_renumbering": order,
        "rejected_claims": claims_doc.get("rejected") or [],
        "group_label_overrides": [n for n in (draft.get("notes") or [])
                                  if n.get("kind") == "group_label_overridden"],
        "human_review_required": [],
        "no_change": (["未改动原论文正文；Tier-A 引用句取自原文并以 quote 回链"]
                      if draft.get("tier") == "A" else
                      ["Tier-B 为证据约束下的改写；原论文正文未改动，"
                       "每句的 source_sentence/quote 与论断继承关系见 sentence_map.csv"]),
        "limits": [
            "被评述工作的信息来自目标论文对它的描述（secondary）或仅有书目条目"
            "（bibliography_only）；本 Skill 不联网读原文，因此不声称已核对原文。",
            "图表内容不做像素级理解；图里画出来但正文/图注没写的趋势不构成证据。",
            "DOI/arXiv 只做格式提取，未联网确认存在性/是否撤稿。",
        ],
    }
    ver = L.load_json(os.path.join(w, "verification.json"), {}) or {}
    change["human_review_required"] = [
        {"code": f["code"], "title": f["title"], "where": f.get("where")}
        for f in (ver.get("findings") or []) if f["severity"] == "review"]
    L.save_json(os.path.join(out, "change_log.json"), change)
    L.save_json(os.path.join(w, "change_log.json"), change)

    # 可选 docx
    docx_note = ""
    try:
        from docx import Document  # noqa: F401
        from docx.shared import Pt
        doc = Document()
        english = str(draft.get("language") or "").lower().startswith("en")
        doc.add_heading("Introduction and related work (draft)" if english
                        else "引言与相关工作（草稿）", level=0)
        for part in L.PART_IDS:
            paras = [p for p in draft.get("paragraphs") or []
                     if p.get("part") == part]
            if not paras:
                continue
            doc.add_heading(L.part_title(part, draft.get("language")), level=1)
            for p in paras:
                lead = p.get("lead_in")
                text = " ".join(s["text"] + (s.get("pointer_annotation") or "")
                                for s in p["sentences"])
                para = doc.add_paragraph()
                if lead:
                    run = para.add_run(f"{lead.capitalize()}. ")
                    run.bold = True
                para.add_run(text)
        doc.save(os.path.join(out, "introduction_related_work.docx"))
        docx_note = "已生成 introduction_related_work.docx"
    except Exception as exc:
        docx_note = (f"未生成 .docx（python-docx 不可用或失败：{type(exc).__name__}）；"
                     f"Markdown / LaTeX 两种可编辑格式已生成，不影响交付")

    # 总报告
    st = claims_doc.get("stats") or {}
    rep = [f"# 交付报告（{cm.get('case_id') or 'case_id 未提供'}）", "",
           "## 1 产物", "",
           "| 文件 | 内容 |", "|---|---|",
           "| introduction_related_work.md | 可编辑稿（Markdown） |",
           "| introduction_related_work.tex | LaTeX 片段（\\cite{} + 路线小标题） |",
           "| references.bib | BibTeX（缺字段如实标注） |",
           "| reference_list.md | 按稿内编号的参考文献表 |",
           "| sentence_map.csv | 逐句溯源（句子→出处类型→锚点/引用→quote） |",
           "| citation_audit.csv | 引用审计（覆盖分类、缺字段、被引次数） |",
           "| group_matrix.md | 分组比较矩阵 |",
           "| gap_map.md | 空白推导表 |",
           "| contribution_map.csv | 贡献×证据对照 |",
           "| coverage.csv | 覆盖闭环表 |",
           "| change_log.json | 修改记录 / 被拒论断 / 人工确认项 |",
           "| result.json | 唯一机器入口（case_id + 合同字段） |",
           "| verification.json / verify_report.md | 机械核验结果 |", "",
           f"{docx_note}", "",
           "## 2 规模", "",
           f"- 句子 {st.get('claims_total')} 条论断候选 → 准入 {st.get('admitted')}、"
           f"被拒 {st.get('rejected')}",
           f"- 被引工作 {st.get('works')} 条（primary {st.get('works_primary')} / "
           f"secondary {st.get('works_secondary')} / "
           f"bibliography_only {st.get('works_bibliography_only')}）",
           f"- 路线组 {st.get('groups')}（满足跨工作比较 {st.get('groups_ok')}）",
           f"- 空白链 {st.get('gaps')}（成立 {st.get('gaps_ok')}）",
           f"- 贡献 {st.get('contributions')}（证据对齐 {st.get('contributions_aligned')}）",
           f"- 稿内引用 {len(order)} 条，引用风格 {style}", "",
           "## 3 状态与边界", ""]
    if ver:
        rep += [f"- 机械核验：{ver.get('status')}（硬门 "
                f"{(ver.get('summary') or {}).get('blocking', 0)} / 语义复核 "
                f"{(ver.get('summary') or {}).get('review', 0)} / 风格建议 "
                f"{(ver.get('summary') or {}).get('style', 0)}）"]
        rep.append(f"- 需要人工复核的条目：{len(change['human_review_required'])} 条"
                   f"（见 change_log.json）")
    rep += ["- 本 Skill 不联网、不读被引工作原文：",
            "  - `secondary` 的转述只能说「本文如此描述」，不等于已核对原文；",
            "  - `bibliography_only` 的工作只能被列出，不得生成其结论/条件/局限。",
            "- `status=success` 只表示硬门全过，不表示稿件已被判定为高质量。", ""]
    L.save_text(os.path.join(out, "report.md"), "\n".join(rep) + "\n")

    files = sorted(f for f in os.listdir(out) if os.path.isfile(os.path.join(out, f)))
    print(json.dumps({"out": os.path.abspath(out), "files": files,
                      "n_files": len(files)}, ensure_ascii=False))
    L.log(f"export {len(files)} files → {out}", "export")
    return 0


if __name__ == "__main__":
    sys.exit(main())
