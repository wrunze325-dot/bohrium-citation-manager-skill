#!/usr/bin/env python3
"""rwlib.py — intro-related-work 的共用内核：文本工具、词表加载、路径与状态。

设计原则（与 SKILL.md 一致）：
  1. 这里的每个函数都是确定性的、不联网、不调用模型。
  2. 所有"找不到"一律返回 None / 空列表 + 原因，不用领域常识补。
  3. 被 verify_draft.py 与 export_draft.py 共用的口径（保护性字面量、否定/情态标记、
     空转垫话）只在这里定义一次，避免两处不一致。

schema 版本：intro-related-work/*\/v1
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

SCHEMA_REF = "intro-related-work/refs/v1"
SCHEMA_EVID = "intro-related-work/evidence/v1"
SCHEMA_GAP = "intro-related-work/groups/v1"
SCHEMA_OUT = "intro-related-work/outline/v1"
SCHEMA_VER = "intro-related-work/verification/v1"
SCHEMA_RES = "intro-related-work/result/v1"

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(os.path.dirname(HERE), "resources")

# 四个必备部分（题面：研究背景 / 相关工作 / 研究空白 / 贡献）
PART_IDS = ["background", "related", "gap", "contribution"]
PART_TITLES = {
    "background": "研究背景",
    "related": "相关工作",
    "gap": "研究空白",
    "contribution": "贡献",
}
PART_TITLES_EN = {
    "background": "Research background",
    "related": "Related work",
    "gap": "Research gap",
    "contribution": "Contributions",
}


def part_title(part, language=""):
    """仅本地化交付标题；内部 part id 与证据结构保持稳定。"""
    if str(language or "").lower().startswith("en"):
        return PART_TITLES_EN.get(part, part)
    return PART_TITLES.get(part, part)

# 句子的三类出处（缺一不可：稿里没有第四类句子）
PROV_KINDS = ("paper_fact", "cited_claim", "author_judgment")

# ---------------------------------------------------------------- 词表（可被 resources 覆盖）
DEFAULT_STOPWORDS = set("""
a an the of for from with without into onto over under between among within
and or but nor so yet if then than that this these those there their they them it its
is are was were be been being do does did done has have had having
we our us you your he she his her i
to in on at by as via per both also such very more most less least
can could may might must should would will shall not no non
which who whom whose what when where while because although though since
one two three four five six seven eight nine ten
et al eg ie etc vs cf fig figs table tables section sections eq eqs
through via using with from into over under between among across within onto
about against during after before above below along around behind beyond
toward towards upon per than only both
""".split())

# 空转垫话：题面点名的「近年来受到广泛关注」式铺垫（只查背景起句位置，不做全文扫）
DEFAULT_FILLER = [
    r"近年来[，,、\s]*(随着|伴随|由于).{0,40}(发展|进步|提升|兴起)",
    r"(随着|伴随)[^。；]{0,30}(快速发展|迅猛发展|日益普及|广泛应用|不断提高)[，,]",
    r"(受到|引起了)(广泛|极大|高度)(关注|重视)",
    r"具有(重要|重大)(的)?(意义|价值|作用)",
    r"(在当今|如今|当前)(社会|时代|信息时代|大数据时代)",
    r"it is (widely|well) (known|recognized) that",
    r"in recent years,?\s+[a-z]{3,20}\s+has\s+(attracted|received)\s+(much|great|significant)\s+attention",
    r"with the (rapid|fast)\s+(development|growth|advance)\s+of",
    r"plays? an? (important|vital|crucial|key) role in",
    r"has become a hot (topic|research area)",
    r"more and more (researchers|scholars|attention)",
]

# 问题/难点线索（背景素材）
PROBLEM_CUES = [
    r"\bhowever\b", r"\bnevertheless\b", r"\bnonetheless\b", r"\byet\b",
    r"\bremains?\b", r"\bremain(ed|ing)?\s+(a\s+)?(challenge|open|difficult|unclear)",
    r"\bchalleng(e|es|ing)\b", r"\bdifficult(y|ies)?\b", r"\bhard to\b",
    r"\bhinders?\b", r"\bobstacle\b", r"\bbottleneck\b", r"\bcomputationally expensive\b",
    r"\bprohibitive(ly)?\b", r"\bscal(e|ing)\b.{0,20}\blimit", r"\blimits?\b",
    r"\bno (existing|prior|current) \w+", r"\black(s|ing)?\b", r"\bsuffer(s|ed)? from\b",
    r"\bdegrades?\b", r"\bcost(ly)?\b", r"\binefficien",
    r"尚未", r"难以", r"不足", r"受限于", r"瓶颈", r"存在.{0,10}(问题|困难|缺陷)",
    r"仍有待", r"无法", r"亟待",
    # 事实底稿里常见的中文问题表述（不是"完整论文"时的主力线索）
    r"限制(了)?(批|规模|长度|并发|效率)", r"开销", r"代价(高|大|昂贵)", r"昂贵",
    r"串行", r"不可并行", r"平方(增长|级)", r"需要大量", r"依赖(于)?(大|人工|标注)",
]

# 贡献线索
CONTRIB_CUES = [
    r"\bwe (propose|present|introduce|develop|design|build|describe)\b",
    r"\bwe (show|demonstrate|find|observe|report) that\b",
    r"\bour (main )?contributions?\b", r"\bwe (make|offer) (the following )?contributions?\b",
    r"\bin this (paper|work|study),? we\b", r"\bwe are the first\b",
    r"本文(提出|给出|构建|设计|表明|发现)", r"我们(提出|给出|构建|设计|发现)",
    r"主要贡献", r"创新点",
    # 事实底稿常写成"我们的做法 / 结果 / 实验表明"，不是"我们提出"
    r"我们的?(做法|方法|方案|工作|贡献|实现)", r"(本文|我们)(采用|使用|引入|实现)",
    r"(结果|实验|评测)\s*[:：]",
    r"(结果|实验|评测)(表明|显示|证明)", r"(取得|达到|实现)了?(新)?(的)?(最好|最优|领先|state)",
    r"\bwe (route|apply|place|train|evaluate|measure)\b",
]

# 空白线索
GAP_CUES = [
    r"\bunlike\b", r"\bin contrast (to|with)\b", r"\bto (the best of )?our knowledge\b",
    r"\bhas not been\b", r"\bhave not been\b", r"\bno (prior|previous|existing) work\b",
    r"\bfew (works?|studies|papers)\b", r"\bnone of (the|these|them)\b",
    r"\bwe are the first\b", r"\bremains? (largely )?(unexplored|unaddressed|open)\b",
    r"\blittle (is|has been) (known|done)\b", r"\boverlooked\b", r"\bunder-?studied\b",
    r"没有(研究|工作)", r"尚未有", r"少有研究", r"鲜有",
    r"(仅|只)(改造|改变|处理|关注)", r"(都|均)(没有|未)(改变|触及|处理)", r"仍(然)?是",
]

# 限制/条件线索（"各工作的局限"靠这些句子拿到）
LIMIT_CUES = [
    r"\bonly\b", r"\blimited to\b", r"\bdoes not\b", r"\bcannot\b", r"\bfails? to\b",
    r"\brequire(s|d)?\b", r"\bassum(e|es|ing)\b", r"\brestrict(ed|s)?\b",
    r"\bunderperforms?\b", r"\bdegrades?\b", r"\bexpensive\b", r"\bslow\b",
    r"仅(能|适用|针对)", r"只(改造|改变|处理|关注|覆盖)", r"局限于", r"无法", r"依赖",
    r"仍(然)?(是|保持|依赖)",
]

# 相关工作的分组维度（题面：问题设定 / 方法路线 / 数据与评价）
DIMENSIONS = {
    "problem_setting": ["task", "problem", "setting", "scenario", "application",
                        "任务", "问题", "场景", "设定"],
    "method_route": ["model", "network", "architecture", "approach", "method",
                     "algorithm", "framework", "strategy", "based", "using",
                     "方法", "模型", "网络", "框架", "算法", "路线"],
    "data_and_eval": ["dataset", "corpus", "benchmark", "evaluation", "metric",
                      "data", "test", "数据集", "语料", "评测", "指标", "基准"],
    "result_regime": ["improve", "outperform", "accuracy", "performance", "efficiency",
                      "latency", "speed", "提升", "准确", "性能", "效率"],
}

# 否定 / 情态标记（V12/V13 共用口径，避免两处不一致）
NEG_RE = re.compile(
    r"\b(not|no|never|none|neither|nor|cannot|can't|doesn't|don't|didn't|isn't|aren't|"
    r"wasn't|weren't|without|fail(s|ed)? to|unable to)\b|不|无|未|没有|无法|未能|并非",
    re.I)
HEDGE_RE = re.compile(
    r"\b(may|might|could|can|suggest(s|ed)?|appears?|seems?|likely|possibly|"
    r"potentially|presumably|we believe|arguably|tends? to)\b|可能|或许|似乎|有望|倾向于", re.I)
STRONG_RE = re.compile(
    r"\b(demonstrat(e|es|ed)|prov(e|es|ed)|establish(es|ed)?|confirm(s|ed)?|"
    r"shows? that|shows?|guarantee(s|d)?|always|never fails)\b|证明|表明|证实|必然|一定",
    re.I)
CAUSAL_RE = re.compile(
    r"\b(causes?|caused by|leads? to|led to|results? in|resulted in|due to|"
    r"because of|drives?|gives? rise to|attributable to)\b|导致|造成|引起|归因于|由于.{0,8}使得", re.I)
CORREL_RE = re.compile(
    r"\b(correlat\w*|associat\w*|co-?occur\w*|linked to|related to)\b|相关|伴随|关联", re.I)

# 数字（含百分号/小数/千分位；不含年份语境之外的纯年份也会命中，靠调用方过滤）
NUM_RE = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)*(?:\s?%|‰)?(?![\w])")

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
CITE_NUM_RE = re.compile(r"\[(\d+(?:\s*[,;\u2013\u2014-]\s*\d+)*)\]")
CITE_TEX_RE = re.compile(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]+)\}")
# 一个"作者片" = 姓 + 可选(et al. | and 姓 | & 姓) + 可选年份
_AY_ONE = (r"[A-Z][A-Za-z'\-]+"
           r"(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'\-]+|&\s*[A-Z][A-Za-z'\-]+))?"
           r"(?:\s*[,，]\s*(?:19|20)\d{2}[a-z]?)?")
CITE_AY_RE = re.compile(r"[（(](" + _AY_ONE + r"(?:\s*[;；]\s*" + _AY_ONE + r")*)[）)]")
# 裸作者-年（不带括号）：「Shazeer et al., 2017」/「Zuo（2021）」这类。
# 只在能解析到已有条目时才认，避免把普通短语当引用。
CITE_BARE_AY_RE = re.compile(
    r"\b([A-Z][A-Za-z'\-]{2,})(?:\s+(?:et\s+al\.?|and\s+[A-Z][A-Za-z'\-]+|&\s*[A-Z][A-Za-z'\-]+))?"
    r"\s*[,，]?\s*[（(]?\s*((?:19|20)\d{2})[a-z]?[）)]?")
XREF_RE = re.compile(
    r"\b(?:Section|Sec\.|§)\s*(\d+(?:\.\d+)*)|\b(?:Figure|Fig\.)\s*(\d+[a-z]?)"
    r"|\b(?:Table|Tab\.)\s*(\d+[a-z]?)|\b(?:Equation|Eq\.)\s*\(?(\d+)\)?"
    r"|第\s*(\d+(?:\.\d+)*)\s*节|图\s*(\d+)|表\s*(\d+)", re.I)

SENT_ABBREV = {
    "al", "e.g", "i.e", "fig", "figs", "eq", "eqs", "sec", "secs", "vs", "cf",
    "no", "nos", "resp", "approx", "ca", "dr", "mr", "mrs", "ms", "prof", "st",
    "inc", "ltd", "co", "corp", "jr", "sr", "etc", "vol", "vols", "pp", "p",
    "ch", "chap", "ref", "refs", "tab", "tabs", "min", "max", "avg", "std",
}


# ------------------------------------------------------------------- 基础 IO
def reconfigure_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def log(msg, tag="rw"):
    sys.stderr.write(f"[{tag}] {msg}\n")


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for c in iter(lambda: fh.read(chunk), b""):
            h.update(c)
    return h.hexdigest()


def load_json(path, default=None):
    """读 JSON：容忍 BOM（utf-8-sig）、宽容尾逗号与行内注释。

    case.json 由平台或用户编辑器生成，BOM 很常见；读不出来会静默退化成"没有合同"，
    那会直接把评分拖到 0 分位，所以这里必须稳。
    """
    try:
        with open(path, encoding="utf-8-sig") as fh:
            raw = fh.read()
    except Exception:
        return default
    for attempt in (raw, re.sub(r",\s*([}\]])", r"\1", raw)):
        try:
            return json.loads(attempt)
        except Exception:
            continue
    return default


def save_json(path, obj, indent=1):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=indent)
        fh.write("\n")
    return path


def save_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return path


def load_resource(name, default):
    """读 resources/<name>；缺失时回退到内置默认值（保证脚本永不因缺资源崩掉）。"""
    for cand in (os.path.join(RES, name), os.path.join(HERE, "..", "resources", name)):
        p = os.path.abspath(cand)
        if os.path.isfile(p):
            try:
                if name.endswith(".json"):
                    return load_json(p, default)
                return open(p, encoding="utf-8").read()
            except Exception:
                continue
    return default


# ------------------------------------------------------------------- 文本工具
def norm_ws(s):
    s = (s or "").replace("\u00ad", "")
    s = re.sub(r"[\u2010\u2011\u2012\u2013\u2014\u2212]", "-", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def is_cjk(s):
    return bool(CJK_RE.search(s or ""))


def split_sentences(text):
    """把段落切成句子，保留可回原文的逐字片段（quote 必须是原文子串）。

    处理：缩写（et al. / e.g. / Fig.）、姓名首字母（J. K.）、小数（3.5）、
    括号内句号、CJK 句末标点（。！？）与分号不切。
    """
    text = text or ""
    out, start, i, n = [], 0, 0, len(text)
    while i < n:
        ch = text[i]
        if ch not in ".!?。！？":
            i += 1
            continue
        # CJK 句末：直接切
        if ch in "。！？":
            j = i + 1
            while j < n and text[j] in "”’）)」』\"'":
                j += 1
            seg = text[start:j].strip()
            if seg:
                out.append(seg)
            start = j
            i = j
            continue
        # ASCII 句点：排除小数、缩写、首字母、URL
        prev = text[i - 1] if i else ""
        nxt = text[i + 1] if i + 1 < n else ""
        if prev.isdigit() and nxt.isdigit():
            i += 1
            continue
        if prev.isalpha():
            m = re.search(r"([A-Za-z][A-Za-z.]*)$", text[:i])
            tok = (m.group(1) if m else "").lower().rstrip(".")
            if tok in SENT_ABBREV:
                i += 1
                continue
            if len(tok) == 1 and tok.isalpha() and tok.isupper():
                i += 1
                continue
        # 句点后必须跟空白 + 大写字/CJK/数字/左括号 才算句末
        j = i + 1
        while j < n and text[j] in "”’）)」』\"'":
            j += 1
        if j >= n:
            seg = text[start:j].strip()
            if seg:
                out.append(seg)
            break
        if not text[j].isspace():
            i += 1
            continue
        k = j
        while k < n and text[k].isspace():
            k += 1
        if k >= n:
            seg = text[start:k].strip()
            if seg:
                out.append(seg)
            break
        c = text[k]
        if c.isupper() or c.isdigit() or CJK_RE.match(c) or c in "(\"[“":
            seg = text[start:k].strip()
            if seg:
                out.append(seg)
            start = k
            i = k
            continue
        i += 1
    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return [s for s in out if s]


def content_words(text, min_len=4):
    """内容词：英文按 ≥min_len 字母的词、CJK 按 2-gram；用于重复检测。"""
    text = (text or "").lower()
    en = [w for w in re.findall(r"[a-z][a-z\-]{%d,}" % (min_len - 1), text)
          if w not in DEFAULT_STOPWORDS]
    cjk = CJK_RE.findall(text or "")
    grams = []
    if len(cjk) >= 2:
        grams = ["".join(cjk[i:i + 2]) for i in range(len(cjk) - 1)]
    return en + grams


def jaccard(a_text, b_text):
    a, b = set(content_words(a_text)), set(content_words(b_text))
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def numbers_in(text):
    """抽出数字字面量（保留 %/千分位原样，便于逐字核对）。"""
    out = []
    for m in NUM_RE.finditer(text or ""):
        s = norm_ws(m.group(0)).replace(" ", "")
        out.append(s)
    return out


def protect_literals(text):
    """保护性字面量：数字、引号内术语、含大写/连字符的专名 token。

    Tier-B 改写后必须全部保留（verify 的 V08/V11 用它判"改写漂移"）。
    """
    t = text or ""
    lits = set(numbers_in(t))
    for m in re.finditer(r"[\"“”'‘’]([^\"“”'‘’]{2,40})[\"“”'‘’]", t):
        lits.add(norm_ws(m.group(1)))
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9]*(?:[-/][A-Za-z0-9]+|[A-Z][a-z]*)*\b", t):
        tok = m.group(0)
        if len(tok) >= 3 and tok.lower() not in DEFAULT_STOPWORDS:
            lits.add(tok)
    return sorted(lits)


def has_negation(text):
    return bool(NEG_RE.search(text or ""))


def has_hedge(text):
    return bool(HEDGE_RE.search(text or ""))


def has_strong(text):
    return bool(STRONG_RE.search(text or ""))


def has_causal(text):
    return bool(CAUSAL_RE.search(text or ""))


def has_correl(text):
    return bool(CORREL_RE.search(text or ""))


def year_in(text):
    ys = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", text or "")]
    return ys


# ---------------------------------------------------------------- 契约与 case
CONTRACT_ALIASES = {
    # output_contract 字段名（大小写/下划线不敏感）→ result.json 的落点
    "introduction": "sections.background",
    "background": "sections.background",
    "relatedwork": "sections.related",
    "related_work": "sections.related",
    "researchgap": "sections.gap",
    "contributions": "sections.contribution",
    "draft": "artifacts.draft_md",
    "manuscript": "artifacts.draft_md",
    "bibliography": "artifacts.references_bib",
    "references": "artifacts.citation_audit_csv",
    "citations": "artifacts.citation_audit_csv",
    "citationaudit": "artifacts.citation_audit_csv",
    "provenance": "artifacts.sentence_map_csv",
    "evidence": "artifacts.sentence_map_csv",
    "sourcemap": "artifacts.sentence_map_csv",
    "groups": "groups",
    "matrix": "artifacts.group_matrix_md",
    "gaps": "gaps",
    "contributionmap": "artifacts.contribution_map_csv",
    "changelog": "artifacts.change_log_json",
    "status": "status",
    "uncertainties": "uncertainties",
    "conflicts": "conflicts",
    "nextactions": "next_actions",
    "notes": "report_md",
    "report": "artifacts.report_md",
}


def _collect_names(obj, out, depth=0):
    """从任意形态里榨出"字段名"清单。只在像"名字"的地方收，避免把 schema 关键字当字段。"""
    if depth > 4 or obj is None:
        return
    if isinstance(obj, str):
        # "introduction" / "introduction: 一段引言" 都收冒号前的词
        head = obj.split(":", 1)[0].split("：", 1)[0].strip()
        if 1 < len(head) <= 40 and " " not in head:
            out.append(head)
        return
    if isinstance(obj, list):
        for it in obj:
            _collect_names(it, out, depth + 1)
        return
    if isinstance(obj, dict):
        KEYWORDS = {"required", "fields", "keys", "required_fields", "properties",
                    "items", "type", "description", "output_contract", "contract",
                    "outputs", "schema", "name", "field", "key", "spec", "format",
                    "enum", "default", "title", "notes", "note", "constraints"}
        for k, v in obj.items():
            kl = str(k).lower()
            if kl in ("required", "fields", "keys", "required_fields", "properties"):
                if isinstance(v, list):
                    for it in v:
                        if isinstance(it, str):
                            out.append(it)
                        else:
                            _collect_names(it, out, depth + 1)
                elif isinstance(v, dict):
                    for name in v.keys():
                        out.append(name)
                continue
            if kl in ("output_contract", "contract", "outputs", "schema", "spec"):
                _collect_names(v, out, depth + 1)
                continue
            if kl in KEYWORDS:
                continue
            # 其余键名本身通常就是字段名
            if 1 < len(str(k)) <= 40 and " " not in str(k):
                out.append(str(k))
            _collect_names(v, out, depth + 1)


def contract_fields(case):
    """从 case.json 的 output_contract 里取出字段名清单（多种写法都认）。

    认不出时退到 task.md 里的"输出/需要包含"清单；仍没有就返回空（由 gate 记录原因）。
    """
    if not isinstance(case, dict):
        return []
    raw = []
    oc = case.get("output_contract") or case.get("outputContract") or {}
    _collect_names(oc, raw)
    if not raw:
        # 有些 case 把合同写在 constraints/goals 里
        for key in ("constraints", "requirements", "goal", "outputs", "expected_output"):
            _collect_names(case.get(key), raw)
    if not raw and case.get("task_md"):
        raw = _names_from_task_text(str(case.get("task_md")))
    seen, out = set(), []
    for n in raw:
        name = str(n).strip()
        key = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", name.lower())
        # 仅去除逐字重复；a b / a_b 是不同合同字段，不能按别名规范合并。
        if key and len(key) >= 2 and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def contract_artifact_names(fields):
    """合同字段 → 唯一、安全且稳定的 Markdown 文件名（Windows 大小写不敏感）。"""
    used, out = set(), {}
    for raw in fields or []:
        field = str(raw)
        safe = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]+", "_", field).strip("_")
        if not safe:
            continue
        candidate = safe
        if candidate.casefold() in used:
            digest = hashlib.sha256(field.encode("utf-8")).hexdigest()[:8]
            candidate = f"{safe}_{digest}"
            serial = 2
            while candidate.casefold() in used:
                candidate = f"{safe}_{digest}_{serial}"
                serial += 1
        used.add(candidate.casefold())
        out[field] = candidate + ".md"
    return out


def _names_from_task_text(text):
    """从 task.md 正文里抠"输出字段"：找含 输出/需要/包含/字段 的行，取其中的英文词或中文名。"""
    names = []
    for line in (text or "").splitlines():
        if not re.search(r"输出|需要|包含|字段|output|include|provide|deliver|contract",
                         line, re.I):
            continue
        for m in re.finditer(r"`([A-Za-z_][A-Za-z0-9_]{1,40})`", line):
            names.append(m.group(1))
        for m in re.finditer(r"\b([a-z][a-z_]{2,30})\b\s*[:：]", line):
            names.append(m.group(1))
    return names


def contract_target(field):
    key = re.sub(r"[^a-z0-9]", "", str(field).lower())
    return CONTRACT_ALIASES.get(key)


def case_meta(case):
    """case.json 里可能用不同层级写 case_id / scope / 语言 / 引用格式。

    非对象 JSON 与数组型 constraints/output 不具字段语义，按空对象读取；
    调用方仍应在 uncertainties 里保留无效配置原因。
    """
    case = case if isinstance(case, dict) else {}
    constraints = case.get("constraints")
    constraints = constraints if isinstance(constraints, dict) else {}
    output = case.get("output")
    output = output if isinstance(output, dict) else {}
    cid = case.get("case_id") or case.get("caseId") or case.get("id")
    cov = case.get("coverage") or {}
    scope = cov.get("scope") if isinstance(cov, dict) else (cov if isinstance(cov, str) else "")
    lang = (case.get("language") or case.get("lang")
            or constraints.get("language") or output.get("language") or "")
    style = (case.get("citation_style") or case.get("citationStyle")
             or constraints.get("citation_style") or output.get("citation_style") or "")
    return {
        "case_id": cid,
        "scope": scope or "",
        "language": str(lang or ""),
        "citation_style": str(style or ""),
        "audience": str(case.get("audience") or constraints.get("audience") or ""),
        "venue": str(case.get("venue") or constraints.get("venue") or ""),
    }


def detect_citation_style(text, refs):
    """判定引用风格：先看正文 callout 形态，再看参考文献条目形态。"""
    t = text or ""
    n_num = len(CITE_NUM_RE.findall(t))
    n_tex = len(CITE_TEX_RE.findall(t))
    n_ay = len(CITE_AY_RE.findall(t))
    if n_tex >= max(1, n_num):
        return "bibtex", {"numeric": n_num, "tex": n_tex, "author_year": n_ay}
    if n_ay > n_num:
        return "author_year", {"numeric": n_num, "tex": n_tex, "author_year": n_ay}
    if n_num:
        return "numeric", {"numeric": n_num, "tex": n_tex, "author_year": n_ay}
    return "author_year" if n_ay else "unknown", {
        "numeric": n_num, "tex": n_tex, "author_year": n_ay}


def fill_filler(patterns):
    return [re.compile(p, re.I) for p in (patterns or DEFAULT_FILLER)]


def cue_hits(text, cues):
    t = text or ""
    hits = []
    for p in cues:
        m = re.search(p, t, re.I)
        if m:
            hits.append(m.group(0))
    return hits


def short(s, n=90):
    s = norm_ws(s)
    return s if len(s) <= n else s[:n - 1] + "…"
