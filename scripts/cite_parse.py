#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cite_parse.py — 文献库与稿件的解析层。

支持（输入方向）：
  文献库：BibTeX / RIS / CSL-JSON / EndNote(.enw) / CNKI(RefWorks 与 字段式) / CSV / TSV
  已排版文献表：GB/T 7714 顺序编码制、APA、IEEE、MLA、Vancouver 的反向解析
  稿件：.md / .txt / .tex / .html / .docx（纯标准库 OOXML，不用 python-docx）

所有解析器返回 (records, meta)，meta 里记录格式判别依据、丢弃条目与告警——不允许静默丢数据。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import zipfile
from xml.etree import ElementTree as ET

from cite_lib import (blank_record, clean_punct_tail, collapse_ws, finalize_record,
                      has_cjk, lang_of, nfkc, norm_arxiv, norm_doi, norm_pages,
                      read_text_any)

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


# --------------------------------------------------------------------------- #
# 格式嗅探
# --------------------------------------------------------------------------- #

def sniff_format(path, text):
    ext = os.path.splitext(path)[1].lower()
    head = (text or "")[:4000]
    if ext in (".bib", ".bibtex"):
        return "bibtex"
    if ext == ".ris":
        return "ris"
    if ext == ".enw":
        return "endnote"
    if ext in (".json", ".csljson"):
        if head.lstrip().startswith(("[", "{")):
            return "csljson"
    if ext == ".csv":
        return "csv"
    if ext == ".tsv":
        return "tsv"
    if ext in (".txt", ".text"):
        if re.search(r"^\s*TY\s{2}-", head, re.M):
            return "ris"
        if re.search(r"^\s*%0\s", head, re.M):
            return "endnote"
        if re.search(r"^\s*(?:RT|T1|A1|JF)\s*\n|^RT\s+\w+", head, re.M):
            return "cnki-refworks"
        if re.search(r"^\s*(?:Title|题名|Author|作者|Source|文献来源)[-－:：]", head, re.M):
            return "cnki-field"
        # 已排版的文献表
        if re.search(r"^\s*\[\d{1,3}\]", head, re.M):
            return "formatted-gbt"
        if re.search(r"^\s*\d{1,3}\.\s", head, re.M) and r"[J]. " in head:
            return "formatted-gbt"
        return "plaintext"
    m = re.search(r"@\w+\s*[{(]", head)
    if m:
        return "bibtex"
    m = re.search(r"^\s*TY\s{2}-", head, re.M)
    if m:
        return "ris"
    m = re.search(r"^\s*%0\s", head, re.M)
    if m:
        return "endnote"
    return "unknown"


# --------------------------------------------------------------------------- #
# BibTeX
# --------------------------------------------------------------------------- #

BIB_TYPES = {
    "article": "article-journal", "book": "book", "booklet": "book",
    "inbook": "chapter", "incollection": "chapter", "inproceedings": "paper-conference",
    "conference": "paper-conference", "proceedings": "book", "manual": "report",
    "mastersthesis": "thesis", "phdthesis": "thesis", "techreport": "report",
    "unpublished": "manuscript", "misc": "other", "online": "webpage",
    "www": "webpage", "electronic": "webpage", "dataset": "dataset",
    "software": "software", "patent": "patent", "standard": "standard",
}

BIB_BUILTIN_STRINGS = {
    "jan": "January", "feb": "February", "mar": "March", "apr": "April",
    "may": "May", "jun": "June", "jul": "July", "aug": "August",
    "sep": "September", "oct": "October", "nov": "November", "dec": "December",
}


