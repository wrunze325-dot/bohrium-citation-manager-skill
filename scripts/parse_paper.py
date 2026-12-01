#!/usr/bin/env python3
"""parse_paper.py — 把 /input 里的论文材料解析成「可按章节回链」的结构化对象。

职责（全部确定性，不调用模型）：
  1. 发现输入：case.json / task.md / 论文文件（pdf、md、txt、html、docx），不做任何"按标签猜内容"。
  2. PDF：交给 pdf_outline.py（版面内核：字符→行→栏→阅读顺序→结构块），拿到带页码/bbox 的块。
  3. 章节树：优先用块自带 heading_level，再用编号/标题词表校正；过滤被误判成标题的正文行。
  4. 段落单元：稳定 pid（p001…）、所属章节、页码、bbox、字符区间；正文/摘要/图注分类型。
  5. 图表公式与参考文献：图 f1、表 t1、公式 e1、参考文献列表，各自带锚点。
  6. 产出：paper.json（机器用）、digest.md（省 token 的阅读地图）、full.md（全文分段，可读行区间）、
     anchors.csv（人工核对用）。

所有输出都写在 --out 目录；不写 /input，不联网，不编造内容。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile

SCHEMA = "intro-related-work/paper/v1"
HERE = os.path.dirname(os.path.abspath(__file__))

# 输出契约（本脚本写 paper.json）：
#   schema/status/status_reason/source{path,sha256,materials,backend,pages,kind,layout}
#   meta{title,authors,year,year_source,doi,doi_source,arxiv,arxiv_version,version_type,
#        url,copyright_year,venue,...}
#   sections/paragraphs/figures/tables/equations/references/uncertainties/next_actions
# 另写 digest.md / full.md / anchors.csv / parse_summary.json。
# 元数据只在原文/PDF 元数据里明确出现时给出；找不到就是 null + uncertainty，不猜。

# ---------------------------------------------------------------- 章节角色词表
ROLE_PATTERNS = [
    ("abstract", r"^abstract$|^summary$|^摘要$"),
    ("intro", r"^introduction$|^intro$|^引言$|^前言$|^绪论$"),
    ("related", r"^related\s+work|^background|^literature\s+review|^prior\s+work|^相关工作|^背景"),
    ("method", r"^method|^approach|^model|^architecture|^materials?\s+and\s+methods|"
               r"^experimental\s+(setup|design|procedure|section)|^proposed|^framework|"
               r"^data\s+and\s+method|^residual\s+learning|^deep\s+residual|^network\s+architect|"
               r"^implementation|^formulation|^problem\s+setup|^setup|"
               r"^方法|^模型|^实验设计|^材料与方法"),
    ("result", r"^result|^experiment|^evaluation|^findings|^analysis|^assessment|^benchmark|"
               r"^结果|^实验|^评估|^分析"),
    ("discussion", r"^discussion|^讨论"),
    ("conclusion", r"^conclusion|^concluding|^outlook|^结论|^总结"),
    ("limitation", r"^limitation|^局限"),
    ("references", r"^references?$|^bibliography$|^works\s+cited$|^参考文献$"),
    ("acknowledge", r"^acknowledg|^致谢"),
    ("appendix", r"^appendix|^supplement|^附录|^补充材料"),
]
ROLE_ORDER = ["abstract", "intro", "related", "method", "result", "discussion",
              "conclusion", "limitation", "references", "acknowledge", "appendix"]
CORE_ROLES = {"abstract", "intro", "method", "result", "discussion", "conclusion"}

# 被误判成标题的正文行特征
BAD_HEADING_END = (".", ",", ";", ":", "?", "!", "。", "，", "；", "：")
CAPTION_VERBS = ("summariz", "show", "compare", "report", "present", "give", "list",
                 "provid", "illustrat", "display", "depict", "说明", "给出", "列出")
CAPTION_RE = re.compile(
    r"^(?P<label>Figure|Fig\.?|FIGURE|Table|TABLE|Algorithm|Listing|Scheme|式|图|表)\s*"
    r"(?P<num>[0-9]+[A-Za-z]?|[IVXLC]+)\s*(?P<sep>[:：.\-–—|])?(?P<rest>.*)$", re.S)
SECTION_NUM_RE = re.compile(r"^(\d+(?:\.\d+){0,3})[\s\.]*(.*)$")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")

# ------------------------------------------------------------ 元数据正则（不猜）
DOI_RE = re.compile(r"(?<![\w/])10\.\d{4,9}/[^\s\"'<>]+", re.I)
ARXIV_ID_RE = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(v\d+)?", re.I)
ARXIV_URL_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/(\d{4}\.\d{4,5})(v\d+)?(?:\.pdf)?", re.I)
URL_RE = re.compile(r"https?://[^\s<>\"'）)\]}，。；]+")
COPYRIGHT_RE = re.compile(r"(?:©|\(c\)|copyright)\s*(?:©\s*)?(\d{4})", re.I)
VENUE_RE = re.compile(
    r"(?:Proceedings of|Journal of|Transactions of|Conference on|Symposium on|"
    r"Workshop on|Annals of)\s+[^.\n]{3,120}", re.I)
DOI_TAIL = ".,;:，。；：、)]}>'\"”’"

# 作者识别用的排除词：机构/公司/邮箱/文档结构词（命中即不当作人名）
AUTHOR_STOP_RE = re.compile(
    r"@|https?://|www\.|\.edu\b|\.com\b|"
    r"University|Universit|Institute|Institution|Department|Dept\b|Faculty|"
    r"Laborator|School|College|Academy|Hospital|Research|Inc\b|Ltd\b|Corporation|"
    r"Foundation|Group\b|Team\b|Google|Microsoft|Meta\b|Facebook|OpenAI|DeepMind|"
    r"Nvidia|IBM|Amazon|Apple|Baidu|Tencent|Alibaba|Huawei|"
    r"大学|学院|研究所|研究院|实验室|公司|集团|医院|"
    r"Abstract|Introduction|Keywords|arXiv|doi|DOI|http", re.I)
AUTHOR_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "da", "di",
                    "du", "la", "le", "bin", "al", "el", "dos", "das", "ter", "ten"}


def log(msg):
    sys.stderr.write(f"[parse] {msg}\n")


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def norm_ws(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


# ------------------------------------------------------------------ 输入发现
MATERIAL_EXT = {".pdf", ".md", ".markdown", ".txt", ".html", ".htm", ".docx", ".tex"}
SKIP_NAMES = {"case.json", "task.md", "resources.yaml", "readme.md", "output_contract.json"}


def discover_inputs(indir):
    """返回 case(dict), task_text, materials(list of abs path)。不依赖扩展名白名单猜内容。"""
    case = {}
    task_text = ""
    materials = []
    if not os.path.isdir(indir):
        return case, task_text, materials
    for root, dirs, files in os.walk(indir):
        dirs[:] = [d for d in dirs if not d.startswith((".", "__"))]
        for name in sorted(files):
            p = os.path.join(root, name)
            low = name.lower()
            if low == "case.json":
                try:
                    with open(p, encoding="utf-8") as fh:
                        obj = json.load(fh)
                    if isinstance(obj, dict):
                        # 多个 case.json 时合并（后者补前者缺的键）
                        for k, v in obj.items():
                            case.setdefault(k, v)
                    else:
                        case.setdefault("_input_warnings", []).append({
                            "kind": "invalid_case_shape",
                            "reason": "case.json 顶层不是对象；已忽略其字段并保留解析材料"})
                except Exception as exc:
                    case.setdefault("_input_warnings", []).append({
                        "kind": "case_json_unreadable",
                        "reason": f"case.json 读取失败：{type(exc).__name__}"})
                    log(f"case.json 读取失败: {exc!r}")
                continue
            if low == "task.md" and not task_text:
                try:
                    task_text = open(p, encoding="utf-8", errors="replace").read()
                except Exception:
                    task_text = ""
                continue
            if low in SKIP_NAMES or low.startswith("."):
                continue
            if os.path.splitext(low)[1] in MATERIAL_EXT:
                materials.append(p)
    # 也可能 case.json 里显式给了材料路径
    declared = set()
    for key in ("materials", "files", "papers", "pdf", "pdf_path", "source"):
        v = case.get(key)
        cands = v if isinstance(v, list) else ([v] if isinstance(v, str) else [])
        for c in cands:
            if not isinstance(c, str):
                continue
            q = c if os.path.isabs(c) else os.path.join(indir, c)
            if os.path.isfile(q):
                declared.add(os.path.abspath(q))
                if q not in materials:
                    materials.append(q)
    # 信息量排序：case.json 显式声明的优先，其次 pdf，再按体积从大到小
    materials.sort(key=lambda x: (0 if os.path.abspath(x) in declared else 1,
                                  0 if x.lower().endswith(".pdf") else 1,
                                  -os.path.getsize(x)))
    return case, task_text, materials


# ---------------------------------------------------------------- PDF → 块
def run_layout_kernel(pdf, outdir, max_pages=0, ocr="auto"):
    os.makedirs(outdir, exist_ok=True)
    cmd = [sys.executable, os.path.join(HERE, "pdf_outline.py"),
           "--pdf", pdf, "--out", outdir, "--json"]
    if max_pages:
        cmd += ["--max-pages", str(max_pages)]
    if ocr and ocr != "auto":
        cmd += ["--ocr", ocr]
    t0 = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=300)
    blocks_path = os.path.join(outdir, "blocks.json")
    if not os.path.isfile(blocks_path):
        raise RuntimeError(f"版面内核没有产出 blocks.json (rc={proc.returncode}) "
                           f"{proc.stderr[-400:]}")
    with open(blocks_path, encoding="utf-8") as fh:
        data = json.load(fh)
    data["_kernel"] = {"seconds": round(time.time() - t0, 2), "rc": proc.returncode,
                       "stderr_tail": (proc.stderr or "")[-600:]}
    return data


def docx_text(path):
    """离线抽取 .docx 正文（zipfile + XML 正则），不依赖 python-docx。

    失败返回空串，由调用方按「无正文」如实报告，不猜内容。
    """
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except Exception:
        return ""
    xml = re.sub(r"(?is)<w:p(?=[ >])", "\n<w:p ", xml)
    xml = re.sub(r"(?is)<w:tab[^>]*/>", "\t", xml)
    xml = re.sub(r"(?is)<w:br[^>]*/>", "\n", xml)
    # 保留单元格/行边界，避免表格文字粘成一句
    xml = re.sub(r"(?is)</w:tc>", "\t", xml)
    xml = re.sub(r"(?is)</w:tr>", "\n", xml)
    text = re.sub(r"(?is)<[^>]+>", "", xml)
    import html as _html
    return _html.unescape(text)


def blocks_from_text(path):
    """纯文本 / markdown / html / tex：切成块，标题按 markdown 或编号规则识别。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".docx":
        raw = docx_text(path)
    else:
        raw = open(path, encoding="utf-8", errors="replace").read()
    raw = raw.lstrip("\ufeff")
    if ext in (".html", ".htm"):
        raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        raw = re.sub(r"(?i)</(p|div|h[1-6]|li|tr)>", "\n\n", raw)
        raw = re.sub(r"(?s)<[^>]+>", " ", raw)
        raw = re.sub(r"[ \t]+", " ", raw)
    if ext == ".tex":
        raw = re.sub(r"(?m)^\s*%.*$", "", raw)
        raw = re.sub(r"\\(begin|end)\{[^}]*\}", "\n", raw)
        raw = re.sub(r"\\(sub)*section\*?\{([^}]*)\}", r"\n\n## \2\n\n", raw)
        raw = re.sub(r"\\[a-zA-Z]+\*?(\[[^\]]*\])?(\{[^{}]*\})?", " ", raw)
        raw = re.sub(r"[{}$]", "", raw)
    lines = raw.splitlines()
    blocks, order = [], 0
    buf = []

    def flush():
        nonlocal order, buf
        txt = norm_ws(" ".join(buf))
        buf = []
        if not txt:
            return
        blocks.append({"type": "body", "text": txt, "page": 1, "bbox": None,
                       "heading_level": None, "id": f"b{order:04d}", "order": order,
                       "confidence": 0.9, "source": "text-input"})
        order += 1

    for line in lines:
        s = line.rstrip()
        if not s.strip():
            flush()
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s.strip())
        if m:
            flush()
            lvl = len(m.group(1))
            # 文首的一级标题就是论文标题（text/markdown 输入没有版面 title 块）
            is_title = (lvl == 1 and not blocks and not buf)
            blocks.append({"type": "title" if is_title else "heading",
                           "text": norm_ws(m.group(2)), "page": 1,
                           "bbox": None, "heading_level": lvl, "id": f"b{order:04d}",
                           "order": order, "confidence": 0.85, "source": "text-input"})
            order += 1
            continue
        # 列表项各自成段：事实底稿/要点清单几乎全是 "- 事实" 行，
        # 若把它们连成一个块，句子会粘在一起（"- a。 - b。 - c。"）且锚点过大。
        if re.match(r"^\s*([-*+•·]|\d{1,2}[.)])\s+\S", s):
            flush()
            s = re.sub(r"^\s*([-*+•·]|\d{1,2}[.)])\s+", "", s)
            buf.append(s)
            flush()
            continue
        buf.append(s)
    flush()
    return {"schema": "paper-notes/kernel/v1", "blocks": blocks, "figures": [],
            "tables": [], "formulas": [], "uncertainties": [],
            "source": {"path": path, "pages": 1, "backend": "text", "meta": {}},
            "layout": {"columns": 1}, "status": "ok",
            "_kernel": {"seconds": 0.0, "rc": 0, "stderr_tail": ""}}


