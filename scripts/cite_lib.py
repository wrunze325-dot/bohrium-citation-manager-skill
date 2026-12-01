#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cite_lib.py — 引用管理内核。

职责（全部为确定性代码，无网络、无模型调用）：

1. 规范记录模型（canonical record）：把各文献库方言解析成同一种结构。
2. 归一化：DOI / arXiv / 标题 / 作者 / 年份，供去重与绑定使用。
3. 样式渲染：GB/T 7714-2015、APA 7、IEEE、MLA 9、Vancouver。

设计原则：任何"判断"都必须落成**可复算的判据 + 证据**，不允许凭印象合并或改写。
作者名同时保留**原样大小写**（供渲染）与**归一键**（供比对），二者不混用。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

CSL_TYPES = {
    "article-journal", "article-magazine", "article-newspaper", "paper-conference",
    "book", "chapter", "thesis", "report", "standard", "patent", "dataset",
    "webpage", "preprint", "software", "manuscript", "entry-encyclopedia", "other",
}

# GB/T 7714-2015 文献类型标识码
GBT_CODES = {
    "article-journal": "J", "article-magazine": "J", "article-newspaper": "N",
    "paper-conference": "C", "book": "M", "chapter": "M", "thesis": "D",
    "report": "R", "standard": "S", "patent": "P", "dataset": "DS",
    "webpage": "EB", "preprint": "J", "software": "CP", "manuscript": "A",
    "entry-encyclopedia": "M", "other": "Z",
}

STYLE_ALIASES = {
    "gbt7714": "gbt7714-2015", "gbt": "gbt7714-2015", "gb/t 7714": "gbt7714-2015",
    "gb/t 7714-2015": "gbt7714-2015", "gbt7714-2015": "gbt7714-2015",
    "国标": "gbt7714-2015", "gb7714": "gbt7714-2015", "顺序编码制": "gbt7714-2015",
    "apa": "apa-7", "apa7": "apa-7", "apa-7": "apa-7", "apa 7": "apa-7",
    "apa7th": "apa-7", "apa 7th": "apa-7",
    "ieee": "ieee", "mla": "mla-9", "mla9": "mla-9", "mla-9": "mla-9",
    "vancouver": "vancouver", "numeric": "gbt7714-2015",
}

CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]")
LATIN_RE = re.compile(r"[A-Za-z]")

_DOI_PREFIX = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*|DOI:\s*)", re.I)
_ARXIV_PREFIX = re.compile(r"^(?:arxiv:\s*|https?://arxiv\.org/(?:abs|pdf)/)", re.I)


# --------------------------------------------------------------------------- #
# 小型工具
# --------------------------------------------------------------------------- #

def sha256_text(s):
    return hashlib.sha256((s or "").encode("utf-8")).hexdigest()


def nfkc(s):
    return unicodedata.normalize("NFKC", s) if s else ""


def strip_accents(s):
    if not s:
        return ""
    return "".join(ch for ch in unicodedata.normalize("NFD", s)
                   if not unicodedata.combining(ch))


def has_cjk(s):
    return bool(CJK_RE.search(s or ""))


def has_latin(s):
    return bool(LATIN_RE.search(s or ""))


def lang_of(s):
    if not s:
        return "und"
    if has_cjk(s):
        return "zh"
    if has_latin(s):
        return "en"
    return "und"


def collapse_ws(s):
    return re.sub(r"[ \t\u00a0\u3000]+", " ", (s or "")).strip()


def clean_punct_tail(s):
    return re.sub(r"[\s.,;:，。；：、]+$", "", (s or "").strip())


def _finish(s):
    """收尾：去多余空白与重复句点，保证恰好一个句号结尾。"""
    s = re.sub(r"[ \t]+", " ", (s or "").strip())
    s = re.sub(r"\.{2,}$", ".", s)
    s = re.sub(r"[.,;]\s*$", "", s)
    return s + "." if s else s


def safe_json_dump(obj, path):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, sort_keys=False)
    os.replace(tmp, path)


def read_text_any(path):
    """按常见编码尽力读取文本；返回 (text, encoding, notes)。"""
    notes = []
    with open(path, "rb") as fh:
        raw = fh.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        notes.append("utf-8-bom-stripped")
        raw = raw[3:]
    for enc in ("utf-8", "gb18030", "utf-16", "latin-1"):
        try:
            return raw.decode(enc), enc, notes
        except UnicodeDecodeError:
            continue
    notes.append("decoded-with-replacement")
    return raw.decode("utf-8", "replace"), "utf-8-replace", notes


