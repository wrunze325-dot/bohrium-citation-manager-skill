#!/usr/bin/env python3
"""compose.py — 在证据约束下成稿：Tier-A 确定性基线 + Tier-B 读回模型自由成段稿。

两条通路，同一套证据校验：

  Tier-A（默认，零模型调用）
    按「背景 → 相关工作 → 研究空白 → 贡献」组织已准入论断。每个句子都是
    原文种子句（paper_fact / cited_claim）或显式标注的作者推理（author_judgment）。
    这一步保证：即使外部 Agent 什么都不写，一题也能产出带完整溯源的可核验稿件。

  Tier-B（模型自由成段）
    若 /app/work/agent_draft.md 存在，则读入模型自己写的段落；模型只需在事实句后面
    挂内联证明标记 ⟦K001,K002@R03,R07⟧（claims / refs），不需要套模板。
    compose 负责：解析标记 → 绑定论断 → 渲染引用 → 剥离标记 → 交 gate 校验。
    标记不成立的句子（引了不存在的 claim/ref）直接判为未绑定，不静默放过。

可选输入：
  group_labels.json   模型对路线组的改名（{"G01": "recurrent sequence models", ...}）
                      改名必须能在论文原文里找到该短语，否则 gate 会拦（不许自造术语）
  agent_draft.md      自由成段稿（见上）

产出：
  draft.json     逐段逐句（含 provenance、引用键、数字、part）
  draft.md       人读稿（引用已按目标风格渲染并重编号）
  outline.json   段落/句子结构（gate 与 export 都读它）
  cite_order.json 稿内引用首次出现顺序（新编号 → ref key）

用法：
  python3 compose.py --work /app/work [--lang auto] [--style auto]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import rwlib as L

MARKER_RE = re.compile(r"[\u27e6\u3010]{1,2}([^\u27e7\u3011]*?)[\u27e7\u3011]{1,2}")
MARKER_INNER = re.compile(r"^\s*(?P<claims>[A-Z]\d+(?:\s*,\s*[A-Z]\d+)*)?"
                          r"(?:\s*@\s*(?P<refs>[A-Za-z0-9_,\s\-]+))?\s*$")

PART_ORDER = ["background", "related", "gap", "contribution"]
PART_HEAD = {
    "background": "1 研究背景",
    "related": "2 相关工作",
    "gap": "3 研究空白",
    "contribution": "4 贡献",
}

# Tier-A 的连接句（作者推理：只做组织，不承担事实）
GLUE = {
    "background_open": "In this section we restate, from the source paper, "
                       "the problem the work addresses and why it matters.",
    "related_open": "Prior work on this problem falls into {n} technical routes, "
                    "grouped below by {dim}.",
    "gap_open": "Taken together, the routes above leave {n} specific gaps that "
                "this work sets out to close.",
    "contrib_open": "The contributions of this work are stated below; each is "
                    "annotated with the part of the paper that substantiates it.",
}


# ------------------------------------------------------------------ 引用渲染
def build_cite_order(paragraphs, style):
    order = []
    for p in paragraphs:
        for s in p["sentences"]:
            for k in s.get("refs") or []:
                if k not in order:
                    order.append(k)
    return order


def render_citations(text, keys_present, refs_by_key, style, number_of):
    """把句子里的数字引用 [n] 换成目标风格的引用；返回 (新文本, 用到的 key)"""
    if not keys_present:
        return text, []

    def num_sub(m):
        out = []
        for part in re.split(r"[,;]", m.group(1)):
            part = part.strip()
            if not part:
                continue
            rng = re.match(r"^(\d+)\s*[-\u2013]\s*(\d+)$", part)
            idxs = ([int(part)] if part.isdigit() else
                    ([i for i in range(int(rng.group(1)), int(rng.group(2)) + 1)]
                     if rng and 0 < int(rng.group(2)) - int(rng.group(1)) <= 60 else []))
            for i in idxs:
                key = f"R{i:02d}"
                if key in refs_by_key:
                    out.append(key)
        if style == "numeric":
            return "[" + ", ".join(str(number_of[k]) for k in out if k in number_of) + "]"
        if style in ("author_year", "unknown"):
            return "(" + "; ".join(format_ay(refs_by_key[k]) for k in out
                                   if k in refs_by_key) + ")"
        if style == "bibtex":
            return "\\cite{" + ",".join(k.lower() for k in out) + "}"
        return m.group(0)

    # 只替换"落在该句 keys 集合"的引用点，避免把无关数字当引用
    new = L.CITE_NUM_RE.sub(num_sub, text)
    return new, keys_present


def format_ay(ref):
    fam = ref.get("first_family") or ""
    yr = ref.get("year")
    n = ref.get("n_authors") or 0
    if not fam:
        return (ref.get("title") or ref.get("key"))[:24] + (f", {yr}" if yr else ", n.d.")
    who = f"{fam} et al." if (n >= 3 or ref.get("et_al")) else fam
    return f"{who}, {yr if yr else 'n.d.'}"


# ------------------------------------------------------------------ Tier-A
def seed_sentence(claim):
    return L.norm_ws(claim.get("seed") or "")


def make_sentence(text, part, prov_kind, claims, refs, meta=None):
    s = {"text": text, "part": part, "prov_kind": prov_kind,
         "claims": claims, "refs": refs,
         "numbers": L.numbers_in(text),
         "negation": L.has_negation(text), "hedge": L.has_hedge(text),
         "causal": L.has_causal(text), "correl": L.has_correl(text)}
    if meta:
        s.update(meta)
    return s


def compose_tier_a(claims_doc, lib, paper, refs_out, style, number_of, refs_by_key):
    claims = claims_doc["claims"]
    admitted = [c for c in claims if c["status"] == "admitted"]
    groups = [g for g in claims_doc["groups"]]
    gaps = claims_doc["gap_chains"]
    matrix = claims_doc["contribution_matrix"]
    paras = []
    notes_placeholder = []

    def cand_list(t, limit):
        return [c for c in admitted if c["type"] == t][:limit]

    # ---------- 1 背景
    bg = sorted(cand_list("background", 8),
                key=lambda c: (c.get("page") or 0, c.get("pid") or "", c.get("sid") or ""))
    if bg:
        sents, used_txt = [], set()
        from rwlib import norm_ws as _nw
        for c in bg:
            t = _nw(seed_sentence(c)).lower()
            if t in used_txt:
                continue
            used_txt.add(t)
            txt, keys = render_seed(seed_sentence(c), c, refs_by_key, style, number_of)
            sents.append(make_sentence(txt, "background", "paper_fact", [c["claim_id"]],
                                       keys,
                                       {"pid": c["pid"], "page": c["page"],
                                        "quote": seed_sentence(c)}))
            if len(sents) >= 6:
                break
        paras.append({"part": "background", "role": "problem_and_scope",
                      "sentences": sents})

    # ---------- 2 相关工作
    from rwlib import norm_ws as _nw2

    def _dup(text, seen):
        t = _nw2(text).lower()
        if t in seen:
            return True
        seen.add(t)
        return False

    seen_txt = {_nw2(s.get("quote") or s["text"]).lower()
                for p in paras for s in p["sentences"]}
    order = sorted(groups, key=lambda g: (-g["n_members"], g["group_id"]))
    rel_paras = []
    for g in order:
        if g["n_members"] < 1:
            continue
        sents = []
        pool = list(g["sentences"])
        pool.sort(key=lambda s: (0 if (s in (g["cross_work_sentences"] or [])) else 1,
                                 s.get("page") or 0, s.get("sid") or ""))
        for s in pool:
            ck = next((c for c in admitted
                       if c.get("sid") == s["sid"] and c["type"] == "related"), None)
            if not ck or _dup(s["quote"], seen_txt):
                continue
            txt, keys = render_seed(s["quote"], ck, refs_by_key, style, number_of)
            sents.append(make_sentence(txt, "related", "cited_claim",
                                       [ck["claim_id"]], keys,
                                       {"pid": s["pid"], "page": s["page"],
                                        "quote": s["quote"],
                                        "group_id": g["group_id"],
                                        "cross_work": s in (g["cross_work_sentences"] or [])}))
            if len(sents) >= 4:
                break
        for s in (g.get("context_limitation_sentences") or [])[:1]:
            if _dup(s["quote"], seen_txt):
                continue
            sents.append(make_sentence(
                L.norm_ws(s["quote"]), "related", "paper_fact", [], [],
                {"pid": s["pid"], "page": s["page"], "quote": s["quote"],
                 "group_id": g["group_id"], "role": "route_limitation"}))
        # 单句路线组也保留：只要它确实是"跨多工作的比较句"，
        # 就比强行凑两句更像真实的相关工作
        if len(sents) >= 2 or (len(sents) >= 1 and g["n_members"] >= 2):
            rel_paras.append({"part": "related", "role": "route:" + g["group_id"],
                              "group_id": g["group_id"], "label": g.get("label"),
                              "lead_in": g.get("label"),
                              "dimension": g.get("dimension"),
                              "sentences": sents})
    if rel_paras:
        n_routes = len(rel_paras)
        head = make_sentence(
            ("Prior work on this problem falls into %d technical route%s, grouped "
             "below by problem setting and technical route." %
             (n_routes, "" if n_routes == 1 else "s")),
            "related", "author_judgment", [], [], {"role": "connective"})
        rel_paras[0]["sentences"].insert(0, head)
    paras.extend(rel_paras)

    # ---------- 3 研究空白
    ok_gaps = [g for g in gaps if g["status"] in ("ok", "needs_response")]
    if ok_gaps:
        sents = []
        gm = {g["group_id"]: g.get("label") for g in groups}
        for g in ok_gaps:
            keys = [p["ref_key"] for p in g["premises"] if p.get("ref_key")]
            label = gm.get(g.get("group_id")) or ""
            if g["gap_kind"] == "self_novelty" and g.get("statement"):
                ck = next((c for c in admitted
                           if c["type"] == "gap" and c.get("sid") == g.get("sid")), None)
                if ck:
                    txt, keys = render_seed(g["statement"], ck, refs_by_key,
                                            style, number_of)
                    sents.append(make_sentence(txt, "gap", "paper_fact",
                                               [ck["claim_id"]], keys,
                                               {"pid": g.get("pid"), "page": g.get("page"),
                                                "quote": g["statement"],
                                                "gap_kind": "self_novelty"}))
                continue
            lim = ""
            # 优先用"同一段落的路线级限制句"（它讲的正是这条路线的局限），
            # 其次才用某个成员工作卡上挂的局限
            for c in (g.get("route_limitation_sentences") or [])[:1]:
                lim = L.short(c["quote"], 240)
            if not lim:
                for p in g["premises"]:
                    if p.get("has_limitation_quote"):
                        lim = L.short((p["limitation"] or {}).get("quote") or "", 240)
                        break
            cite = format_citation_keys(keys, refs_by_key, style, number_of)
            who = f"the {label} route" if label else "this route"
            if lim:
                txt = (f'For {who} the source paper notes that '
                       f'"{lim.rstrip(".")}"{(" " + cite) if cite else ""}.')
            else:
                txt = (f"For {who} the source paper reports no explicit limitation"
                       f"{(' ' + cite) if cite else ''}.")
            sents.append(make_sentence(txt, "gap", "author_judgment",
                                       [g["claim_id"]] if g.get("claim_id") else [],
                                       keys,
                                       {"gap_id": g["gap_id"], "basis_premises": keys,
                                        "operation": g.get("operation"),
                                        "role": "derived_gap",
                                        "quote": lim}))
        if sents:
            sents.append(make_sentence(
                "Taken together, these route-level limitations leave the specific "
                "problem that this work sets out to address.",
                "gap", "author_judgment", [], [], {"role": "connective"}))
            paras.append({"part": "gap", "role": "gap_derivation", "sentences": sents})

    # 材料里确实推不出空白时：写一句如实的"没有明确限制陈述"，而不是留空，
    # 也不编一个空白出来。这类句子是 author_judgment，并会被 gate 列进 review。
    if not any(p.get("part") == "gap" for p in paras):
        rel_paras_list = [p for p in paras if p.get("part") == "related"]
        if rel_paras_list:
            paras.append({"part": "gap", "role": "gap_placeholder", "sentences": [
                make_sentence(
                    "Within the literature reviewed here, the source paper does not "
                    "state an explicit limitation of the cited routes that could be "
                    "quoted as a gap; the problem this work addresses is therefore "
                    "taken from the paper's own framing rather than derived from the "
                    "cited work.",
                    "gap", "author_judgment", [], [],
                    {"role": "gap_placeholder", "no_derived_gap": True})]})
            notes_placeholder.append({
                "kind": "gap_placeholder_used",
                "reason": "材料里没有可作为空白的已引文献限制陈述；已如实写明，"
                          "未编造空白（gate 会列为语义复核项）"})

    # ---------- 4 贡献
    contr = [c for c in admitted if c["type"] == "contribution"]
    cmap = {m["claim_id"]: m for m in matrix}
    if contr:
        sents = []
        for c in contr:
            txt, keys = render_seed(seed_sentence(c), c, refs_by_key, style, number_of)
            m = cmap.get(c["claim_id"]) or {}
            ptrs = pick_best_pointers(m)
            ann = (" (" + "; ".join(ptrs) + ")") if ptrs else ""
            sents.append(make_sentence(txt, "contribution", "paper_fact",
                                       [c["claim_id"]], keys,
                                       {"pid": c["pid"], "page": c["page"],
                                        "quote": seed_sentence(c),
                                        "pointer_annotation": ann,
                                        "kind_hint": c.get("kind_hint")}))
        paras.append({"part": "contribution", "role": "contributions", "sentences": sents})
    return paras, notes_placeholder


def pick_best_pointers(matrix_row):
    """挑最具体的证据指针：图/表 > 公式 > 数值 > 深编号章节；最多 2 个。

    "role=method 章节存在"这种结构性兜底指针，只在没有更具体指针时才用。
    """
    def rank(p):
        order = {"figure": 0, "table": 1, "equation": 2, "number": 3, "section": 4}
        tgt = str(p.get("target") or p.get("value") or "")
        depth = -len(re.findall(r"\.", tgt))
        generic = 1 if p.get("basis") == "role=method 章节存在" else 0
        return (generic, order.get(p.get("kind"), 9), depth)
    ptrs = [p for p in (matrix_row.get("pointers") or []) if p.get("resolved")]
    if not ptrs and matrix_row.get("evidence_basis") and matrix_row.get("pid"):
        return [f"fact:{matrix_row.get('pid')}, p.{matrix_row.get('page')}"]
    ptrs.sort(key=rank)
    specific = [p for p in ptrs if p.get("basis") != "role=method 章节存在"]
    if not specific and matrix_row.get("kind_hint") == "empirical" \
            and matrix_row.get("result_sentences"):
        # 通用“方法章节存在”不是实证贡献的好指针；优先给真正的结果句。
        claim_nums = set(L.numbers_in(matrix_row.get("statement") or ""))
        candidates = list(matrix_row["result_sentences"])
        candidates.sort(key=lambda r: (-len(claim_nums & set(r.get("numbers") or [])),
                                      r.get("pid") or ""))
        rs = candidates[0]
        return [f"result:{rs.get('pid')}, p.{rs.get('page')}"]
    out = []
    for p in (specific or ptrs):
        tgt = str(p.get("target") or "")
        if p.get("kind") == "number":
            tgt = str(p.get("value"))
        if tgt and tgt not in out:
            out.append(tgt)
        if len(out) >= 2:
            break
    if not out and matrix_row.get("result_sentences"):
        rs = matrix_row["result_sentences"][0]
        out = ["p." + str(rs.get("page"))]
    return out


def render_seed(quote, claim, refs_by_key, style, number_of):
    """把种子句里的引用渲染成目标风格；作者—年份原句也可转数字引用。"""
    keys = [e["key"] for e in claim.get("evidence") or [] if e["kind"] == "ref"]
    text, used = render_citations(quote, keys, refs_by_key, style, number_of)
    if not keys:
        return text, used
    visible = (bool(L.CITE_NUM_RE.search(text)) if style == "numeric"
               else bool(L.CITE_TEX_RE.search(text)) if style == "bibtex"
               else bool(L.CITE_AY_RE.search(text)))
    if visible:
        return text, used
    if style in ("numeric", "bibtex"):
        # 原句是 (Shazeer et al., 2017) 等形式时，先移除旧引用表面，
        # 再在句末统一放目标风格，避免同句双套引用。
        text = L.CITE_AY_RE.sub("", text)
        text = re.sub(r"\s+([,.;:.!?。！？])", r"\1", text)
    cite = format_citation_keys(keys, refs_by_key, style, number_of)
    if cite:
        text = text.rstrip()
        if text and text[-1] in ".!?。！？":
            text = text[:-1].rstrip() + " " + cite + text[-1]
        else:
            text += " " + cite
    return text, used


# ------------------------------------------------------------------ Tier-B
def heading_part(head):
    """只把四个显式部分标题识别为正文边界，避免把示例前言写进稿件。"""
    h = (head or "").strip().lower()
    aliases = {
        "background": ("研究背景", "background", "introduction", "引言"),
        "related": ("相关工作", "related work", "related_work", "related"),
        "gap": ("研究空白", "research gap", "research_gap", "gap"),
        "contribution": ("贡献", "contributions", "contribution"),
    }
    for part, names in aliases.items():
        if any(re.search(r"(?<![a-z_])" + re.escape(name) + r"(?![a-z_])", h)
               if re.search(r"[a-z_]", name) else name in h for name in names):
            return part
    return None


def format_citation_keys(keys, refs_by_key, style, number_of):
    """按目标风格渲染一组已知 ref key；只接受已解析且已编号的键。"""
    keys = [k for k in keys if k in refs_by_key and k in number_of]
    if not keys:
        return ""
    if style == "numeric":
        return "[" + ", ".join(str(number_of[k]) for k in keys) + "]"
    if style in ("author_year", "unknown"):
        return "(" + "; ".join(format_ay(refs_by_key[k]) for k in keys) + ")"
    if style == "bibtex":
        return "\\cite{" + ",".join(k.lower() for k in keys) + "}"
    return ""


def parse_agent_draft(path, claims_doc, refs_by_key, style, number_of):
    """读模型自由成段稿：只收四个显式部分，证明标记会落实为可见引用。"""
    raw = open(path, encoding="utf-8-sig").read()
    claims = {c["claim_id"]: c for c in claims_doc["claims"]}
    claim_anchor = {}
    for c in claims.values():
        for e in c.get("evidence") or []:
            if e.get("kind") == "quote" and e.get("pid"):
                claim_anchor[c["claim_id"]] = e
                break
    matrix = {m.get("claim_id"): m for m in claims_doc.get("contribution_matrix") or []}
    claim_group = {}
    group_by_id = {g.get("group_id"): g for g in claims_doc.get("groups") or []}
    for g in claims_doc.get("groups") or []:
        sids = {s.get("sid") for s in g.get("sentences") or []}
        for c in claims.values():
            if c.get("type") == "related" and c.get("sid") in sids:
                claim_group[c["claim_id"]] = g.get("group_id")
    paras, cur, cur_head = [], [], None
    for line in raw.splitlines():
        s = line.rstrip()
        if s.startswith("##"):
            if cur:
                paras.append({"head": cur_head, "lines": cur})
            cur_head, cur = s.lstrip("#").strip(), []
            continue
        if not s.strip():
            if cur:
                paras.append({"head": cur_head, "lines": cur})
                cur = []
            continue
        cur.append(s.strip())
    if cur:
        paras.append({"head": cur_head, "lines": cur})

    out = []
    started = False
    LEAD_ONLY_RE = re.compile(r"^\*\*(.+?)\*\*[.。:：]?$")
    LEAD_PREFIX_RE = re.compile(r"^\*\*(.+?)\*\*\s*")
    for p in paras:
        head = (p.get("head") or "").strip()
        part = heading_part(head)
        if part is not None:
            started = True
        elif not started:
            # 文件级标题、示例说明、模型思考等前言一律不是正文。
            continue
        if part is None:
            part = guess_part(" ".join(p["lines"]))
        sents = []
        lead_in = None
        for block in p["lines"]:
            # 整行或行首加粗 = 路线小标题；两种写法都不能留进句子。
            m_lead = LEAD_ONLY_RE.match(block)
            if m_lead:
                lead_in = m_lead.group(1).strip().rstrip(".。:：")
                continue
            m_lead = LEAD_PREFIX_RE.match(block)
            if m_lead:
                lead_in = m_lead.group(1).strip().rstrip(".。:：")
                block = block[m_lead.end():].strip()
                if not block:
                    continue
            for sent in split_with_markers(block):
                text, markers = sent
                cl, rf, unresolved = [], [], []
                for m in markers:
                    inner = MARKER_INNER.match(m)
                    if not inner:
                        unresolved.append(m)
                        continue
                    for cid in (inner.group("claims") or "").split(","):
                        cid = cid.strip()
                        if not cid:
                            continue
                        (cl.append(cid) if cid in claims else unresolved.append(cid))
                    for k in (inner.group("refs") or "").split(","):
                        k = k.strip()
                        if not k:
                            continue
                        (rf.append(k) if k in refs_by_key else unresolved.append(k))
                # 同一标记重复写不影响输出；未解析项保留给 gate 阻断。
                cl, rf = list(dict.fromkeys(cl)), list(dict.fromkeys(rf))
                if not cl and not rf:
                    kind = "author_judgment"
                elif rf:
                    kind = "cited_claim"
                else:
                    kind = "paper_fact"
                had_citation_surface = bool(L.CITE_NUM_RE.search(text) or
                                            L.CITE_TEX_RE.search(text))
                txt, used = render_citations(text, rf, refs_by_key, style, number_of)
                if rf and not had_citation_surface:
                    # Tier-B 正文通常只写 ⟦Kxxx@Rxx⟧，不含原论文的 [n]。
                    # 必须把标记渲染成可见引用，不能只记在 provenance 里。
                    cite = format_citation_keys(rf, refs_by_key, style, number_of)
                    if cite:
                        txt = txt.rstrip()
                        if txt and txt[-1] in ".!?。！？":
                            txt = txt[:-1].rstrip() + " " + cite + txt[-1]
                        else:
                            txt += " " + cite
                meta = {"unresolved_markers": unresolved, "role": "agent_draft",
                        "evidence_marked": bool(markers)}
                # 改写句没有自己的逐字 quote：从它挂的论断继承锚点，
                # 这样"这句话的证据在哪"依然可回链，且标记 paraphrase 供人工核语义等价
                anchor = claim_anchor.get(cl[0]) if cl else None
                if anchor:
                    meta.update({"pid": anchor.get("pid"),
                                 "page": anchor.get("page"),
                                 "quote": anchor.get("quote"),
                                 "derived_from_claims": list(cl),
                                 "paraphrase": True})
                if part == "contribution" and cl:
                    ptrs = pick_best_pointers(matrix.get(cl[0]) or {})
                    if ptrs:
                        meta["pointer_annotation"] = " (" + "; ".join(ptrs) + ")"
                sents.append(make_sentence(txt, part, kind, cl, used, meta))
        if sents:
            para = {"part": part, "role": "agent_draft",
                    "head": p.get("head"), "sentences": sents}
            gids = [claim_group.get(cid) for s in sents for cid in s.get("claims") or []
                    if part == "related" and claim_group.get(cid)]
            gid = max(set(gids), key=gids.count) if gids else None
            if gid:
                para["group_id"] = gid
            if lead_in:
                para["lead_in"] = lead_in
            elif gid:
                para["lead_in"] = (group_by_id.get(gid) or {}).get("label")
            out.append(para)
    return out


def split_with_markers(block):
    """把一个块按句切，同时抽出句后的证明标记。

    - 句末必须跟空白才切（否则 "99.7" 会被切成 "99." + "7 BLEU"）；
    - 形如 "……。⟦K015⟧" 的尾随标记不能单独成句后被丢掉：
      纯标记碎片要把标记并回前一句，否则"没绑证据"的误判会凭空出现。
    """
    parts = re.split(r"(?<=[.!?。！？])\s+(?=\S)|(?<=[。！？])(?=\S)|"
                     r"(?<=[\u27e6\u27e7\u3011])\s+(?=\S)", block)
    out = []
    for p in parts:
        if not p.strip():
            continue
        markers = MARKER_RE.findall(p)
        text = MARKER_RE.sub("", p).strip()
        if not text:
            if markers and out:
                prev_text, prev_markers = out[-1]
                out[-1] = (prev_text, prev_markers + markers)
            continue
        out.append((text, markers))
    return out


def guess_part(text):
    t = (text or "").lower()
    if re.search(r"\b(we propose|we present|our contribution|contribution|we show that)", t):
        return "contribution"
    if re.search(r"\b(gap|remains? (open|unaddressed)|none of|has not been|"
                 r"to the best of our knowledge|little (is|has been))", t):
        return "gap"
    if re.search(r"\b(prior work|related work|previous (work|studies)|recent work|"
                 r"earlier (work|approaches)|unlike)\b", t):
        return "related"
    return "background"


# ------------------------------------------------------------------ 主流程
def apply_group_labels(claims_doc, work):
    """模型可给 group_labels.json 改名；改名必须是论文原文里出现过的短语。"""
    p = os.path.join(work, "group_labels.json")
    if not os.path.isfile(p):
        return []
    try:
        over = json.load(open(p, encoding="utf-8"))
    except Exception:
        return [{"kind": "group_labels_unreadable",
                 "reason": "group_labels.json 无法解析为 JSON"}]
    if not isinstance(over, dict):
        return [{"kind": "group_labels_unreadable",
                 "reason": "group_labels.json 顶层必须是 {group_id: 路线名} 对象"}]
    notes = []
    for g in claims_doc["groups"]:
        new = over.get(g["group_id"])
        if isinstance(new, str) and new.strip():
            g["label_old"] = g["label"]
            g["label"] = new.strip()
            g["label_source"] = "agent"
            notes.append({"kind": "group_label_overridden",
                          "group_id": g["group_id"], "label": g["label"]})
    return notes


def main(argv=None):
    L.reconfigure_stdio()
    ap = argparse.ArgumentParser(description="在证据约束下成稿（Tier-A 基线 + Tier-B 读回）")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--style", default="auto",
                    help="numeric | author_year | bibtex | auto（默认取引用台账判定）")
    ap.add_argument("--force-tier-a", action="store_true", help="忽略 agent_draft.md")
    ap.add_argument("--lang", default="auto",
                    help="目标语言：zh | en | auto（auto 读 case.json）。"
                         "Agent 可直接写目标语言；仅译文层需要 translations.json")
    args = ap.parse_args(argv)
    w = args.work

    claims_doc = L.load_json(os.path.join(w, "claims.json"))
    lib = L.load_json(os.path.join(w, "library.json"))
    if not claims_doc or not lib:
        L.log("缺少 claims.json / library.json；先跑 ingest.py + workcards.py", "compose")
        return 2
    refs_out = L.load_json(os.path.join(w, "refs.json"), {"items": [], "checks": {}})
    refs_by_key = {r["key"]: r for r in refs_out.get("items") or []}
    mid = lib.get("primary")
    paper = L.load_json(os.path.join(w, "mats", mid, "paper.json"), {}) or {}
    style = refs_out.get("style") if args.style == "auto" else args.style
    if style in (None, "unknown"):
        style = "numeric" if refs_by_key else "author_year"

    notes = apply_group_labels(claims_doc, w)

    # 先按 Tier-A 组一稿，确定引用首次出现顺序（重编号的依据）
    base, base_notes = compose_tier_a(claims_doc, lib, paper, refs_out, style, {}, refs_by_key)
    order = build_cite_order(base, style)
    for k in refs_by_key:                     # 补充未被引用的 key 的编号，避免 None
        if k not in order:
            order.append(k)
    number_of = {k: i + 1 for i, k in enumerate(order)}
    # 用真实编号重渲染
    base, base_notes = compose_tier_a(claims_doc, lib, paper, refs_out, style, number_of, refs_by_key)

    agent_path = os.path.join(w, "agent_draft.md")
    tier = "A"
    paras = base
    base_order, base_number = list(order), dict(number_of)
    if os.path.isfile(agent_path) and not args.force_tier_a:
        try:
            agent = parse_agent_draft(agent_path, claims_doc, refs_by_key, style, number_of)
            if agent:
                order2 = build_cite_order(agent, style)
                for k in refs_by_key:
                    if k not in order2:
                        order2.append(k)
                number_of = {k: i + 1 for i, k in enumerate(order2)}
                agent = parse_agent_draft(agent_path, claims_doc, refs_by_key, style, number_of)
                paras, tier, order = agent, "B", order2
            else:
                notes.append({"kind": "tier_b_not_completed",
                              "reason": "agent_draft 未解析出正文；保留 Tier-A 兜底"})
        except Exception as exc:
            paras, tier = base, "A"
            order, number_of = base_order, base_number
            notes.append({"kind": "tier_b_not_completed",
                          "reason": f"agent_draft 读回异常（{type(exc).__name__}）；保留 Tier-A 兜底"})

    # 排序：按 PART_ORDER 稳定排序（同部分内保持模型/基线的顺序）
    rank = {p: i for i, p in enumerate(PART_ORDER)}
    paras.sort(key=lambda x: rank.get(x.get("part"), 99))

    # ---------------- 双语 / 目标语言：译文层 ----------------
    # 逐字 quote 不能翻译（复核者要用原 PDF 搜），所以：
    #   正文换成译文，source_text + quote 保留原文；数字必须在译文里保真（gate H13）。
    src_lang = "zh" if L.is_cjk(" ".join(s["text"] for p in paras
                                         for s in p["sentences"])) else "en"
    target = (args.lang or "").strip().lower()
    if target in ("", "auto"):
        target = (L.case_meta(L.load_json(os.path.join(w, "case_seen.json"), {}) or {})
                  .get("language") or "").strip().lower()
        if target in ("auto",):
            target = ""
    target = "zh" if target.startswith("zh") else (
        "en" if target.startswith("en") else "")
    need_tr = bool(target and src_lang and target != src_lang)
    tr_file = os.path.join(w, "translations.json")
    translations, lead_tr = {}, {}
    if need_tr and os.path.isfile(tr_file):
        raw = L.load_json(tr_file, {}) or {}
        if not isinstance(raw, dict):
            notes.append({"kind": "translations_unreadable",
                          "reason": "translations.json 顶层必须是对象；已按缺译处理"})
            raw = {}
        raw_sentences = raw.get("sentences") or {}
        raw_leads = raw.get("lead_ins") or {}
        if not isinstance(raw_sentences, dict) or not isinstance(raw_leads, dict):
            notes.append({"kind": "translations_unreadable",
                          "reason": "translations.json 的 sentences/lead_ins 必须是对象；已按缺译处理"})
            raw_sentences = raw_sentences if isinstance(raw_sentences, dict) else {}
            raw_leads = raw_leads if isinstance(raw_leads, dict) else {}
        translations = dict(raw_sentences)
        lead_tr = dict(raw_leads)
        for k, v in raw.items():          # 也接受把 LEAD_* 直接写在顶层
            if str(k).startswith("LEAD_") and isinstance(v, str):
                lead_tr.setdefault(k, v)
            elif str(k).startswith("S") and isinstance(v, str):
                translations.setdefault(k, v)
    todo, used_tr, miss_tr = [], 0, 0
    idx = 0
    for p in paras:
        for s in p["sentences"]:
            idx += 1
            s["key"] = f"S{idx:04d}"
            s["source_text"] = s["text"]
            s["source_numbers"] = list(s.get("numbers") or [])
            if need_tr:
                tr = translations.get(s["key"])
                if isinstance(tr, str) and tr.strip():
                    s["text"] = tr.strip()
                    s["translated"] = True
                    used_tr += 1
                else:
                    s["translated"] = False
                    miss_tr += 1
                    todo.append({"key": s["key"], "part": p.get("part"),
                                 "kind": s["prov_kind"], "source_text": s["source_text"]})
        if p.get("lead_in") and need_tr:
            p["lead_in_source"] = p["lead_in"]
            p["lead_in"] = (lead_tr.get("LEAD_" + p["group_id"])
                            or translations.get("LEAD_" + p["group_id"])
                            or p["lead_in"])
    if need_tr:
        L.save_json(os.path.join(w, "translation_todo.json"), {
            "schema": "intro-related-work/translation_todo/v1",
            "note": ("把每条的译文填进 translations.json 的 sentences 里"
                     "（以及 LEAD_<group_id> 用于路线小标题），key 不要改。"
                     "译文必须保留原文的全部数字与引用编号；"
                     "逐字 quote 保留原文，不要翻译 quote。"),
            "target_language": target, "source_language": src_lang,
            "sentences": todo,
            "lead_ins": [{"key": "LEAD_" + p["group_id"], "source_text": p["lead_in_source"]}
                         for p in paras if p.get("lead_in_source")],
        })
        notes = notes + [{"kind": "translation_required",
                          "target": target, "translated": used_tr,
                          "missing": miss_tr,
                          "todo": "work/translation_todo.json"}]

    # 组装 markdown
    md = []
    md.append("<!-- 由 intro-related-work skill 生成：Tier-{} -->".format(tier))
    md.append("")
    for part in PART_ORDER:
        group = [p for p in paras if p.get("part") == part]
        if not group:
            continue
        md.append(f"## {PART_ORDER.index(part) + 1} "
                  f"{L.part_title(part, target or src_lang)}")
        md.append("")
        for p in group:
            lead = p.get("lead_in")
            lead_sep = "。" if lead and L.is_cjk(lead) else "."
            lead_md = f"**{lead.capitalize()}{lead_sep}** " if lead else ""
            body = " ".join(s["text"] + (s.get("pointer_annotation") or "")
                            for s in p["sentences"])
            md.append((lead_md + body).strip())
            md.append("")
    draft_md = "\n".join(md) + "\n"

    # 原文语言版本（译文层启用时另存一份，便于对照与人工复核语义等价）
    source_md = None
    if need_tr:
        smd = ["<!-- 原文语言版本（quote 的出处；译文见 introduction_related_work.md） -->", ""]
        for part in PART_ORDER:
            group = [p for p in paras if p.get("part") == part]
            if not group:
                continue
            smd += [f"## {PART_ORDER.index(part) + 1} "
                    f"{L.part_title(part, src_lang)}", ""]
            for p in group:
                lead = p.get("lead_in_source") or p.get("lead_in")
                lead_sep = "。" if lead and L.is_cjk(lead) else "."
                lm = f"**{lead.capitalize()}{lead_sep}** " if lead else ""
                body = " ".join(s.get("source_text") or s["text"]
                                for s in p["sentences"])
                smd.append((lm + body).strip())
                smd.append("")
        source_md = "\n".join(smd) + "\n"

    n_sent = sum(len(p["sentences"]) for p in paras)
    used_ref_keys = {k for p in paras for s in p["sentences"]
                     for k in (s.get("refs") or [])}
    # 未绑定 = 既没有论断、也没有引用、也没有原文锚点，却自称是事实句
    unbound = [s for p in paras for s in p["sentences"]
               if not s["claims"] and not s["refs"] and not s.get("pid")
               and s["prov_kind"] != "author_judgment"]
    out = {
        "schema": L.SCHEMA_OUT,
        "tier": tier,
        "language": target or src_lang,
        "source_language": src_lang,
        "translation": {"required": need_tr, "target": target or None,
                        "applied": used_tr, "missing": miss_tr,
                        "todo": "translation_todo.json" if need_tr else None},
        "citation_style": style,
        "cite_order": [{"number": number_of[k], "ref_key": k} for k in order
                       if k in number_of],
        "paragraphs": paras,
        "stats": {"paragraphs": len(paras), "sentences": n_sent,
                  "citations_used": len(used_ref_keys),
                  "unbound_sentences": len(unbound),
                  "translated_sentences": used_tr,
                  "untranslated_sentences": miss_tr,
                  "parts_present": sorted({p["part"] for p in paras})},
        "notes": notes + [n for n in base_notes if n.get("kind") not in
                          {x.get("kind") for x in notes}],
        "inputs": {"agent_draft": tier == "B",
                   "group_labels": bool(notes),
                   "claims": len(claims_doc["claims"])},
    }
    L.save_json(os.path.join(w, "draft.json"), out)
    L.save_json(os.path.join(w, "outline.json"),
                {"schema": "intro-related-work/outline/v1",
                 "tier": tier,
                 "parts": [{"part": part,
                            "paragraphs": [{"role": p.get("role"),
                                            "group_id": p.get("group_id"),
                                            "n_sentences": len(p["sentences"])}
                                           for p in paras if p.get("part") == part]}
                           for part in PART_ORDER],
                 "citation_style": style})
    L.save_json(os.path.join(w, "cite_order.json"),
                {"schema": "intro-related-work/cite_order/v1",
                 "style": style,
                 "order": out["cite_order"]})
    L.save_text(os.path.join(w, "draft.md"), draft_md)
    if source_md:
        L.save_text(os.path.join(w, "draft.source.md"), source_md)
    print(json.dumps(out["stats"], ensure_ascii=False))
    L.log(f"compose tier={tier} paras={len(paras)} sents={n_sent} "
          f"unbound={len(unbound)} style={style} "
          f"lang={out['language']} translated={used_tr}/{need_tr and miss_tr}",
          "compose")
    return 0


if __name__ == "__main__":
    sys.exit(main())
