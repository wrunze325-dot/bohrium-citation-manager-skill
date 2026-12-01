#!/usr/bin/env python3
"""po_refs.py — 参考文献专用重抽：按「栏」而不是按「块」重建参考文献文本。

为什么需要它：
  版面内核（pdf_outline）把整页块按阅读顺序拼成段落，对**双栏参考文献**很容易把
  左右栏的条目交错拼进同一段（"…Learning long-term dependen- [29] V. Nair and …"），
  于是条目被切错、条目数少于正文引用的最大编号，表现为大量 dangling。
  参考文献区不是散文，几乎不需要"跨栏续段"，所以可以按栏独立抽取：
  每页按中缝分成左右两栏，栏内按 (y, x) 排序，右栏接在左栏之后。

不做什么：
  - 不做 OCR（无文字层时返回空，由调用方如实报告）；
  - 不做 OCR 之外的图像理解；
  - 不猜条目字段（字段解析仍在 cite_ledger.py）。

用法（库）：
  from po_refs import extract_references_from_pdf
  items, meta = extract_references_from_pdf(pdf_path, pages=[8, 9, 10, 11])
"""
from __future__ import annotations

import re

REF_HEAD_RE = re.compile(
    r"^\s*(?:\d+\.?\s*)?(references?|bibliography|works\s+cited|literature\s+cited|"
    r"参考文献)\s*$", re.I)
# 栏内拼接后标题常和别的块粘在一行，放宽一档（行首出现即可）
REF_HEAD_LOOSE = re.compile(
    r"(?:^|\n)\s*(?:\d{1,2}\.?\s*)?(references?|bibliography|works\s+cited|参考文献)\s*"
    r"(?:\n|$)", re.I)
MARK_RE = re.compile(r"\[(\d{1,3})\](?!\d)")
HYPH_ENDS = re.compile(r"([A-Za-z]{2,})-\s*\n\s*([a-z])")


def _open(pdf):
    try:
        import pymupdf as fitz
    except Exception:
        try:
            import fitz
        except Exception:
            return None
    try:
        return fitz.open(pdf)
    except Exception:
        return None


def _page_columns(page, split_ratio=0.5):
    """把一页的文字块按中缝分左右栏；返回 [(x0,y0,text)] 已按栏内顺序排好。"""
    W = page.rect.width
    try:
        blocks = page.get_text("blocks")
    except Exception:
        return []
    out = []
    for b in blocks:
        if len(b) < 5:
            continue
        x0, y0, x1, y1, txt = b[0], b[1], b[2], b[3], b[4]
        if not (txt or "").strip():
            continue
        out.append((x0, y0, x1, y1, txt.strip()))
    mid = W * split_ratio
    left = [b for b in out if (b[0] + b[2]) / 2.0 < mid]
    right = [b for b in out if (b[0] + b[2]) / 2.0 >= mid]
    left.sort(key=lambda b: (round(b[1], 1), b[0]))
    right.sort(key=lambda b: (round(b[1], 1), b[0]))
    return left + right


def _dehyphenate(text):
    """合并行末连字符断词：'dependen-\\nt' → 'dependent'（只在小写续行时合并）。"""
    prev = None
    while prev != text:
        prev = text
        text = HYPH_ENDS.sub(r"\1\2", text)
    return text


def _pages_text(doc, pages):
    chunks = []
    for pno in pages:
        if pno < 0 or pno >= doc.page_count:
            continue
        try:
            page = doc.load_page(pno)
        except Exception:
            continue
        for b in _page_columns(page):
            chunks.append(b[4])
    return "\n".join(chunks)


def _split_by_increasing_marker(text, start=1):
    """按编号严格递增切条目；允许跳号（缺 [28] 也继续找 [29]）。"""
    hits, want = [], start
    drop = 0
    for m in MARK_RE.finditer(text):
        n = int(m.group(1))
        if n < want:
            continue
        left = text[max(0, m.start() - 14):m.start()].rstrip()
        if left.endswith("(") or re.search(
                r"\b(see|cf|in|of|and|or|the|Table|Fig\.?)\s*$", left, re.I):
            continue                      # 正文里的引用写法，不是条目起点
        if n > want:
            drop += n - want              # 记录跳号，便于如实报告
        hits.append((m.start(), m.end(), n))
        want = n + 1
    if not hits:
        return [], 0
    items = []
    for i, (s, e, n) in enumerate(hits):
        end = hits[i + 1][0] if i + 1 < len(hits) else len(text)
        body = re.sub(r"\s+", " ", text[e:end]).strip()
        if body:
            items.append((n, body))
    return items, drop