class _BibScanner:
    def __init__(self, text):
        self.s = text
        self.i = 0
        self.n = len(text)

    def eof(self):
        return self.i >= self.n

    def peek(self):
        return self.s[self.i] if self.i < self.n else ""

    def skip_ws(self):
        while self.i < self.n and self.s[self.i] in " \t\r\n":
            self.i += 1

    def read_until(self, chars):
        start = self.i
        while self.i < self.n and self.s[self.i] not in chars:
            self.i += 1
        return self.s[start:self.i]

    def read_balanced(self, open_ch, close_ch):
        """读取以 open_ch 开头、按层配平的块，返回内部内容。"""
        assert self.s[self.i] == open_ch
        depth = 0
        start = self.i + 1
        while self.i < self.n:
            ch = self.s[self.i]
            if ch == "\\":
                self.i += 2
                continue
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return self.s[start:self.i - 1]
            self.i += 1
        return self.s[start:self.i]

    def read_quoted(self):
        assert self.s[self.i] == '"'
        self.i += 1
        depth = 0
        start = self.i
        while self.i < self.n:
            ch = self.s[self.i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            elif ch == '"' and depth <= 0:
                self.i += 1
                return self.s[start:self.i - 1]
            self.i += 1
        return self.s[start:self.i]


def _bib_clean_value(v):
    """去掉 BibTeX 保护性花括号、把 ~ 换成空格、折叠空白。"""
    if v is None:
        return ""
    v = re.sub(r"\\([&%$#_{}])", r"\1", v)
    v = re.sub(r"--", "\u2013", v)
    v = v.replace("~", " ")
    # 去一层层包裹的 {}（只去"整串被包住"的那种）
    for _ in range(6):
        t = v.strip()
        if len(t) >= 2 and t.startswith("{") and t.endswith("}") and _balanced_inner(t):
            v = t[1:-1]
        else:
            break
    v = re.sub(r"[{}]", "", v)
    return collapse_ws(v)


def _balanced_inner(t):
    depth = 0
    for idx, ch in enumerate(t):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and idx != len(t) - 1:
                return False
    return depth == 0


def parse_bibtex(text):
    records, meta = [], {"format": "bibtex", "entries": 0, "dropped": [], "notes": []}
    strings = dict(BIB_BUILTIN_STRINGS)
    sc = _BibScanner(text)
    while True:
        at = text.find("@", sc.i)
        if at < 0:
            break
        sc.i = at + 1
        sc.skip_ws()
        etype = sc.read_until(" \t\r\n{(").strip().lower()
        sc.skip_ws()
        if sc.eof() or sc.peek() not in "{(":
            continue
        open_ch = sc.peek()
        close_ch = "}" if open_ch == "{" else ")"
        body = sc.read_balanced(open_ch, close_ch)

        if etype in ("comment", "preamble"):
            continue
        if etype == "string":
            name, _, val = body.partition("=")
            strings[name.strip().lower()] = _bib_clean_value(val.strip().strip(","))
            continue

        key, _, rest = body.partition(",")
        key = key.strip()
        fields = {"_entrytype": etype}
        sub = _BibScanner(rest)
        while True:
            sub.skip_ws()
            if sub.eof():
                break
            if sub.peek() == ",":
                sub.i += 1
                continue
            fname = sub.read_until("=").strip().lower()
            if not fname:
                break
            if sub.eof() or sub.peek() != "=":
                break
            sub.i += 1
            # 读取值（支持 # 拼接、{}、"", 宏、裸数字）
            chunks, guard = [], 0
            while not sub.eof() and guard < 200:
                guard += 1
                sub.skip_ws()
                ch = sub.peek()
                if ch == "{":
                    chunks.append(sub.read_balanced("{", "}"))
                elif ch == '"':
                    chunks.append(sub.read_quoted())
                else:
                    tok = sub.read_until(",}").strip()
                    if tok.lower() in strings:
                        chunks.append(strings[tok.lower()])
                    else:
                        chunks.append(_bib_clean_value(tok))
                    break
                sub.skip_ws()
                if not sub.eof() and sub.peek() == "#":
                    sub.i += 1
                    continue
                break
            fields[fname] = _bib_clean_value("".join(chunks))

        meta["entries"] += 1
        rec = _record_from_bib(fields, key)
        if rec is None:
            meta["dropped"].append({"key": key, "reason": "no-title-no-author"})
            continue
        records.append(rec)
    return records, meta


def _record_from_bib(f, key):
    rec = blank_record()
    rec["keys"] = [key] if key else []
    rec["raw"] = dict(f)
    rec["source_ids"] = [f"bib#{key or 'nokey'}"]
    rec["title"] = f.get("title") or ""
    rec["title_alt"] = f.get("titleaddon") or f.get("shorttitle") or ""
    rec["container"] = (f.get("journal") or f.get("journaltitle") or f.get("booktitle")
                        or f.get("series") or "")
    rec["year"] = (f.get("year") or (f.get("date") or "")[:4] or
                   ((f.get("urldate") or "")[:4]) or None)
    rec["volume"] = f.get("volume") or ""
    rec["issue"] = f.get("number") or f.get("issue") or ""
    rec["pages"] = f.get("pages") or f.get("page") or ""
    rec["doi"] = f.get("doi") or ""
    rec["url"] = f.get("url") or ""
    rec["publisher"] = f.get("publisher") or f.get("school") or f.get("institution") or ""
    rec["place"] = f.get("address") or f.get("location") or ""
    rec["edition"] = f.get("edition") or ""
    rec["abstract"] = f.get("abstract") or ""
    rec["note"] = f.get("note") or ""
    rec["isbn"] = f.get("isbn") or ""
    if f.get("eprint") and (f.get("eprinttype") or "").lower() in ("arxiv", ""):
        rec["arxiv"] = f.get("eprint")
    if "arxiv" in (f.get("archiveprefix") or "").lower():
        rec["arxiv"] = f.get("eprint") or rec.get("arxiv")
    if f.get("keywords"):
        rec["keywords"] = [k.strip() for k in re.split(r"[;,]", f["keywords"]) if k.strip()]
    rec["type"] = BIB_TYPES.get((f.get("_entrytype") or "").lower(), "other")
    # 字段级类型纠正：@article 带了 booktitle 说明其实是会议论文；
    # @inproceedings 没有 booktitle 但有 journal 则反过来。
    if rec["type"] == "article-journal" and f.get("booktitle") and not (
            f.get("journal") or f.get("journaltitle")):
        rec["type"] = "paper-conference"
    if rec["type"] == "paper-conference" and not f.get("booktitle") and (
            f.get("journal") or f.get("journaltitle")):
        rec["type"] = "article-journal"
    rec["_bibtype"] = f.get("_entrytype", "")
    # 作者与编者
    au = f.get("author") or f.get("editor") or ""
    names = []
    if au:
        # BibTeX 用 " and " 分隔（大小写不敏感、两侧要有空白）
        parts = re.split(r"\s+and\s+", au, flags=re.I)
        for p in parts:
            p = p.strip()
            if p:
                names.append(p)
    rec["authors"] = names
    finalize_record(rec)
    if not rec["title"] and not rec["authors"]:
        return None
    return rec


def _bibtype_from_fields(fields):
    return ""


# --------------------------------------------------------------------------- #
# RIS
# --------------------------------------------------------------------------- #

RIS_TYPES = {
    "JOUR": "article-journal", "MGZN": "article-magazine", "NEWS": "article-newspaper",
    "BOOK": "book", "CHAP": "chapter", "CONF": "paper-conference",
    "CPAPER": "paper-conference", "THES": "thesis", "RPRT": "report",
    "ELEC": "webpage", "WEB": "webpage", "DATA": "dataset", "GEN": "other",
    "PAT": "patent", "STAND": "standard", "COMP": "software", "UNPB": "manuscript",
    "EBOOK": "book", "SER": "book", "MANSCPT": "manuscript",
}


def parse_ris(text):
    records, meta = [], {"format": "ris", "entries": 0, "dropped": [], "notes": []}
    cur = {}
    for line in text.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9])\s{1,2}-\s?(.*)$", line)
        if not m:
            if cur and line.strip() and "AB" in cur:
                cur["AB"] += " " + line.strip()
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"TY": val}
            continue
        if not cur:
            continue
        if tag == "ER":
            rec = _record_from_ris(cur)
            meta["entries"] += 1
            if rec is None:
                meta["dropped"].append({"id": cur.get("ID", ""), "reason": "no-title-no-author"})
            else:
                records.append(rec)
            cur = {}
            continue
        if tag in ("AU", "A1", "A2"):
            cur.setdefault(tag, []).append(val)
        elif tag == "KW":
            cur.setdefault("KW", []).append(val)
        else:
            cur[tag] = (cur[tag] + " " + val).strip() if tag in cur else val
    if cur:
        rec = _record_from_ris(cur)
        meta["entries"] += 1
        if rec is not None:
            records.append(rec)
        else:
            meta["dropped"].append({"id": cur.get("ID", ""), "reason": "unterminated-entry"})
    return records, meta


def _record_from_ris(c):
    rec = blank_record()
    rec["raw"] = dict(c)
    rec["type"] = RIS_TYPES.get((c.get("TY") or "").upper(), "other")
    rec["title"] = c.get("TI") or c.get("T1") or ""
    rec["title_alt"] = c.get("ST") or c.get("TT") or ""
    rec["container"] = c.get("JO") or c.get("JF") or c.get("T2") or c.get("JA") or ""
    rec["year"] = c.get("PY") or c.get("Y1") or c.get("DA") or None
    rec["volume"] = c.get("VL") or ""
    rec["issue"] = c.get("IS") or ""
    sp = c.get("SP") or ""
    ep = c.get("EP") or ""
    rec["pages"] = f"{sp}-{ep}" if (sp and ep and ep != sp) else sp
    rec["doi"] = c.get("DO") or ""
    rec["url"] = c.get("UR") or c.get("L2") or ""
    rec["abstract"] = c.get("AB") or c.get("N2") or ""
    rec["publisher"] = c.get("PB") or ""
    rec["place"] = c.get("CY") or ""
    rec["keywords"] = c.get("KW") or []
    rec["isbn"] = c.get("SN") or ""
    rec["note"] = c.get("N1") or ""
    if c.get("ID"):
        rec["keys"] = [c["ID"]]
    rec["source_ids"] = [f"ris#{c.get('ID') or rec['title'][:24] or 'noid'}"]
    rec["authors"] = [x for x in (c.get("AU") or c.get("A1") or []) if x]
    finalize_record(rec)
    if not rec["title"] and not rec["authors"]:
        return None
    return rec


