#!/usr/bin/env python3
"""cite_ledger.py — 参考文献条目结构化 + 正文引用点绑定 + 引用审计（库 + 单篇 CLI）。

被 ingest.py 调用；也可单独对一份 paper.json 跑。

做什么（全部确定性，不调用模型、不联网）：
  1. 把 parse_paper.py 切出的参考文献原文串解析成结构化条目：
     authors / year / title / venue / type / doi / arxiv / url，缺就 null 并记进 missing。
  2. 扫描正文引用点（numeric `[12]`、`[3,5]`、`[2-4]`；BibTeX `\\cite{a,b}`；
     author-year `(Smith et al., 2017)`），解析到 ref key，记录它在哪一段、哪一页。
  3. 引用审计：dangling / uncited / order / duplicates / year_conflict / missing_fields / style。

不做的事：不联网核验 DOI/arXiv（只查格式）；解析不出的字段留 null，不按常见作者名猜；
     unresolved 的引用点如实记录，不静默丢弃。

用法：python3 cite_ledger.py --work /app/work
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re

import rwlib as L

DOI_RE = re.compile(r"(?<![\w/])10\.\d{4,9}/[^\s\"'<>]+", re.I)
ARXIV_RE = re.compile(r"(?:arXiv[:/\s]*|abs/|CoRR,?\s*abs/)(\d{4}\.\d{4,5})(v\d+)?", re.I)
URL_RE = re.compile(r"https?://[^\s<>\"'）)\]}，。；]+")
GB_TYPE_RE = re.compile(r"\[(J|C|M|D|R|N|P|S|Z|EB/OL|DB/OL|A|G)\]")
GB_TYPE_MAP = {"J": "journal", "C": "conference", "M": "book", "D": "thesis",
               "R": "report", "N": "newspaper", "P": "patent", "S": "standard",
               "Z": "other", "EB/OL": "web", "DB/OL": "web", "A": "book_chapter",
               "G": "other"}
DOI_TAIL = ".,;:，。；：、)]}>'\"”’"

VENUE_HINT = re.compile(
    r"proceedings|proc\.|conference|symposium|workshop|journal|transactions|"
    r"letters|annals|arxiv|corr|preprint|springer|elsevier|ieee|acm|"
    r"advances in|neural information|machine learning|学报|杂志|期刊|出版社|会议", re.I)
PREPRINT_HINT = re.compile(r"arxiv|corr\b|preprint|biorxiv|medrxiv|ssrn|tech\.?\s*rep", re.I)
CONF_HINT = re.compile(r"proceedings|proc\.|conference|symposium|workshop|"
                       r"in\s+advances\s+in|meeting of", re.I)
JOURNAL_HINT = re.compile(r"journal|transactions|letters|review|annals|"
                          r"vol\.?\s*\d+|\(\d+\)|pp\.?\s*\d+", re.I)
PAGE_YEAR_TAIL = re.compile(r"\b(19|20)\d{2}\b")

# 作者段里合法的小写连接词
NAME_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "da", "di",
                  "du", "la", "le", "bin", "al", "el", "dos", "das", "ter",
                  "ten", "and", "und", "y", "e", "zu", "vom"}

# 明显不是作者段的开头（版式/出版项）
VENUE_HEAD_RE = re.compile(
    r"^(In\b|In:|Proceedings\b|Proc\.|Advances\b|Journal\b|Transactions\b|"
    r"arXiv\b|CoRR\b|Preprint\b|Technical\b|Department\b|University\b|"
    r"IEEE\b|ACM\b|Springer\b|Elsevier\b|Wiley\b|MIT\b|Vol\.|vol\.|pp\.|"
    r"Conference\b|Symposium\b|Workshop\b|Annual\b|"
    r"第.{0,4}届|中国|学报|出版社)", re.I)

# 题名后面粘上的出版项（参考文献里 ". arXiv preprint" 常被切进题名）
TAIL_VENUE_SPLIT = re.compile(
    r"\.\s+(?=(?:arXiv|CoRR|In\s+[A-Z0-9]|Proceedings|Proc\.|Journal|Transactions|"
    r"IEEE|ACM|Advances|Neural|Conference|Symposium|Workshop|Preprint|Technical|"
    r"Department|University|Nature|Science|Cell|bioRxiv|medRxiv|vol\.|pp\.|"
    r"Springer|Elsevier|Wiley|MIT\s+Press|第.{0,4}届))")
BARE_NUM_RE = re.compile(r"^\d{1,4}$|^[ivxlcdm]{1,6}$", re.I)


# ------------------------------------------------------------- 引用风格（正文）
def scan_callouts(paper, refs_by_idx, refs_by_key, refs_ay):
    """扫正文引用点。返回 callout 列表（带 pid / 字符偏移 / 解析结果）。"""
    out = []
    for p in (paper.get("paragraphs") or []):
        if p.get("kind") not in ("body", "caption", "footnote"):
            continue
        text = p.get("text") or ""
        if not text:
            continue
        pid, page = p.get("pid"), p.get("page")
        seen_span = []

        def push(m, mode, keys, unresolved, surface):
            if any(a <= m.start() < b for a, b in seen_span):
                return
            seen_span.append((m.start(), m.end()))
            out.append({"cid": None, "pid": pid, "page": page,
                        "start": m.start(), "end": m.end(),
                        "surface": L.norm_ws(surface), "mode": mode,
                        "keys": [k for k in keys if k],
                        "unresolved": [u for u in unresolved if u]})

        for m in L.CITE_TEX_RE.finditer(text):
            keys, unres = [], []
            for raw in m.group(1).split(","):
                k = raw.strip()
                if not k:
                    continue
                r = refs_by_key.get(k.lower())
                (keys.append(r["key"]) if r else unres.append(k))
            push(m, "tex", keys, unres, m.group(0))

        for m in L.CITE_NUM_RE.finditer(text):
            keys, unres = [], []
            for part in re.split(r"[,;]", m.group(1)):
                part = part.strip()
                if not part:
                    continue
                rng = re.match(r"^(\d+)\s*[-\u2013\u2014]\s*(\d+)$", part)
                if rng:
                    a, b = int(rng.group(1)), int(rng.group(2))
                    if 0 < b - a <= 60:
                        for i in range(a, b + 1):
                            r = refs_by_idx.get(i)
                            (keys.append(r["key"]) if r else unres.append(f"[{i}]"))
                        continue
                    unres.append(part)
                    continue
                if part.isdigit():
                    r = refs_by_idx.get(int(part))
                    (keys.append(r["key"]) if r else unres.append(f"[{part}]"))
                else:
                    unres.append(part)
            push(m, "numeric", keys, unres, m.group(0))

        for m in L.CITE_AY_RE.finditer(text):
            inner = m.group(1)
            if not re.search(r"\b(19|20)\d{2}\b", inner):
                continue
            keys, unres = [], []
            for chunk in inner.split(";"):
                chunk = chunk.strip()
                if not chunk:
                    continue
                ym = re.search(r"\b((?:19|20)\d{2})[a-z]?\b", chunk)
                year = int(ym.group(1)) if ym else None
                fam = re.split(r"\s*(?:et al\.?|and|&|,)\s*", chunk)[0].strip()
                fam = re.sub(r"[^A-Za-z\u4e00-\u9fff'\-]", "", fam)
                hit = None
                for r in refs_ay.get((fam.lower(), year), []):
                    hit = r
                    break
                if not hit and year:
                    for r in refs_by_key.values():
                        if r.get("year") == year and \
                                (r.get("first_family") or "").lower() == fam.lower():
                            hit = r
                            break
                (keys.append(hit["key"]) if hit else unres.append(chunk))
            if keys or unres:
                push(m, "author_year", keys, unres, m.group(0))

        # 4) 裸作者-年（不带括号）：事实底稿常见「Shazeer et al., 2017」。
        #    只有能解析到已有条目时才认，否则宁可不标（避免把普通短语当引用）。
        for m in L.CITE_BARE_AY_RE.finditer(text):
            fam = m.group(1).strip()
            year = int(m.group(2))
            hit = None
            for r in refs_ay.get((fam.lower(), year), []):
                hit = r
                break
            if not hit:
                for r in refs_by_key.values():
                    if r.get("year") == year and \
                            (r.get("first_family") or "").lower() == fam.lower():
                        hit = r
                        break
            if hit:
                push(m, "author_year_bare", [hit["key"]], [], m.group(0))
    out.sort(key=lambda c: (c["pid"] or "", c["start"]))
    for i, c in enumerate(out, 1):
        c["cid"] = f"C{i:04d}"
    return out


# ------------------------------------------------------------- 参考文献结构化
def split_ref_segments(raw):
    """按句点切段，保护首字母缩写/小数/URL；`?`/`!` 也算段末；丢掉纯页码残段。"""
    s = L.norm_ws(raw)
    # PDF 常见 "Graves.Generating" / "networks.arXiv" 粘连：字母.字母 → 补空格。
    # 参考文献是条目不是散文，这样补不会破坏语义（J.K. → J. K. 无害）。
    s = re.sub(r"(?<=[A-Za-z])\.(?=[A-Za-z])", ". ", s)
    segs, start, i, n = [], 0, 0, len(s)
    while i < n:
        ch = s[i]
        if ch not in ".?!":
            i += 1
            continue
        prev = s[i - 1] if i else ""
        nxt = s[i + 1] if i + 1 < n else ""
        if ch == ".":
            if prev.isdigit() and nxt.isdigit():
                i += 1
                continue
            if prev.isalpha():
                m = re.search(r"([A-Za-z][A-Za-z.]*)$", s[:i])
                tok = (m.group(1) if m else "").lower().rstrip(".")
                # "et al." 在参考文献里是作者表结尾，是合法切点
                et_al = bool(re.search(r"\bet\s+al$", s[:i], re.I))
                if not et_al and (tok in L.SENT_ABBREV
                                  or (len(tok) == 1 and tok.isalpha())):
                    i += 1
                    continue
        if i + 1 >= n:
            break
        if not nxt.isspace():
            i += 1
            continue
        j = i + 1
        while j < n and s[j].isspace():
            j += 1
        if j >= n:
            break
        c = s[j]
        # 句点后允许小写开头的"出版项首词"（arXiv / CoRR / preprint），
        # 否则 "…neural networks.arXiv preprint…" 会把 arXiv 并进题名
        venue_tail = re.match(r"(?:arXiv|CoRR|bioRxiv|medRxiv|preprint|"
                              r"In\s+(?:the|this|Proceedings|Proc)\b)", s[j:], re.I)
        if c.isupper() or c.isdigit() or L.CJK_RE.match(c) or c in "([\"“" or venue_tail:
            seg = s[start:j].strip().rstrip(".")
            if seg and not BARE_NUM_RE.match(seg):
                segs.append(seg)
            start = j
            i = j
            continue
        i += 1
    tail = s[start:].strip().rstrip(".")
    if tail and not BARE_NUM_RE.match(tail):
        segs.append(tail)
    return segs


AUTHOR_SPLIT_RE = re.compile(r"\s*(?:,|;| and |&|\bund\b)\s*", re.I)


def parse_authors(seg):
    """从作者段取人名列表；不是人名列表就返回空。"""
    if not seg:
        return [], ""
    s = L.norm_ws(seg)
    s = re.sub(r",?\s*\bet\s+al\.?", "", s, flags=re.I).strip()
    parts = [p.strip() for p in AUTHOR_SPLIT_RE.split(s) if p.strip()]
    names = []
    for p in parts:
        p = re.sub(r"[*∗†‡§¶#0-9⁰¹²³⁴⁵⁶⁷⁸⁹\u2217]+$", "", p).strip()
        p = re.sub(r"^[*∗†‡§¶#\u2217\s]+", "", p).strip()
        if not p or len(p) > 60:
            continue
        if L.CJK_RE.search(p):
            if 2 <= len(p) <= 12:
                names.append({"family": p, "given": ""})
            continue
        toks = [t for t in p.replace(".", ". ").split() if t]
        if not toks or len(toks) > 5:
            continue
        fam, giv = (toks[0], "") if len(toks) == 1 else (toks[-1], " ".join(toks[:-1]))
        fam = fam.strip(",")
        # Unicode 姓氏（Çaglar / Jürgen / Łukasz / 姓氏里的重音字母）也要认
        if not re.fullmatch(r"[^\W\d_][\w'\-]{1,}", fam, re.U) or not fam[0].isupper():
            continue
        if fam.lower() in L.DEFAULT_STOPWORDS:
            continue
        names.append({"family": fam, "given": L.norm_ws(giv)})
    return (names or []), (L.norm_ws(seg) if names else "")


def looks_like_author_segment(seg):
    """判作者段：本质是「所有实词都大写开头的人名列表」。

    比"含逗号就是作者"稳：标题 'Fast and accurate ... parsing' 被小写实词否掉，
    'In Proceedings of NAACL' 被版式开头否掉，'Ofir Press and Lior Wolf' 能通过。
    """
    s = L.norm_ws(seg)
    if not s or len(s) > 400:
        return False
    if VENUE_HEAD_RE.match(s):
        return False
    words = re.findall(r"[^\W\d_][\w'\u2019\-]*", s, re.U)
    if L.CJK_RE.search(s) and not words:
        return 2 <= len(s) <= 60
    if not words or len(words) > 24:
        return False
    if any(len(w) >= 3 and w[0].islower() and w.lower() not in NAME_PARTICLES
           for w in words):
        return False
    if re.search(r"\b(19|20)\d{2}\b", s):
        return False
    names, _ = parse_authors(s)
    return bool(names)


def classify_type(venue, title, raw):
    blob = f"{venue or ''} {title or ''} {raw or ''}"
    if PREPRINT_HINT.search(blob):
        return "preprint"
    if CONF_HINT.search(blob):
        return "conference"
    if re.search(r"ph\.?d\.?\s+(thesis|dissertation)|dissertation|学位论文", blob, re.I):
        return "thesis"
    if JOURNAL_HINT.search(blob):
        return "journal"
    if re.search(r"\bpress\b|\bpublisher\b|springer|elsevier|wiley|出版社", blob, re.I):
        return "book"
    return "unknown"


def parse_ref_item(raw, idx, anchor_pid=None, anchor_page=None):
    raw = L.norm_ws(raw)
    rec = {"key": f"R{idx:02d}", "idx": idx, "raw": raw,
           "anchor_pid": anchor_pid, "anchor_page": anchor_page,
           "authors": [], "authors_raw": "", "first_family": "",
           "n_authors": 0, "et_al": bool(re.search(r"\bet\s+al\.?", raw, re.I)),
           "year": None, "year_source": None, "title": None, "venue": None,
           "type": "unknown", "doi": None, "arxiv": None, "arxiv_version": None,
           "url": None, "gb_type": None, "missing": [], "confidence": 0.0,
           "is_self": False}

    m = DOI_RE.search(raw)
    if m:
        rec["doi"] = m.group(0).rstrip(DOI_TAIL)
    m = ARXIV_RE.search(raw)
    if m:
        rec["arxiv"] = m.group(1)
        rec["arxiv_version"] = (m.group(2) or "").lstrip("v") or None
    m = URL_RE.search(raw)
    if m:
        rec["url"] = m.group(0).rstrip(DOI_TAIL)
    gbm = GB_TYPE_RE.search(raw)
    if gbm:
        rec["gb_type"] = gbm.group(1)
        rec["type"] = GB_TYPE_MAP.get(gbm.group(1), "unknown")

    segs = split_ref_segments(raw) or [raw]

    ai = 0
    names, araw = parse_authors(segs[0]) if looks_like_author_segment(segs[0]) else ([], "")
    if names:
        rec["authors"], rec["authors_raw"], ai = names, araw, 1
        if ai < len(segs) and looks_like_author_segment(segs[ai]) and len(segs[ai]) < 80:
            more, mraw = parse_authors(segs[ai])
            if more:
                rec["authors"] += more
                rec["authors_raw"] = (araw + ", " + mraw).strip(", ")
                ai += 1
    rec["n_authors"] = len(rec["authors"])
    rec["first_family"] = rec["authors"][0]["family"] if rec["authors"] else ""

    years = []
    for seg in segs[ai:]:
        for y in PAGE_YEAR_TAIL.finditer(seg):
            years.append(int(y.group(0)))
    if years:
        rec["year"], rec["year_source"] = years[-1], "venue_segment"
    else:
        ys = L.year_in(raw)
        if ys:
            rec["year"], rec["year_source"] = ys[-1], "anywhere"

    title_i = None
    for k in range(ai, len(segs)):
        seg = segs[k]
        if not seg:
            continue
        if VENUE_HEAD_RE.match(seg) and k > ai:
            break
        if len(seg) >= 8:
            title_i = k
            break
    if title_i is not None:
        t = segs[title_i].strip().rstrip(".")
        tail_venue = []
        m = TAIL_VENUE_SPLIT.search(t)
        if m:
            tail_venue.append(t[m.end():].strip())
            t = t[:m.start()].strip()
        rec["title"] = t
        venue_parts = list(tail_venue) + [s for i, s in enumerate(segs) if i > title_i]
        if venue_parts:
            rec["venue"] = L.norm_ws(" ; ".join(venue_parts))[:300]
    else:
        rec["title"] = segs[0].strip().rstrip(".")[:300]
        if len(segs) > 1:
            rec["venue"] = L.norm_ws(" ; ".join(segs[1:]))[:300]

    if rec["type"] == "unknown":
        rec["type"] = classify_type(rec["venue"], rec["title"], raw)

    missing = [f for f in ("authors", "year", "title", "venue")
               if not rec.get(f if f != "authors" else "authors")]
    rec["missing"] = missing
    score = 1.0 - (0.25 if "authors" in missing else 0) - (0.25 if "year" in missing else 0) \
        - (0.2 if "title" in missing else 0) - (0.1 if "venue" in missing else 0)
    rec["confidence"] = round(max(0.0, min(1.0, score)), 2)
    return rec


def norm_title(t):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (t or "").lower())


def build_refs(paper):
    ref = paper.get("references") or {}
    ref_paras = [p for p in (paper.get("paragraphs") or [])
                 if p.get("sid") == ref.get("sid")]
    out = []
    for it in (ref.get("items") or []):
        idx = int(it.get("idx") or len(out) + 1)
        head = L.norm_ws(it.get("text") or "")[:40]
        pid, page = ref.get("sid"), None
        for p in ref_paras:
            if head and head[:24] in L.norm_ws(p.get("text") or ""):
                pid, page = p.get("pid"), p.get("page")
                break
        if page is None and ref_paras:
            page, pid = ref_paras[0].get("page"), pid or ref_paras[0].get("pid")
        out.append(parse_ref_item(it.get("text") or "", idx, pid, page))
    return out


def refs_author_year_index(refs):
    idx = {}
    for r in refs:
        fam = (r.get("first_family") or "").lower()
        if fam and r.get("year"):
            idx.setdefault((fam, r["year"]), []).append(r)
    return idx


def audit(refs, callouts, style, style_counts):
    by_key = {r["key"]: r for r in refs}
    used = {}
    for c in callouts:
        for k in c["keys"]:
            used.setdefault(k, []).append(c["cid"])
    uncited = [r["key"] for r in refs if r["key"] not in used]
    dangling = [{"cid": c["cid"], "pid": c["pid"], "page": c["page"],
                 "surface": c["surface"], "unresolved": c["unresolved"]}
                for c in callouts if c["unresolved"]]
    order = []
    for c in callouts:
        if c["mode"] != "numeric":
            continue
        for k in c["keys"]:
            if k not in order:
                order.append(k)
    order_idx = [by_key[k]["idx"] for k in order if k in by_key]
    order_ok = order_idx == sorted(order_idx)
    order_violations = []
    if not order_ok:
        for pos, idx in enumerate(order_idx):
            if pos + 1 != idx:
                order_violations.append({"position": pos + 1, "ref_idx": idx,
                                         "note": "数字引用首次出现顺序与条目编号不一致"})
                break
    seen, dups = {}, []
    for r in refs:
        nt = norm_title(r.get("title"))
        dk = ("doi:" + r["doi"].lower()) if r.get("doi") else \
             ("t:" + nt if len(nt) > 12 else None)
        if not dk:
            continue
        if dk in seen:
            dups.append({"keys": [seen[dk], r["key"]], "by": dk.split(":")[0]})
        else:
            seen[dk] = r["key"]
    year_conflicts = []
    for c in callouts:
        if c["mode"] != "author_year":
            continue
        ym = re.search(r"\b((?:19|20)\d{2})\b", c["surface"])
        if not ym:
            continue
        for k in c["keys"]:
            r = by_key.get(k)
            if r and r.get("year") and r["year"] != int(ym.group(1)):
                year_conflicts.append({"cid": c["cid"], "key": k,
                                       "callout_year": int(ym.group(1)),
                                       "ref_year": r["year"]})
    missing = {r["key"]: r["missing"] for r in refs
               if r["missing"] and r["key"] in used}
    years = [r["year"] for r in refs if r.get("year")]
    return {"style": style, "style_counts": style_counts,
            "n_refs": len(refs), "n_cited": len(used), "n_uncited": len(uncited),
            "uncited": uncited, "dangling": dangling, "n_dangling": len(dangling),
            "order_ok": order_ok, "order_violations": order_violations,
            "duplicates": dups, "year_conflicts": year_conflicts,
            "missing_fields": missing,
            "year_range": [min(years), max(years)] if years else [None, None],
            "type_counts": {t: sum(1 for r in refs if r["type"] == t)
                            for t in sorted({r["type"] for r in refs})},
            "used_by": used}


def write_csv(path, rows, fields):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: "" if r.get(k) is None else r.get(k) for k in fields})


def ledger_for_paper(paper, work, tag=""):
    """对一份 paper.json 做完整台账，落盘 refs/callouts/citations.csv/citation_audit.csv。"""
    refs = build_refs(paper)
    by_idx = {r["idx"]: r for r in refs}
    by_key = {r["key"].lower(): r for r in refs}
    ay = refs_author_year_index(refs)
    full = "\n".join((p.get("text") or "") for p in (paper.get("paragraphs") or []))
    style, counts = L.detect_citation_style(full, refs)
    callouts = scan_callouts(paper, by_idx, by_key, ay)
    report = audit(refs, callouts, style, counts)
    out = {"schema": L.SCHEMA_REF, "style": style, "style_counts": counts,
           "count": len(refs), "items": refs, "checks": report, "notes": []}
    if not refs:
        out["notes"].append("未解析出参考文献条目：可能无参考文献章节、条目为图片，"
                            "或编号不是 [n]/n.。引用覆盖无法评估。")
    if report["n_uncited"]:
        out["notes"].append(f"{report['n_uncited']} 条条目在正文中无引用点（uncited）"
                            f"：不得当作已引工作转述。")
    if report["n_dangling"]:
        out["notes"].append(f"{report['n_dangling']} 个引用点无法解析（dangling）"
                            f"：稿中原样保留或标 TODO，不猜指向。")
    if work:
        suf = ("_" + tag) if tag else ""
        L.save_json(os.path.join(work, f"refs{suf}.json"), out)
        L.save_json(os.path.join(work, f"callouts{suf}.json"),
                    {"schema": "intro-related-work/callouts/v1",
                     "count": len(callouts), "items": callouts})
        write_csv(os.path.join(work, f"citations{suf}.csv"),
                  [{"cid": c["cid"], "pid": c["pid"], "page": c["page"],
                    "mode": c["mode"], "surface": c["surface"],
                    "keys": ",".join(c["keys"]),
                    "unresolved": ",".join(c["unresolved"])} for c in callouts],
                  ["cid", "pid", "page", "mode", "surface", "keys", "unresolved"])
        write_csv(os.path.join(work, f"citation_audit{suf}.csv"),
                  [{"key": r["key"], "idx": r["idx"], "year": r["year"],
                    "type": r["type"], "first_family": r["first_family"],
                    "n_authors": r["n_authors"], "title": r["title"],
                    "venue": (r["venue"] or "")[:120], "doi": r["doi"],
                    "arxiv": r["arxiv"],
                    "cited_at": ",".join(report["used_by"].get(r["key"], [])) or "UNCITED",
                    "missing": ",".join(r["missing"]),
                    "confidence": r["confidence"]} for r in refs],
                  ["key", "idx", "year", "type", "first_family", "n_authors",
                   "title", "venue", "doi", "arxiv", "cited_at", "missing",
                   "confidence"])
    return out, callouts


def ledger_markdown(refs_out):
    r = refs_out["checks"]
    lines = ["# 引用台账（cite ledger）", "",
             f"- 引用风格：**{refs_out['style']}**（numeric={r['style_counts']['numeric']}"
             f" / tex={r['style_counts']['tex']} / author-year={r['style_counts']['author_year']}）",
             f"- 条目 {r['n_refs']}；被引 {r['n_cited']}；未被引 {r['n_uncited']}",
             f"- dangling（引了没条目）{r['n_dangling']}",
             f"- 数字编号首次出现顺序：{'一致' if r['order_ok'] else '不一致'}",
             f"- 重复条目 {len(r['duplicates'])}；年份冲突 {len(r['year_conflicts'])}",
             f"- 年份范围 {r['year_range'][0]}–{r['year_range'][1]}",
             f"- 类型分布 " + ", ".join(f"{k}:{v}" for k, v in r["type_counts"].items()), ""]
    if r["dangling"]:
        lines += ["## dangling", ""]
        for d in r["dangling"][:20]:
            lines.append(f"- `{d['surface']}` @ {d['pid']} p.{d['page']} → "
                         f"未解析 {d['unresolved']}")
        lines.append("")
    if r["uncited"]:
        lines += ["## uncited（有条目、正文未引）", "", "- " + ", ".join(r["uncited"][:40]), ""]
    if r["duplicates"]:
        lines += ["## 重复条目", ""]
        for d in r["duplicates"]:
            lines.append(f"- {d['keys']}（{d['by']}）")
        lines.append("")
    lines += ["## 条目", "", "| key | 年 | 类型 | 首作者 | 题名 | 被引于 | 缺字段 |",
              "|---|---|---|---|---|---|---|"]
    for it in refs_out["items"]:
        lines.append(f"| {it['key']} | {it['year'] or '—'} | {it['type']} | "
                     f"{it['first_family'] or '—'} | {L.short(it['title'], 70)} | "
                     f"{','.join(r['used_by'].get(it['key'], [])) or '**UNCITED**'} | "
                     f"{','.join(it['missing']) or '—'} |")
    return "\n".join(lines) + "\n"


def main(argv=None):
    L.reconfigure_stdio()
    ap = argparse.ArgumentParser(description="参考文献结构化 + 引用点绑定 + 引用审计")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args(argv)
    paper = L.load_json(os.path.join(args.work, "paper.json"))
    if not paper:
        L.log("缺少 paper.json；先跑 parse_paper.py", "cite")
        return 2
    out, callouts = ledger_for_paper(paper, args.work)
    L.save_text(os.path.join(args.work, "cite_ledger.md"), ledger_markdown(out))
    c = out["checks"]
    L.log(f"refs={out['count']} cited={c['n_cited']} uncited={c['n_uncited']} "
          f"dangling={c['n_dangling']} style={out['style']}", "cite")
    print(json.dumps({"status": "ok" if out["count"] else "partial",
                      "refs": out["count"], "cited": c["n_cited"],
                      "uncited": c["n_uncited"], "dangling": c["n_dangling"],
                      "callouts": len(callouts), "style": out["style"]},
                     ensure_ascii=False))
    return 0 if out["count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
