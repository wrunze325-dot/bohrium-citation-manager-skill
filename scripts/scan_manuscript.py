#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scan_manuscript.py — 稿件扫描。

产出三件事（都带**字符偏移**，供后续高保真重写）：

1. `occurrences`：正文里每一次引用标记出现，含方言、解析出的编号/键/著者-年、所在章节与句子。
2. `claim_candidates`：需要来源支撑但附近没有引用的论断句，带机器可算的评分。
3. `reference_region`：文末参考文献表的字符区间——正文改写绝不能碰它里面的标记。

方言（同一篇稿件里可能混用，逐次记录，不做全局假设）：
  numeric-bracket      [1] [1,2] [1-3] [1–3] [1, 3-5]
  numeric-superscript  ^[1]^ , <sup>1</sup> , 上标圈号 ①②
  latex-cite           \\cite{a,b} \\citep{} \\citet{} \\cite[3]{a}
  pandoc-cite          [@doe2020; @smith2019]
  author-year          (Smith, 2020) (Smith & Jones, 2020) (Smith et al., 2020) （张三，2020）
  numeric-plain        正文里裸 文[1] 之外少见；仅作兜底识别
"""
from __future__ import annotations

import re

from cite_lib import collapse_ws, has_cjk, nfkc

# --------------------------------------------------------------------------- #
# 正则目录
# --------------------------------------------------------------------------- #

RE_NUMERIC_BRACKET = re.compile(
    r"[\[［]\s*\d{1,3}(?:\s*[,，、\-–—~]\s*\d{1,3})*\s*(?:[,，]\s*et al\.?)?\s*[\]］]"
)
RE_SUP_MARKER = re.compile(r"\^\[([^\]]{1,40})\]\^")
RE_HTML_SUP = re.compile(r"<sup>\s*([^<]{1,40}?)\s*</sup>", re.I)
RE_CIRCLED = re.compile(r"[\u2460-\u2473\u3251-\u325f]+")   # ①-⑳ ㉑-㉟
RE_LATEX_CITE = re.compile(
    r"\\(?:cite|citep|citet|citealp|citealt|citeauthor|citeyear|parencite|textcite|autocite|supercite)"
    r"\s*(?:\[[^\]]{0,80}\]\s*){0,2}\{([^{}]{1,400})\}"
)
RE_PANDOC_CITE = re.compile(r"\[((?:@[\w:.\-]+|[^\]]*?@[\w:.\-]+)[^\]]*)\]")
RE_AUTHOR_YEAR_EN = re.compile(
    r"\(([A-Z][A-Za-z\u00c0-\u024f'\-]+(?:\s+(?:et\s+al\.?|&\s*[A-Z][A-Za-z'\-]+))?)"
    r",?\s*((?:1[89]|20)\d{2})([a-z]?)\)"
)
RE_AUTHOR_YEAR_EN2 = re.compile(
    r"\(([A-Z][A-Za-z'\-]+)\s+(?:and|&)\s+([A-Z][A-Za-z'\-]+),?\s*((?:1[89]|20)\d{2})([a-z]?)\)"
)
RE_AUTHOR_YEAR_ZH = re.compile(
    r"[（(]([\u4e00-\u9fff·]{2,8})(?:\s*等)?[，,]\s*((?:1[89]|20)\d{2})([a-z]?)[）)]"
)

RE_REF_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:参考文献|引用文献|References?|Bibliography|Bibliography\n|"
    r"\\section\*?\{\s*(?:References?|参考文献)\s*\}|"
    r"Works\s+Cited)\s*[:：]?\s*$",
    re.I | re.M,
)
RE_SECTION_HEADING = re.compile(
    r"^\s*(?:#{1,6}\s+.+|\\section\*?\{[^}]+\}|\\subsection\*?\{[^}]+\}|"
    r"\d+(?:\.\d+)*\s+[^\n]{2,60})$",
    re.M,
)


# --------------------------------------------------------------------------- #
# 参考文献表区间
# --------------------------------------------------------------------------- #

def find_reference_region(text):
    """返回 (start, end, heading_text, how)。找不到就 (len(text), len(text), None, 'no-heading')。

    区间终点取"附录/致谢/补充材料"标题，或**分隔线**（`---` `***` `___`）——
    否则文献表后面紧跟的编号列表（如"1. 2. 3."的说明）会被当成文献条目。
    """
    matches = list(RE_REF_HEADING.finditer(text))
    if not matches:
        return len(text), len(text), None, "no-heading"
    m = matches[-1]          # 取最后一个（正文里可能出现"参考"字样）
    start = m.start()
    tail = text[m.end():]
    stop = re.search(
        r"(?m)^\s*(?:#{1,6}\s*)?(?:附录|Appendix|致谢|Acknowledg(?:e)?ments?|作者贡献|"
        r"Author\s+Contributions?|补充材料|Supplementary|"
        r"作者简介|Author\s+[Bb]iograph)\s*[:：]?\s*$"
        r"|^\s*(?:-{3,}|\*{3,}|_{3,})\s*$",
        tail)
    end = m.end() + (stop.start() if stop else len(tail))
    return start, end, m.group(0).strip(), "heading"


def split_body_and_refs(text):
    s, e, heading, how = find_reference_region(text)
    return text[:s], text[s:e], text[e:], {"start": s, "end": e,
                                          "heading": heading, "how": how}


RE_FENCED_CODE = re.compile(r"(?ms)^[ \t]*(?:```|~~~).*?^[ \t]*(?:```|~~~)[ \t]*$")
RE_INLINE_CODE = re.compile(r"`[^`\n]{1,300}`")
RE_URL = re.compile(r"https?://[^\s<>\u3000\u3001\u3002\uff0c\uff1b\uff09]+")
RE_HTML_COMMENT = re.compile(r"(?s)<!--.*?-->")
RE_MATH_BLOCK = re.compile(r"(?s)\$\$.*?\$\$")
RE_MATH_INLINE = re.compile(r"(?<!\\)\$[^$\n]{1,200}(?<!\\)\$")


def find_protected_spans(text, limit=None):
    """找出**不该当成引用**的区域：代码块、行内代码、URL、HTML 注释、数学公式。

    `data[0]`、`x = [1,2,3]`、`https://x/a[0]` 这类方括号不是引用标记。
    """
    limit = len(text) if limit is None else limit
    spans = []
    for pat in (RE_FENCED_CODE, RE_INLINE_CODE, RE_URL, RE_HTML_COMMENT,
                RE_MATH_BLOCK, RE_MATH_INLINE):
        for m in pat.finditer(text[:limit]):
            spans.append((m.start(), m.end(), pat.pattern[:14]))
    spans.sort()
    return spans


def _in_spans(s, e, spans):
    for ss, se, _ in spans:
        if s < se and e > ss:
            return True
    return False


# --------------------------------------------------------------------------- #
# 引用标记扫描
# --------------------------------------------------------------------------- #

def _expand_numeric_group(raw):
    """'[1,3-5]' -> [1,3,4,5]；保留出现顺序。"""
    body = re.sub(r"^[\[［]|[\]］]$", "", raw)
    body = re.sub(r"et\s+al\.?", "", body, flags=re.I)
    nums = []
    for part in re.split(r"[,，、]", body):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,3})\s*[\-–—~]\s*(\d{1,3})", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a <= b and b - a <= 200:
                nums.extend(range(a, b + 1))
            else:
                nums.extend([a, b])
        else:
            m2 = re.search(r"\d{1,3}", part)
            if m2:
                nums.append(int(m2.group(0)))
    seen, out = set(), []
    for n in nums:
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def _section_at(text, offset, headings):
    label = ""
    for pos, lab in headings:
        if pos <= offset:
            label = lab
        else:
            break
    return label


def _line_of(text, offset):
    return text.count("\n", 0, offset) + 1


def collect_headings(text, body_end=None):
    limit = body_end if body_end is not None else len(text)
    out = []
    for m in RE_SECTION_HEADING.finditer(text[:limit]):
        lab = m.group(0).strip()
        lab = re.sub(r"^#{1,6}\s*", "", lab)
        lab = re.sub(r"^\\(?:sub)*section\*?\{([^}]*)\}", r"\1", lab)
        if len(lab) > 90:
            lab = lab[:90] + "…"
        out.append((m.start(), lab))
    return out


def scan_markers(text, body_end=None, headings=None, protect=True):
    """扫描正文中的引用标记，返回有序 occurrence 列表。

    protect=True 时跳过代码块/行内代码/URL/注释/公式里的"方括号数字"——
    否则 `x = [1, 2, 3]` 会被误判为三处引用。
    """
    limit = body_end if body_end is not None else len(text)
    body = text[:limit]
    if headings is None:
        headings = collect_headings(text, limit)
    protected = find_protected_spans(text, limit) if protect else []
    occ = []
    covered = []   # 记录已消费的区间，避免同一段文字被两种方言重复计入

    def overlaps(s, e):
        for cs, ce in covered:
            if s < ce and e > cs:
                return True
        return False

    def push(s, e, dialect, numbers=None, keys=None, ay=None, note=""):
        if overlaps(s, e):
            return
        if protected and _in_spans(s, e, protected):
            return          # 代码/URL/公式里的方括号不是引用
        covered.append((s, e))
        occ.append({
            "occ_id": "",
            "start": s, "end": e, "raw": body[s:e],
            "dialect": dialect,
            "numbers": numbers or [],
            "keys": keys or [],
            "author_year": ay or [],
            "section": _section_at(body, s, headings),
            "line": _line_of(body, s),
            "note": note,
        })

    # 1) LaTeX \cite
    for m in RE_LATEX_CITE.finditer(body):
        keys = [k.strip() for k in re.split(r"[,，]", m.group(1)) if k.strip()]
        push(m.start(), m.end(), "latex-cite", keys=keys)

    # 2) pandoc [@key]
    for m in RE_PANDOC_CITE.finditer(body):
        if overlaps(m.start(), m.end()):
            continue
        keys = [k.lstrip("@").strip() for k in re.findall(r"@([\w:.\-]+)", m.group(1))]
        if keys:
            push(m.start(), m.end(), "pandoc-cite", keys=keys)

    # 3) 上标方括号 ^[1]^ / <sup>1</sup>
    for m in RE_SUP_MARKER.finditer(body):
        nums = _expand_numeric_group("[" + m.group(1) + "]")
        if nums:
            push(m.start(), m.end(), "numeric-superscript", numbers=nums)
        else:
            keys = [k.strip() for k in re.split(r"[,，]", m.group(1)) if k.strip()]
            push(m.start(), m.end(), "numeric-superscript", keys=keys)
    for m in RE_HTML_SUP.finditer(body):
        nums = _expand_numeric_group("[" + m.group(1) + "]")
        if nums:
            push(m.start(), m.end(), "numeric-superscript", numbers=nums)

    # 4) 圈号
    for m in RE_CIRCLED.finditer(body):
        nums = []
        for ch in m.group(0):
            code = ord(ch)
            if 0x2460 <= code <= 0x2473:
                nums.append(code - 0x2460 + 1)
            elif 0x3251 <= code <= 0x325F:
                nums.append(code - 0x3251 + 21)
        if nums:
            push(m.start(), m.end(), "numeric-superscript", numbers=nums, note="circled")

    # 5) 方括号数字
    for m in RE_NUMERIC_BRACKET.finditer(body):
        nums = _expand_numeric_group(m.group(0))
        if nums:
            push(m.start(), m.end(), "numeric-bracket", numbers=nums)

    # 6) 著者-出版年
    for m in RE_AUTHOR_YEAR_EN2.finditer(body):
        ay = [{"family": m.group(1).lower(), "co": m.group(2).lower(),
               "year": int(m.group(3)), "suffix": m.group(4) or ""}]
        push(m.start(), m.end(), "author-year", ay=ay)
    for m in RE_AUTHOR_YEAR_EN.finditer(body):
        fam = m.group(1)
        fam = re.sub(r"\s+et\s+al\.?", "", fam)
        fam = re.sub(r"\s*&\s*.*$", "", fam).strip().lower()
        ay = [{"family": fam, "year": int(m.group(2)), "suffix": m.group(3) or ""}]
        push(m.start(), m.end(), "author-year", ay=ay)
    for m in RE_AUTHOR_YEAR_ZH.finditer(body):
        ay = [{"family": m.group(1), "year": int(m.group(2)),
               "suffix": m.group(3) or "", "lang": "zh"}]
        push(m.start(), m.end(), "author-year", ay=ay)

    occ.sort(key=lambda o: o["start"])
    for i, o in enumerate(occ, 1):
        o["occ_id"] = f"OC{i:04d}"
    return occ


# --------------------------------------------------------------------------- #
# 句子切分与论断候选
# --------------------------------------------------------------------------- #

_ABBREV = {"et al", "e.g", "i.e", "etc", "vs", "fig", "figs", "tab", "ref", "refs",
           "eq", "sec", "no", "vol", "pp", "p", "al", "cf", "approx", "dr", "prof"}


def split_sentences(text):
    """返回 [(start, end, sentence)]，对中英文混排、小数、缩写做保守处理。"""
    out = []
    n = len(text)
    start = 0
    i = 0
    while i < n:
        ch = text[i]
        if ch in "。！？\n":
            # 换行只在后面像新段落时切
            if ch == "\n":
                nxt = text[i + 1:i + 2]
                if nxt and nxt not in "\n#-*• \t":
                    i += 1
                    continue
            seg = text[start:i + 1]
            if seg.strip():
                out.append((start, i + 1, seg))
            start = i + 1
            i += 1
            continue
        if ch in ".!?":
            nxt = text[i + 1:i + 2]
            if ch == ".":
                # 小数 / 缩写 / 版本号 不切
                prev = text[max(0, i - 1):i]
                if prev.isdigit() and nxt.isdigit():
                    i += 1
                    continue
                word = re.search(r"([A-Za-z.]{1,12})$", text[max(0, i - 40):i])
                if word and word.group(1).lower().strip(".") in _ABBREV:
                    i += 1
                    continue
                if re.match(r"^[a-z]", nxt or ""):   # 后面是小写 -> 还没完
                    i += 1
                    continue
            if nxt in ("", " ", "\n", "\t", '"', "\u201d", "）", ")", "」") or has_cjk(nxt):
                seg = text[start:i + 1]
                if seg.strip():
                    out.append((start, i + 1, seg))
                start = i + 1
            i += 1
            continue
        i += 1
    if start < n:
        seg = text[start:]
        if seg.strip():
            out.append((start, n, seg))
    return out


CLAIM_STRONG = [
    (r"首次|首创|第一次|first\s+time|for\s+the\s+first\s+time", 3.0, "novelty-claim"),
    (r"显著(?:提升|提高|降低|改善|优于)|significantly?\s+(?:better|higher|lower|improv)", 3.0, "significance-claim"),
    (r"证明|表明|说明|证实|demonstrat\w+|prove[sd]?|indicat\w+\s+that|show(?:s|n)?\s+that", 2.0, "causal-claim"),
    (r"优于|超过|好于|outperform\w*|superior\s+to|better\s+than", 2.5, "comparison-claim"),
    (r"最(?:高|低|优|佳|好)|state[- ]of[- ]the[- ]art|SOTA", 2.0, "superlative"),
    (r"普遍认为|已有研究|前人|已有工作|一般认为|it\s+is\s+well\s+known|prior\s+work|previous\s+studies?", 3.0, "prior-work-claim"),
    (r"据(?:统计|报道|估计)|according\s+to|reported\s+by", 3.0, "attribution-claim"),
]
RE_CLAIM_STAT = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|个百分点|倍|次|例|人|年|ms|s\b|GB|MB|k\b|K\b|万|亿)"
    r"|\b\d+(?:\.\d+)?\s*(?:%|percent|times|folds?|ms|GB|TB|FLOPs)\b"
)
RE_CLAIM_CITE_NEAR = re.compile(r"[\[［]\s*\d|@[\w]+|\\(?:cite|citep|citet)")


def find_claim_candidates(body, occurrences, max_candidates=40):
    """挑出"需要来源但没有引用"的论断句，并给出机器可算的评分。"""
    occ_spans = [(o["start"], o["end"]) for o in occurrences]
    sentences = split_sentences(body)
    cands = []
    for idx, (s, e, seg) in enumerate(sentences):
        core = seg.strip()
        if len(core) < 15 or len(core) > 600:
            continue
        # 章节标题行不算论断
        if re.match(r"^\s*(?:#{1,6}\s|\\section|\\subsection|\d+(?:\.\d+)*\s+\S{2,40}$)", core):
            continue
        if core.startswith(("|", "```", ">", "- ", "* ", "<!--")):
            continue
        has_cite = any(not (oe <= s or os_ >= e) for os_, oe in occ_spans)
        score = 0.0
        kinds = []
        for pattern, w, kind in CLAIM_STRONG:
            if re.search(pattern, core, re.I):
                score += w
                kinds.append(kind)
        if RE_CLAIM_STAT.search(core):
            score += 2.5
            kinds.append("numeric-claim")
        # 参考文献里的句子排除
        if re.search(r"\[[A-Z]{1,2}(?:/OL)?\]", core):
            continue
        if has_cite:
            continue
        if score <= 0:
            continue
        cands.append({
            "cand_id": "",
            "start": s, "end": e, "line": body.count("\n", 0, s) + 1,
            "sentence": collapse_ws(core)[:400],
            "score": round(score, 2),
            "kinds": kinds,
            "has_citation_nearby": has_cite,
        })
    cands.sort(key=lambda c: (-c["score"], c["start"]))
    cands = cands[:max_candidates]
    for i, c in enumerate(cands, 1):
        c["cand_id"] = f"CC{i:04d}"
    return cands


# --------------------------------------------------------------------------- #
# 编号体检（只读，不改）
# --------------------------------------------------------------------------- #

def numbering_report(occurrences, n_entries, ref_entries=None):
    """正文编号 vs 文献表条目的体检。ref_entries 形如 [{"number":1,"id":"rec0001"}]。"""
    cited = []
    for o in occurrences:
        cited.extend(o["numbers"])
    cited_set = sorted(set(cited))
    total_mentions = len(cited)
    numbers_in_list = []
    if ref_entries:
        numbers_in_list = [r.get("number") for r in ref_entries if r.get("number") is not None]
    elif n_entries:
        numbers_in_list = list(range(1, n_entries + 1))
    list_set = set(numbers_in_list)

    gaps = []
    if numbers_in_list:
        lo, hi = min(numbers_in_list), max(numbers_in_list)
        gaps = [n for n in range(lo, hi + 1) if n not in list_set]
    max_used = max(numbers_in_list) if numbers_in_list else 0
    out_of_range = [n for n in cited_set if n > max_used or n < 1]
    orphan_citations = [n for n in cited_set if n not in list_set]
    uncited_entries = [n for n in numbers_in_list if n not in set(cited_set)]
    dup_mentions = {}
    for n in cited:
        dup_mentions[n] = dup_mentions.get(n, 0) + 1
    first_appearance = []
    seen = set()
    for o in occurrences:
        for n in o["numbers"]:
            if n not in seen:
                seen.add(n)
                first_appearance.append((n, o["occ_id"], o["line"]))
    return {
        "citations_total": total_mentions,
        "distinct_numbers_cited": len(cited_set),
        "numbers_in_list": len(numbers_in_list),
        "max_number_in_list": max_used,
        "gaps": gaps,
        "out_of_range": out_of_range,
        "orphan_citations": orphan_citations,
        "uncited_entries": uncited_entries,
        "first_appearance_order": first_appearance,
        "is_consecutive": not gaps and not out_of_range,
        "style_mix": sorted({o["dialect"] for o in occurrences}),
        "citation_density_per_1k_chars": None,
    }


def empty_state():
    return {
        "occurrences": [],
        "claim_candidates": [],
        "headings": [],
        "reference_region": {},
    }
