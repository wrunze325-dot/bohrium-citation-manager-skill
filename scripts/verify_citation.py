#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_citation.py — 机械核验 + 覆盖面台账（Coverage Ledger）。

两条设计红线（来自评审经验）：

1. **"有字段"不等于 satisfied。** 每个对象（文档部件 / 引用点 / 文献条目 / 论断候选）
   都必须有一个明确状态，且状态能被机械复算；不能靠最后汇总几个漂亮数字。
2. **不许把"格式合法"写成"来源已核验"。** 离线环境只能做到 `format_valid` 与
   `metadata_consistent`；`verified_external` 必须真的访问过外部来源才允许出现。

核验项 C01–C24，分 blocking / major / minor。
"""
from __future__ import annotations

import json
import re

from cite_lib import (NUMBERED_STYLES, first_author_family, norm_doi, norm_title,
                      sha256_text, title_similarity)

SEV_BLOCKING = "blocking"
SEV_MAJOR = "major"
SEV_MINOR = "minor"

DOI_RE = re.compile(r"^10\.\d{4,9}/[^\s]+$")
ARXIV_RE = re.compile(r"^\d{4}\.\d{4,5}$|^[a-z\-]+(\.[a-z]{2})?/\d{7}$", re.I)

VERIFICATION_LEVELS = (
    "verified_external",              # 真的联网核对过（本 Skill 离线运行时不产生）
    "verified_against_supplied_source",  # 与题目提供的材料/库逐字段一致
    "metadata_consistent",            # 同一记录多来源字段一致
    "format_valid",                   # 仅形式合法
    "unverified_offline",             # 无任何标识符
    "metadata_mismatch",              # 发现具体冲突
)


def new_check(cid, name, severity, passed, detail="", items=None):
    return {"id": cid, "name": name, "severity": severity,
            "passed": bool(passed), "detail": detail, "items": items or []}


# --------------------------------------------------------------------------- #
# 来源核验分级（诚实版）
# --------------------------------------------------------------------------- #

def assess_verification(rec):
    """给一条记录打"核验级别"。

    规则：
      - 同一 DOI/arXiv 出现在 >=2 个独立来源字段中且一致 -> metadata_consistent
      - 有 DOI 但只有一处 -> format_valid
      - 有字段冲突（已记录在 warnings 的 doi_conflict 等） -> metadata_mismatch
      - 无 DOI/arXiv/ISBN -> unverified_offline
    绝不返回 verified_external（离线运行）。
    """
    warns = rec.get("warnings") or []
    if any(isinstance(w, dict) and w.get("code") in
           ("doi_conflict_after_merge", "metadata_conflict") for w in warns):
        return "metadata_mismatch", "合并后 DOI 冲突已记录"

    alt = rec.get("alternate_ids") or {}
    doi_values = ([rec.get("doi")] if rec.get("doi") else []) + list(alt.get("doi") or [])
    arxiv_values = ([rec.get("arxiv")] if rec.get("arxiv") else []) + list(alt.get("arxiv") or [])
    dois = [norm_doi(d) for d in doi_values if d]
    arxs = [a for a in arxiv_values if a]
    if len(set(dois)) >= 2:
        return "metadata_mismatch", f"同一记录出现多个 DOI: {sorted(set(dois))}"
    if len(set(dois)) == 1 and len(rec.get("source_ids") or []) >= 2:
        return "metadata_consistent", "同一 DOI 在多个来源条目中出现且一致"
    if dois:
        return "format_valid", "DOI 形式合法；未联网核验存在性"
    if arxs:
        return "format_valid", "arXiv 号形式合法；未联网核验"
    if rec.get("isbn"):
        return "format_valid", "ISBN 形式合法；未联网核验"
    return "unverified_offline", "无 DOI/arXiv/ISBN，离线无法确认来源"


# --------------------------------------------------------------------------- #
# 覆盖面台账
# --------------------------------------------------------------------------- #

def build_coverage_ledger(ctx):
    """ctx 需包含：manuscript meta、occurrences、bindings、plan、records、
    ref_meta、claim_candidates、region、apply_report。
    """
    occ = ctx.get("occurrences") or []
    bindings = ctx.get("bindings") or {}
    plan = ctx.get("plan") or {}
    records = ctx.get("records") or []
    rec_by_id = {r["id"]: r for r in records}
    rec_to_new = plan.get("rec_to_new") or {}

    occ_rows = []
    for o in occ:
        b = bindings.get(o["occ_id"], {})
        status = b.get("status", "unresolved")
        occ_rows.append({
            "occ_id": o["occ_id"],
            "dialect": o.get("dialect"),
            "raw_marker": o.get("raw"),
            "numbers": o.get("numbers") or [],
            "keys": o.get("keys") or [],
            "author_year": o.get("author_year") or [],
            "section": o.get("section"),
            "line": o.get("line"),
            "char_span": [o.get("start"), o.get("end")],
            "binding_status": status,
            "bound_record_ids": b.get("record_ids") or [],
            "new_numbers": [rec_to_new.get(r) for r in (b.get("record_ids") or [])
                            if rec_to_new.get(r)],
            "verification": ("bound" if status.startswith("bound") else
                             "ambiguous" if status == "ambiguous" else
                             "error"),
            "action": ("renumbered" if (b.get("record_ids") and
                                        any(rec_to_new.get(r) for r in b["record_ids"]))
                       else "left_unchanged"),
        })

    entry_rows = []
    for e in plan.get("entries") or []:
        r = rec_by_id.get(e["record_id"]) or {}
        level, why = assess_verification(r)
        entry_rows.append({
            "record_id": e["record_id"],
            "new_number": e["number"],
            "old_numbers": e.get("old_numbers") or [],
            "title": r.get("title", ""),
            "year": r.get("year"),
            "doi": r.get("doi") or "",
            "source_ids": r.get("source_ids") or [],
            "merged_from": r.get("merged_from") or [],
            "merge_status": "merged" if r.get("merged_from") else "single",
            "metadata_complete": (r.get("metadata_status") or {}).get("complete", False),
            "verification_level": level,
            "verification_note": why,
            "uncited": bool(e.get("uncited")),
            "render_status": "rendered",
        })

    claim_rows = []
    for c in ctx.get("claim_candidates") or []:
        claim_rows.append({
            "cand_id": c["cand_id"],
            "line": c.get("line"),
            "score": c.get("score"),
            "kinds": c.get("kinds") or [],
            "sentence": c.get("sentence", "")[:200],
            "status": c.get("resolution") or "flagged_no_source",
            "action": c.get("action") or "reported_for_human_review",
        })

    parts = []
    ms_meta = ctx.get("manuscript_meta") or {}
    parts.append({"part": "manuscript", "kind": ms_meta.get("kind", "plaintext"),
                  "chars": ms_meta.get("chars", 0), "status": "scanned",
                  "detail": f"格式={ms_meta.get('fmt')}"})
    if ctx.get("region"):
        reg = ctx["region"]
        parts.append({"part": "reference_list",
                      "chars": max(0, (reg.get("end") or 0) - (reg.get("start") or 0)),
                      "status": "rebuilt" if (ctx.get("apply_report") or {}).get(
                          "reference_list", {}).get("rebuilt") else "read_only",
                      "detail": f"标题={reg.get('heading')!r} 定位方式={reg.get('how')}"})
    for lib in ctx.get("libraries") or []:
        parts.append({"part": "library_file", "name": lib.get("file"),
                      "format": lib.get("format"), "entries": lib.get("entries", 0),
                      "status": "parsed" if not lib.get("error") else "error",
                      "detail": lib.get("error") or ""})

    counts = {
        "citation_occurrences": len(occ_rows),
        "occurrences_bound": sum(1 for r in occ_rows if r["binding_status"].startswith("bound")),
        "occurrences_ambiguous": sum(1 for r in occ_rows if r["binding_status"] == "ambiguous"),
        "occurrences_error": sum(1 for r in occ_rows
                                 if r["binding_status"] in ("unresolved", "partial_orphan")),
        "reference_entries": len(entry_rows),
        "entries_rendered": sum(1 for r in entry_rows if r["render_status"] == "rendered"),
        "entries_uncited": sum(1 for r in entry_rows if r["uncited"]),
        "claim_candidates": len(claim_rows),
        "claims_flagged": sum(1 for r in claim_rows
                              if r["status"] == "flagged_no_source"),
    }
    todo = (counts["occurrences_ambiguous"] + counts["occurrences_error"]
            + counts["claims_flagged"])
    return {
        "counts": counts,
        "documents": parts,
        "citation_occurrences": occ_rows,
        "reference_entries": entry_rows,
        "claims": claim_rows,
        "open_items": todo,
        "closure": ("complete" if todo == 0 else "partial"),
    }


# --------------------------------------------------------------------------- #
# 主核验
# --------------------------------------------------------------------------- #

def verify(ctx):
    checks = []
    records = ctx.get("records") or []
    occ = ctx.get("occurrences") or []
    bindings = ctx.get("bindings") or {}
    plan = ctx.get("plan") or {}
    ledger = ctx.get("coverage") or {}
    rec_by_id = {r["id"]: r for r in records}
    rec_to_new = plan.get("rec_to_new") or {}

    # C01 输入可用
    ok = bool(ctx.get("manuscript")) and bool(records or occ)
    checks.append(new_check("C01", "输入材料可解析且非空", SEV_BLOCKING, ok,
                            f"manuscript={bool(ctx.get('manuscript'))} "
                            f"records={len(records)} occurrences={len(occ)}"))

    # C01b 防空转：正文里明明有引用标记，却扫出 0 个引用点 = 扫描失效
    import re as _re
    body = ctx.get("body_text") or ""
    looks_cited = bool(_re.search(r"[\[［]\s*\d{1,3}", body)) or \
        bool(_re.search(r"\\(?:cite|citep|citet)", body)) or \
        bool(_re.search(r"@[\w:.\-]{3,}", body)) or \
        bool(_re.search(r"\(\s*[A-Z][A-Za-z'\-]+,\s*(?:1[89]|20)\d{2}\s*\)", body))
    vacuous = looks_cited and not occ
    checks.append(new_check("C01b", "扫描未空转（正文有标记则必须扫出引用点）",
                            SEV_BLOCKING, not vacuous,
                            f"body_looks_cited={looks_cited} occurrences={len(occ)}"))

    # C02 case_id
    checks.append(new_check("C02", "case_id 已从 case.json 原样读取", SEV_BLOCKING,
                            bool(ctx.get("case_id")),
                            f"case_id={ctx.get('case_id')!r}"))

    # C03 每个引用点都有状态
    unstated = [o["occ_id"] for o in occ if o["occ_id"] not in bindings]
    checks.append(new_check("C03", "每个引用点都有绑定状态（引用点守恒）", SEV_BLOCKING,
                            not unstated, f"无状态引用点 {len(unstated)}", unstated))

    # C04 每个条目都有渲染状态
    unrendered = [e["record_id"] for e in (plan.get("entries") or [])
                  if not rec_by_id.get(e["record_id"])]
    checks.append(new_check("C04", "文献表每个条目都能渲染（条目守恒）", SEV_BLOCKING,
                            not unrendered, f"无法渲染 {len(unrendered)}", unrendered))

    # C05 编号连续
    nums = sorted(e["number"] for e in (plan.get("entries") or []))
    consecutive = nums == list(range(1, len(nums) + 1))
    checks.append(new_check("C05", "文末编号 1..N 连续无空缺", SEV_BLOCKING, consecutive,
                            f"编号={nums[:5]}...{nums[-3:] if len(nums) > 5 else ''} 共 {len(nums)}"))

    # C06 无悬空引用
    cited_ids = set()
    for o in occ:
        cited_ids.update(bindings.get(o["occ_id"], {}).get("record_ids") or [])
    dangling = sorted(cited_ids - set(rec_to_new))
    checks.append(new_check("C06", "正文引用都能落到文献表条目（无悬空）", SEV_BLOCKING,
                            not dangling, f"悬空 {len(dangling)}", dangling))

    # C07 孤儿编号已报告
    orphan_occ = [r for r in (ledger.get("citation_occurrences") or [])
                  if r["binding_status"] == "partial_orphan"]
    reported = bool(ctx.get("binding_notes")) or not orphan_occ
    checks.append(new_check("C07", "正文中不存在的旧编号已显式报告", SEV_MAJOR,
                            reported, f"孤儿引用点 {len(orphan_occ)}"))

    # C08 未引用条目已报告
    uncited = plan.get("uncited") or []
    reported8 = (not uncited) or any(n.get("kind", "").startswith("uncited_entries")
                                     for n in (plan.get("notes") or []))
    checks.append(new_check("C08", "未被正文引用的条目已显式说明处置", SEV_MAJOR,
                            reported8, f"未引用条目 {len(uncited)}"))

    # C09 去重后无残留重复
    leftovers = []
    ids = list(rec_by_id.keys())
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = rec_by_id[ids[i]], rec_by_id[ids[j]]
            da, db = norm_doi(a.get("doi")), norm_doi(b.get("doi"))
            if da and db and da == db:
                leftovers.append([a["id"], b["id"], "same-doi"])
                continue
            na = norm_title(a.get("title"))
            if na and na == norm_title(b.get("title")) and \
                    first_author_family(a) == first_author_family(b):
                leftovers.append([a["id"], b["id"], "same-title-author"])
    checks.append(new_check("C09", "去重后不存在同 DOI / 同题同作者的残留重复",
                            SEV_MAJOR, not leftovers,
                            f"残留 {len(leftovers)}", leftovers[:20]))

    # C10 元数据完整性
    incomplete = [r["id"] for r in records
                  if not (r.get("metadata_status") or {}).get("complete")]
    checks.append(new_check("C10", "每条文献都有 title/authors/year 三项必需字段",
                            SEV_MAJOR, not incomplete,
                            f"缺必需字段 {len(incomplete)} / {len(records)}", incomplete[:30]))

    # C11 DOI 形式
    bad_doi = [(r["id"], r.get("doi")) for r in records
               if r.get("doi") and not DOI_RE.match(r["doi"])]
    checks.append(new_check("C11", "DOI 形式合法（仅形式，不含存在性核验）", SEV_MAJOR,
                            not bad_doi, f"形式异常 {len(bad_doi)}", bad_doi[:10]))

    # C12 arXiv 形式
    bad_arx = [(r["id"], r.get("arxiv")) for r in records
               if r.get("arxiv") and not ARXIV_RE.match(r["arxiv"])]
    checks.append(new_check("C12", "arXiv 号形式合法", SEV_MINOR, not bad_arx,
                            f"形式异常 {len(bad_arx)}", bad_arx[:10]))

    # C13 保真：非标记区域未变
    fid = ctx.get("fidelity") or {}
    checks.append(new_check("C13", "除引用标记与文献表外，正文逐字未变", SEV_BLOCKING,
                            bool(fid.get("ok")), json.dumps(
                                {k: fid.get(k) for k in
                                 ("identical_after_masking", "first_diff_at")},
                                ensure_ascii=False)))

    # C14 幂等
    idem = ctx.get("idempotent")
    checks.append(new_check("C14", "同一输入重跑一次结果不变（幂等）", SEV_MAJOR,
                            idem is not False, f"idempotent={idem}"))

    # C15 标记方言
    dialects = sorted({o.get("dialect") for o in occ})
    checks.append(new_check("C15", "同一稿件内引用标记方言已记录", SEV_MINOR, True,
                            f"方言={dialects}"))

    # C16 格式转换字段保留
    style = ctx.get("target_style")
    lost = []
    if style in NUMBERED_STYLES:
        for r in records:
            if r.get("doi") and r.get("_doi_in_output") is False:
                lost.append([r["id"], "doi"])
    checks.append(new_check("C16", "格式转换保留 DOI/卷/期/页等关键字段",
                            SEV_BLOCKING, not lost,
                            f"目标样式={style}；丢失字段 {len(lost)}", lost[:10]))

    # C17 论断候选都有状态
    claims = ctx.get("claim_candidates") or []
    cstat = [c for c in claims if not c.get("resolution")]
    checks.append(new_check("C17", "论断候选句都有明确状态（不静默丢弃）", SEV_MAJOR,
                            not cstat, f"无状态 {len(cstat)} / {len(claims)}"))

    # C18 核验级别诚实
    levels = {e.get("verification_level") for e in (ledger.get("reference_entries") or [])}
    bad_levels = levels - set(VERIFICATION_LEVELS)
    fake_external = "verified_external" in levels and not ctx.get("network_used")
    checks.append(new_check("C18", "核验级别诚实：离线不声称已联网核验", SEV_BLOCKING,
                            not bad_levels and not fake_external,
                            f"级别={sorted(x for x in levels if x)}"))

    # C19 歧义不静默
    amb = [r["occ_id"] for r in (ledger.get("citation_occurrences") or [])
           if r["binding_status"] == "ambiguous"]
    amb_noted = all(any(n.get("occ_id") == a for n in (ctx.get("binding_notes") or []))
                    for a in amb)
    checks.append(new_check("C19", "歧义绑定已留痕而非默默改号", SEV_BLOCKING,
                            amb_noted, f"歧义 {len(amb)}"))

    # C20 改动记录完整
    ops = (ctx.get("apply_report") or {}).get("edits_applied")
    ms_ops = ctx.get("manuscript_ops") or []
    incomplete_ops = [o for o in ms_ops if o.get("op") == "replace"
                      and (o.get("before") is None or o.get("after") is None
                           or not o.get("reason"))]
    checks.append(new_check("C20", "每处改动都有 before/after/reason", SEV_MAJOR,
                            not incomplete_ops,
                            f"改动 {len(ms_ops)} 条，缺记录 {len(incomplete_ops)}"))

    # C21 样式渲染
    rendered = (ctx.get("apply_report") or {}).get("reference_list") or {}
    checks.append(new_check("C21", "文末文献表按目标样式重建", SEV_MAJOR,
                            bool(rendered.get("rebuilt")) or bool(ctx.get("no_reference_list")),
                            f"style={style} entries={rendered.get('entries')}"))

    # C22 无编造条目
    untraceable = [r["id"] for r in records if not (r.get("source_ids") or [])]
    checks.append(new_check("C22", "每条输出记录都能追回原始来源条目", SEV_BLOCKING,
                            not untraceable, f"无来源 {len(untraceable)}", untraceable[:20]))

    # C23 语种/译名一致
    lang_conf = [r["id"] for r in records
                 if r.get("title_lang") == "zh" and r.get("language") == "en"]
    checks.append(new_check("C23", "题名语种与记录语种字段不矛盾", SEV_MINOR,
                            not lang_conf, f"矛盾 {len(lang_conf)}", lang_conf[:10]))

    # C24 可序列化
    ser_ok = True
    try:
        json.dumps(ctx.get("result") or {}, ensure_ascii=False)
    except Exception as exc:
        ser_ok = False
        detail = str(exc)
    checks.append(new_check("C24", "结果可稳定序列化并重新解析", SEV_BLOCKING, ser_ok,
                            "json ok" if ser_ok else "json 序列化失败"))

    # C25 引用点原文片段逐字可回查
    ms = ctx.get("manuscript")
    orig = getattr(ms, "original", "") if ms is not None else ""
    bad_span = []
    if orig:
        for o in occ:
            if o.get("inserted"):
                continue
            raw = o.get("raw") or ""
            s, e = o.get("start"), o.get("end")
            if not raw or s is None or e is None:
                continue
            if orig[s:e] != raw:
                bad_span.append({"occ_id": o["occ_id"], "raw": raw[:40],
                                 "actual": (orig[s:e] or "")[:40]})
    checks.append(new_check(
        "C25", "每个引用点的标记可在原稿逐字命中（offset 与原文一致）",
        SEV_BLOCKING, not bad_span,
        f"校验 {sum(1 for o in occ if not o.get('inserted'))} 个槽位，命中失败 {len(bad_span)}",
        bad_span[:10]))

    # C26 文献条目的题名可在来源（文献库快照 / 稿件文献表）中逐字命中
    lib_texts = ctx.get("library_texts") or []
    blob = "\n".join(lib_texts)
    missing_src = []
    if blob:
        for r in records:
            t = (r.get("title") or "").strip()
            if len(t) < 4:
                continue
            core = re.sub(r"\s+", "", t)[:24]
            probe = t if t in blob else (core if core and core in re.sub(r"\s+", "", blob) else None)
            if not probe:
                missing_src.append({"record_id": r["id"], "title": t[:60]})
    checks.append(new_check(
        "C26", "每条文献题名都能在原始材料（文献库/稿件文献表）中逐字回溯",
        SEV_MAJOR, not missing_src,
        f"可回溯 {len(records) - len(missing_src)}/{len(records)}", missing_src[:10]))

    # C27 六类动作都执行了（未执行只会让 case_status 降级，不直接判 failed）
    acts = ctx.get("actions") or []
    not_performed = [a.get("action") for a in acts if not a.get("performed")]
    checks.append(new_check(
        "C27", "任务要求的六类动作都有执行记录（含「无事可做」的显式说明）",
        SEV_MAJOR, bool(acts) and not not_performed,
        f"动作 {len(acts)} 项；未执行 {not_performed}",
        [{"action": a.get("action"), "name": a.get("name")}
         for a in acts if not a.get("performed")]))

    # C28 文档结构清单存在且带章节
    ds = ctx.get("document_structure") or {}
    secs = ds.get("sections") or []
    cnt = ds.get("counts") or {}
    checks.append(new_check(
        "C28", "文档结构清单存在且逐章节带位置（覆盖『全部章节』）",
        SEV_MAJOR, bool(secs),
        f"章节 {len(secs)}；图表题注 {cnt.get('figure_captions')}；"
        f"公式 {cnt.get('equations')}；文献条目 {cnt.get('reference_entries')}",
        []))

    # C29 case_status 的取值必须与其依据一致（不能乐观）
    cs = ctx.get("case_status")
    cs_reason = ctx.get("case_status_reason") or ""
    acts = ctx.get("actions") or []
    not_done = [a.get("action") for a in acts if not a.get("performed")]
    unresolved_now = [r.get("occ_id") for r in
                      ((ctx.get("coverage") or {}).get("citation_occurrences") or [])
                      if r.get("binding_status") in ("unresolved", "partial_orphan")]
    optimistic = (cs == "complete" and (not_done or unresolved_now or
                                        (ctx.get("fidelity") or {}).get("ok") is False))
    empty_reason = (cs in ("incomplete", "blocked", "failed") and not cs_reason)
    checks.append(new_check(
        "C29", "case_status 由校验决定，不得比证据更乐观",
        SEV_BLOCKING, not optimistic and not empty_reason,
        f"case_status={cs}；未执行动作={not_done}；未解析引用点={len(unresolved_now)}；"
        f"reason={'有' if cs_reason else '缺'}"))

    blocking = [c for c in checks if c["severity"] == SEV_BLOCKING and not c["passed"]]
    major = [c for c in checks if c["severity"] == SEV_MAJOR and not c["passed"]]
    minor = [c for c in checks if c["severity"] == SEV_MINOR and not c["passed"]]
    passed = sum(1 for c in checks if c["passed"])

    # 未解析 / 孤儿的引用点是"没干完"，不是"做错了"：
    # 即使全部 blocking 都通过，也不能报 pass —— 否则就是把没干完写成成功。
    open_bindings = [o for o in (ledger.get("citation_occurrences") or [])
                     if o.get("binding_status") in ("unresolved", "partial_orphan")]
    ambiguous = [o for o in (ledger.get("citation_occurrences") or [])
                 if o.get("binding_status") == "ambiguous"]
    unmet_contract = ctx.get("contract_unmet_count") or 0

    if blocking:
        status = "failed"
    elif major or open_bindings or ambiguous or unmet_contract:
        status = "partial"
    else:
        status = "pass"

    return {
        "status": status,
        "checks_total": len(checks),
        "checks_passed": passed,
        "overall": round(passed / len(checks), 4),
        "overall_kind": "mechanical_ratio",
        "open_citation_issues": {
            "unresolved_or_orphan": len(open_bindings),
            "ambiguous": len(ambiguous),
            "contract_unmet": unmet_contract,
        },
        "blocking_failures": blocking,
        "major_failures": major,
        "minor_failures": minor,
        "checks": checks,
        "notes": [
            "overall 是机械核验通过率，不是概率、不是质量分、不是平台评分。",
            "C11/C12 只查形式合法；离线环境未做 DOI 存在性与撤稿状态核验。",
            "语义正确性（引用是否真支撑论断）需人工复核，见 report.md 的人工确认清单。",
            "存在未解析/歧义引用点时 status 不会是 pass，即使 blocking 检查全通过。",
        ],
    }


def check_gate(verify_result):
    """交付闸门：返回 (allow_success, reasons)。"""
    reasons = []
    if verify_result.get("status") == "failed":
        reasons.append("存在 blocking 失败")
    oi = verify_result.get("open_citation_issues") or {}
    if oi.get("unresolved_or_orphan"):
        reasons.append(f"{oi['unresolved_or_orphan']} 个引用点未解析或编号悬空")
    if oi.get("ambiguous"):
        reasons.append(f"{oi['ambiguous']} 个引用点绑定歧义")
    if oi.get("contract_unmet"):
        reasons.append(f"{oi['contract_unmet']} 个契约字段未满足")
    return (not reasons), reasons