# --------------------------------------------------------------- 章节/标题
def clean_heading(text):
    t = norm_ws(text)
    t = re.sub(r"^(\d+(?:\.\d+){0,3})(?=[A-Z\u4e00-\u9fff(])", r"\1 ", t)
    return t


def heading_number(text):
    m = SECTION_NUM_RE.match(text)
    if m and m.group(1):
        return m.group(1), m.group(2).strip()
    return None, text


def looks_like_heading(text, size, body_size):
    t = norm_ws(text)
    if not t or len(t) > 90:
        return False
    if t.endswith(BAD_HEADING_END):
        return False
    words = t.split()
    if len(words) > 14:
        return False
    if t[:1].islower() and not re.match(r"^[a-z]+\s*$", t):
        return False
    num, rest = heading_number(t)
    if num and rest:
        return True
    low = t.lower().strip(" .:0123456789")
    for _, pat in ROLE_PATTERNS:
        if re.search(pat, low, re.I):
            return True
    if size and body_size and size >= body_size * 1.15 and len(t) <= 70:
        return True
    if t.isupper() and 2 <= len(words) <= 8:
        return True
    return False


def role_of(title):
    low = norm_ws(title).lower()
    low = re.sub(r"^\d+(\.\d+)*\s*", "", low).strip(" .:：")
    for role, pat in ROLE_PATTERNS:
        if re.search(pat, low, re.I):
            return role
    return "other"