def _cut_after_heading(text):
    """把参考文献正文之前的正文块切掉：取**最后一次**标题出现之后的部分。

    标题在栏内拼接后可能和页码/栏首块粘在一行，所以先用严格行匹配，
    再用宽松匹配（行首出现即可）兜底；都没有就原样返回。
    """
    cuts = [m.end() for m in REF_HEAD_RE.finditer(text)]
    if not cuts:
        cuts = [m.end() for m in REF_HEAD_LOOSE.finditer(text)]
    # 只接受位置靠前的标题（参考文献标题一定在正文条目之前）
    cuts = [c for c in cuts if c < max(2000, len(text) // 3)]
    if not cuts:
        return text, False
    return text[max(cuts):], True


def extract_references_from_pdf(pdf, pages, page_width_ratio=0.5):
    """从 PDF 指定页重建参考文献文本并按编号切条目。

    返回 (items, meta)：
      items = [{"idx": n, "text": "…"}]
      meta  = {"ok", "reason", "method", "chars", "marker_gaps", "pages",
               "heading_found"}
    """
    meta = {"ok": False, "reason": "", "pages": list(pages), "chars": 0,
            "marker_gaps": 0, "method": None, "heading_found": False}
    doc = _open(pdf)
    if doc is None:
        meta["reason"] = "no_pdf_backend"
        return [], meta
    try:
        text = _pages_text(doc, pages)
    finally:
        try:
            doc.close()
        except Exception:
            pass
    meta["chars"] = len(text)
    if not text.strip():
        meta["reason"] = "no_text_layer"
        return [], meta
    text = _dehyphenate(text)
    body, found = _cut_after_heading(text)
    meta["heading_found"] = found

    items, gaps = _split_by_increasing_marker(body, start=1)
    if len(items) < 2:
        nums = [int(x.group(1)) for x in MARK_RE.finditer(body)]
        if nums:
            items, gaps = _split_by_increasing_marker(body, start=min(nums))
    meta["marker_gaps"] = gaps
    if len(items) < 2:
        meta["reason"] = "no_marker"
        return [], meta
    meta["ok"] = True
    meta["method"] = "pdf_columns"
    return [{"idx": n, "text": t[:600]} for n, t in items], meta


def best_references(pdf, page_start, page_end):
    """在几个候选页范围里挑条目最多、跳号最少的那次重建。

    为什么要试多个范围：参考文献可能从上一页下半页开始，也可能因为
    章节切分把起始页判晚了；试窄范围可以避免把正文章节里的 [n] 当条目。
    """
    cands = []
    for back in (1, 0, 2):
        for ahead in (0, 1):
            p0 = max(0, int(page_start) - 1 - back)      # 1-based → 0-based
            p1 = int(page_end) + ahead
            rng = list(range(p0, p1 + 1))
            if rng not in cands:
                cands.append(rng)
    best = ([], {"ok": False, "reason": "no_candidate"})
    for rng in cands:
        items, meta = extract_references_from_pdf(pdf, rng)
        if not meta.get("ok"):
            continue
        score = (len(items), -int(meta.get("marker_gaps") or 0))
        cur = (len(best[0]), -int(best[1].get("marker_gaps") or 0))
        if score > cur:
            best = (items, meta)
    return best


if __name__ == "__main__":
    import json
    import sys
    pdf = sys.argv[1]
    pages = [int(x) for x in sys.argv[2].split(",")] if len(sys.argv) > 2 else [8, 9, 10, 11]
    items, meta = extract_references_from_pdf(pdf, pages)
    print(json.dumps(meta, ensure_ascii=False))
    for it in items:
        print(it["idx"], "::", it["text"][:150])