# --------------------------------------------------------------------------- #
# CSL-JSON
# --------------------------------------------------------------------------- #

def parse_csljson(text):
    meta = {"format": "csljson", "entries": 0, "dropped": [], "notes": []}
    try:
        data = json.loads(text)
    except Exception as exc:
        meta["error"] = f"json_invalid: {exc}"
        meta["notes"].append("JSON 解析失败，未产生记录")
        return [], meta
    if isinstance(data, dict):
        for k in ("items", "references", "records", "data"):
            if isinstance(data.get(k), list):
                data = data[k]
                meta["notes"].append(f"wrapped-key:{k}")
                break
        else:
            data = [data]
    records = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            meta["dropped"].append({"index": idx, "reason": "not-an-object"})
            continue
        rec = _record_from_csl(item)
        meta["entries"] += 1
        if rec is None:
            meta["dropped"].append({"index": idx, "reason": "no-title-no-author"})
            continue
        records.append(rec)
    return records, meta


def _record_from_csl(it):
    rec = blank_record()
    rec["raw"] = _truncate_raw(it)
    rec["type"] = it.get("type") or "other"
    rec["title"] = it.get("title") or ""
    rec["title_alt"] = it.get("title-short") or ""
    rec["container"] = (it.get("container-title") or it.get("collection-title")
                        or it.get("event") or "")
    issued = it.get("issued") or it.get("published-print") or it.get("published") or {}
    year = None
    if isinstance(issued, dict):
        dp = issued.get("date-parts") or []
        if dp and isinstance(dp[0], list) and dp[0]:
            year = dp[0][0]
        elif issued.get("raw"):
            year = issued["raw"]
    elif isinstance(issued, str):
        year = issued
    rec["year"] = year
    rec["volume"] = str(it.get("volume") or "")
    rec["issue"] = str(it.get("issue") or "")
    rec["pages"] = it.get("page") or ""
    rec["doi"] = it.get("DOI") or ""
    rec["url"] = it.get("URL") or ""
    rec["publisher"] = it.get("publisher") or ""
    rec["place"] = it.get("publisher-place") or ""
    rec["edition"] = str(it.get("edition") or "")
    rec["abstract"] = it.get("abstract") or ""
    rec["isbn"] = it.get("ISBN") or it.get("ISSN") or ""
    rec["note"] = it.get("note") or ""
    if it.get("PMID"):
        rec["pmid"] = str(it["PMID"])
    note = (it.get("note") or "") + " " + (it.get("number") or "")
    m = re.search(r"arXiv:\s*([0-9]{4}\.[0-9]{4,5})", note, re.I)
    if m:
        rec["arxiv"] = m.group(1)
    kw = it.get("keyword")
    if isinstance(kw, str):
        rec["keywords"] = [k.strip() for k in re.split(r"[;,]", kw) if k.strip()]
    elif isinstance(kw, list):
        rec["keywords"] = [k for k in kw if k]
    au = []
    for a in (it.get("author") or []):
        if isinstance(a, dict):
            au.append({"family": a.get("family") or "",
                       "given": a.get("given") or "",
                       "literal": a.get("literal") or "",
                       "raw": a.get("literal") or
                              (f"{a.get('family','')}, {a.get('given','')}".strip(", "))
                              or a.get("family") or ""})
        elif isinstance(a, str):
            au.append(a)
    if not au:
        for a in (it.get("editor") or []):
            if isinstance(a, dict):
                au.append({"family": a.get("family") or "", "given": a.get("given") or "",
                           "literal": a.get("literal") or "",
                           "raw": a.get("literal") or a.get("family") or ""})
    rec["authors"] = au
    iid = it.get("id")
    if iid:
        rec["keys"] = [str(iid)]
    rec["source_ids"] = [f"csl#{iid if iid is not None else rec['title'][:24]}"]
    finalize_record(rec)
    if not rec["title"] and not rec["authors"]:
        return None
    return rec


def _truncate_raw(it, limit=1200):
    out = {}
    for k, v in it.items():
        if isinstance(v, (str, int, float, bool)) or v is None:
            out[k] = v[:limit] if isinstance(v, str) else v
        elif isinstance(v, list) and len(v) <= 30:
            out[k] = [x if not isinstance(x, dict) else {kk: vv for kk, vv in list(x.items())[:8]}
                      for x in v]
        else:
            out[k] = "[omitted]"
    return out


# --------------------------------------------------------------------------- #
# EndNote (.enw)
# --------------------------------------------------------------------------- #

ENW_TYPES = {
    "journal article": "article-journal", "book": "book", "book section": "chapter",
    "conference paper": "paper-conference", "conference proceedings": "book",
    "thesis": "thesis", "report": "report", "web page": "webpage",
    "dataset": "dataset", "patent": "patent", "generic": "other",
    "magazine article": "article-magazine", "newspaper article": "article-newspaper",
    "edited book": "book", "electronic article": "article-journal",
}


def parse_endnote(text):
    records, meta = [], {"format": "endnote", "entries": 0, "dropped": [], "notes": []}
    cur = {}
    order = []

    def flush():
        nonlocal cur, order
        if not cur:
            return
        rec = _record_from_enw(cur)
        meta["entries"] += 1
        if rec is None:
            meta["dropped"].append({"title": cur.get("%T", ""), "reason": "no-title-no-author"})
        else:
            records.append(rec)
        cur, order = {}, []

    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.match(r"^%(\w)\s?(.*)$", line)
        if m:
            tag, val = m.group(1), m.group(2).strip()
            if tag == "0" and cur:
                flush()
            cur.setdefault(tag, [])
            cur[tag].append(val)
            order.append(tag)
        elif order:
            cur[order[-1]][-1] += " " + line.strip()
    flush()
    return records, meta


def _record_from_enw(c):
    def one(tag):
        v = c.get(tag) or []
        return v[0] if v else ""

    def many(tag):
        return [x for x in (c.get(tag) or []) if x]

    rec = blank_record()
    rec["raw"] = {k: v for k, v in c.items()}
    t0 = one("0").lower().strip()
    rec["type"] = ENW_TYPES.get(t0, "other")
    rec["title"] = one("T")
    rec["container"] = one("J") or one("B")
    rec["year"] = one("D") or None
    rec["volume"] = one("V")
    rec["issue"] = one("N")
    rec["pages"] = one("P")
    rec["doi"] = one("R")
    rec["url"] = one("U")
    rec["abstract"] = one("X")
    rec["publisher"] = one("I")
    rec["place"] = one("C")
    rec["isbn"] = one("@")
    rec["note"] = one("Z")
    rec["keywords"] = [k.strip() for k in many("K")]
    rec["authors"] = many("A")
    rec["source_ids"] = [f"enw#{one('T')[:24] or 'noid'}"]
    finalize_record(rec)
    if not rec["title"] and not rec["authors"]:
        return None
    return rec