def build_sections(blocks, body_size):
    """返回 (sections, block_section_index)。sections 按原文顺序。"""
    title_idx = None
    for i, b in enumerate(blocks):
        if b.get("type") == "title":
            title_idx = i
            break
    headings = []
    for i, b in enumerate(blocks):
        if i == title_idx:
            continue
        if b.get("type") not in ("heading", "title"):
            continue
        txt = clean_heading(b.get("text") or "")
        if not looks_like_heading(txt, b.get("size"), body_size):
            continue
        num, rest = heading_number(txt)
        if num:
            lvl = num.count(".") + 1
        else:
            lvl = b.get("heading_level") or 1
        headings.append({"index": i, "order": b.get("order", i), "title": txt,
                         "num": num, "level": max(1, min(lvl, 4)),
                         "page": b.get("page") or 1, "role": role_of(txt)})
    if not headings:
        # 退化：整篇当一个章节，仍能产出可用笔记
        return [{"sid": "S1", "level": 1, "title": "Full text", "role": "other",
                 "num": None, "page_start": blocks[0].get("page", 1) if blocks else 1,
                 "page_end": blocks[-1].get("page", 1) if blocks else 1,
                 "parent": None, "block_range": [0, len(blocks) - 1]}], {}

    sections = []
    stack = []  # (level, sid)
    for hi, h in enumerate(headings):
        sid = f"S{hi + 1}"
        while stack and stack[-1][0] >= h["level"]:
            stack.pop()
        parent = stack[-1][1] if stack else None
        start = h["index"]
        end = (headings[hi + 1]["index"] - 1) if hi + 1 < len(headings) else len(blocks) - 1
        sections.append({"sid": sid, "level": h["level"], "title": h["title"],
                         "role": h["role"], "num": h["num"], "page_start": h["page"],
                         "page_end": blocks[end].get("page", h["page"]) if end >= start else h["page"],
                         "parent": parent, "block_range": [start, end]})
        stack.append((h["level"], sid))
    block_section = {}
    for s in sections:
        for i in range(s["block_range"][0], s["block_range"][1] + 1):
            block_section[i] = s["sid"]
    return sections, block_section


# ---------------------------------------------------------------- 段落单元
def para_kind(b):
    t = b.get("type")
    if t == "title":
        return "title"
    if t == "heading":
        return "heading"
    if t in ("caption",):
        return "caption"
    if t in ("footnote", "footer", "header"):
        return "footnote"
    if t == "formula":
        return "formula"
    return "body"


def build_paragraphs(blocks, block_section, sections_by_id, doc_title):
    paras = []
    pid_n = 0
    used_chars = 0
    for i, b in enumerate(blocks):
        kind = para_kind(b)
        if kind in ("title", "heading"):
            continue
        text = (b.get("rich_text") or b.get("text") or "").strip()
        if not text:
            continue
        # 被误分类为 caption 的正文句：改回 body
        if kind == "caption" and not is_caption_text(text):
            kind = "body"
        # 文本输入没有版面 caption 类型；用图注正则 + 明确分隔符判为 caption
        if kind == "body" and is_caption_text(text):
            kind = "caption"
        sid = block_section.get(i)
        pid_n += 1
        pid = f"p{pid_n:03d}"
        c0 = used_chars + 1
        used_chars += len(text) + 1
        paras.append({
            "pid": pid, "sid": sid, "kind": kind, "page": b.get("page") or 1,
            "page_end": b.get("page") or 1, "bbox": b.get("bbox"),
            "column": b.get("column"), "char_start": c0,
            "char_end": c0 + len(text) - 1, "char_len": len(text),
            "text": text, "heading_level": b.get("heading_level"),
            "size": b.get("size"),
        })
    # 合并跨页续段：上一段以无句末标点结尾且下一段以小写开头 / 同章节
    paras = merge_continuations(paras)
    for n, p in enumerate(paras, 1):
        p["pid"] = f"p{n:03d}"
    return paras


def merge_continuations(paras):
    out = []
    for p in paras:
        if out:
            prev = out[-1]
            same_sid = prev["sid"] == p["sid"]
            prev_tail = prev["text"][-1:] if prev["text"] else ""
            cont = (same_sid and prev["kind"] == p["kind"] == "body"
                    and prev_tail not in ".!?。！？:：" and len(prev["text"]) > 40
                    and (p["text"][:1].islower() or p["char_len"] < 90)
                    and prev["char_len"] + p["char_len"] < 4000)
            if cont:
                prev["text"] = prev["text"] + " " + p["text"]
                prev["char_len"] = len(prev["text"])
                prev["char_end"] = prev["char_start"] + prev["char_len"] - 1
                prev["page_end"] = max(prev["page_end"], p["page"])
                prev["merged"] = prev.get("merged", 0) + 1
                prev["cross_page"] = prev["page"] != p["page"]
                continue
        out.append(p)
    return out


def is_caption_text(text):
    t = norm_ws(text)
    m = CAPTION_RE.match(t)
    if not m:
        return False
    rest = (m.group("rest") or "").strip()
    if not rest:
        return False
    low = rest.lower()
    if m.group("sep") in (":", "：", "—", "–", "|"):
        return True
    if any(low.startswith(v) for v in CAPTION_VERBS) and not m.group("sep"):
        return False
    return len(rest) > 3


# ------------------------------------------------------------ 图表/公式/引用
def capsule(paras):
    """建立 pid → 文本 的快速访问。"""
    return {p["pid"]: p for p in paras}


def extract_items(kernel, paras):
    pmap = capsule(paras)
    by_text = {}
    for p in paras:
        by_text.setdefault(norm_ws(p["text"]), p["pid"])

    def nearest_pid(page, want_kind=None):
        cands = [p for p in paras if want_kind is None or p["kind"] == want_kind]
        cands = [p for p in paras] if not cands else cands
        same = [p for p in cands if p["page"] == page]
        pool = same or cands
        if not pool:
            return None
        return pool[0]["pid"]

    figures, tables, equations = [], [], []
    seen_caption_text = set()
    for p in paras:
        if p["kind"] != "caption":
            continue
        t = norm_ws(p["text"])
        if t in seen_caption_text:
            continue
        m = CAPTION_RE.match(t)
        if not m:
            continue
        label = m.group("label").lower().rstrip(".")
        num = m.group("num")
        if label in ("figure", "fig", "图"):
            aid = f"f{len(figures) + 1}"
            figures.append({"aid": aid, "label": f"Figure {num}", "num": num,
                            "caption": t, "page": p["page"], "bbox": p["bbox"],
                            "para_id": p["pid"]})
        elif label in ("table", "表"):
            aid = f"t{len(tables) + 1}"
            tables.append({"aid": aid, "label": f"Table {num}", "num": num,
                           "caption": t, "page": p["page"], "bbox": p["bbox"],
                           "para_id": p["pid"]})
        elif label in ("algorithm", "listing", "scheme"):
            aid = f"t{len(tables) + 1}"
            tables.append({"aid": aid, "label": f"{label.title()} {num}", "num": num,
                           "caption": t, "page": p["page"], "bbox": p["bbox"],
                           "para_id": p["pid"]})
        seen_caption_text.add(t)

    # 版面内核识别到的图（没有图注正文时也有锚点）
    for fg in kernel.get("figures") or []:
        cap = norm_ws(fg.get("caption") or fg.get("text") or "")
        if cap and any(norm_ws(f["caption"]) == cap for f in figures):
            continue
        if not cap:
            continue
        figures.append({"aid": f"f{len(figures) + 1}", "label": fg.get("label") or "Figure",
                        "num": str(fg.get("num") or ""), "caption": cap,
                        "page": fg.get("page") or 1, "bbox": fg.get("bbox"),
                        "para_id": nearest_pid(fg.get("page") or 1)})

    for b in kernel.get("formulas") or []:
        txt = norm_ws(b.get("text") or "")
        num = b.get("number") or b.get("num") or ""
        if not num:
            mm = re.search(r"\((\d+[a-z]?)\)\s*$", txt)
            num = mm.group(1) if mm else ""
        n = len(equations) + 1
        equations.append({"aid": f"e{n}",
                          "label": f"Eq. ({num})" if num else f"Eq. #{n}",
                          "num": str(num), "numbered": bool(num), "text": txt[:500],
                          "page": b.get("page") or 1, "bbox": b.get("bbox"),
                          "para_id": nearest_pid(b.get("page") or 1, "formula")})
    if equations and not any(e["numbered"] for e in equations):
        figures_note = True  # 编号可从图注/正文交叉引用补，但不猜：交由笔记用页码锚定

    # 参考文献：references 章节内按 [n] / n. 切分
    return figures, tables, equations


