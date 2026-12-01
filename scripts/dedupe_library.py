#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dedupe_library.py — 文献去重与条目归并。

核心不是"相似度阈值"，而是**分级判据 + 可解释证据 + 误合并护栏**：

  D1  DOI 完全一致                      strong
  D2  arXiv 完全一致（忽略 vN）         strong
  D3  ISBN/PMID 完全一致                strong
  D4  归一标题完全一致                  strong
  D5  标题主干一致 + 首作者一致          strong   （预印本/正式版标题删减）
  D6  甲的标题 == 乙的译名（中英同名）    strong   （中英文题名重复收录）
  D7  标题相似 ≥0.93 + 首作者一致 + 同年   medium
  D8  标题相似 ≥0.90 + 同年 + 同刊名/会议  medium
  D9  首作者+年+刊名+卷期一致             medium   （不同数据库导出）
  D10 标题相似 ≥0.85 + 同年 + 双方无 DOI   weak     （必须人工确认）

护栏（防止把同作者的不同论文并成一条）：
  G1 双方 DOI 均非空且不同 -> 不并要求 D1/D2 命中，只在标题完全一致时降级为 weak
  G2 年份差 >1 且无 D1/D2/D3 -> 不并
  G3 首作者都非空且不同，且无 D1/D2/D3 -> 不并
  G4 标题归一后都非空但相似 <0.85 -> 不并
  G5 一方是 erratum/comment/reply 且另一方不是 -> 不并（同题不同文体）

合并策略：
  以"字段最全"者为规范记录；其余字段按空位补齐；译名并入 title_alt；
  所有 DOI/arXiv/ISBN 进 alternate_ids；merged_from 与 merge_evidence 全量留痕。