# --------------------------------------------------------------------------- #
# CNKI（两种导出格式）
# --------------------------------------------------------------------------- #

CNKI_FIELD_MAP = {
    "title": ("title", "题名", "篇名", "ti", "t1"),
    "authors": ("author", "作者", "au", "a1"),
    "container": ("source", "文献来源", "刊名", "journal", "jf", "jo"),
    "year": ("year", "年", "pubtime", "发表时间", "yr", "py"),
    "volume": ("vol", "卷", "volume", "vo", "vl"),
    "issue": ("period", "期", "issue", "is"),
    "pages": ("pagecount", "页码", "page", "op", "sp"),
    "doi": ("doi", "do"),
    "url": ("url", "ur", "l2"),
    "abstract": ("summary", "摘要", "ab", "n2"),
    "keywords": ("keyword", "关键词", "k1", "kw"),
    "publisher": ("publisher", "出版单位", "pb"),
    "type": ("srcdatabase", "来源库", "rt", "ty"),
}

CNKI_PAREN_RE = re.compile(r"^([A-Za-z]+|[\u4e00-\u9fff]+)[-－:：]\s*(.*)$")


def parse_cnki(text):
    """同时支持 CNKI 字段式（`Title-题名: x`）与 RefWorks 式（`T1 x`）。"""
    refworks = bool(re.search(r"^\s*RT\s+\S", text, re.M))
    if refworks:
        return _parse_cnki_refworks(text)
    return _parse_cnki_field(text)


def _parse_cnki_field(text):
    meta = {"format": "cnki-field", "entries": 0, "dropped": [], "notes": []}
    records = []
    blocks, cur = [], {}
    for line in text.splitlines():
        if not line.strip():
            if cur:
                blocks.append(cur)
                cur = {}
            continue
        m = CNKI_PAREN_RE.match(line.strip())
        if m:
            k, v = m.group(1).lower(), m.group(2).strip()
            for canon, aliases in CNKI_FIELD_MAP.items():
                if k in aliases:
                    cur.setdefault(canon, []).append(v)
                    break
            else:
                cur.setdefault("_other", []).append(line.strip())
        elif cur:
            # 续行（摘要换行）
            for key in ("abstract", "title"):
                if key in cur:
                    cur[key][-1] += " " + line.strip()
                    break
    if cur:
        blocks.append(cur)
    for b in blocks:
        rec = _record_from_cnki(b)
        meta["entries"] += 1
        if rec is None:
            meta["dropped"].append({"title": (b.get("title") or [""])[0], "reason": "no-title"})
            continue
        records.append(rec)
    return records, meta


def _parse_cnki_refworks(text):
    meta = {"format": "cnki-refworks", "entries": 0, "dropped": [], "notes": []}
    records = []
    blocks = re.split(r"\n\s*\n", text)
    for b in blocks:
        if not b.strip():
            continue
        cur = {}
        for line in b.splitlines():
            m = re.match(r"^([A-Z][A-Z0-9])\s+(.*)$", line)
            if not m:
                continue
            tag, val = m.group(1), m.group(2).strip()
            cur.setdefault(tag, []).append(val)
        if not cur:
            continue
        rec = _record_from_cnki(cur)
        meta["entries"] += 1
        if rec is None:
            meta["dropped"].append({"title": (cur.get("T1") or [""])[0], "reason": "no-title"})
            continue
        records.append(rec)
    return records, meta


def _record_from_cnki(b):
    def one(k):
        v = b.get(k) or []
        return v[0] if v else ""

    def many(k):
        out = []
        for v in b.get(k) or []:
            out.extend([x.strip() for x in re.split(r"[;；]", v) if x.strip()])
        return out

    # RefWorks 标签 -> 规范键
    alias = {"T1": "title", "A1": "authors", "JF": "container", "JO": "container",
             "YR": "year", "VO": "volume", "IS": "issue", "OP": "pages", "AB": "abstract",
             "K1": "keywords", "DO": "doi", "UR": "url", "PB": "publisher", "RT": "type",
             "AD": "publisher"}
    norm = {}
    for k, v in b.items():
        canon = alias.get(k, k)
        norm.setdefault(canon, []).extend(v if isinstance(v, list) else [v])

    rec = blank_record()
    rec["raw"] = {k: v for k, v in b.items()}
    rec["title"] = one_c(norm, "title")
    rec["container"] = one_c(norm, "container")
    rec["year"] = one_c(norm, "year")
    rec["volume"] = one_c(norm, "volume")
    rec["issue"] = one_c(norm, "issue")
    rec["pages"] = one_c(norm, "pages")
    rec["doi"] = one_c(norm, "doi")
    rec["url"] = one_c(norm, "url")
    rec["abstract"] = one_c(norm, "abstract")
    rec["publisher"] = one_c(norm, "publisher")
    rec["keywords"] = many_c(norm, "keywords")
    au = many_c(norm, "authors")
    rec["authors"] = au
    t = (one_c(norm, "type") or "").lower()
    if "journal" in t or "期刊" in t:
        rec["type"] = "article-journal"
    elif "dissertation" in t or "学位" in t or "thesis" in t:
        rec["type"] = "thesis"
    elif "conference" in t or "会议" in t:
        rec["type"] = "paper-conference"
    elif "book" in t or "图书" in t:
        rec["type"] = "book"
    else:
        rec["type"] = "article-journal"
    # CNKI 常见"中文题名 + 英文题名"双行；英文标题在 abstract 之前偶见
    if has_cjk(rec["title"]):
        cand = _find_english_title(norm)
        if cand:
            rec["title_alt"] = cand
    rec["source_ids"] = [f"cnki#{rec['title'][:24] or 'notitle'}"]
    finalize_record(rec)
    if not rec["title"] and not rec["authors"]:
        return None
    return rec


def one_c(d, k):
    v = d.get(k) or []
    return v[0] if v else ""


def many_c(d, k):
    out = []
    for v in d.get(k) or []:
        out.extend([x.strip() for x in re.split(r"[;；]", v) if x.strip()])
    return out


def _find_english_title(norm):
    for key in ("_other", "title_alt", "title"):
        for v in norm.get(key) or []:
            if v and not has_cjk(v) and len(re.findall(r"[A-Za-z]{3,}", v)) >= 2:
                return v
    return ""


# --------------------------------------------------------------------------- #
# CSV / TSV
# --------------------------------------------------------------------------- #

CSV_ALIASES = {
    "title": ("title", "题名", "篇名", "ti", "name"),
    "authors": ("author", "authors", "作者", "au"),
    "container": ("journal", "source", "container", "刊名", "文献来源", "venue"),
    "year": ("year", "年", "date", "py"),
    "volume": ("volume", "vol", "卷", "vl"),
    "issue": ("issue", "number", "期", "is"),
    "pages": ("pages", "page", "页码", "sp"),
    "doi": ("doi", "do"),
    "url": ("url", "link", "ur"),
    "abstract": ("abstract", "摘要", "ab"),
    "keywords": ("keywords", "keyword", "关键词", "kw"),
    "type": ("type", "类型", "genre"),
}