REF_MARK_RE = re.compile(r"\[(\d{1,3})\](?!\d)")


def _split_refs_by_marker(text):
    """按「编号递增」切成条目。

    双栏 PDF 抽出来的参考文献常常**不是一行一条**：上一条的尾部与下一条的 [n]
    会在同一行里（例如 "Learning long-term dependen- [29] V. Nair and G. E. Hinton…"），
    所以不能只认行首编号。这里要求编号严格递增（1,2,3…），
    一旦下一个期望编号找不到就停，避免把正文里的 ([41]) 之类当条目起点。
    """
    hits, want = [], 1
    for m in REF_MARK_RE.finditer(text):
        if int(m.group(1)) != want:
            continue
        # 排除明显是正文引用的写法："([12])" / "see [12]" / "Table [12]"
        left = text[max(0, m.start() - 12):m.start()].rstrip()
        if left.endswith("(") or re.search(r"\b(see|in|of|and|or|the|Table|Fig\.)$",
                                            left, re.I):
            continue
        hits.append((m.start(), m.end()))
        want += 1
    if len(hits) < 2:
        return []
    segs = []
    for i, (s, e) in enumerate(hits):
        end = hits[i + 1][0] if i + 1 < len(hits) else len(text)
        body = text[e:end]
        segs.append(norm_ws(body))
    return segs


def _looks_like_reference(seg):
    """丢掉混进参考文献章节的正文残段与空白残段。"""
    if not seg or len(seg) < 12:
        return False
    low = seg.lower()
    # 正文残段的常见特征：以连接词/代词开头，或含第一人称叙述
    if re.match(r"^(and|but|or|so|thus|however|we|our|this|these|it|the results|"
                r"as shown|figure|table)\b", low):
        return False
    if re.search(r"\b(we (first|then|also)|\bwe\b.{0,20}\bperform)\b", low):
        return False
    # 至少要有"像条目"的东西：年份，或 : / , + 大写词序列
    has_year = bool(re.search(r"\b(19|20)\d{2}\b", seg))
    has_sep = bool(re.search(r"[.:]\s", seg))
    return has_year or has_sep


def _max_cited_index(paras, ref_sid):
    """正文里出现过的最大引用编号（用 [n] 形态估计），用于判断条目是否切全。"""
    hi = 0
    for p in paras:
        if p.get("sid") == ref_sid:
            continue
        for m in re.finditer(r"\[(\d{1,3})\](?!\d)", p.get("text") or ""):
            n = int(m.group(1))
            if 0 < n <= 400:
                hi = max(hi, n)
    return hi


def extract_references(paras, sections, pdf_path=None, page_start=None, page_end=None):
    ref_sec = None
    for s in sections:
        if s["role"] == "references":
            ref_sec = s
            break
    if not ref_sec:
        return {"aid": "refs", "count": 0, "items": [], "sid": None,
                "note": "未识别到参考文献章节", "splitter": None}
    body = [p for p in paras if p["sid"] == ref_sec["sid"]
            and p["kind"] in ("body", "footnote")]
    text = "\n".join(p["text"] for p in body)
    splitter = None

    # ① 优先：按编号递增切（对双栏串行最稳）
    items = [s for s in _split_refs_by_marker(text) if _looks_like_reference(s)]
    if items:
        splitter = "numeric_marker"

    # ② 退路：行首编号 / "1." 切分（单栏、GB/T 7714 常见）
    if not items:
        cur = []
        for line in text.split("\n"):
            m = re.match(r"^\s*(\[\d+\]|\d+\.)\s*", line)
            if m:
                if cur:
                    items.append(norm_ws(" ".join(cur)))
                cur = [line[m.end():]]
            elif cur:
                cur.append(line)
        if cur:
            items.append(norm_ws(" ".join(cur)))
        items = [it for it in items if len(it) > 15]
        splitter = "line_start" if items else None

    # ③ 条目数少于正文最大引用编号 → 双栏串行了，按「栏」重抽一次
    note = "" if items else "章节存在但未能切分条目"
    max_cited = _max_cited_index(paras, ref_sec["sid"])
    if pdf_path and max_cited and len(items) < max_cited:
        try:
            import po_refs
            ps = int(page_start or ref_sec.get("page_start") or 1)
            pe = int(page_end or ref_sec.get("page_end") or ps)
            got, meta = po_refs.best_references(pdf_path, ps, pe)
            if meta.get("ok") and len(got) > len(items):
                before = len(items)
                items = [it["text"] for it in got]
                splitter = "pdf_columns"
                note = (f"段落切分只得到 {before} 条，而正文最大引用编号为 "
                        f"[{max_cited}]；已按栏重建参考文献（{len(items)} 条，"
                        f"跳号 {meta.get('marker_gaps')}，页 {meta.get('pages')}）")
        except Exception as exc:                     # 抽不到就保留原结果，不编造
            note = (note + f"；按栏重抽失败：{type(exc).__name__}").lstrip("；")

    return {"aid": ref_sec["sid"], "sid": ref_sec["sid"], "count": len(items),
            "items": [{"idx": i + 1, "text": t[:600]} for i, t in enumerate(items)],
            "splitter": splitter, "max_cited_index": max_cited,
            "note": note}


# ------------------------------------------------------------------- 元数据
def clean_doi(raw):
    """去尾标点，保留 DOI 合法字符；不做大小写/前缀猜测。"""
    s = (raw or "").strip().rstrip(DOI_TAIL)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    return s


def first_hit(pattern, texts, group=0, cleaner=None):
    """按 texts 顺序找第一个命中；返回 (value, index) 或 (None, None)。"""
    for i, t in enumerate(texts):
        m = pattern.search(t or "")
        if not m:
            continue
        val = m.group(group)
        if cleaner:
            val = cleaner(val)
        if val:
            return val, i
    return None, None