# --------------------------------------------------------------------------- #
# 归一化
# --------------------------------------------------------------------------- #

def norm_doi(doi):
    if not doi:
        return ""
    d = _DOI_PREFIX.sub("", str(doi).strip())
    d = d.strip().rstrip(".,;)")
    return d.lower()


def norm_arxiv(arxiv):
    if not arxiv:
        return ""
    a = _ARXIV_PREFIX.sub("", str(arxiv).strip())
    a = re.sub(r"v\d+$", "", a.strip(), flags=re.I)
    return a.strip().lower()


def norm_title(title):
    if not title:
        return ""
    t = nfkc(str(title))
    t = strip_accents(t).lower()
    t = re.sub(r"<[^>]+>", "", t)
    t = re.sub(r"[^a-z0-9\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff]+", "", t)
    return t


_SUBTITLE_SPLIT = re.compile(r"\s*(?:——|—|--|: |：)\s*")


def norm_title_core(title):
    """标题主干。只在主干足够长（>=12 归一字符）时才切副标题。"""
    n = norm_title(title)
    if not n:
        return ""
    parts = [p for p in _SUBTITLE_SPLIT.split(nfkc(str(title))) if p.strip()]
    if len(parts) >= 2:
        core = norm_title(parts[0])
        if len(core) >= 12:
            return core
    return n


def _key(s):
    return re.sub(r"[^a-z0-9]", "", strip_accents((s or "").lower()))


def norm_person(name):
    """作者名归一。

    返回同时含"原样大小写"（family/given，供渲染）与"比对键"（family_key/given_key）。
    """
    if not name:
        return {"family": "", "given": "", "literal": "", "lang": "und", "raw": "",
                "family_key": "", "given_key": ""}
    raw = collapse_ws(str(name))
    disp = collapse_ws(strip_accents(nfkc(raw)))
    if has_cjk(disp):
        flat = re.sub(r"[\s,.\-'\u00b7]", "", disp)
        return {"family": flat, "given": "", "literal": flat, "lang": "zh",
                "raw": raw, "family_key": flat.lower(), "given_key": ""}
    # 去掉首尾非姓名标点（如 "*" "†" 上标标记）
    disp = re.sub(r"^[^0-9A-Za-z\u00c0-\u024f]+|[^0-9A-Za-z\u00c0-\u024f.]+$", "", disp).strip()
    if "," in disp:
        fam, _, giv = disp.partition(",")
    else:
        toks = [t for t in disp.split() if t]
        if len(toks) <= 1:
            fam, giv = (toks[0] if toks else ""), ""
        else:
            fam, giv = toks[-1], " ".join(toks[:-1])
    fam = collapse_ws(fam).strip(" .")
    giv = collapse_ws(giv).strip(" .")
    return {"family": fam, "given": giv, "literal": "", "lang": "en", "raw": raw,
            "family_key": _key(fam), "given_key": _key(giv)}


def norm_year(year):
    if year is None:
        return None
    m = re.search(r"(1[5-9]\d{2}|20\d{2}|21\d{2})", str(year))
    return int(m.group(1)) if m else None


def norm_pages(pages):
    if not pages:
        return ""
    p = nfkc(str(pages)).strip()
    p = re.sub(r"[\u2010-\u2015\u2212]", "-", p)
    p = re.sub(r"-{2,}", "-", p)
    p = re.sub(r"\s+", "", p)
    return p


def title_similarity(a, b):
    from difflib import SequenceMatcher
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


# --------------------------------------------------------------------------- #
# 规范记录
# --------------------------------------------------------------------------- #

def blank_record(rid="rec0000"):
    return {
        "id": rid,
        "type": "other",
        "title": "", "title_lang": "und",
        "title_alt": "", "title_alt_lang": "und",
        "authors": [],
        "year": None,
        "container": "", "volume": "", "issue": "", "pages": "",
        "doi": "", "doi_display": "", "arxiv": "", "pmid": "", "isbn": "", "url": "",
        "publisher": "", "place": "", "edition": "",
        "language": "und", "keywords": [], "abstract": "", "note": "",
        "keys": [], "source_ids": [], "raw": {}, "warnings": [],
        "merged_from": [], "merged_into": None, "merge_evidence": [],
        "metadata_status": {},
    }