def parse_csv(text, delim=","):
    meta = {"format": "csv" if delim == "," else "tsv", "entries": 0,
            "dropped": [], "notes": []}
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    except Exception as exc:
        meta["error"] = str(exc)
        return [], meta
    if not rows:
        meta["notes"].append("empty-table")
        return [], meta
    header = [collapse_ws(h).lower() for h in rows[0]]
    colmap = {}
    for idx, h in enumerate(header):
        for canon, aliases in CSV_ALIASES.items():
            if h in aliases:
                colmap[canon] = idx
                break
    if "title" not in colmap:
        meta["error"] = "no-title-column"
        meta["notes"].append(f"header={header[:12]}")
        return [], meta
    records = []
    for r in rows[1:]:
        if not any(x.strip() for x in r):
            continue
        d = {}
        for canon, idx in colmap.items():
            d[canon] = r[idx].strip() if idx < len(r) else ""
        rec = blank_record()
        rec["raw"] = d
        rec["title"] = d.get("title", "")
        rec["container"] = d.get("container", "")
        rec["year"] = d.get("year") or None
        rec["volume"] = d.get("volume", "")
        rec["issue"] = d.get("issue", "")
        rec["pages"] = d.get("pages", "")
        rec["doi"] = d.get("doi", "")
        rec["url"] = d.get("url", "")
        rec["abstract"] = d.get("abstract", "")
        rec["keywords"] = [x.strip() for x in re.split(r"[;,；]", d.get("keywords", "")) if x.strip()]
        au = d.get("authors", "")
        rec["authors"] = [x.strip() for x in re.split(r"[;；]|\band\b", au) if x.strip()]
        tt = (d.get("type") or "").lower()
        rec["type"] = {"journal": "article-journal", "article": "article-journal",
                       "book": "book", "conference": "paper-conference",
                       "thesis": "thesis", "report": "report"}.get(tt, "article-journal")
        rec["source_ids"] = [f"csv#{meta['entries'] + 1}"]
        finalize_record(rec)
        meta["entries"] += 1
        if not rec["title"] and not rec["authors"]:
            meta["dropped"].append({"index": meta["entries"], "reason": "empty-row"})
            continue
        records.append(rec)
    return records, meta


# --------------------------------------------------------------------------- #
# 已排版文献表：反向解析（GB/T 7714 / APA / IEEE / Vancouver）
# --------------------------------------------------------------------------- #

GBT_LINE_RE = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[.)、])\s*(.+)$")
GBT_CODE_RE = re.compile(r"\[([A-Z]{1,2})(?:/OL)?\]")


def parse_formatted_gbt(text):
    """把 GB/T 7714 顺序编码制的参考文献表反向解析成记录。"""
    meta = {"format": "formatted-gbt", "entries": 0, "dropped": [], "notes": []}
    # 先按行切，处理条目内的换行续行
    lines = [l.rstrip() for l in text.splitlines()]
    blocks, cur, curnum = [], None, None
    for line in lines:
        m = GBT_LINE_RE.match(line)
        if m:
            if cur is not None:
                blocks.append((curnum, " ".join(cur)))
            curnum = int(m.group(1) or m.group(2))
            cur = [m.group(3).strip()]
        elif cur is not None and line.strip():
            # 续行：判断是否是新条目（缩进丢失时）
            if GBT_LINE_RE.match(line):
                continue
            cur.append(line.strip())
    if cur is not None:
        blocks.append((curnum, " ".join(cur)))

    records = []
    for num, body in blocks:
        rec = _parse_gbt_entry(body, num)
        meta["entries"] += 1
        if rec is None:
            meta["dropped"].append({"number": num, "text": body[:120], "reason": "unparsed"})
            continue
        records.append(rec)
    return records, meta


GBT_CODE_TO_TYPE = {
    "J": "article-journal", "M": "book", "C": "paper-conference", "D": "thesis",
    "R": "report", "S": "standard", "P": "patent", "N": "article-newspaper",
    "A": "manuscript", "Z": "other", "DS": "dataset", "DB": "dataset",
    "EB": "webpage", "CP": "software", "G": "other",
}
GBT_JOURNAL_TYPES = ("article-journal", "article-magazine", "article-newspaper")
RE_EDITION = re.compile(
    r"^(?:第\s*)?([0-9]+|[一二三四五六七八九十]+)\s*版\s*[.．]?\s*"
    r"|^([0-9]+)\s*(?:st|nd|rd|th)?\s*ed(?:ition)?\.?\s*", re.I)
YEAR_RE = re.compile(r"^(1[5-9]\d{2}|20\d{2}|21\d{2})[a-z]?$")


def _extract_ids(after, rec):
    """从尾部抽出 DOI / URL，返回剩下的部分。"""
    m = re.search(r"(?:DOI|doi)\s*[:：]\s*(\S+?)\.?\s*$", after)
    if m:
        rec["doi"] = m.group(1).rstrip(".")
        after = after[:m.start()]
    m = re.search(r"https?://(?:dx\.)?doi\.org/(\S+?)\.?\s*$", after)
    if m:
        if not rec.get("doi"):
            rec["doi"] = m.group(1).rstrip(".")
        after = after[:m.start()]
    m = re.search(r"(https?://\S+?)\.?\s*$", after)
    if m:
        rec["url"] = m.group(1).rstrip(".")
        after = after[:m.start()]
    return after


def _split_first_seg(s):
    """切出第一个顶层逗号前的段（括号内的逗号不算）。"""
    s = (s or "").strip()
    if not s:
        return None
    depth = 0
    for i, ch in enumerate(s):
        if ch in "([（":
            depth += 1
        elif ch in ")]）":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            return s[:i].strip(), s[i + 1:].strip()
    return s, ""


def _parse_gbt_entry(body, num):
    """反向解析单条 GB/T 7714 著录。按文献类型走不同字段布局。"""
    raw = collapse_ws(body)
    if not raw:
        return None
    code_m = GBT_CODE_RE.search(raw)
    code = code_m.group(1) if code_m else ""
    rec = blank_record()
    rec["raw"] = {"gbt_text": raw, "number": num}
    rec["keys"] = [str(num)] if num is not None else []
    rec["source_ids"] = [f"gbt#{num if num is not None else 'noid'}"]
    typ = GBT_CODE_TO_TYPE.get(code, "other")
    rec["type"] = typ

    before = raw[:code_m.start()].strip() if code_m else raw
    after = raw[code_m.end():].strip() if code_m else ""
    au_part, title = _split_authors_title(before)
    rec["authors"] = _split_gbt_authors(au_part)
    rec["title"] = clean_punct_tail(title)

    after = _extract_ids(after, rec).strip(" .")

    if typ == "paper-conference":
        # 作者. 题名[C]//论文集名. 出版地: 出版者, 年: 页
        m = re.match(r"^//\s*([^.]{1,240}?)(?:\s*[.．]\s*(.*))?$", after)
        if m:
            rec["container"] = clean_punct_tail(m.group(1))
            after = (m.group(2) or "").strip()
    elif typ in GBT_JOURNAL_TYPES:
        seg = _split_first_seg(after)
        if seg:
            cand, rest = seg
            if cand and not YEAR_RE.fullmatch(cand.strip()):
                rec["container"] = clean_punct_tail(cand)
                after = rest

    _fill_gbt_tail(rec, after, typ)
    finalize_record(rec)
    if not rec["title"] and not rec["authors"]:
        return None
    # 文献表解析的"像不像一条文献"闸门：编号列表（如"1. 先看……"）会被行首正则误抓，
    # 必须靠文献特征挡掉，否则会把正文说明当成条目（导致 C10 失败与假条目）。
    if not _looks_bibliographic(rec, raw):
        return None
    rec["parse_confidence"] = _gbt_confidence(rec)
    return rec