def pdf_head_text(path, pages=2):
    """用 pymupdf 读 PDF 前 pages 页的原始文本，**仅作元数据检索域**。

    版面内核（pdf_outline）按阅读顺序重建块，会丢旋转边栏/页脚侧栏里的
    arXiv 编号、DOI、URL；这里补一份原始文本。读不到（非 PDF/无后端/加密）
    就返回空串——不抛异常、不猜内容。
    """
    if not path or not str(path).lower().endswith(".pdf"):
        return ""
    try:
        try:
            import pymupdf as fitz
        except Exception:
            import fitz
    except Exception:
        return ""
    try:
        doc = fitz.open(path)
    except Exception:
        return ""
    try:
        chunks = []
        for i in range(min(pages, doc.page_count)):
            try:
                chunks.append(doc.load_page(i).get_text("text") or "")
            except Exception:
                continue
        return "\n".join(chunks).strip()
    finally:
        try:
            doc.close()
        except Exception:
            pass


# 作者名两端可能粘附的标记/上标：
#   ASCII * 与 U+2217 ∗（真实 Attention 作者块用的就是 U+2217，不是 ASCII *）、
#   U+2020 †、U+2021 ‡、§、¶、#、ASCII 数字与 Unicode 上标数字。
# 只剥两侧；姓名内部的连字符/撇号/点号与 Unicode 字母一律保留。
AUTHOR_MARK_CHARS = "*∗†‡§¶#﹡٭0123456789⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻"
_AUTHOR_EDGE_RE = re.compile(
    r"^[" + re.escape(AUTHOR_MARK_CHARS) + r"\s,;]+|"
    r"[" + re.escape(AUTHOR_MARK_CHARS) + r"\s,;]+$")
_AUTHOR_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_AUTHOR_URL_RE = re.compile(r"(?:https?://|www\.)\S+")


def strip_author_marks(text):
    """剥掉姓名两端粘附的作者标记/上标数字/空白/逗号；不碰姓名内部字符。

    兼容 "Ashish Vaswani∗"（U+2217）、"Noam Shazeer†"、"Aidan N. Gomez∗†"、
    "Kai Chen1,2" 这类真实 PDF 抽取结果；返回干净的人名 token。
    """
    return _AUTHOR_EDGE_RE.sub("", norm_ws(text))


def _author_words(text):
    t = strip_author_marks(text)
    return [w for w in t.split(" ") if w]


def _name_word_ok(word):
    w = strip_author_marks(word).strip(",;:.")
    if not w:
        return False
    if w.lower() in AUTHOR_PARTICLES:
        return True
    if any(ch.isdigit() for ch in w):
        return False
    if not (w[0].isalpha() and w[0].isupper()):
        return False
    # 保留连字符（含 U+2010/U+2011）、撇号（含 U+2019）、点号与 Unicode 字母
    return all(ch.isalpha() or ch in "'’ʼ`-\u2010\u2011\u2013." for ch in w)


def looks_like_person_name(text):
    """2–4 词、首字母大写（允许 */∗/†/‡/§/¶/#/上标数字、连字符、撇号、Unicode 字母）。

    "Noam Shazeer∗"（U+2217）与 "Kai Chen¹" 都算人名；机构/邮箱/长句不算。
    """
    t = norm_ws(text)
    if not t or len(t) > 60 or AUTHOR_STOP_RE.search(t):
        return False
    words = _author_words(t)
    if not (2 <= len(words) <= 4):
        return False
    if not all(_name_word_ok(w) for w in words):
        return False
    strong = [w for w in words if len(strip_author_marks(w).strip(",;:.")) >= 2]
    return bool(strong)


def detect_authors(blocks, title_blk):
    """标题块之后、Abstract/正文之前的短块里按人名为单位切作者。

    真实 PDF 常是「一人一块」或「多人一块逗号分隔」，也可能带 ∗/† 与上标数字，
    甚至把邮箱粘在名字后面（"Illia Polosukhin∗‡ illia@x.com"）；这些标记先剥掉
    再判人名。机构/公司/邮箱/长句一律不认。识别不到就返回 []（调用方写 uncertainty），
    不按机构或邮箱猜作者。
    """
    if not title_blk:
        return []
    try:
        idx = blocks.index(title_blk)
    except ValueError:
        return []
    out = []
    # 作者网格可能有多列/多行（真实 Attention 首页在 Abstract 前有 20 来个块），
    # 窗口放宽到 25 个块；遇到 heading 或 Abstract 立即停，不会读进正文。
    for b in blocks[idx + 1: idx + 25]:
        t = norm_ws(b.get("text") or "")
        if not t:
            continue
        if b.get("type") in ("heading", "title"):
            break
        if re.match(r"^(abstract|摘要)\b", t, re.I):
            break
        if len(t) > 320:
            continue
        # 块内可能混着邮箱/URL："Name∗ email@x.com" / "Google Brain name@x.com"
        t = _AUTHOR_URL_RE.sub(" ", t)
        t = _AUTHOR_EMAIL_RE.sub(" ", t)
        t = norm_ws(t)
        if not t or len(t) > 200:
            continue
        for chunk in re.split(r"[,;·|，、]|\s+and\s+|\s+&\s+", t):
            cand = re.sub(r"^\s*(?:and|&)\s+", "", norm_ws(chunk), flags=re.I)
            cand = strip_author_marks(cand)
            if looks_like_person_name(cand) and cand not in out:
                out.append(cand)
        if len(out) >= 20:
            break
    return out


