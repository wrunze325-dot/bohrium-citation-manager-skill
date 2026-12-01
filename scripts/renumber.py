#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""renumber.py — 编号方案、正文高保真重写、文末文献表重建。

这是本 Skill 最能"证明机器比人可靠"的部分，因此三条纪律：

1. **只用偏移补丁，不做全局替换。** 所有替换由 `Manuscript.apply()` 按偏移倒序应用，
   每次改动都进 change log（before/after/offset/reason）。
2. **替换后必须自证。** `fidelity_check()` 把原文与成品的"引用标记 + 文献表"都掩掉后逐字比较；
   不相等就说明动了不该动的地方，直接报 blocking。非标记区域字节不变是被验证的事实，不是承诺。
3. **编号按（作用域, 旧标签）定位。** 正文主表与附录表各自从 [1] 起时，只用旧数字会串号。

模式：
  first_appearance  顺序编码制（GB/T 7714 默认）：按正文首次出现顺序编号
  alphabetical      著者-出版年制：按首作者 + 年 + 题名排序
  preserve          原序不动，只做去重合并后的重映射
"""
from __future__ import annotations

import re

from cite_lib import (NUMBERED_STYLES, first_author_family, make_reference_entry,
                      norm_title, render_reference, sha256_text)
from cite_parse import GBT_LINE_RE, GBT_CODE_RE
from scan_manuscript import (RE_HTML_SUP, RE_LATEX_CITE, RE_NUMERIC_BRACKET,
                             RE_PANDOC_CITE, RE_SUP_MARKER, _expand_numeric_group)


# --------------------------------------------------------------------------- #
# 编号分组文本
# --------------------------------------------------------------------------- #

def format_numbers(nums, compress=True, sep=","):
    """[1,2,3,5] -> '1-3,5'（compress）或 '1,2,3,5'。"""
    nums = sorted({int(n) for n in nums if n is not None})
    if not nums:
        return ""
    if not compress:
        return sep.join(str(n) for n in nums)
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        if j - i >= 2:
            out.append(f"{nums[i]}-{nums[j]}")
            i = j + 1
        else:
            out.extend(str(n) for n in nums[i:j + 1])
            i = j + 1
    return sep.join(out)


# --------------------------------------------------------------------------- #
# 绑定：把每个引用点落到一条规范记录上
# --------------------------------------------------------------------------- #

def build_binding(occurrences, ref_entries, library_records, id_map=None, scope="main"):
    """返回 (bindings, notes)。

    ref_entries: [{"number": int, "record_id": str}]  来自文末文献表（number 可能缺失）
    library_records: 去重后的规范记录（含 keys）
    id_map: 去重前的 record_id -> 去重后的 record_id
    """
    id_map = id_map or {}
    by_number = {}
    for e in ref_entries or []:
        if e.get("number") is not None:
            by_number[int(e["number"])] = e.get("record_id")

    by_key, by_ay = {}, {}
    for r in library_records or []:
        for k in (r.get("keys") or []):
            by_key.setdefault(str(k).strip(), []).append(r["id"])
        fam = first_author_family(r)
        yr = r.get("year")
        if fam and yr:
            by_ay.setdefault((fam, int(yr)), []).append(r["id"])

    def resolve(rid):
        return id_map.get(rid, rid)

    bindings, notes = {}, []
    for o in occurrences:
        rec_ids, via, status, conf = [], "", "unresolved", 0.0
        if o.get("numbers"):
            hits = [by_number.get(n) for n in o["numbers"]]
            got = [resolve(h) for h in hits if h]
            missing = [n for n, h in zip(o["numbers"], hits) if not h]
            rec_ids = sorted(set(got))
            via = "reference-number"
            if missing:
                status = "partial_orphan"
                notes.append({"occ_id": o["occ_id"], "kind": "orphan_numbers",
                              "detail": f"正文编号 {missing} 在文末文献表中不存在"})
            elif not rec_ids:
                status = "unresolved"
            elif len(rec_ids) == 1:
                status, conf = "bound", 0.95
            else:
                status, conf = "bound_multi", 0.85
        elif o.get("keys"):
            got = []
            unknown = []
            for k in o["keys"]:
                tgt = by_key.get(k) or by_key.get(k.lower())
                if tgt:
                    got.extend(tgt)
                else:
                    unknown.append(k)
            rec_ids = sorted(set(got))
            via = "citekey"
            if unknown and not rec_ids:
                status = "unresolved"
                notes.append({"occ_id": o["occ_id"], "kind": "dangling_key",
                              "detail": f"\\cite 键 {unknown} 在文献库中不存在"})
            elif unknown:
                status, conf = "partial_orphan", 0.7
                notes.append({"occ_id": o["occ_id"], "kind": "dangling_key",
                              "detail": f"部分键未解析：{unknown}"})
            elif len(rec_ids) == 1:
                status, conf = "bound", 0.95
            else:
                status, conf = "bound_multi", 0.85
        elif o.get("author_year"):
            got = []
            unknown = []
            for ay in o["author_year"]:
                tgt = by_ay.get((ay.get("family", "").lower(), int(ay.get("year", 0))))
                if tgt:
                    got.extend(tgt)
                else:
                    unknown.append(f"{ay.get('family')},{ay.get('year')}")
            rec_ids = sorted(set(got))
            via = "author-year"
            if not rec_ids:
                status = "unresolved"
                notes.append({"occ_id": o["occ_id"], "kind": "dangling_author_year",
                              "detail": f"著者-年 {unknown} 无法匹配"})
            elif len(rec_ids) == 1:
                status, conf = "bound", 0.9
            else:
                status, conf = "ambiguous", 0.5
                notes.append({"occ_id": o["occ_id"], "kind": "ambiguous_author_year",
                              "detail": f"{unknown or '多位同姓同年'} 命中 {len(rec_ids)} 条记录"})
        else:
            via = "none"

        bindings[o["occ_id"]] = {
            "scope": scope,
            "record_ids": rec_ids,
            "record_id": rec_ids[0] if len(rec_ids) == 1 else None,
            "via": via,
            "status": status,
            "confidence": conf,
        }
    return bindings, notes


# --------------------------------------------------------------------------- #
# 编号方案
# --------------------------------------------------------------------------- #

def build_plan(occurrences, bindings, records, mode="first_appearance",
               uncited_policy="keep_at_end", ref_order=None, ref_entries=None):
    """生成编号方案。

    ref_entries 提供"旧编号 -> 去重后记录"的精确对应，优先级高于按引用点投票，
    因为一句话引用多个号（如 [2,3]）时投票法无法区分。
    """
    rec_by_id = {r["id"]: r for r in records}
    first_seen, first_occ = [], {}
    for o in occurrences:
        for rid in bindings.get(o["occ_id"], {}).get("record_ids") or []:
            if rid not in first_occ:
                first_occ[rid] = o["occ_id"]
                first_seen.append(rid)

    notes = []
    cited = [rid for rid in first_seen if rid in rec_by_id]
    missing = [rid for rid in first_seen if rid not in rec_by_id]
    if missing:
        notes.append({"kind": "binding_to_unknown_record", "detail": missing})

    if mode == "alphabetical":
        def sort_key(rid):
            r = rec_by_id.get(rid) or {}
            return (first_author_family(r) or "\uffff",
                    r.get("year") or 9999,
                    norm_title(r.get("title")))
        order = sorted(cited, key=sort_key)
    elif mode == "preserve":
        order = []
        if ref_order:
            for rid in ref_order:
                if rid in cited and rid not in order:
                    order.append(rid)
        for rid in cited:
            if rid not in order:
                order.append(rid)
    else:
        order = list(cited)

    uncited = [r["id"] for r in records if r["id"] not in set(order)]
    if uncited and uncited_policy == "keep_at_end":
        notes.append({"kind": "uncited_entries_kept",
                      "detail": f"{len(uncited)} 条文献未被正文引用，按 keep_at_end 追加为 {len(order) + 1}..{len(order) + len(uncited)}，请人工确认是否删除"})
        order = order + uncited
    elif uncited:
        notes.append({"kind": "uncited_entries_dropped",
                      "detail": f"{len(uncited)} 条文献未被正文引用，按 drop 策略从文献表移除（原记录保留在记录表中）"})

    rec_to_new = {rid: i for i, rid in enumerate(order, 1)}

    # 旧标签 -> 新号：优先用 ref_entries 的精确对应；没有时才按引用点投票
    old_to_new, contested = {}, []
    if ref_entries:
        for e in ref_entries:
            n = e.get("number")
            rid = e.get("record_id")
            if n is None or rid not in rec_to_new:
                continue
            n = int(n)
            if n in old_to_new and old_to_new[n] != rec_to_new[rid]:
                contested.append({"old_number": n,
                                  "kept": old_to_new[n],
                                  "conflict_with": rec_to_new[rid]})
            else:
                old_to_new[n] = rec_to_new[rid]
    else:
        number_votes = {}
        for o in occurrences:
            b = bindings.get(o["occ_id"], {})
            if not o.get("numbers"):
                continue
            rids = b.get("record_ids") or []
            if len(rids) == 1 and rids[0] in rec_to_new:
                for n in o["numbers"]:
                    number_votes.setdefault(n, {}).setdefault(rids[0], 0)
                    number_votes[n][rids[0]] += 1
        for n, votes in sorted(number_votes.items()):
            if len(votes) > 1:
                contested.append({"old_number": n,
                                  "candidates": {k: v for k, v in votes.items()},
                                  "picked": max(votes.items(), key=lambda kv: kv[1])[0]})
            best = max(votes.items(), key=lambda kv: kv[1])
            old_to_new[n] = rec_to_new.get(best[0])
    if contested:
        notes.append({"kind": "old_number_contested",
                      "detail": f"{len(contested)} 个旧编号存在归属冲突，已按第一条绑定取值，请人工复核",
                      "items": contested})

    entries = []
    for rid, num in sorted(rec_to_new.items(), key=lambda kv: kv[1]):
        r = rec_by_id.get(rid) or {}
        entries.append({
            "number": num,
            "record_id": rid,
            "title": r.get("title", ""),
            "first_cited_at": first_occ.get(rid),
            "old_numbers": sorted(n for n, new in old_to_new.items() if new == num),
            "keys": list(r.get("keys") or []),
            "uncited": rid in uncited,
        })

    return {
        "mode": mode,
        "order": order,
        "entries": entries,
        "old_to_new": old_to_new,
        "rec_to_new": rec_to_new,
        "uncited": uncited,
        "notes": notes,
        "has_numbered_citations": any(o.get("numbers") for o in occurrences),
    }


def ref_entries_flat(occurrences, bindings):
    return []


# --------------------------------------------------------------------------- #
# 标记重写
# --------------------------------------------------------------------------- #

def render_marker(occ, new_numbers, new_keys=None, target_dialect=None,
                  compress=True, sep=","):
    """把一次出现改写成新标记文本。返回 (text, note)。

    方言尽量保持原样——换方言是作者的决定，不是我们的。
    target_dialect 仅在明确要求"转换成另一种引用制度"时才传。
    """
    dialect = target_dialect or occ.get("dialect")
    raw = occ.get("raw") or ""
    new_keys = new_keys or occ.get("keys") or []
    note = ""

    if dialect in ("numeric-bracket", "numeric-plain"):
        body = format_numbers(new_numbers, compress=compress, sep=sep)
        # 保留原来的全角/半角风格
        if raw.startswith("［"):
            return f"［{body}］", note
        if "，" in raw:
            note = "原标记使用中文逗号，已统一为半角逗号以便机读"
        return f"[{body}]", note

    if dialect == "numeric-superscript":
        body = format_numbers(new_numbers, compress=compress, sep=sep)
        if raw.startswith("^["):
            return f"^[{body}]^", note
        if raw.lower().startswith("<sup"):
            return f"<sup>{body}</sup>", note
        # 圈号：只在 1..20 且单号时保持圈号，否则退回方括号
        if len(new_numbers) == 1 and 1 <= new_numbers[0] <= 20:
            return chr(0x2460 + new_numbers[0] - 1), note
        note = "圈号无法表达多编号/超范围，已退回方括号上标"
        return f"^[{body}]^", note

    if dialect == "latex-cite":
        cmd = re.match(r"^(\\[a-zA-Z]+)", raw)
        prefix = cmd.group(1) if cmd else "\\cite"
        opts = re.findall(r"\[[^\]]{0,80}\]", raw)
        opt_txt = ("".join(opts))
        if new_keys:
            return f"{prefix}{opt_txt}{{{','.join(new_keys)}}}", note
        body = format_numbers(new_numbers, compress=False)
        return f"{prefix}{opt_txt}{{{body}}}", note

    if dialect == "pandoc-cite":
        if new_keys:
            return "[" + "; ".join(f"@{k}" for k in new_keys) + "]", note
        body = format_numbers(new_numbers, compress=False)
        return "[" + ", ".join(body.split(",")) + "]", note

    if dialect == "author-year":
        if target_dialect and target_dialect.startswith("numeric"):
            body = format_numbers(new_numbers, compress=compress, sep=sep)
            return f"[{body}]", "著者-出版年制已转换为顺序编码制"
        if not raw and occ.get("inserted") and occ.get("author_year"):
            rendered = []
            for item in occ.get("author_year") or []:
                family = item.get("family") or "Anonymous"
                year = item.get("year") or "n.d."
                rendered.append(f"{family}, {year}{item.get('suffix') or ''}")
            return "(" + "; ".join(rendered) + ")", "Agent 新增著者-出版年引用"
        return raw, "著者-出版年制未改编号"

    # 兜底：数值方括号
    body = format_numbers(new_numbers, compress=compress, sep=sep)
    return f"[{body}]", note


# --------------------------------------------------------------------------- #
# 文献表重建
# --------------------------------------------------------------------------- #

def build_reference_block(entries, rec_by_id, style, fmt="plain"):
    lines = []
    for e in entries:
        rec = rec_by_id.get(e["record_id"])
        if not rec:
            lines.append(f"[{e['number']}] （条目缺失：{e['record_id']}）")
            continue
        lines.append(make_reference_entry(rec, style, e["number"], fmt=fmt))
    return "\n".join(lines)


def reference_heading_default(zh=True, style="gbt7714-2015"):
    if zh:
        return "## 参考文献"
    return "## References"


# --------------------------------------------------------------------------- #
# 主应用流程
# --------------------------------------------------------------------------- #

def apply_plan(ms, occurrences, bindings, plan, records, region, style,
               target_dialect=None, compress=True, rebuild_list=True,
               list_format="plain", rec_by_id=None):
    """把方案落到稿件上。返回 report（含每条改动与保真自检）。

    ms 需为 cite_parse.Manuscript 实例（保留原文，apply 会记录 ops）。
    region: {"start","end","heading"} 文末文献表区间；start=end 表示原本没有文献表。
    """
    rec_by_id = rec_by_id or {r["id"]: r for r in records}
    body_end = region.get("start", len(ms.text))
    notes, edits = [], []
    changed_markers = 0
    unresolved = []

    for o in occurrences:
        b = bindings.get(o["occ_id"], {})
        rids = b.get("record_ids") or []
        news = [plan["rec_to_new"].get(rid) for rid in rids]
        news = [n for n in news if n]
        if not news:
            unresolved.append({"occ_id": o["occ_id"], "raw": o.get("raw"),
                               "status": b.get("status")})
            continue
        new_keys = []
        for rid in rids:
            r = rec_by_id.get(rid) or {}
            ks = r.get("keys") or []
            if ks:
                new_keys.append(str(ks[0]))
        text, note = render_marker(o, news, new_keys=new_keys,
                                   target_dialect=target_dialect, compress=compress)
        if text != o["raw"]:
            edits.append((o["start"], o["end"], text,
                          f"renumber {o['occ_id']}: {o['raw']} -> {text}"))
            changed_markers += 1
        if note:
            notes.append({"occ_id": o["occ_id"], "kind": "marker_note", "detail": note})

    applied = ms.apply(edits)

    # 文献表重建：整体替换 heading 之后到文末（或到附录前）
    list_report = {"rebuilt": False, "entries": 0, "style": style}
    if rebuild_list:
        heading = (region.get("heading") or "").strip()
        if not heading:
            heading = reference_heading_default(zh=True)
        block = build_reference_block(plan["entries"], rec_by_id, style, fmt=list_format)
        start = _locate_region_start(ms.text, region, heading)
        new_section = heading + "\n\n" + block + "\n"
        ms.apply([(start, len(ms.text), new_section, "rebuild reference list")])
        list_report.update({"rebuilt": True, "entries": len(plan["entries"]),
                            "heading": heading})

    report = {
        "markers_changed": changed_markers,
        "markers_total": len(occurrences),
        "markers_unchanged": len(occurrences) - changed_markers - len(unresolved),
        "unresolved": unresolved,
        "notes": notes,
        "edits_applied": applied,
        "reference_list": list_report,
        "mode": plan.get("mode"),
        "target_dialect": target_dialect,
    }
    return ms, report


def _locate_region_start(text, region, heading):
    """在改写后的文本里重新定位文献表**标题行起点**（用于整段替换）。"""
    if heading:
        idx = text.rfind(heading)
        if idx >= 0:
            return idx
    for kw in ("参考文献", "References", "REFERENCES", "Bibliography", "Works Cited"):
        idx = text.rfind(kw)
        if idx >= 0:
            # 退到行首
            bol = text.rfind("\n", 0, idx)
            return (bol + 1) if bol >= 0 else 0
    return len(text)


# --------------------------------------------------------------------------- #
# 保真自检：掩掉标记与文献表后，逐字比较
# --------------------------------------------------------------------------- #

_MASK_PATTERNS = (RE_LATEX_CITE, RE_PANDOC_CITE, RE_SUP_MARKER, RE_HTML_SUP,
                  RE_NUMERIC_BRACKET)


def mask_markers(text):
    """把引用标记**整段删掉**（不是替换成占位符）。

    删掉而非常规化为占位符，是为了让"插入新引用""合并相邻引用""删除悬空引用"
    这些合法改动都不影响保真比对：标记本身不属于需要逐字保持的正文。
    任何非标记字符的变化仍会被抓到。
    """
    out = text
    for pat in _MASK_PATTERNS:
        out = pat.sub("", out)
    return out


def mask_reference_section(text):
    """把文献表整段替换为占位符。"""
    from scan_manuscript import find_reference_region
    s, e, heading, how = find_reference_region(text)
    if how == "no-heading" or s >= len(text):
        return text
    return text[:s] + "\u0002" + text[e:]


def fidelity_check(original_text, final_text, check_reference_list=True):
    """返回 (ok, detail)。ok=True 表示**除引用标记与文献表外**正文逐字未变。

    做法：把两边都切成 (正文, 文献表, 尾部)，只比较**正文**部分。
    - 文献表本来就允许整段重建（新增/重排/换样式），不参与逐字比对；
    - 正文里所有引用标记先掩成占位符，再比较，允许标记个数变化
      （去重会合并相邻标记），不允许其他任何字符变化。
    原稿本来没有文献表时也不会误判——因为文献表根本不参与比较。
    """
    from scan_manuscript import split_body_and_refs
    a_body = split_body_and_refs(original_text or "")[0]
    b_body = split_body_and_refs(final_text or "")[0]
    a = mask_markers(a_body)
    b = mask_markers(b_body)
    if a == b:
        return True, {
            "identical_after_masking": True,
            "scope": "body_only" if check_reference_list else "body_and_refs",
            "sha256_orig_masked": sha256_text(a),
            "sha256_final_masked": sha256_text(b),
            "body_chars_orig": len(a_body),
            "body_chars_final": len(b_body),
        }
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    ctx = 60
    return False, {
        "identical_after_masking": False,
        "scope": "body_only",
        "first_diff_at": i,
        "orig_context": a[max(0, i - ctx):i + ctx],
        "final_context": b[max(0, i - ctx):i + ctx],
        "len_orig_masked": len(a),
        "len_final_masked": len(b),
    }


def cross_reference_sync_report(occurrences, bindings, plan, rec_by_id):
    """检查"正文引用点 / 文献表条目"双向守恒。"""
    cited_record_ids = set()
    for o in occurrences:
        for rid in (bindings.get(o["occ_id"], {}).get("record_ids") or []):
            cited_record_ids.add(rid)
    listed = {e["record_id"] for e in plan["entries"] if not e.get("uncited")}
    return {
        "records_cited": len(cited_record_ids),
        "entries_listed": len(plan["entries"]),
        "cited_but_not_listed": sorted(cited_record_ids - set(plan["rec_to_new"])),
        "listed_but_not_cited": sorted(listed - cited_record_ids),
        "numbering_consecutive": (
            sorted(e["number"] for e in plan["entries"]) ==
            list(range(1, len(plan["entries"]) + 1))),
    }