def _looks_bibliographic(rec, raw):
    """有类型标识码 / 有年份 / 有作者+出处 —— 三者之一才算文献条目。"""
    if GBT_CODE_RE.search(raw or ""):
        return True
    if rec.get("year"):
        return True
    if rec.get("authors") and (rec.get("container") or rec.get("publisher")):
        return True
    if rec.get("doi") or rec.get("url"):
        return True
    return False


def _fill_gbt_tail(rec, tail, typ):
    """按类型填 year / volume / issue / pages（期刊类）或 版本/出版地/出版者/年（专著类）。"""
    tail = (tail or "").strip(" .")
    if not tail:
        return

    if typ in GBT_JOURNAL_TYPES or typ in ("paper-conference", "preprint"):
        segs = [s.strip() for s in tail.split(",") if s.strip()]
        year_idx = None
        for i, s in enumerate(segs):
            if YEAR_RE.fullmatch(s):
                year_idx = i
                rec["year"] = int(re.match(r"\d{4}", s).group(0))
                break
        if year_idx is not None:
            rest = ", ".join(segs[year_idx + 1:])
            if rest:
                rec.update(_parse_vol_iss_pages(rest))
            else:
                rec.update(_parse_vol_iss_pages(segs[year_idx]))
        else:
            rec.update(_parse_vol_iss_pages(tail))
        return

    # 专著/学位论文/报告/标准：版本. 出版地: 出版者, 年[: 页]
    m = RE_EDITION.match(tail)
    if m:
        rec["edition"] = (m.group(1) or m.group(2) or "").strip()
        tail = tail[m.end():].strip(" .")
    segs = [s.strip() for s in tail.split(",") if s.strip()]
    main = segs[0] if segs else ""
    pm = re.match(r"^([^:：]{1,30})[:：]\s*(.+)$", main)
    if pm:
        rec["place"] = clean_punct_tail(pm.group(1))
        rec["publisher"] = clean_punct_tail(pm.group(2))
    elif main and not YEAR_RE.fullmatch(main):
        rec["publisher"] = clean_punct_tail(main)
    for s in segs[1:]:
        s = s.strip()
        if YEAR_RE.fullmatch(s):
            rec["year"] = int(re.match(r"\d{4}", s).group(0))
        elif re.fullmatch(r"\d{1,6}(?:\s*[-\u2013]\s*\d{1,6})?", s):
            rec["pages"] = norm_pages(s)
    if not rec.get("year"):
        ym = re.search(r"((?:1[5-9]|20)\d{2})", main)
        if ym:
            rec["year"] = int(ym.group(1))


def _split_authors_title(before):
    """在 "作者. 题名" 里找出分界。作者串通常是"姓 首字母"或"姓, 名"列表。"""
    before = before.strip()
    if not before:
        return "", ""
    # 英文作者串：SMITH J, JONES A B. Title  （姓 + 至多三个首字母）
    m = re.match(r"^((?:[A-Z][A-Za-z\u00c0-\u024f'\-]+(?:\s+[A-Z]{1,3})*)(?:\s*,\s*"
                 r"(?:[A-Z][A-Za-z\u00c0-\u024f'\-]+(?:\s+[A-Z]{1,3})*))*(?:,\s*(?:et al\.?|等))?)\.\s*(.+)$",
                 before)
    if m:
        return m.group(1), m.group(2)
    # 中文作者：张三, 李四. 题名
    m = re.match(r"^((?:[\u4e00-\u9fff·]{2,8})(?:\s*,\s*[\u4e00-\u9fff·]{2,8})*(?:,\s*(?:等|et al\.?))?)\.\s*(.+)$",
                 before)
    if m:
        return m.group(1), m.group(2)
    # 兜底：第一个 ". " 切分
    idx = before.find(". ")
    if idx > 0:
        cand = before[:idx]
        if len(cand) <= 160:
            return cand, before[idx + 2:]
    idx = before.find("．")
    if idx > 0:
        return before[:idx], before[idx + 1:]
    return "", before


def _split_gbt_authors(s):
    s = (s or "").strip()
    if not s:
        return []
    s = re.sub(r",?\s*(?:et al\.?|等)\s*$", "", s)
    parts = [p.strip() for p in re.split(r"\s*,\s*", s) if p.strip()]
    out = []
    for p in parts:
        if has_cjk(p):
            out.append(p)
        else:
            # "SMITH J" -> family=SMITH given=J ; "SMITH J A" -> family SMITH given J A
            toks = p.split()
            if len(toks) >= 2:
                fam = toks[0]
                given = " ".join(toks[1:])
                out.append({"family": fam.title() if fam.isupper() else fam,
                            "given": given, "literal": "", "raw": p})
            else:
                out.append({"family": p, "given": "", "literal": "", "raw": p})
    return out


def _parse_vol_iss_pages(s):
    """从 "43(5): 45-67" / "43: 45-67" / "12, 45-67" 提取卷期页。"""
    out = {"volume": "", "issue": "", "pages": ""}
    if not s:
        return out
    s = nfkc(s)
    m = re.search(r"(\d{1,5})\s*(?:\(([\dA-Za-z\-\u2013/]+)\))?\s*:\s*([A-Za-z]?\d[\w\-\u2013.]*(?:\s*[-–]\s*[A-Za-z]?\d[\w]*)?)", s)
    if m:
        out["volume"] = m.group(1)
        out["issue"] = m.group(2) or ""
        out["pages"] = norm_pages(m.group(3))
        return out
    m = re.search(r"(\d{1,5})\s*\(([\dA-Za-z\-\u2013/]+)\)", s)
    if m:
        out["volume"] = m.group(1)
        out["issue"] = m.group(2)
        pm = re.search(r":\s*([\w\-\u2013.]+)", s)
        if pm:
            out["pages"] = norm_pages(pm.group(1))
        return out
    pm = re.search(r"\b([A-Za-z]?\d{1,6}\s*[-–]\s*[A-Za-z]?\d{1,6}|e\d{3,7})\b", s)
    if pm:
        out["pages"] = norm_pages(pm.group(1))
    vm = re.search(r"\b(\d{1,5})\b", s)
    if vm and not re.fullmatch(r"1[5-9]\d{2}|20\d{2}|21\d{2}", vm.group(1)):
        out["volume"] = vm.group(1)
    return out