def detect_meta(blocks, paras, sections, filename, pdf_meta=None, pdf_fulltext=None):
    meta = {"title": None, "authors": [], "year": None, "year_source": None,
            "venue": None, "doi": None, "doi_source": None, "arxiv": None,
            "arxiv_version": None, "version_type": None, "url": None,
            "authors_source": None, "arxiv_source": None, "url_source": None,
            "copyright_year": None, "copyright_year_source": None,
            "title_source": None, "confidence": {}}
    # 标题：type=title 块；否则第一页字号最大的短块
    title_blk = next((b for b in blocks if b.get("type") == "title"), None)
    if title_blk:
        meta["title"] = norm_ws(title_blk.get("text"))
        meta["title_source"] = "layout:title-block"
        meta["confidence"]["title"] = 0.95
    else:
        cands = [b for b in blocks[:40] if b.get("size") and b.get("type") == "body"]
        if cands:
            best = max(cands, key=lambda b: (b.get("size") or 0) * (1 if len(norm_ws(b.get("text"))) < 160 else 0))
            meta["title"] = norm_ws(best.get("text"))[:300]
            meta["title_source"] = "layout:max-font"
            meta["confidence"]["title"] = 0.6
    if not meta["title"]:
        meta["title"] = os.path.splitext(os.path.basename(filename))[0]
        meta["title_source"] = "filename"
        meta["confidence"]["title"] = 0.3
    # 作者：标题块之后、Abstract 之前的短块里按人名切（启发式，标注来源）
    meta["authors"] = detect_authors(blocks, title_blk)
    if meta["authors"]:
        meta["authors_source"] = "layout:title-following-name-blocks"
        meta["confidence"]["authors"] = 0.45
    # 前两页正文 + PDF 原始文本前两页 + PDF 元数据作为元数据检索域（明确写出才认）
    head_paras = [norm_ws(p["text"]) for p in paras if p["page"] <= 2]
    head = " ".join(head_paras)[:6000]
    pdf_vals = []
    if isinstance(pdf_meta, dict):
        for k in ("title", "author", "subject", "keywords", "creator", "doi", "arxiv"):
            v = pdf_meta.get(k)
            if isinstance(v, str) and v.strip():
                pdf_vals.append(v.strip())
    haystacks = [head]
    src_labels = ["first-2-pages"]
    if pdf_fulltext:
        # 版面内核会丢旋转边栏；原始文本只用来找 DOI/arXiv/URL，不参与正文解析
        haystacks.append(str(pdf_fulltext)[:8000])
        src_labels.append("pdf-fulltext-first-2-pages")
    haystacks.extend(pdf_vals)
    src_labels.extend(["pdf-metadata"] * len(pdf_vals))
    _conf_by_src = {"first-2-pages": 0.85, "pdf-fulltext-first-2-pages": 0.8,
                    "pdf-metadata": 0.9}
    # DOI
    doi, di = first_hit(DOI_RE, haystacks, cleaner=clean_doi)
    if doi:
        src_label = src_labels[di] if isinstance(di, int) and di < len(src_labels) else "unknown"
        meta["doi"] = doi
        meta["doi_source"] = src_label
        meta["confidence"]["doi"] = _conf_by_src.get(src_label, 0.8)
    # arXiv（编号 + 版本）
    arx, ai = first_hit(ARXIV_ID_RE, haystacks, group=1)
    av = None
    if arx:
        m = ARXIV_ID_RE.search(haystacks[ai] or "")
        av = (m.group(2) or "") if m else ""
    else:
        arx, ai = first_hit(ARXIV_URL_RE, haystacks, group=1)
        if arx:
            m = ARXIV_URL_RE.search(haystacks[ai] or "")
            av = (m.group(2) or "") if m else ""
    if arx:
        src_label = src_labels[ai] if isinstance(ai, int) and ai < len(src_labels) else "unknown"
        meta["arxiv"] = arx
        meta["arxiv_version"] = av[1:] if av and av.lower().startswith("v") else (av or None)
        meta["version_type"] = "arxiv" if meta["arxiv_version"] else "arxiv_no_version"
        meta["arxiv_source"] = src_label
        meta["confidence"]["arxiv"] = 0.85 if src_label == "pdf-metadata" else 0.8
    # URL（排除 DOI 解析器/arXiv 自身重复：保留第一条明确 URL）
    url, ui = first_hit(URL_RE, haystacks,
                        cleaner=lambda s: s.rstrip(DOI_TAIL))
    if url:
        meta["url"] = url
        meta["url_source"] = (src_labels[ui] if isinstance(ui, int) and ui < len(src_labels)
                              else "unknown")
        meta["confidence"]["url"] = 0.6
    # 版权年份
    cy, ci = first_hit(COPYRIGHT_RE, haystacks, group=1)
    if cy:
        meta["copyright_year"] = int(cy)
        meta["copyright_year_source"] = (src_labels[ci]
                                         if isinstance(ci, int) and ci < len(src_labels)
                                         else "unknown")
        meta["confidence"]["copyright_year"] = 0.7
    # 年份：版权年 > 前两页 19xx/20xx 最大值
    if meta["copyright_year"]:
        meta["year"] = meta["copyright_year"]
        meta["year_source"] = "copyright"
    else:
        ym = re.findall(r"\b(19[89]\d|20[0-4]\d)\b", head)
        if ym:
            meta["year"] = int(max(ym))
            meta["year_source"] = "first-2-pages:max"
            meta["confidence"]["year"] = 0.5
    # venue：只认 "Proceedings of ..." / "Journal of ..." 这类明确写法；
    # 尾部地点/日期（"… (NIPS 2017), Long Beach, CA, USA"）截掉，宁可短也不误填
    vm = VENUE_RE.search(head)
    if vm:
        vt = norm_ws(vm.group(0))
        head_part = norm_ws(vt.split(",")[0])
        if len(head_part) >= 12:
            vt = head_part
        meta["venue"] = vt
        meta["confidence"]["venue"] = 0.5
    return meta


def build_next_actions(u_kinds, missing_core, has_paras):
    """把解析层 uncertainty 转成可执行动作。

    完全不可读（没有段落）时不允许出现"按章节写笔记"这类要求——没有正文就无从写；
    改给检查/替换材料的动作。
    """
    acts = []
    if any("no_text_layer" in k or "ocr_unavailable" in k for k in u_kinds):
        acts.append("本机无可用的文字层/OCR 后端：安装 OCR（tesseract 或 pymupdf-ocr）后重跑 --ocr on，"
                    "或请用户提供带文字层的 PDF/文本；在此之前不要写笔记内容")
    if any("encrypted" in k for k in u_kinds):
        acts.append("PDF 被加密：请提供无密码文件；不要猜测正文")
    if has_paras and missing_core:
        acts.append(f"未识别到核心章节 {missing_core}：按实际解析出的章节写笔记，并在 uncertainty 中说明")
    if not has_paras and not any(("OCR" in a) or ("加密" in a) for a in acts):
        acts.append("本次没有任何可读文字：先确认文件是否加密/损坏，或提供带文字层的 PDF/文字版；"
                    "在此之前不要写笔记内容")
    return acts


def abstract_para(paras, sections):
    for s in sections:
        if s["role"] == "abstract":
            for p in paras:
                if p["sid"] == s["sid"] and p["kind"] != "heading":
                    return p
    # 没有 Abstract 标题时：第一页第一段
    for p in paras:
        if p["page"] == 1 and p["char_len"] > 200:
            return p
    return None


# ------------------------------------------------------------------- 输出
def build_digest(paper, budget_chars=42000):
    """省 token 的阅读地图：结构 + 摘要 + 图表 + 每节首段要点；超预算再压缩。"""
    lines = []
    src = paper["source"]
    lines.append(f"# {paper['meta']['title']}")
    lines.append("")
    lines.append(f"case_id: `{paper['case'].get('case_id', '')}` | "
                 f"source: {src['kind']} / {src['pages']} pages / backend={src['backend']} | "
                 f"paras={paper['stats']['n_paragraphs']} sections={paper['stats']['n_sections']}")
    if paper.get("task"):
        lines.append("")
        lines.append("**TASK**（来自 case.json / task.md，按其字段作答）:")
        lines.append("```")
        lines.append(paper["task"].strip()[:2500])
        lines.append("```")
    lines.append("")
    lines.append("## 章节地图（笔记骨架必须按此顺序，sid 用作出处）")
    for s in paper["sections"]:
        indent = "  " * (s["level"] - 1)
        eff = s.get("role_effective") or s["role"]
        tag = eff if eff == s["role"] else f"{eff}←{s['role']}"
        lines.append(f"- {indent}{s['sid']} `{s['title']}` [{tag}] "
                     f"p.{s['page_start']}-{s['page_end']} · {len(s['para_ids'])} 段 · {s['char_count']} 字符")
    lines.append("")
    ab = paper.get("abstract")
    if ab:
        lines.append(f"## 摘要（{ab['pid']}, p.{ab['page']}）")
        lines.append(ab["text"])
        lines.append("")
    if paper["figures"] or paper["tables"]:
        lines.append("## 图表清单")
        for f in paper["figures"]:
            lines.append(f"- {f['aid']} {f['label']} p.{f['page']} (锚 {f['para_id']}): {f['caption'][:220]}")
        for t in paper["tables"]:
            lines.append(f"- {t['aid']} {t['label']} p.{t['page']} (锚 {t['para_id']}): {t['caption'][:220]}")
        lines.append("")
    if paper["equations"]:
        lines.append("## 公式清单")
        for e in paper["equations"][:40]:
            lines.append(f"- {e['aid']} {e['label']} p.{e['page']}: {e['text'][:160]}")
        lines.append("")
    if paper["references"]["count"]:
        lines.append(f"## 参考文献：{paper['references']['count']} 条（前 15）")
        for it in paper["references"]["items"][:15]:
            lines.append(f"- [{it['idx']}] {it['text'][:200]}")
        lines.append("")
    head = "\n".join(lines)
    # 每节首段/末段摘要，帮助定位，不塞全文
    detail = ["## 各节首末段（定位用；正文用 full.md 读行区间）"]
    for s in paper["sections"]:
        plist = [p for p in paper["paragraphs"] if p["sid"] == s["sid"] and p["kind"] == "body"]
        if not plist:
            continue
        detail.append("")
        detail.append(f"### {s['sid']} {s['title']} [{s['role']}] p.{s['page_start']}-{s['page_end']}")
        first = plist[0]
        detail.append(f"- 首段 {first['pid']} (p.{first['page']}, {first['char_len']} 字符): "
                      f"{first['text'][:420]}")
        if len(plist) > 1:
            last = plist[-1]
            detail.append(f"- 末段 {last['pid']} (p.{last['page']}, {last['char_len']} 字符): "
                          f"{last['text'][:300]}")
        nums = [p["pid"] for p in plist]
        detail.append(f"- 本节全部段落 id: {', '.join(nums)}")
    out = head + "\n" + "\n".join(detail)
    if len(out) > budget_chars:
        out = out[:budget_chars] + "\n\n[digest 已按字符预算截断；完整正文见 full.md]"
    return out, len(out)