REQUIRED_FIELDS = ("title", "authors", "year")
RECOMMENDED_FIELDS = ("container", "volume", "issue", "pages", "doi")


def _norm_author_entry(a):
    if isinstance(a, str):
        return norm_person(a)
    if not isinstance(a, dict):
        return norm_person("")
    fam = a.get("family") or ""
    giv = a.get("given") or ""
    lit = a.get("literal") or ""
    raw = a.get("raw") or (f"{fam}, {giv}" if fam and giv else (lit or fam or ""))
    if not fam and not lit:
        return norm_person(raw)
    out = {
        "family": fam, "given": giv, "literal": lit,
        "lang": a.get("lang") or lang_of(raw or fam),
        "raw": raw,
        "family_key": a.get("family_key") or _key(fam or lit),
        "given_key": a.get("given_key") or _key(giv),
    }
    return out


def finalize_record(rec):
    """补齐派生字段。幂等。"""
    rec["title"] = clean_punct_tail(rec.get("title") or "")
    rec["title_alt"] = clean_punct_tail(rec.get("title_alt") or "")
    if not rec.get("title_lang") or rec["title_lang"] == "und":
        rec["title_lang"] = lang_of(rec["title"])
    if rec.get("title_alt") and (not rec.get("title_alt_lang") or rec["title_alt_lang"] == "und"):
        rec["title_alt_lang"] = lang_of(rec["title_alt"])
    if not rec.get("language") or rec["language"] == "und":
        rec["language"] = rec.get("title_lang") or lang_of(rec.get("title"))
    rec["year"] = norm_year(rec.get("year"))
    rec["pages"] = norm_pages(rec.get("pages"))
    # DOI：保留原样大小写用于**显示**，归一小写用于**比对**
    if rec.get("doi") and not rec.get("doi_display"):
        rec["doi_display"] = collapse_ws(str(rec["doi"]))
    rec["doi"] = norm_doi(rec.get("doi"))
    if not rec.get("doi_display") and rec.get("doi"):
        rec["doi_display"] = rec["doi"]
    rec["arxiv"] = norm_arxiv(rec.get("arxiv"))
    for k in ("volume", "issue", "publisher", "place", "container", "url", "edition"):
        if rec.get(k):
            rec[k] = collapse_ws(str(rec[k]))
    if rec.get("type") not in CSL_TYPES:
        rec["type"] = "other"
    fixed = [_norm_author_entry(a) for a in (rec.get("authors") or [])]
    rec["authors"] = [a for a in fixed
                      if a.get("family") or a.get("literal") or a.get("raw")]
    rec["metadata_status"] = {
        "required_missing": [f for f in REQUIRED_FIELDS if not rec.get(f)],
        "recommended_missing": [f for f in RECOMMENDED_FIELDS if not rec.get(f)],
    }
    rec["metadata_status"]["complete"] = not rec["metadata_status"]["required_missing"]
    rec["metadata_status"]["rich"] = not rec["metadata_status"]["recommended_missing"]
    return rec


def first_author_family(rec):
    """比对用的首作者键（小写去重音）。"""
    for a in rec.get("authors") or []:
        k = a.get("family_key") or _key(a.get("family") or a.get("literal") or "")
        if k:
            return k
    return ""


def first_author_display(rec):
    for a in rec.get("authors") or []:
        if a.get("family") or a.get("literal"):
            return a.get("family") or a.get("literal")
    return ""


def author_literal_list(rec):
    return [collapse_ws(a.get("raw") or a.get("family") or "") for a in (rec.get("authors") or [])]


# --------------------------------------------------------------------------- #
# 作者渲染
# --------------------------------------------------------------------------- #

def _initials(given, sep=""):
    if not given:
        return ""
    if has_cjk(given):
        return given
    parts = re.findall(r"[A-Za-z\u00c0-\u024f]+", strip_accents(given))
    return sep.join(p[0].upper() for p in parts if p)


def _fam(a):
    return a.get("family") or a.get("literal") or ""


def _is_zh(a):
    return a.get("lang") == "zh" or has_cjk(a.get("raw") or a.get("family") or "")