def _gbt_confidence(rec):
    score = 0
    if rec.get("title"):
        score += 2
    if rec.get("authors"):
        score += 2
    if rec.get("year"):
        score += 2
    if rec.get("container"):
        score += 2
    if rec.get("pages"):
        score += 2
    return round(score / 10.0, 2)


def parse_reference_list(text):
    """自动判定已排版文献表的风格并反向解析。"""
    head = "\n".join(text.splitlines()[:40])
    style = None
    if re.search(r"^\s*\[\d{1,3}\]\s*\S+\s*\[[A-Z]{1,2}\]", text, re.M):
        style = "gbt7714-2015"
    elif re.search(r"^\s*\d{1,3}\.\s+[A-Z][a-z]+.*\b\d{4}\b", text, re.M) and "(20" in text:
        style = "vancouver"
    elif re.search(r"^\s*\[\d{1,3}\]\s*[A-Z]\.\s", text, re.M):
        style = "ieee"
    elif re.search(r"\((?:1[89]\d{2}|20\d{2})\)\.\s", text):
        style = "apa-7"
    elif re.search(r"^\s*\[\d{1,3}\]", text, re.M):
        style = "gbt7714-2015"

    if style in (None, "gbt7714-2015", "ieee", "vancouver"):
        recs, meta = parse_formatted_gbt(text)
        meta["detected_style"] = style or "gbt7714-2015"
        meta["parser"] = "formatted-numbered"
        return recs, meta
    recs, meta = _parse_formatted_author_year(text, style)
    return recs, meta


def _parse_formatted_author_year(text, style):
    meta = {"format": "formatted-author-year", "detected_style": style,
            "entries": 0, "dropped": [], "parser": "formatted-author-year", "notes": []}
    blocks = re.split(r"\n\s*\n", text)
    records = []
    for b in blocks:
        t = collapse_ws(b)
        if len(t) < 12:
            continue
        rec = blank_record()
        rec["raw"] = {"text": t}
        m = re.match(r"^(.{2,180}?)\((\d{4})\)\.\s*(.+)$", t)
        if m:
            rec["authors"] = _split_gbt_authors(m.group(1).strip(" ."))
            rec["year"] = m.group(2)
            rest = m.group(3)
        else:
            rec["year"] = (re.search(r"\b(1[89]\d{2}|20\d{2})\b", t) or [None, None])[1] if re.search(r"\b(1[89]\d{2}|20\d{2})\b", t) else None
            rest = t
        tm = re.split(r"(?<=[.?!])\s+", rest)
        rec["title"] = clean_punct_tail(tm[0]) if tm else rest
        if len(tm) > 1:
            rec["container"] = clean_punct_tail(re.split(r"[,.]", tm[1])[0])
        dm = re.search(r"(10\.\d{4,9}/\S+)", t)
        if dm:
            rec["doi"] = dm.group(1).rstrip(".")
        rec["type"] = "article-journal"
        rec["source_ids"] = [f"ay#{len(records) + 1}"]
        finalize_record(rec)
        meta["entries"] += 1
        if rec["title"]:
            records.append(rec)
        else:
            meta["dropped"].append({"text": t[:100], "reason": "no-title"})
    return records, meta


# --------------------------------------------------------------------------- #
# 统一加载入口
# --------------------------------------------------------------------------- #

def load_library_file(path):
    """加载一个文献库文件，返回 (records, meta)。"""
    text, enc, notes = read_text_any(path)
    fmt = sniff_format(path, text)
    meta = {"path": path, "size": os.path.getsize(path), "encoding": enc,
            "encoding_notes": notes, "sniffed": fmt}
    try:
        if fmt == "bibtex":
            recs, m = parse_bibtex(text)
        elif fmt == "ris":
            recs, m = parse_ris(text)
        elif fmt == "csljson":
            recs, m = parse_csljson(text)
        elif fmt == "endnote":
            recs, m = parse_endnote(text)
        elif fmt in ("cnki-field", "cnki-refworks"):
            recs, m = parse_cnki(text)
        elif fmt == "csv":
            recs, m = parse_csv(text, ",")
        elif fmt == "tsv":
            recs, m = parse_csv(text, "\t")
        elif fmt == "formatted-gbt":
            recs, m = parse_formatted_gbt(text)
        else:
            recs, m = parse_reference_list(text)
            if not recs:
                m["notes"] = m.get("notes", []) + ["fallback-reference-list-failed"]
    except Exception as exc:  # 解析器内部的意外也不能让整个流程崩
        meta["error"] = f"{type(exc).__name__}: {exc}"
        return [], meta
    meta.update(m)
    meta["format"] = m.get("format", fmt)
    for i, r in enumerate(recs):
        r["id"] = f"rec{i + 1:04d}"
        for j, sid in enumerate(r.get("source_ids") or []):
            r["source_ids"][j] = f"{os.path.basename(path)}:{sid}"
        if not r["source_ids"]:
            r["source_ids"] = [f"{os.path.basename(path)}#row{i + 1}"]
        r["_file"] = os.path.basename(path)
    return recs, meta


# --------------------------------------------------------------------------- #
# 稿件读取：md / txt / tex / html / docx
# --------------------------------------------------------------------------- #

class Manuscript:
    """稿件容器：保留原文全文，记录每次改写，保证"除标记外不改字"。"""

    def __init__(self, text, path="", fmt="txt"):
        self.original = text
        self.text = text
        self.path = path
        self.fmt = fmt
        self.ops = []          # [{"op","before","after","offset","reason"}]
        self.meta = {}

    def apply(self, edits):
        """edits: [(start, end, replacement, reason)] —— 从后往前应用，保证偏移不串。"""
        if not edits:
            return 0
        ordered = sorted(edits, key=lambda e: (e[0], e[1]), reverse=True)
        buf = self.text
        applied = 0
        last_start = None
        for start, end, repl, reason in ordered:
            if start is None or end is None:
                continue
            if last_start is not None and end > last_start:
                self.ops.append({"op": "skipped-overlap", "before": buf[start:end],
                                 "after": repl, "offset": start, "reason": reason})
                continue
            before = buf[start:end]
            buf = buf[:start] + repl + buf[end:]
            self.ops.append({"op": "replace", "before": before, "after": repl,
                             "offset": start, "reason": reason})
            last_start = start
            applied += 1
        self.text = buf
        return applied

    def changed(self):
        return self.text != self.original

    def diff_summary(self):
        return {
            "changed": self.changed(),
            "original_chars": len(self.original),
            "final_chars": len(self.text),
            "ops": len(self.ops),
            "ops_applied": sum(1 for o in self.ops if o["op"] == "replace"),
            "ops_skipped": sum(1 for o in self.ops if o["op"] != "replace"),
            "sha256_original": _sha(self.original),
            "sha256_final": _sha(self.text),
        }