def build_full(paper):
    lines = [f"# FULL TEXT — {paper['meta']['title']}", ""]
    cur = None
    for p in paper["paragraphs"]:
        if p["sid"] != cur:
            cur = p["sid"]
            sec = paper["sections_by_id"].get(cur) if isinstance(paper.get("sections_by_id"), dict) else None
            title = next((s["title"] for s in paper["sections"] if s["sid"] == cur), "")
            role = next((s["role"] for s in paper["sections"] if s["sid"] == cur), "")
            lines.append("")
            lines.append(f"## {cur} {title} [{role}]")
            lines.append("")
        tag = p["kind"]
        pg = p["page"] if p["page"] == p["page_end"] else f"{p['page']}-{p['page_end']}"
        lines.append(f"<!-- {p['pid']} p.{pg} {tag} -->")
        lines.append(p["text"])
        lines.append("")
    return "\n".join(lines)


def build_anchors_csv(paper, path):
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["anchor", "type", "sid", "page", "chars", "head"])
        for p in paper["paragraphs"]:
            w.writerow([p["pid"], p["kind"], p["sid"] or "", p["page"], p["char_len"],
                        norm_ws(p["text"])[:80]])
        for k in ("figures", "tables", "equations"):
            for it in paper[k]:
                w.writerow([it["aid"], k[:-1], it.get("sid") or "", it["page"], "",
                            norm_ws(it.get("caption") or it.get("text") or "")[:80]])