def _fmt_author_gbt(a):
    if _is_zh(a):
        return re.sub(r"\s+", "", _fam(a))
    fam = _fam(a).upper()
    ini = _initials(a.get("given") or "")
    return (fam + (" " + ini if ini else "")).strip()


def _fmt_author_apa(a):
    if _is_zh(a):
        return re.sub(r"\s+", "", _fam(a))
    fam = _fam(a)
    ini = _initials(a.get("given") or "", sep=". ")
    return f"{fam}, {ini}." if ini else fam


def _fmt_author_ieee(a):
    if _is_zh(a):
        return re.sub(r"\s+", "", _fam(a))
    ini = _initials(a.get("given") or "", sep=". ")
    fam = _fam(a)
    return f"{ini}. {fam}" if ini else fam


def _fmt_author_vancouver(a):
    if _is_zh(a):
        return re.sub(r"\s+", "", _fam(a))
    ini = _initials(a.get("given") or "")
    fam = _fam(a)
    return (fam + (" " + ini if ini else "")).strip()


def fmt_authors(rec, style, max_n=3):
    """返回 (作者串, 姓名总数, 是否截断)。"""
    authors = rec.get("authors") or []
    n = len(authors)
    zh = (rec.get("language") == "zh") or has_cjk(rec.get("title") or "")
    if n == 0:
        return "", 0, False

    if style == "gbt7714-2015":
        names = [_fmt_author_gbt(a) for a in authors[:max_n]]
        s = ", ".join(x for x in names if x)
        if n > max_n:
            s = s + (", 等" if zh else ", et al")
        return s, n, n > max_n

    if style == "apa-7":
        if n > max_n:
            names = [_fmt_author_apa(a) for a in authors[:max_n]]
            return ", ".join(names) + ", et al.", n, True
        names = [_fmt_author_apa(a) for a in authors]
        if n == 1:
            return names[0], n, False
        if n == 2:
            return f"{names[0]}, & {names[1]}", n, False
        return ", ".join(names[:-1]) + ", & " + names[-1], n, False

    if style == "ieee":
        names = [_fmt_author_ieee(a) for a in authors[:max_n]]
        if n > max_n:
            return ", ".join(names) + ", et al.", n, True
        if n == 1:
            return names[0], n, False
        if n == 2:
            return f"{names[0]} and {names[1]}", n, False
        return ", ".join(names[:-1]) + ", and " + names[-1], n, False

    if style == "mla-9":
        names = [_fmt_author_ieee(a) for a in authors[:max_n]]
        if n > max_n:
            return names[0] + ", et al.", n, True
        if n == 1:
            return names[0], n, False
        if n == 2:
            return f"{names[0]}, and {names[1]}", n, False
        return ", ".join(names[:-1]) + ", and " + names[-1], n, False

    if style == "vancouver":
        names = [_fmt_author_vancouver(a) for a in authors[:max_n]]
        s = ", ".join(names)
        if n > max_n:
            s += ", et al"
        return s, n, n > max_n

    return ", ".join(author_literal_list(rec)), n, False


# --------------------------------------------------------------------------- #
# 样式渲染
# --------------------------------------------------------------------------- #

def _en_dash(pages):
    return (pages or "").replace("-", "\u2013")


def _doi_block(rec, style):
    """返回不含结尾句点的 DOI 片段（结尾句点由 _finish 统一处理）。

    显示用原样大小写（doi_display），比对用归一（doi）——不把作者的 DOI 改小写。
    """
    doi = rec.get("doi_display") or rec.get("doi")
    if not doi:
        return ""
    if style == "apa-7":
        return f"https://doi.org/{doi}"
    if style in ("ieee", "vancouver"):
        return f"doi:{doi}"
    if style == "mla-9":
        return f"https://doi.org/{doi}"
    return f"DOI: {doi}"


def render_reference(rec, style, number=None, lang=None):
    """把一条规范记录渲染成目标样式的参考文献字符串（不含编号前缀）。"""
    style = STYLE_ALIASES.get(str(style).lower().strip(), style)
    rec = finalize_record(dict(rec))
    zh = (lang or rec.get("language")) == "zh" or has_cjk(rec.get("title") or "")
    args = (rec, zh, rec.get("title") or "", rec.get("container") or "",
            rec.get("year"), rec.get("volume") or "", rec.get("issue") or "",
            rec.get("pages") or "", rec.get("type") or "other")
    fn = {"gbt7714-2015": _render_gbt, "apa-7": _render_apa, "ieee": _render_ieee,
          "mla-9": _render_mla, "vancouver": _render_vancouver}.get(style, _render_gbt)
    return fn(*args)


