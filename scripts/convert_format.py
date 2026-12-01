#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""convert_format.py — 跨格式导出与样式渲染。

输入方向（解析）在 cite_parse.py；本模块负责**输出方向**：

  BibTeX / RIS / CSL-JSON / EndNote(.enw) / CNKI(RefWorks) / 纯文献表(GB/T 等)

以及"字段保留核验"：转换前后逐字段比对 DOI/卷/期/页/年/题名，
任何字段丢失都进 `field_report.lost`，不允许静默丢字段。
"""
from __future__ import annotations

import json
import re

from cite_lib import (GBT_CODES, NUMBERED_STYLES, STYLE_ALIASES, finalize_record,
                      first_author_family, make_reference_entry, norm_title,
                      render_reference)

BIB_TYPE_OF = {
    "article-journal": "article", "article-magazine": "article",
    "article-newspaper": "article", "paper-conference": "inproceedings",
    "book": "book", "chapter": "incollection", "thesis": "phdthesis",
    "report": "techreport", "standard": "standard", "patent": "patent",
    "dataset": "misc", "webpage": "misc", "preprint": "article",
    "software": "misc", "manuscript": "unpublished", "other": "misc",
}

RIS_TYPE_OF = {
    "article-journal": "JOUR", "article-magazine": "MGZN", "article-newspaper": "NEWS",
    "paper-conference": "CPAPER", "book": "BOOK", "chapter": "CHAP",
    "thesis": "THES", "report": "RPRT", "standard": "STAND", "patent": "PAT",
    "dataset": "DATA", "webpage": "ELEC", "preprint": "JOUR",
    "software": "COMP", "manuscript": "UNPB", "other": "GEN",
}

ENW_TYPE_OF = {
    "article-journal": "Journal Article", "article-magazine": "Magazine Article",
    "article-newspaper": "Newspaper Article", "paper-conference": "Conference Paper",
    "book": "Book", "chapter": "Book Section", "thesis": "Thesis",
    "report": "Report", "standard": "Standard", "patent": "Patent",
    "dataset": "Dataset", "webpage": "Web Page", "preprint": "Journal Article",
    "software": "Generic", "manuscript": "Generic", "other": "Generic",
}


def _bib_escape(s):
    if not s:
        return ""
    s = str(s).replace("\\", "\\\\").replace("&", "\\&").replace("%", "\\%")
    s = s.replace("$", "\\$").replace("#", "\\#").replace("_", "\\_")
    return s


def _bib_key(rec, used):
    # LaTeX 正文与导出库必须共用原 BibTeX 键；只有缺失或冲突时才生成新键。
    original = next((str(k).strip() for k in (rec.get("keys") or []) if str(k).strip()), "")
    fam = (first_author_family(rec) or "anon").replace(" ", "")
    yr = rec.get("year") or "nd"
    base = re.sub(r"\s+", "", original) if original else f"{fam}{yr}"
    k, i = base, 1
    while k in used:
        i += 1
        k = f"{base}{chr(96 + i)}"
    used.add(k)
    return k


def to_bibtex(records, key_map=None):
    used = set()
    out = []
    key_map = key_map if key_map is not None else {}
    for rec in records:
        rec = finalize_record(dict(rec))
        key = key_map.get(rec.get("id"))
        if not key:
            key = _bib_key(rec, used)
        else:
            used.add(key)
        etype = BIB_TYPE_OF.get(rec.get("type"), "misc")
        fields = []
        names = [a.get("raw") or (f"{a.get('family')}, {a.get('given')}".strip(", "))
                 for a in (rec.get("authors") or [])]
        names = [n for n in names if n]
        if names:
            fields.append(("author", " and ".join(names)))
        if rec.get("title"):
            fields.append(("title", "{" + rec["title"] + "}"))
        if rec.get("container"):
            fname = "booktitle" if etype in ("inproceedings", "incollection") else "journal"
            fields.append((fname, rec["container"]))
        if rec.get("year"):
            fields.append(("year", str(rec["year"])))
        if rec.get("volume"):
            fields.append(("volume", rec["volume"]))
        if rec.get("issue"):
            fields.append(("number", rec["issue"]))
        if rec.get("pages"):
            fields.append(("pages", rec["pages"].replace("-", "--")))
        if rec.get("doi"):
            fields.append(("doi", rec["doi"]))
        if rec.get("url"):
            fields.append(("url", rec["url"]))
        if rec.get("publisher"):
            fields.append(("publisher", rec["publisher"]))
        if rec.get("place"):
            fields.append(("address", rec["place"]))
        if rec.get("edition"):
            fields.append(("edition", rec["edition"]))
        if rec.get("arxiv"):
            fields.append(("eprint", rec["arxiv"]))
            fields.append(("archiveprefix", "arXiv"))
        if rec.get("keywords"):
            fields.append(("keywords", ", ".join(rec["keywords"])))
        if rec.get("abstract"):
            fields.append(("abstract", "{" + rec["abstract"][:2000] + "}"))
        body = ",\n  ".join(f"{k} = {{{_bib_escape(v)}}}" for k, v in fields)
        out.append(f"@{etype}{{{key},\n  {body}\n}}")
    return "\n\n".join(out) + "\n"


def to_ris(records):
    out = []
    for rec in records:
        rec = finalize_record(dict(rec))
        lines = [f"TY  - {RIS_TYPE_OF.get(rec.get('type'), 'GEN')}"]
        for a in (rec.get("authors") or []):
            nm = a.get("raw") or f"{a.get('family')}, {a.get('given')}".strip(", ")
            if nm:
                lines.append(f"AU  - {nm}")
        if rec.get("title"):
            lines.append(f"TI  - {rec['title']}")
        if rec.get("container"):
            lines.append(f"JO  - {rec['container']}")
        if rec.get("year"):
            lines.append(f"PY  - {rec['year']}")
        if rec.get("volume"):
            lines.append(f"VL  - {rec['volume']}")
        if rec.get("issue"):
            lines.append(f"IS  - {rec['issue']}")
        pages = rec.get("pages") or ""
        if pages:
            if "-" in pages:
                sp, _, ep = pages.partition("-")
                lines.append(f"SP  - {sp}")
                if ep:
                    lines.append(f"EP  - {ep}")
            else:
                lines.append(f"SP  - {pages}")
        if rec.get("doi"):
            lines.append(f"DO  - {rec['doi']}")
        if rec.get("url"):
            lines.append(f"UR  - {rec['url']}")
        if rec.get("publisher"):
            lines.append(f"PB  - {rec['publisher']}")
        if rec.get("place"):
            lines.append(f"CY  - {rec['place']}")
        for k in (rec.get("keywords") or []):
            lines.append(f"KW  - {k}")
        if rec.get("abstract"):
            lines.append(f"AB  - {rec['abstract'][:2000]}")
        lines.append("ER  - ")
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def to_csljson(records):
    items = []
    for rec in records:
        rec = finalize_record(dict(rec))
        it = {"id": rec.get("id"), "type": rec.get("type") or "other"}
        if rec.get("title"):
            it["title"] = rec["title"]
        if rec.get("title_alt"):
            it["title-short"] = rec["title_alt"]
        au = []
        for a in (rec.get("authors") or []):
            if a.get("language_hint") == "zh" or not a.get("given"):
                au.append({"literal": a.get("raw") or a.get("family") or ""})
            else:
                au.append({"family": a.get("family") or "", "given": a.get("given") or ""})
        au = [x for x in au if any(x.values())]
        if au:
            it["author"] = au
        if rec.get("container"):
            it["container-title"] = rec["container"]
        if rec.get("year"):
            it["issued"] = {"date-parts": [[int(rec["year"])]]}
        for k_src, k_dst in (("volume", "volume"), ("issue", "issue"), ("pages", "page")):
            if rec.get(k_src):
                it[k_dst] = rec[k_src]
        if rec.get("doi"):
            it["DOI"] = rec["doi"]
        if rec.get("url"):
            it["URL"] = rec["url"]
        if rec.get("publisher"):
            it["publisher"] = rec["publisher"]
        if rec.get("place"):
            it["publisher-place"] = rec["place"]
        if rec.get("edition"):
            it["edition"] = rec["edition"]
        if rec.get("isbn"):
            it["ISBN"] = rec["isbn"]
        if rec.get("abstract"):
            it["abstract"] = rec["abstract"]
        if rec.get("keywords"):
            it["keyword"] = "; ".join(rec["keywords"])
        notes = []
        if rec.get("arxiv"):
            notes.append(f"arXiv: {rec['arxiv']}")
        if rec.get("title_alt"):
            notes.append(f"original-title: {rec['title_alt']}")
        if notes:
            it["note"] = "; ".join(notes)
        items.append(it)
    return json.dumps(items, ensure_ascii=False, indent=1)


def to_endnote(records):
    out = []
    for rec in records:
        rec = finalize_record(dict(rec))
        lines = [f"%0 {ENW_TYPE_OF.get(rec.get('type'), 'Generic')}"]
        for a in (rec.get("authors") or []):
            nm = a.get("raw") or f"{a.get('family')}, {a.get('given')}".strip(", ")
            if nm:
                lines.append(f"%A {nm}")
        for tag, key in (("%T", "title"), ("%J", "container"), ("%D", "year"),
                         ("%V", "volume"), ("%N", "issue"), ("%P", "pages"),
                         ("%R", "doi"), ("%U", "url"), ("%I", "publisher"),
                         ("%C", "place")):
            if rec.get(key):
                lines.append(f"{tag} {rec[key]}")
        for k in (rec.get("keywords") or []):
            lines.append(f"%K {k}")
        if rec.get("abstract"):
            lines.append(f"%X {rec['abstract'][:2000]}")
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def to_cnki_refworks(records):
    out = []
    for rec in records:
        rec = finalize_record(dict(rec))
        lines = [f"RT {ENW_TYPE_OF.get(rec.get('type'), 'Generic')}"]
        for a in (rec.get("authors") or []):
            nm = re.sub(r"\s+", "", a.get("raw") or a.get("family") or "")
            if nm:
                lines.append(f"A1 {nm};")
        for tag, key in (("T1", "title"), ("JF", "container"), ("YR", "year"),
                         ("VO", "volume"), ("IS", "issue"), ("OP", "pages"),
                         ("DO", "doi"), ("UR", "url"), ("PB", "publisher")):
            if rec.get(key):
                lines.append(f"{tag} {rec[key]}")
        if rec.get("keywords"):
            lines.append("K1 " + ";".join(rec["keywords"]) + ";")
        if rec.get("abstract"):
            lines.append(f"AB {rec['abstract'][:2000]}")
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def to_reference_list(records, style, numbers=None, fmt="plain"):
    style = STYLE_ALIASES.get(str(style).lower().strip(), style)
    lines = []
    for i, rec in enumerate(records, 1):
        num = None
        if numbers:
            num = numbers.get(rec.get("id"))
        elif style in NUMBERED_STYLES:
            num = i
        lines.append(make_reference_entry(rec, style, num, fmt=fmt))
    return "\n".join(lines) + "\n"


WRITERS = {
    "bibtex": to_bibtex, "ris": to_ris, "csljson": to_csljson,
    "endnote": to_endnote, "cnki": to_cnki_refworks,
}


FORMAT_EXT = {"bibtex": ".bib", "ris": ".ris", "csljson": ".json",
              "endnote": ".enw", "cnki": ".txt", "txt": ".txt", "markdown": ".md"}


# --------------------------------------------------------------------------- #
# 字段保留核验
# --------------------------------------------------------------------------- #

PROTECTED = ("title", "year", "doi", "volume", "issue", "pages", "container", "arxiv")


def field_preservation(before_records, after_records):
    """比对"转换前后"的关键字段是否都还在（按 DOI 或归一标题配对）。"""
    def key(r):
        return r.get("doi") or norm_title(r.get("title"))

    after_by_key = {key(r): r for r in after_records}
    lost, checked, kept = [], 0, 0
    for b in before_records:
        k = key(b)
        if not k:
            continue
        a = after_by_key.get(k)
        checked += 1
        if not a:
            lost.append({"record": b.get("id"), "field": "*", "reason": "record-missing"})
            continue
        for f in PROTECTED:
            bv, av = b.get(f), a.get(f)
            if bv and not av:
                lost.append({"record": b.get("id"), "field": f,
                             "before": bv, "after": av})
            elif bv and av:
                kept += 1
    return {
        "records_checked": checked,
        "fields_kept": kept,
        "lost": lost,
        "ok": not lost,
    }


def convert_text(records, target):
    """把记录导出成目标格式文本。target: bibtex|ris|csljson|endnote|cnki|<style>。"""
    t = str(target).lower().strip()
    if t in WRITERS:
        return WRITERS[t](records), t
    style = STYLE_ALIASES.get(t, t)
    return to_reference_list(records, style), style


# --------------------------------------------------------------------------- #
# 映射表 / 改动日志的表格化输出
# --------------------------------------------------------------------------- #

def mapping_table_csv(plan, records):
    rec_by_id = {r["id"]: r for r in records}
    rows = ["old_number,new_number,record_id,title,year,doi,changed"]
    for e in plan.get("entries") or []:
        r = rec_by_id.get(e["record_id"]) or {}
        olds = e.get("old_numbers") or []
        old_s = "|".join(str(x) for x in olds) if olds else ""
        changed = "yes" if (not olds) or any(int(x) != e["number"] for x in olds) else "no"
        rows.append(",".join([
            _csv(old_s), str(e["number"]), e["record_id"],
            _csv(r.get("title", "")), _csv(str(r.get("year") or "")),
            _csv(r.get("doi") or ""), changed,
        ]))
    return "\n".join(rows) + "\n"


def change_log_csv(ops):
    rows = ["seq,op,offset,before,after,reason"]
    for i, o in enumerate(ops, 1):
        rows.append(",".join([
            str(i), o.get("op", ""), str(o.get("offset", "")),
            _csv(o.get("before", "")), _csv(o.get("after", "")),
            _csv(o.get("reason", "")),
        ]))
    return "\n".join(rows) + "\n"


def _csv(s):
    s = "" if s is None else str(s)
    if any(ch in s for ch in ',"\n'):
        return '"' + s.replace('"', '""') + '"'
    return s