def main(argv=None):
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="论文 → 章节化段落单元 + 锚点")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--out", default="/app/work", help="工作目录（默认 /app/work）")
    ap.add_argument("--max-pages", type=int, default=0, help="只读前 N 页（0=全部）")
    ap.add_argument("--ocr", default="auto", choices=["auto", "on", "off"])
    ap.add_argument("--digest-budget", type=int, default=42000, help="digest.md 字符预算")
    ap.add_argument("--text", default="", help="直接指定单个论文文件（跳过发现）")
    args = ap.parse_args(argv)

    t0 = time.time()
    os.makedirs(args.out, exist_ok=True)
    case, task_text, materials = discover_inputs(args.input)
    if args.text:
        materials = [args.text]
    uncertainties = []
    if not materials:
        out = {"schema": SCHEMA, "status": "failed", "case": case, "task": task_text,
               "uncertainties": [{"kind": "no_material",
                                  "reason": f"在 {args.input} 下没有发现可解析的论文文件"}],
               "source": {}, "meta": {}, "sections": [], "paragraphs": [],
               "figures": [], "tables": [], "equations": [],
               "references": {"count": 0, "items": []},
               "stats": {}, "timing": {"seconds": round(time.time() - t0, 2)}}
        json.dump(out, open(os.path.join(args.out, "paper.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        log("no material found; wrote failed paper.json")
        return 2

    primary = materials[0]
    kind = "pdf" if primary.lower().endswith(".pdf") else "text"
    kernel_error = None
    if kind == "pdf":
        try:
            kernel = run_layout_kernel(primary, os.path.join(args.out, "kernel"), args.max_pages, args.ocr)
        except Exception as exc:  # 加密 / 损坏 / 后端缺失：如实报告，不中断
            kernel_error = str(exc)[:400]
            kernel = {"blocks": [], "figures": [], "tables": [], "formulas": [],
                      "uncertainties": [], "status": "failed",
                      "source": {"path": primary, "pages": 0, "backend": "none"}, "layout": {}}
    else:
        kernel = blocks_from_text(primary)
    if kernel.get("status") == "failed":
        uncertainties.append({"kind": "kernel_failed", "reason": "版面内核未能读取任何文字"})
    if kernel_error:
        enc = bool(re.search(r"encrypt|password|needs_pass|authenticate|密码", kernel_error, re.I))
        uncertainties.append({
            "kind": "encrypted_pdf" if enc else "kernel_exception",
            "reason": ("PDF 需要密码/被加密，无法读取正文" if enc else "版面内核异常") + f": {kernel_error}",
            "action": ("请提供无密码版本，或在允许时用密码打开后另存；在此之前不应编造正文" if enc
                       else "检查文件是否为有效 PDF；可尝试 --ocr 或换后端")})
    blocks = kernel.get("blocks") or []
    layout = kernel.get("layout") or {}
    body_size = layout.get("body_font_size") or 10.0

    sections, block_section = build_sections(blocks, body_size)
    paras = build_paragraphs(blocks, block_section, {}, None)
    meta = detect_meta(blocks, paras, sections, primary,
                       kernel.get("source", {}).get("meta") or {},
                       pdf_fulltext=pdf_head_text(primary) if kind == "pdf" else "")
    # 元数据缺失：null + uncertainty，不猜（DOI/arXiv/URL/版权年逐项交代）
    # 文案只说"本次解析未取到"，不谎称"原文未出现"——旋转边栏/图片里的文字版面内核会丢
    if not meta.get("doi"):
        uncertainties.append({"kind": "doi_not_found",
                              "reason": "本次解析未取到明确 DOI（可能只在图片/旋转文本/边栏，"
                                        "或 PDF 元数据里也没有）；source.doi 保持 null，不要猜",
                              "action": "如需 DOI，请从出版页/Crossref 人工补齐后再写入 nanopubs.json"})
    if not meta.get("arxiv"):
        uncertainties.append({"kind": "arxiv_not_found",
                              "reason": "本次解析未取到 arXiv 编号（可能只在图片/旋转文本/边栏）；"
                                        "source.arxiv 保持 null",
                              "action": "预印本请在原文首页确认 arXiv:xxxx.xxxxx 后再补"})
    elif not meta.get("arxiv_version"):
        uncertainties.append({"kind": "arxiv_version_not_found",
                              "reason": "出现了 arXiv 编号但未带 vN 版本号；source.version 应留空而非补猜",
                              "action": "若首页/水印明确写了 vN，请人工写入 source.version 与 version_type"})
    if not meta.get("authors"):
        uncertainties.append({"kind": "authors_not_found",
                              "reason": "本次解析未从标题下方短块识别出人名（可能只在图片/旋转文本/边栏，"
                                        "或排版为机构块）；meta.authors 保持空数组",
                              "action": "作者如需写入 source.authors，请人工从原文首页核对后补齐；不要按机构/邮箱猜"})
    if not meta.get("url"):
        uncertainties.append({"kind": "url_not_found",
                              "reason": "本次解析未取到可确认的 http(s) URL（可能只在图片/旋转文本/边栏）；"
                                        "source.url 保持 null"})
    if not meta.get("copyright_year"):
        uncertainties.append({"kind": "copyright_year_not_found",
                              "reason": "本次解析未发现 © / Copyright + 年份声明（可能在页脚图片/旋转文本中）；"
                                        "meta.copyright_year 保持 null"})
    figures, tables, equations = extract_items(kernel, paras)
    if equations and not any(e["numbered"] for e in equations):
        uncertainties.append({"kind": "equation_numbers_not_detected",
                              "reason": "公式编号未从版面识别；笔记请用 e<序号> + 页码锚定，不要猜编号"})
    references = extract_references(paras, sections, pdf_path=primary,
                                    page_start=(next((s.get("page_start") for s in sections
                                                      if s["role"] == "references"), None)),
                                    page_end=(next((s.get("page_end") for s in sections
                                                    if s["role"] == "references"), None)))
    # 回填每节 para_ids、字符数；子章节 role=other 时继承父章节 role
    by_id = {s["sid"]: s for s in sections}
    for s in sections:
        s["para_ids"] = [p["pid"] for p in paras if p["sid"] == s["sid"]]
        s["char_count"] = sum(p["char_len"] for p in paras if p["sid"] == s["sid"])
    for s in sections:
        cur, seen = s, set()
        s["role_effective"] = s["role"]
        while cur and cur["sid"] not in seen:
            seen.add(cur["sid"])
            if cur.get("role") and cur["role"] != "other":
                s["role_effective"] = cur["role"]
                break
            cur = by_id.get(cur.get("parent")) if cur.get("parent") else None
    # 图注段与图表块的 sid
    pmap = {p["pid"]: p for p in paras}
    for group in (figures, tables, equations):
        for it in group:
            pid = it.get("para_id")
            it["sid"] = pmap.get(pid, {}).get("sid") if pid else None

    ab = abstract_para(paras, sections)
    roles_present = [s.get("role_effective") or s["role"] for s in sections]
    missing_core = [r for r in ("intro", "method", "result", "conclusion") if r not in roles_present]
    if missing_core:
        uncertainties.append({"kind": "missing_core_sections", "roles": missing_core,
                              "reason": "标题识别未找到这些核心章节，笔记中需按实际章节如实说明"})
    if layout.get("columns", 1) > 1:
        uncertainties.append({"kind": "multi_column", "columns": layout["columns"],
                              "reason": "多栏版面，阅读顺序由版面内核按栏带排序；跨栏断段已在段落合并中处理"})
    for u in kernel.get("uncertainties") or []:
        uncertainties.append(dict(u, kind="kernel:" + str(u.get("kind"))))
    if kernel.get("source", {}).get("backend") in ("pypdf", "pdfplumber"):
        uncertainties.append({"kind": "degraded_backend",
                              "reason": f"PDF 后端降级为 {kernel['source']['backend']}，几何/字号可能不准"})
    if not references["count"]:
        uncertainties.append({"kind": "references_not_parsed",
                              "reason": "未切分出参考文献条目（可能无参考文献章节或为图片）"})
    if len(materials) > 1:
        uncertainties.append({"kind": "multiple_materials", "count": len(materials),
                              "files": [os.path.basename(m) for m in materials[1:6]],
                              "reason": "一题多材料；主文档已解析，其余未纳入笔记"})

    u_kinds = {str(u.get("kind")) for u in uncertainties}
    next_actions = build_next_actions(u_kinds, missing_core, bool(paras))
    status = "ok" if paras else "failed"
    status_reason = "" if paras else (
        "未能从材料中提取任何文字（可能是扫描件无文字层、加密 PDF、或文件损坏）；"
        "已如实记录原因，未生成任何笔记内容")
    paper = {
        "schema": SCHEMA,
        "case": {k: v for k, v in case.items() if k not in ("materials",)},
        "task": task_text or (case.get("task") or ""),
        "source": {
            "path": os.path.abspath(primary), "sha256": sha256_file(primary),
            "kind": kind, "pages": kernel.get("source", {}).get("pages", 0),
            "backend": kernel.get("source", {}).get("backend", "text"),
            "layout": layout, "materials": [os.path.abspath(m) for m in materials],
            "kernel_seconds": kernel.get("_kernel", {}).get("seconds"),
        },
        "meta": meta,
        "sections": sections,
        "paragraphs": paras,
        "figures": figures, "tables": tables, "equations": equations,
        "references": references,
        "abstract": ({"pid": ab["pid"], "page": ab["page"], "text": ab["text"]} if ab else None),
        "stats": {
            "n_sections": len(sections), "n_paragraphs": len(paras),
            "n_body": sum(1 for p in paras if p["kind"] == "body"),
            "n_captions": sum(1 for p in paras if p["kind"] == "caption"),
            "chars": sum(p["char_len"] for p in paras),
            "est_tokens": int(sum(p["char_len"] for p in paras) / 2.2),
            "n_figures": len(figures), "n_tables": len(tables), "n_equations": len(equations),
            "n_references": references["count"],
            "roles_present": sorted(set(roles_present)),
            "core_roles_missing": missing_core,
        },
        "uncertainties": uncertainties,
        "status": status,
        "status_reason": status_reason,
        "next_actions": next_actions,
        "timing": {"seconds": round(time.time() - t0, 2)},
    }
    # sections_by_id 便于脚本内部使用（不写进 JSON，避免膨胀）
    digest, dlen = build_digest({**paper, "sections_by_id": {s["sid"]: s for s in sections}},
                                args.digest_budget)
    full = build_full(paper)
    with open(os.path.join(args.out, "paper.json"), "w", encoding="utf-8") as fh:
        json.dump(paper, fh, ensure_ascii=False, indent=1)
    with open(os.path.join(args.out, "digest.md"), "w", encoding="utf-8") as fh:
        fh.write(digest)
    with open(os.path.join(args.out, "full.md"), "w", encoding="utf-8") as fh:
        fh.write(full)
    build_anchors_csv(paper, os.path.join(args.out, "anchors.csv"))
    summary = {
        "status": paper["status"], "case_id": case.get("case_id"),
        "title": meta["title"], "pages": paper["source"]["pages"],
        "backend": paper["source"]["backend"], "sections": len(sections),
        "paragraphs": len(paras), "figures": len(figures), "tables": len(tables),
        "equations": len(equations), "references": references["count"],
        "digest_chars": dlen, "full_chars": len(full),
        "core_roles_missing": missing_core, "uncertainties": len(uncertainties),
        "seconds": round(time.time() - t0, 2),
    }
    with open(os.path.join(args.out, "parse_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False))
    log(f"done {summary['sections']} sections, {len(paras)} paragraphs, {summary['seconds']}s")
    return 0 if paper["status"] == "ok" else 2


if __name__ == "__main__":
    sys.exit(main())