def _render_gbt(rec, zh, title, container, year, vol, iss, pages, typ):
    """GB/T 7714-2015 顺序编码制。"""
    au, _, _ = fmt_authors(rec, "gbt7714-2015", 3)
    code = GBT_CODES.get(typ, "Z")
    online = bool(rec.get("url"))
    marker = f"[{code}/OL]" if (online and typ in (
        "article-journal", "article-magazine", "article-newspaper", "preprint",
        "webpage", "dataset", "software")) else f"[{code}]"
    head = f"{au}. {title}{marker}" if au else f"{title}{marker}"
    d = _doi_block(rec, "gbt7714-2015")

    if typ in ("article-journal", "article-magazine", "article-newspaper", "preprint"):
        # 作者. 题名[J]. 刊名, 年, 卷(期): 起止页码. DOI.
        tail = str(year) if year else ""
        if vol:
            tail += f", {vol}" if tail else vol
        if iss:
            tail += f"({iss})"
        if pages:
            tail += f": {pages}"
        s = head
        if container:
            s += f". {container}"
        if tail:
            s += f", {tail}"
        if d:
            s += f". {d}"
        return _finish(s)

    if typ == "paper-conference":
        # 作者. 题名[C]//论文集名. 出版地: 出版者, 年: 起止页码.
        place, pub = rec.get("place") or "", rec.get("publisher") or ""
        seg = f"{place}: {pub}" if (place and pub) else (pub or place)
        s = head + (f"//{container}" if container else "")
        if seg:
            s += f". {seg}"
        tail = ", ".join(x for x in [str(year) if year else "", pages] if x)
        if tail:
            s += f", {tail}"
        if d:
            s += f". {d}"
        return _finish(s)

    if typ in ("book", "chapter", "thesis", "report", "standard",
               "entry-encyclopedia", "manuscript"):
        # 作者. 书名[M]. 版本. 出版地: 出版者, 年.
        place, pub = rec.get("place") or "", rec.get("publisher") or ""
        seg = f"{place}: {pub}" if (place and pub) else (pub or place)
        parts = [head]
        ed = rec.get("edition")
        if ed:
            parts.append(f"{ed}版" if zh else f"{ed} ed")
        if typ == "chapter" and container:
            parts.append(f"//{container}")
        if seg:
            parts.append(seg)
        s = ". ".join(p for p in parts if p)
        if year:
            s += f", {year}"
        if pages:
            s += f": {pages}"
        if d:
            s += f". {d}"
        return _finish(s)

    # 其它
    seg = rec.get("publisher") or rec.get("place") or ""
    parts = [head]
    if seg:
        parts.append(seg)
    if year:
        parts.append(str(year))
    s = ". ".join(p for p in parts if p)
    if rec.get("url"):
        s += f". {rec['url']}"
    if d:
        s += f". {d}"
    return _finish(s)


def _render_apa(rec, zh, title, container, year, vol, iss, pages, typ):
    au, _, _ = fmt_authors(rec, "apa-7", 20)
    yr = f"({year})." if year else "(n.d.)."
    if au:
        s = au if au.endswith((".", "!")) else au + "."
        s += f" {yr}"
    else:
        s = yr
    s += f" {title}."
    if typ in ("article-journal", "article-magazine", "article-newspaper", "preprint"):
        if container:
            s += f" {container}"
            if vol:
                s += f", {vol}"
                if iss:
                    s += f"({iss})"
            if pages:
                s += f", {_en_dash(pages)}"
            s += "."
        elif pages:
            s += f" {pages}."
    else:
        if container:
            s += f" {container}."
        if rec.get("publisher"):
            s += f" {rec['publisher']}."
    d = _doi_block(rec, "apa-7")
    if d:
        s += " " + d
    elif rec.get("url"):
        s += f" {rec['url']}"
    return _finish(re.sub(r"\s+", " ", s))