def _sha(s):
    import hashlib
    return hashlib.sha256((s or "").encode("utf-8")).hexdigest()


def read_manuscript(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        return _read_docx(path)
    if ext == ".pdf":
        return _read_pdf(path)
    text, enc, notes = read_text_any(path)
    fmt = {".md": "md", ".markdown": "md", ".tex": "tex", ".latex": "tex",
           ".html": "html", ".htm": "html", ".txt": "txt"}.get(ext, "txt")
    ms = Manuscript(text, path, fmt)
    ms.meta = {"encoding": enc, "encoding_notes": notes, "kind": "plaintext",
               "paragraphs": len([p for p in re.split(r"\n\s*\n", text) if p.strip()])}
    return ms


def _read_pdf(path):
    """PDF 稿件：按页抽文字，页间空行分段；无后端/无文字层时如实报错不编造。"""
    ms = Manuscript("", path, "pdf")
    try:
        from docio import read_pdf
        text, meta = read_pdf(path)
    except Exception as exc:
        ms.meta = {"kind": "pdf", "error": f"{type(exc).__name__}: {exc}"}
        return ms
    if not text.strip():
        ms.meta = {"kind": "pdf", "error": meta.get("error") or "no_text_layer",
                   "pdf_backend": meta.get("backend"), "pages": meta.get("pages")}
        return ms
    # 页码注释，方便下游定位（与 md 的段落锚点语义一致）
    ms = Manuscript(text, path, "pdf")
    ms.meta = {"kind": "pdf", "pdf_backend": meta.get("backend"),
               "pages": meta.get("pages"), "error": None,
               "paragraphs": len([p for p in re.split(r"\n\s*\n", text) if p.strip()])}
    return ms


def _read_docx(path):
    """纯标准库读 docx：保留段落、上标/下标、域、脚注；丢弃已删除修订。"""
    notes = []
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if "word/document.xml" not in names:
                ms = Manuscript("", path, "docx")
                ms.meta = {"error": "no_document_xml", "kind": "docx"}
                return ms
            doc = ET.fromstring(z.read("word/document.xml"))
            footnotes = {}
            if "word/footnotes.xml" in names:
                try:
                    fns = ET.fromstring(z.read("word/footnotes.xml"))
                    for fn in fns.iter(W_NS + "footnote"):
                        fid = fn.get(W_NS + "id")
                        footnotes[fid] = _para_text_list(fn)
                except Exception as exc:
                    notes.append(f"footnotes_unreadable:{exc}")
    except zipfile.BadZipFile:
        ms = Manuscript("", path, "docx")
        ms.meta = {"error": "bad_zip", "kind": "docx"}
        return ms
    except Exception as exc:
        ms = Manuscript("", path, "docx")
        ms.meta = {"error": f"{type(exc).__name__}: {exc}", "kind": "docx"}
        return ms

    paras = []
    for p in doc.iter(W_NS + "p"):
        paras.append(_para_text(p))
    text = "\n\n".join(x for x in paras if x != "\u0000")
    ms = Manuscript(text, path, "docx")
    ms.meta = {"kind": "docx", "paragraphs": len(paras), "footnotes": footnotes,
               "notes": notes, "superscripts_preserved": True}
    return ms


_DELETED = "\u0000"  # 标记"本段落在修订中被删除"的哨兵


def _run_is_super(run):
    rpr = run.find(W_NS + "rPr")
    if rpr is None:
        return False
    va = rpr.find(W_NS + "vertAlign")
    if va is None:
        return False
    return (va.get(W_NS + "val") or "").lower() in ("superscript", "super")


def _run_is_sub(run):
    rpr = run.find(W_NS + "rPr")
    if rpr is None:
        return False
    va = rpr.find(W_NS + "vertAlign")
    if va is None:
        return False
    return (va.get(W_NS + "val") or "").lower() == "subscript"


def _para_text(p):
    """提取段落文本。

    - 上标 run 包成 ^[...]^，下标包成 _[...]_，供引用标记识别与保真回写使用
    - 修订删除（w:del）里的文字不取，修订插入（w:ins）正常取（取的是当前稿面）
    - 域代码 w:instrText 丢弃，域结果正常取
    """
    out = []
    del_runs = set()
    for d in p.iter(W_NS + "del"):
        for r in d.iter(W_NS + "r"):
            del_runs.add(id(r))

    def walk(node, deleted=False):
        for child in list(node):
            tag = child.tag
            if tag == W_NS + "del":
                walk(child, True)
                continue
            if tag == W_NS + "ins":
                walk(child, deleted)
                continue
            if tag == W_NS + "r":
                run_deleted = deleted or id(child) in del_runs
                buf = []
                for sub in child:
                    if sub.tag == W_NS + "t":
                        buf.append(sub.text or "")
                    elif sub.tag == W_NS + "tab":
                        buf.append("\t")
                    elif sub.tag == W_NS + "br":
                        buf.append("\n")
                    elif sub.tag == W_NS + "instrText":
                        continue  # 域代码不取
                    elif sub.tag == W_NS + "fldChar":
                        continue
                text = "".join(buf)
                if not text:
                    continue
                if run_deleted:
                    continue
                if _run_is_super(child) and text.strip():
                    out.append("^[" + text + "]^")
                elif _run_is_sub(child) and text.strip():
                    out.append("_[" + text + "]_")
                else:
                    out.append(text)
                continue
            walk(child, deleted)

    walk(p, False)
    return "".join(out)


def _para_text_list(node):
    return [_para_text(p) for p in node.iter(W_NS + "p")]


# --------------------------------------------------------------------------- #
# 文档类型判别：这个文件是"稿件"还是"文献库"
# --------------------------------------------------------------------------- #

LIB_EXTS = {".bib", ".bibtex", ".ris", ".enw", ".csljson"}
DOC_EXTS = {".docx", ".pdf"}


def classify_material(path, text=None):
    ext = os.path.splitext(path)[1].lower()
    if ext in LIB_EXTS:
        return "library"
    if ext in DOC_EXTS:
        return "manuscript"
    if text is None:
        try:
            text = read_text_any(path)[0]
        except Exception:
            return "unknown"
    fmt = sniff_format(path, text)
    if fmt in ("bibtex", "ris", "endnote", "csljson", "cnki-field", "cnki-refworks",
               "csv", "tsv"):
        # CSV 可能是文献库，也可能不是——看有没有 title 列
        if fmt in ("csv", "tsv"):
            head = text.splitlines()[0].lower() if text.splitlines() else ""
            if any(k in head for k in ("title", "题名", "篇名")):
                return "library"
            return "unknown"
        return "library"
    if fmt in ("formatted-gbt",):
        # 纯文献表没有正文特征
        if re.search(r"\n\s*\n", text) and len(text) > 800 and not re.search(r"^\s*#", text, re.M):
            return "reference-list"
        return "reference-list"
    # 有正文特征 -> 稿件
    if re.search(r"(?:^|\n)\s*#|\\section|\\cite|\[\d+\]|参考文献|References", text[:6000]):
        return "manuscript"
    return "unknown"