"""
from __future__ import annotations

import itertools
import re

from cite_lib import (first_author_family, has_cjk, norm_doi, norm_title,
                      norm_title_core, title_similarity)

STRENGTH_ORDER = {"strong": 3, "medium": 2, "weak": 1}

ERRATUM_RE = re.compile(
    r"\b(?:erratum|corrigendum|correction|retraction|comment\s+on|reply\s+to|"
    r"勘误|更正|撤稿|商榷|答\s*\S+\s*商榷)\b", re.I)


# --------------------------------------------------------------------------- #
# 单条判据
# --------------------------------------------------------------------------- #

def _guard(a, b):
    """返回 (blocked:bool, reason)。"""
    da, db = norm_doi(a.get("doi")), norm_doi(b.get("doi"))
    if da and db and da != db:
        # DOI 不同是强反证；仅当标题完全一致时放行到 weak
        if norm_title(a.get("title")) == norm_title(b.get("title")):
            return False, "doi-conflict-but-identical-title"
        return True, f"doi-conflict:{da}!={db}"
    ya, yb = a.get("year"), b.get("year")
    if ya and yb and abs(int(ya) - int(yb)) > 1:
        return True, f"year-gap:{ya}!={yb}"
    fa, fb = first_author_family(a), first_author_family(b)
    if fa and fb and fa != fb:
        ea = norm_doi(a.get("doi")) or a.get("arxiv")
        eb = norm_doi(b.get("doi")) or b.get("arxiv")
        if not (ea and eb):
            return True, f"first-author-differs:{fa}!={fb}"
    na, nb = norm_title(a.get("title")), norm_title(b.get("title"))
    if na and nb and na != nb and title_similarity(na, nb) < 0.85:
        return True, "title-too-different"
    ea = bool(ERRATUM_RE.search((a.get("title") or "") + " " + (a.get("note") or "")))
    eb = bool(ERRATUM_RE.search((b.get("title") or "") + " " + (b.get("note") or "")))
    if ea != eb:
        return True, "erratum-vs-article"
    return False, ""


def _cross_lang_hit(a, b):
    """中英题名互认：一方的标题等于另一方的译名。返回命中的证据或 None。"""
    na, nb = norm_title(a.get("title")), norm_title(b.get("title"))
    alt_a, alt_b = norm_title(a.get("title_alt")), norm_title(b.get("title_alt"))
    if na and alt_b and na == alt_b:
        return {"cross_lang": "a.title==b.title_alt", "title": na}
    if nb and alt_a and nb == alt_a:
        return {"cross_lang": "b.title==a.title_alt", "title": nb}
    return None


def compare(a, b):
    """对一对记录给出 (is_dup, strength, rule_id, evidence)。"""
    # 跨语言译名互认必须**先于**标题差异护栏判定：
    # 中英标题本来就归一后完全不像，作者也会因罗马化而不同，不能据此否掉。
    cl = _cross_lang_hit(a, b)
    if cl:
        ya, yb = a.get("year"), b.get("year")
        if not (ya and yb) or abs(int(ya) - int(yb)) <= 1:
            return True, "strong", "D6", cl

    blocked, why = _guard(a, b)
    if blocked:
        return False, "none", "", {"blocked_by": why}
    hits = []

    da, db = norm_doi(a.get("doi")), norm_doi(b.get("doi"))
    if da and db and da == db:
        return True, "strong", "D1", {"doi": da}

    aa, ab = (a.get("arxiv") or "").lower().strip(), (b.get("arxiv") or "").lower().strip()
    if aa and ab and re.sub(r"v\d+$", "", aa) == re.sub(r"v\d+$", "", ab):
        return True, "strong", "D2", {"arxiv": aa}

    for field in ("isbn", "pmid"):
        va, vb = (a.get(field) or "").strip(), (b.get(field) or "").strip()
        if va and vb and va.lower() == vb.lower():
            return True, "strong", "D3", {field: va}

    na, nb = norm_title(a.get("title")), norm_title(b.get("title"))
    if na and nb and na == nb:
        return True, "strong", "D4", {"norm_title": na}

    ca, cb = norm_title_core(a.get("title")), norm_title_core(b.get("title"))
    fa, fb = first_author_family(a), first_author_family(b)
    if ca and cb and ca == cb and fa and fb and fa == fb:
        return True, "strong", "D5", {"norm_title_core": ca, "first_author": fa}

    # 中英标题互认
    alt_a, alt_b = norm_title(a.get("title_alt")), norm_title(b.get("title_alt"))
    if na and alt_b and na == alt_b:
        return True, "strong", "D6", {"cross_lang": "a.title==b.title_alt", "title": na}
    if nb and alt_a and nb == alt_a:
        return True, "strong", "D6", {"cross_lang": "b.title==a.title_alt", "title": nb}

    sim = title_similarity(a.get("title"), b.get("title"))
    ya, yb = a.get("year"), b.get("year")
    same_year = bool(ya and yb and abs(int(ya) - int(yb)) <= 1)

    if sim >= 0.93 and fa and fb and fa == fb and same_year:
        return True, "medium", "D7", {"title_similarity": round(sim, 3),
                                      "first_author": fa, "years": [ya, yb]}

    ca_c = norm_title(a.get("container") or "")
    cb_c = norm_title(b.get("container") or "")
    if sim >= 0.90 and same_year and ca_c and cb_c and ca_c == cb_c:
        return True, "medium", "D8", {"title_similarity": round(sim, 3), "container": ca_c}

    if (fa and fb and fa == fb and same_year
            and (a.get("container") and norm_title(a.get("container")) == norm_title(b.get("container") or ""))
            and (a.get("volume") or a.get("issue"))
            and (a.get("volume") or "") == (b.get("volume") or "")
            and (a.get("issue") or "") == (b.get("issue") or "")):
        return True, "medium", "D9", {"first_author": fa, "container": ca_c,
                                      "volume": a.get("volume"), "issue": a.get("issue")}

    if sim >= 0.85 and same_year and not da and not db:
        return True, "weak", "D10", {"title_similarity": round(sim, 3), "years": [ya, yb]}

    return False, "none", "", {"title_similarity": round(sim, 3)}


# --------------------------------------------------------------------------- #
# 聚类（并查集）
# --------------------------------------------------------------------------- #

class _UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _blocking_key(rec):
    """分块键：用归一标题前 4 字符 + 首作者，减少不必要的两两比较；
    DOI/arXiv 命中的记录用其自身作键，保证跨块也能并上。"""
    keys = set()
    d = norm_doi(rec.get("doi"))
    if d:
        keys.add("doi:" + d)
    a = (rec.get("arxiv") or "").lower()
    if a:
        keys.add("arx:" + re.sub(r"v\d+$", "", a))
    t = norm_title(rec.get("title"))
    if t:
        keys.add("ttl:" + t[:6])
    f = first_author_family(rec)
    if f:
        keys.add("au:" + f)
    return keys


def find_duplicates(records, allow_weak=True, max_pairs=200000):
    """返回 (clusters, pairs)。clusters: [[rec_id,...]]（仅含 >=2 成员的组）。"""
    n = len(records)
    uf = _UF(n)
    pairs = []
    # 候选对：分块取并集
    buckets = {}
    for i, r in enumerate(records):
        for k in _blocking_key(r):
            buckets.setdefault(k, []).append(i)
    cand = set()
    for k, idxs in buckets.items():
        if len(idxs) < 2 or len(idxs) > 400:
            continue
        for i, j in itertools.combinations(sorted(idxs), 2):
            cand.add((i, j))
    if not cand:  # 记录很少时直接全比较
        for i, j in itertools.combinations(range(n), 2):
            cand.add((i, j))
    if len(cand) > max_pairs:
        cand = set(sorted(cand)[:max_pairs])

    for i, j in sorted(cand):
        a, b = records[i], records[j]
        is_dup, strength, rule, ev = compare(a, b)
        if not is_dup:
            continue
        if strength == "weak" and not allow_weak:
            pairs.append({"a": a["id"], "b": b["id"], "matched": False,
                          "rule": rule, "strength": strength, "evidence": ev,
                          "deferred": "weak-needs-human"})
            continue
        uf.union(i, j)
        pairs.append({"a": a["id"], "b": b["id"], "matched": True,
                      "rule": rule, "strength": strength, "evidence": ev})

    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)
    clusters = [sorted(g) for g in groups.values() if len(g) >= 2]
    clusters.sort(key=lambda g: g[0])
    return clusters, pairs


# --------------------------------------------------------------------------- #
# 合并
# --------------------------------------------------------------------------- #

FILL_FIELDS = ("title_alt", "container", "volume", "issue", "pages", "doi", "arxiv",
               "pmid", "isbn", "url", "publisher", "place", "edition", "abstract", "note")


def completeness_score(rec):
    """字段完整度打分，用于挑选规范记录。越全越高。"""
    s = 0.0
    if rec.get("title"):
        s += 3
    if rec.get("authors"):
        s += 3
    if rec.get("year"):
        s += 2
    if rec.get("doi"):
        s += 4
    if rec.get("arxiv"):
        s += 2
    if rec.get("container"):
        s += 2
    if rec.get("volume"):
        s += 1
    if rec.get("issue"):
        s += 1
    if rec.get("pages"):
        s += 2
    if rec.get("publisher"):
        s += 1
    if rec.get("abstract"):
        s += 0.5
    if rec.get("title_alt"):
        s += 0.5
    s += 0.1 * len(rec.get("authors") or [])
    return round(s, 3)


def classify_relation(a, b, rule):
    """区分"完全重复"与"同一著作的不同版本/语种"——删不删要由任务策略决定。"""
    if rule in ("D1", "D2", "D3", "D4"):
        return "exact_duplicate"
    if rule == "D5":
        return "same_work_version"      # 预印本/正式版副标题增删
    if rule == "D6":
        return "translation_duplicate"  # 中英题名互认
    if rule in ("D7", "D8", "D9"):
        return "reexport_variant"       # 同一篇、不同数据库导出
    return "candidate_needs_review"


def _pub_status(rec):
    """published / preprint / unknown —— 用来判断版本链方向。"""
    if rec.get("container") and (rec.get("volume") or rec.get("issue") or rec.get("pages")):
        return "published"
    if rec.get("arxiv") and not rec.get("container"):
        return "preprint"
    if rec.get("doi") and rec.get("container"):
        return "published"
    return "unknown"


def merge_cluster(cluster_records, rules_used):
    """把一个簇合成一条规范记录。返回 (merged_record, merge_log)。

    合并只做"字段互补 + 留痕"，不删信息：被合并者的标题、标识符全量保留在
    alternate_titles / alternate_ids / version_chain 里。
    """
    ranked = sorted(cluster_records, key=lambda r: (-completeness_score(r), r["id"]))
    canon = ranked[0]
    merged = dict(canon)
    merged["authors"] = [dict(a) for a in (canon.get("authors") or [])]
    merged["keys"] = list(canon.get("keys") or [])
    merged["source_ids"] = list(canon.get("source_ids") or [])
    merged["warnings"] = list(canon.get("warnings") or [])
    merged["merged_from"] = list(canon.get("merged_from") or [])
    log = []
    alt_ids = {}
    if canon.get("doi"):
        alt_ids["doi"] = [norm_doi(canon["doi"])]
    if canon.get("arxiv"):
        alt_ids["arxiv"] = [canon["arxiv"]]
    version_chain = [{"id": canon["id"], "year": canon.get("year"),
                      "status": _pub_status(canon), "doi": canon.get("doi") or "",
                      "arxiv": canon.get("arxiv") or "", "kept": True}]

    for other in ranked[1:]:
        rule_info = (rules_used.get((canon["id"], other["id"]))
                     or rules_used.get((other["id"], canon["id"])) or {})
        rule = rule_info.get("rule", "?")
        relation = classify_relation(canon, other, rule)
        log.append({
            "dropped_id": other["id"], "kept_id": canon["id"],
            "rule": rule_info, "relation": relation,
            "titles": [canon.get("title"), other.get("title")],
        })
        version_chain.append({"id": other["id"], "year": other.get("year"),
                              "status": _pub_status(other),
                              "doi": other.get("doi") or "",
                              "arxiv": other.get("arxiv") or "", "kept": False})
        for f in FILL_FIELDS:
            if not merged.get(f) and other.get(f):
                merged[f] = other[f]
        ot, mt = other.get("title"), merged.get("title")
        if ot and norm_title(ot) and norm_title(ot) != norm_title(mt):
            if not merged.get("title_alt") and (has_cjk(ot) != has_cjk(mt)):
                merged["title_alt"] = ot
                merged["title_alt_lang"] = other.get("title_lang") or ""
            else:
                merged.setdefault("alternate_titles", []).append(ot)
        elif ot and norm_title(ot) == norm_title(mt) and ot != mt:
            merged.setdefault("alternate_titles", []).append(ot)
        if len(other.get("authors") or []) > len(merged.get("authors") or []):
            merged["authors"] = [dict(a) for a in other["authors"]]
        if other.get("doi"):
            alt_ids.setdefault("doi", [])
            d = norm_doi(other["doi"])
            if d not in alt_ids["doi"]:
                alt_ids["doi"].append(d)
        if other.get("arxiv"):
            alt_ids.setdefault("arxiv", [])
            if other["arxiv"] not in alt_ids["arxiv"]:
                alt_ids["arxiv"].append(other["arxiv"])
        for f in ("pmid", "isbn"):
            if other.get(f):
                alt_ids.setdefault(f, [])
                if other[f] not in alt_ids[f]:
                    alt_ids[f].append(other[f])
        merged["keys"] = sorted(set(merged["keys"]) | set(other.get("keys") or []))
        merged["source_ids"] = sorted(set(merged["source_ids"]) | set(other.get("source_ids") or []))
        if other.get("abstract") and len(other["abstract"]) > len(merged.get("abstract") or ""):
            merged["abstract"] = other["abstract"]
        merged["merged_from"] = sorted(set(merged["merged_from"]) | {other["id"]})
        merged["warnings"].extend(other.get("warnings") or [])

    merged["alternate_ids"] = alt_ids
    merged["merge_evidence"] = log
    merged["version_chain"] = version_chain
    dois = [d for d in alt_ids.get("doi", []) if d]
    if len(set(dois)) > 1:
        merged.setdefault("warnings", []).append(
            {"code": "doi_conflict_after_merge", "dois": sorted(set(dois)),
             "action": "保留规范记录 DOI，其余进 alternate_ids，版本链留痕"})
    return merged, log


def dedupe_library(records, allow_weak=True):
    """主入口：返回 (merged_records, report)。"""
    if not records:
        return [], {"clusters": [], "pairs": [], "stats": {
            "input": 0, "output": 0, "merged_groups": 0, "removed": 0}}

    clusters, pairs = find_duplicates(records, allow_weak=allow_weak)
    by_id = {r["id"]: r for r in records}
    rules_used = {}
    for p in pairs:
        if p.get("matched"):
            rules_used[(p["a"], p["b"])] = {"rule": p["rule"], "strength": p["strength"],
                                            "evidence": p["evidence"]}

    # 建立 id -> cluster 索引
    in_cluster = {}
    for ci, g in enumerate(clusters):
        for i in g:
            in_cluster[records[i]["id"]] = ci

    out, merge_log = [], []
    emitted = set()
    for r in records:
        rid = r["id"]
        if rid in emitted:
            continue
        if rid not in in_cluster:
            # 关键：不原地复用输入字典。否则下面重编号会改掉调用方手里的
            # pre-dedupe id，导致后续"旧编号 -> 记录"的映射整体错位。
            copy = dict(r)
            copy["_pre_id"] = rid
            out.append(copy)
            emitted.add(rid)
            continue
        ci = in_cluster[rid]
        group_ids = [records[i]["id"] for i in clusters[ci]]
        if any(g in emitted for g in group_ids):
            continue
        group = [by_id[g] for g in group_ids]
        merged, log = merge_cluster(group, rules_used)
        merged["_pre_id"] = merged.get("id")
        out.append(merged)
        merge_log.extend(log)
        emitted.update(group_ids)

    # ---- 建立 原始 id -> 最终 id 映射（必须在重编号之前抓取身份）----
    member_of_out = {}
    for r in out:
        member_of_out[id(r)] = {r["_pre_id"]} | set(r.get("merged_from") or [])

    # 重新编号，保证 id 连续稳定
    for i, r in enumerate(out, 1):
        r["id"] = f"rec{i:04d}"

    final_id_map = {}
    for r in out:
        for pre_id in member_of_out.get(id(r), set()):
            final_id_map[pre_id] = r["id"]
    for rec in records:
        final_id_map.setdefault(rec["id"], rec["id"])

    # 把证据里的 pre-id 换成最终 id，报告才不会与 result.json 的 id 打架
    for m in merge_log:
        m["kept_id_pre"] = m.get("kept_id")
        m["dropped_id_pre"] = m.get("dropped_id")
        m["kept_id"] = final_id_map.get(m.get("kept_id"), m.get("kept_id"))
        m["dropped_id"] = final_id_map.get(m.get("dropped_id"), m.get("dropped_id"))
    clusters_report = []
    for g in clusters:
        pre_ids = [records[i]["id"] for i in g]
        clusters_report.append({
            "group_size": len(g),
            "ids": sorted({final_id_map.get(p, p) for p in pre_ids}),
            "pre_ids": pre_ids,
            "titles": [records[i].get("title", "")[:80] for i in g],
        })

    rule_counts = {}
    for p in pairs:
        if p.get("matched"):
            rule_counts[p["rule"]] = rule_counts.get(p["rule"], 0) + 1
    report = {
        "clusters": clusters_report,
        "pairs": [{k: p[k] for k in ("a", "b", "matched", "rule", "strength", "evidence")
                   if k in p} for p in pairs],
        "merge_log": merge_log,
        "id_map": final_id_map,
        "relations": {k: sum(1 for m in merge_log if m.get("relation") == k)
                      for k in sorted({m.get("relation") for m in merge_log})},
        "stats": {
            "input": len(records),
            "output": len(out),
            "merged_groups": len(clusters),
            "removed": len(records) - len(out),
            "by_rule": rule_counts,
            "weak_deferred": sum(1 for p in pairs if p.get("deferred")),
        },
    }
    return out, report