def _render_ieee(rec, zh, title, container, year, vol, iss, pages, typ):
    au, _, _ = fmt_authors(rec, "ieee", 6)
    if typ in ("book", "report", "thesis", "standard"):
        s = (f"{au}, {title}" if au else title) + "."
        if rec.get("publisher"):
            s += f" {rec['publisher']},"
        if year:
            s += f" {year}"
    else:
        q = f"\u201c{title},\u201d"
        s = f"{au}, {q}" if au else q
        if container:
            s += f" {container}"
        if vol:
            s += f", vol. {vol}"
        if iss:
            s += f", no. {iss}"
        if pages:
            s += f", pp. {_en_dash(pages)}"
        if year:
            s += f", {year}"
    d = _doi_block(rec, "ieee")
    if d:
        s += f". {d}"
    elif rec.get("url"):
        s += f". {rec['url']}"
    return _finish(re.sub(r"\s+", " ", s))


def _render_mla(rec, zh, title, container, year, vol, iss, pages, typ):
    au, _, _ = fmt_authors(rec, "mla-9", 3)
    bookish = typ in ("book", "report", "thesis", "standard")
    t = f"{title}." if bookish else f"\u201c{title}.\u201d"
    s = (au + ". " if au else "") + t
    if bookish:
        # 作者. 书名. 出版者, 年.
        if rec.get("publisher"):
            s += f" {rec['publisher']}"
            if year:
                s += f", {year}"
        elif year:
            s += f" {year}"
        s = s.rstrip(",") + "."
    else:
        bits = []
        if container:
            bits.append(container)
        if vol:
            bits.append(f"vol. {vol}")
        if iss:
            bits.append(f"no. {iss}")
        if year:
            bits.append(str(year))
        if pages:
            bits.append(f"pp. {_en_dash(pages)}")
        if bits:
            s += " " + ", ".join(bits) + "."
    d = _doi_block(rec, "mla-9")
    if d:
        s += " " + d
    elif rec.get("url"):
        s += f" {rec['url']}."
    return _finish(re.sub(r"\s+", " ", s))


def _render_vancouver(rec, zh, title, container, year, vol, iss, pages, typ):
    au, _, _ = fmt_authors(rec, "vancouver", 6)
    s = (au + ". " if au else "") + f"{title}."
    if typ in ("article-journal", "preprint"):
        if container:
            s += f" {container}."
        if year:
            s += f" {year}"
        if vol:
            s += f";{vol}"
        if iss:
            s += f"({iss})"
        if pages:
            s += f":{pages}"
        s = re.sub(r"[;:]\s*$", "", s) + "."
    else:
        if rec.get("publisher"):
            s += f" {rec['publisher']}"
        if year:
            s += f"; {year}"
    d = _doi_block(rec, "vancouver")
    if d:
        s += f" {d}"
    return _finish(re.sub(r"\s+", " ", s))


NUMBERED_STYLES = {"gbt7714-2015", "ieee", "vancouver"}


def make_reference_entry(rec, style, number, fmt="plain"):
    style = STYLE_ALIASES.get(str(style).lower().strip(), style)
    body = render_reference(rec, style)
    if style in NUMBERED_STYLES:
        n = number if number is not None else ""
        return f"[{n}] {body}"
    return body


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #

def record_fingerprint(rec):
    payload = {
        "type": rec.get("type"), "title": norm_title(rec.get("title")),
        "year": rec.get("year"), "doi": rec.get("doi"),
        "authors": [first_author_family(rec)],
    }
    return sha256_text(json.dumps(payload, ensure_ascii=False, sort_keys=True))[:16]


def summarize_records(records):
    n = len(records)
    langs = {}
    for r in records:
        lg = r.get("language") or "und"
        langs[lg] = langs.get(lg, 0) + 1
    comp = sum(1 for r in records if (r.get("metadata_status") or {}).get("complete"))
    return {
        "records": n,
        "with_doi": sum(1 for r in records if r.get("doi")),
        "with_arxiv": sum(1 for r in records if r.get("arxiv")),
        "with_url": sum(1 for r in records if r.get("url")),
        "metadata_complete": comp,
        "metadata_complete_ratio": round(comp / n, 4) if n else 0.0,
        "languages": langs,
        "types": {t: sum(1 for r in records if r.get("type") == t)
                  for t in sorted({r.get("type") for r in records})},
    }
