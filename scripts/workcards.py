#!/usr/bin/env python3
"""workcards.py — 工作卡 + 论断准入台账 + 路线分组 + 空白链 + 贡献对照 + 覆盖闭环。

这是本 Skill 的推理核心，全部确定性（不调用模型）。它把「素材」变成「可准入的论断」：

  work_card   每条被引工作一张卡：元数据 + 证据角色（primary/secondary/bibliography_only）
              + 被本文描述成什么 + 适用条件 + 局限。没有证据的格子留 null，不补。
  claim       每条拟入稿的论断：类型（background/related/gap/contribution）+ 证据
              （quote 锚点 / ref key / 结构与图表指针）+ 情态极性 + 证据角色。
  admission   准入规则：没有证据的事实论断被拒（rejected 写清原因），而不是"先写再补引用"。
  group       相关工作按路线分组（候选由目标论文自己的 related 句给出），
              每组建比较维度并标出是否有跨工作比较句。
  gap_chain   空白 = 已引文献的实际限制（premises）+ 推理操作 + 本文哪条贡献回应它。
  contribution_matrix  贡献 × 证据（章节/图/表/公式/结果句），逐条对得上才算成立。
  coverage    以 case.json 的 scope 与材料全集为分母的闭环表。

用法：
  python3 workcards.py --work /app/work
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

import rwlib as L

# 贡献线索：方法声明 + 实证声明 + 首创声明
CONTRIB_EXTRA = [
    r"\bour (model|method|approach|system|architecture|work) "
    r"(achieves?|reaches?|outperforms?|improves?|establishes?|requires?)\b",
    r"\bwe (achieve|reach|obtain|improve|establish|reduce)\b",
    r"\bwe (show|demonstrate|find|observe|report)\b",
    r"\bstate[- ]of[- ]the[- ]art\b", r"\bnew (single-model )?state\b",
    r"达到|优于|超过",
]

# 纯元话语句（"本文贡献有三点""下面依次介绍"）不是贡献条目
META_ONLY = re.compile(
    r"^(our |the )?contributions? (are|is)\b|are (as follows|threefold|twofold)\b|"
    r"we (organi[sz]e|structure) (the|this) (paper|work)\b|"
    r"the rest of (the|this) (paper|work)\b|本文(的)?贡献|如下所示", re.I)

# 组标签里要滤掉的泛词（否则组名会变成 "neural / model"）
GENERIC_TERMS = {
    "model", "models", "network", "networks", "neural", "work", "works", "approach",
    "approaches", "method", "methods", "task", "tasks", "using", "based", "result",
    "results", "performance", "paper", "section", "following", "number", "state",
    "art", "these", "those", "which", "their", "there", "however", "also", "such",
    "show", "shows", "shown", "used", "uses", "use", "propose", "proposed", "present",
    "presented", "first", "new", "different", "several", "many", "various", "including",
    "based on", "in particular", "sequence", "sequences", "data", "training",
}

# 短语不能以这些词开头（副词/动词/限定词开头的一定不是路线名）
BAD_PHRASE_HEAD = {
    "numerous", "achieved", "significant", "recent", "since", "continued", "push",
    "boundaries", "forms", "form", "making", "allowing", "reduced", "reduce", "learn",
    "learning", "describe", "discuss", "motivate", "follow", "following", "goal",
    "makes", "make", "become", "became", "applied", "apply", "used", "although",
    "while", "whereas", "because", "instead", "entirely", "solely", "rather",
    "both", "each", "every", "other", "others", "some", "most", "much", "very",
    "improvements", "improve", "improved", "obtain", "obtained", "reaches", "reached",
    "lead", "leads", "give", "gives", "performed", "perform", "performs",
    "grows", "grow", "increases", "decreases", "reduces", "requires", "remains",
    "shows", "achieves", "keeps", "handles", "covers", "contains", "includes",
    "offers", "provides", "yields", "gains", "learns", "trains", "reflects",
    "distant", "positions",
    "avoid", "avoids", "expensive", "costly", "slow", "fast", "cheap", "small",
    "large", "long", "short", "dense", "sparse", "difficult", "hard", "easy",
    "better", "worse", "high", "low", "good", "strong", "weak", "main", "same",
    "other", "similar", "different", "additional", "further", "overall", "new",
}

# 摘要里"交代结果"的句子（带指标数值）不进背景
RESULT_LIKE = re.compile(
    r"\b(bleu|rouge|f1|accuracy|perplexity|speed-?up|times faster|times less|"
    r"points?)\b|\d+(\.\d+)?\s*%", re.I)


def contribution_cues():
    return L.CONTRIB_CUES + CONTRIB_EXTRA


def resolve_by_concept(text, paper):
    """贡献句的概念对齐：组件名指到同名章节；数字指到结果章节/表格里同一数值。"""
    out = []
    t = (text or "").lower()
    # 1) 章节标题出现在贡献句里（≥2 个实词重合或整段标题命中）
    for s in (paper.get("sections") or []):
        title = str(s.get("title") or "")
        bare = re.sub(r"^[\d.]+\s*", "", title).strip()
        if not bare or len(bare) < 6:
            continue
        tw = [w for w in re.findall(r"[A-Za-z]{4,}", bare.lower())
              if w not in L.DEFAULT_STOPWORDS]
        if bare.lower() in t or (len(tw) >= 2 and sum(1 for w in tw if w in t) >= 2):
            m = re.match(r"^(\d+(?:\.\d+)*)", title)
            out.append({"kind": "section",
                        "target": f"§{m.group(1)}" if m else f"§{bare}",
                        "sid": s.get("sid"), "title": title,
                        "resolved": True, "basis": "概念命中章节标题"})
    # 2) 方法章节存在 → method 类贡献的结构性对齐
    method_secs = [s for s in (paper.get("sections") or [])
                   if (s.get("role_effective") or s.get("role")) == "method"]
    for s in method_secs[:1]:
        m = re.match(r"^(\d+(?:\.\d+)*)", str(s.get("title") or ""))
        out.append({"kind": "section", "target": f"§{m.group(1)}" if m else "§方法",
                    "sid": s.get("sid"), "title": s.get("title"),
                    "resolved": True, "basis": "role=method 章节存在"})
    # 3) 数字：在结果章节/表格里出现同值 → 数值对齐
    nums = L.numbers_in(text)
    if nums:
        pool = []
        for s in (paper.get("sections") or []):
            if (s.get("role_effective") or s.get("role")) in ("result", "discussion"):
                pool.append(s.get("sid"))
        hit = {}
        for it in (paper.get("paragraphs") or []):
            if it.get("sid") not in pool and it.get("kind") != "caption":
                continue
            for n in L.numbers_in(it.get("text") or ""):
                if n in nums:
                    hit.setdefault(n, {"pid": it.get("pid"), "page": it.get("page"),
                                       "sid": it.get("sid")})
        for n, where in hit.items():
            out.append({"kind": "number", "value": n, "resolved": True,
                        "seen_in": where.get("pid"), "page": where.get("page"),
                        "basis": "同一数值出现在结果章节/图表"})
    return out
CONTRIB_KINDS = {
    "method": {"cues": [r"\bwe (propose|present|introduce|develop|design|build)\b",
                        r"\b(architecture|model|framework|algorithm|method|approach)\b",
                        r"本文(提出|给出|构建|设计|采用)"],
               "needs": ["section", "equation"]},
    "empirical": {"cues": [r"\b(we show|we demonstrate|experiments?|results?|achiev|outperform|"
                           r"state[- ]of[- ]the[- ]art|bleu|accuracy|f1|error rate)\b",
                           r"实验(结果)?|表明|准确率|指标|^(结果|实验|评测)\s*[:：]"],
                  "needs": ["figure", "table", "number", "result_sentence"]},
    "data": {"cues": [r"\b(dataset|corpus|benchmark|we release|we collect)\b", r"数据集|语料|基准"],
             "needs": ["section", "table", "number"]},
    "theory": {"cues": [r"\b(theorem|lemma|proof|we prove|proposition|bound)\b", r"定理|证明|命题"],
               "needs": ["equation", "section"]},
}

# 空白推导的推理操作
GAP_OPS = [
    ("shared_limitation", [r"\ball of (these|which)\b", r"\bcommon(ly)?\b",
                           r"\btogether\b", r"\bthese (models|methods|works)\b",
                           r"共同|都(依赖|需要|受限于)|均"]),
    ("uncovered_setting", [r"\bhowever\b", r"\bbut\b", r"\bremains?\b", r"\bunexplored\b",
                           r"\bhas not been\b", r"\bno (prior|existing)\b",
                           r"尚未|然而|但|空白"]),
    ("conflicting_results", [r"\bconflict\w*\b", r"\binconsistent\b", r"\bcontradict\w*\b",
                             r"\bdisagree\w*\b", r"不一致|矛盾|相反"]),
]

ROLE_RANK = {"primary": 3, "secondary": 2, "bibliography_only": 1}


def norm_cmp(s):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (s or "").lower())


# ------------------------------------------------------------------ 工作卡
def build_work_cards(lib, paper, refs_out, sentences):
    by_key = {r["key"]: r for r in refs_out["items"]}
    # referenced_work 材料：能按标题/年份/作者对上 → 该工作的原文在手（primary 证据）
    prim = {}
    for m in lib["materials"]:
        if m.get("role") != "referenced_work" or not m.get("title"):
            continue
        prim.setdefault(norm_cmp(m["title"]), m)
    cards = {}
    for r in refs_out["items"]:
        card = {
            "work_id": "W_" + r["key"], "ref_key": r["key"],
            "label": (f"{r['first_family']} et al. ({r['year']})" if r.get("et_al")
                      else f"{r['first_family']} ({r['year']})")
            if r.get("first_family") and r.get("year")
            else (r.get("title") or r["key"])[:60],
            "metadata": {"authors": r.get("authors") or [], "year": r.get("year"),
                         "title": r.get("title"), "venue": r.get("venue"),
                         "doi": r.get("doi"), "arxiv": r.get("arxiv"),
                         "type": r.get("type"), "raw": r.get("raw"),
                         "missing": r.get("missing") or []},
            "metadata_source": "target_bibliography",
            "evidence_role": "bibliography_only",
            "material_mid": None,
            "described_as": [], "route": None, "reported_result": None,
            "conditions": None, "limitations": None,
            "cited_in_sections": [], "callout_ids": [],
            "coverage_classes": [], "status": "unverified",
        }
        mt = prim.get(norm_cmp(r.get("title")))
        if mt:
            card["evidence_role"] = "primary"
            card["material_mid"] = mt["mid"]
            card["metadata_source"] = f"material:{mt['mid']}"
            card["status"] = "primary_verified"
        cards[r["key"]] = card

    # 用目标论文里带引用点的句子填 described_as / conditions / limitations
    for s in sentences:
        if not s["keys"]:
            continue
        txt = s["text"]
        has_limit = bool(L.cue_hits(txt, L.LIMIT_CUES))
        has_result = bool(re.search(
            r"\b(achiev|improv|outperform|reach|yield|report|state[- ]of[- ]the[- ]art|"
            r"perform\w*|accuracy|bleu|f1|速度|效果|提升|达到)\b", txt, re.I))
        for k in s["keys"]:
            c = cards.get(k)
            if not c:
                continue
            if s["role"] not in c["cited_in_sections"]:
                c["cited_in_sections"].append(s["role"])
            c["callout_ids"] += [x for x in s["callouts"] if x not in c["callout_ids"]]
            c["described_as"].append({"sid": s["sid"], "pid": s["pid"],
                                      "page": s["page"], "role": s["role"],
                                      "quote": txt})
            if has_result and not c["reported_result"]:
                c["reported_result"] = {"sid": s["sid"], "pid": s["pid"],
                                        "page": s["page"], "quote": txt,
                                        "support": "secondary"}
            if has_limit and not c["limitations"]:
                c["limitations"] = {"sid": s["sid"], "pid": s["pid"],
                                    "page": s["page"], "quote": txt,
                                    "support": "secondary"}
            if re.search(r"\b(under|when|in case of|requires?|assum\w+|only)\b|在.{0,8}条件下",
                         txt, re.I) and not c["conditions"]:
                c["conditions"] = {"sid": s["sid"], "pid": s["pid"],
                                   "page": s["page"], "quote": txt,
                                   "support": "secondary"}
    # 二手转述只说明"本文这样描述"，不等于核对过原文
    for c in cards.values():
        if c["evidence_role"] == "secondary" or (
                c["evidence_role"] == "bibliography_only" and c["described_as"]):
            c["evidence_role"] = "secondary"
            c["status"] = "secondary_only"
        if c["evidence_role"] == "bibliography_only":
            c["status"] = "unverified"
    return cards


# ------------------------------------------------------------------ 论断候选
# 不进论断的章节角色（参考文献/致谢/附录）与"任务说明"类标题
EXCL_ROLES = {"references", "acknowledge", "appendix"}
TASK_TITLE_RE = re.compile(r"^(任务|要求|指令|说明|背景|task|instruction|requirement|brief)s?$",
                           re.I)


def pick_sentences(sentences, roles, cues, limit=200):
    """按章节角色 + 线索取句。

    roles=None 表示"扁平模式"：材料没有 Introduction/Abstract 这类章节时
    （事实底稿、要点清单、docx 摘要），仍然可以从所有正文段落取句，
    只排除参考文献/致谢/附录与"任务说明"页。
    """
    out = []
    for s in sentences:
        if roles is None:
            if s["role"] in EXCL_ROLES:
                continue
            if TASK_TITLE_RE.match((s.get("section_title") or "").strip()):
                continue
        elif s["role"] not in roles:
            continue
        hits = L.cue_hits(s["text"], cues)
        if not hits:
            continue
        out.append((s, hits))
        if len(out) >= limit:
            break
    return out


def build_claims(lib, paper, refs_out, sentences, cards, groups=None):
    claims = []
    rejected = []
    groups = groups or []
    years = [r["year"] for r in refs_out["items"] if r.get("year")]
    maxy = max(years) if years else None
    recent_cut = (maxy - 2) if maxy else None

    # ---- 章节角色回退：材料是"事实底稿/要点清单/docx 摘要"时没有 Introduction 之类章节，
    # 这时不能因为角色不匹配就一条论断都不产出（那样四部分会全空）。判据很简单：
    # 有没有抽象/引言/方法/结果这类角色；没有就进入扁平模式，按线索取句。
    roles_present = {s["role"] for s in sentences}
    FLAT = not (roles_present & {"abstract", "intro", "method", "result",
                                 "discussion", "conclusion"})
    bg_roles = None if FLAT else {"abstract", "intro"}
    rel_roles = None if FLAT else {"related", "intro", "discussion", "conclusion"}
    gap_roles = None if FLAT else {"intro", "related", "discussion", "abstract"}
    ctr_roles = None if FLAT else {"abstract", "intro", "conclusion"}

    # ---- C1 背景：问题/约束句（只取摘要与引言；已被路线组占用的句子不重复进背景）
    grouped_sids = {s["sid"] for g in groups for s in g["sentences"]}
    # 同一句可能在两个 pid 里各出现一次（版面内核重复块），所以还要按文本排重，
    # 否则同一句话会同时出现在「背景」和「相关工作」
    grouped_texts = {L.norm_ws(s["quote"]).lower()[:160]
                     for g in groups for s in g["sentences"]}
    # 先补一句"问题域/范围"句（intro 里第一句不带问题线索的陈述），
    # 否则背景会从半截论证开始，读者不知道在讲什么任务
    scope_pick = []
    for s in sentences:
        if FLAT:
            if s["role"] in EXCL_ROLES or s.get("keys"):
                continue
            if TASK_TITLE_RE.match((s.get("section_title") or "").strip()):
                continue
            if L.cue_hits(s["text"], contribution_cues()) or RESULT_LIKE.search(s["text"]):
                continue          # 扁平材料中的方法/结果句不得当成研究背景
        elif s["role"] != "intro":
            continue
        if L.cue_hits(s["text"], L.PROBLEM_CUES):
            continue
        if len(s["text"]) < 40 or s["text"].rstrip().endswith("?"):
            continue
        scope_pick.append((s, []))
        break
    # 再用摘要里"交代任务/设定"的句子（没有引用点、不是贡献声明）
    abstract_lead = []
    for s in sentences:
        if FLAT:
            if s["role"] in EXCL_ROLES or s.get("keys"):
                continue
            if TASK_TITLE_RE.match((s.get("section_title") or "").strip()):
                continue
            if L.cue_hits(s["text"], contribution_cues()):
                continue          # "我们提出/结果："属于贡献，不是背景
            if RESULT_LIKE.search(s["text"]):
                continue          # 带指标数值的是结果
        elif s["role"] != "abstract" or s["keys"]:
            continue
        if len(s["text"]) < 40:
            continue
        if L.cue_hits(s["text"], contribution_cues()):
            continue          # 摘要里的"我们提出…"是贡献，不是背景
        if RESULT_LIKE.search(s["text"]):
            continue          # 摘要里的"达到 X BLEU"是结果，不是背景
        abstract_lead.append((s, []))
        if len(abstract_lead) >= 2:
            break
    picked = scope_pick + abstract_lead
    if not picked:
        picked = pick_sentences(sentences, bg_roles, L.PROBLEM_CUES)
    # 再补问题/约束句（跳过已被路线组占用的句子，避免同一句同时出现在
    # 背景与相关工作两个部分）
    for s, hits in pick_sentences(sentences, bg_roles, L.PROBLEM_CUES, limit=40):
        if s["sid"] in grouped_sids:
            continue
        if L.norm_ws(s["text"]).lower()[:160] in grouped_texts:
            continue          # 与某个路线组的描述句同文 → 属于相关工作部分
        if L.cue_hits(s["text"], L.GAP_CUES):
            continue          # 讲"没有前人做到"的句子属于空白部分，不重复进背景
        if any(s["sid"] == x[0]["sid"] for x in picked):
            continue
        # 摘要里带指标数值的句子是"结果"；"我们提出/我们达到"是贡献 —— 都不是背景
        if FLAT and RESULT_LIKE.search(s["text"]) and \
                L.cue_hits(s["text"], contribution_cues()):
            continue
        if s["role"] == "abstract":
            if RESULT_LIKE.search(s["text"]):
                continue
            if L.cue_hits(s["text"], contribution_cues()) and not re.search(
                    r"\b(however|but|yet|remains?|limit|challenge|difficult)\b",
                    s["text"], re.I):
                continue
        picked.append((s, hits))
        if len(picked) >= (10 if FLAT else 8):
            break
    if not picked:
        picked = pick_sentences(sentences, {"abstract", "intro"}, [r"."], limit=6)
    for s, hits in picked[:(18 if FLAT else 14)]:
        claims.append({
            "claim_id": None, "type": "background",
            "seed": s["text"], "sid": s["sid"], "pid": s["pid"], "page": s["page"],
            "evidence": [{"kind": "quote", "pid": s["pid"], "page": s["page"],
                          "sid": s["sid"], "quote": s["text"]}]
                        + [{"kind": "ref", "key": k} for k in s["keys"]],
            "evidence_role": "primary",
            "polarity": "negate" if L.has_negation(s["text"]) else "affirm",
            "modality": "hedged" if L.has_hedge(s["text"]) else "asserted",
            "numbers": L.numbers_in(s["text"]),
            "instantiated": True, "cue": hits[:3],
        })

    # ---- C2 相关工作：带引用点的描述句（按 ref 拆）
    for s in sentences:
        if not s["keys"]:
            continue
        if s["role"] in EXCL_ROLES:
            continue
        if re.search(r"参考文献|references?|bibliography", s.get("section_title") or "",
                     re.I):
            continue
        if rel_roles is not None and s["role"] not in rel_roles:
            continue
        desc = [card for card in (cards.get(k) for k in s["keys"]) if card]
        if not desc:
            continue
        roles = [c["evidence_role"] for c in desc]
        role = "primary" if "primary" in roles else (
            "secondary" if "secondary" in roles else "bibliography_only")
        claims.append({
            "claim_id": None, "type": "related",
            "seed": s["text"], "sid": s["sid"], "pid": s["pid"], "page": s["page"],
            "evidence": [{"kind": "quote", "pid": s["pid"], "page": s["page"],
                          "sid": s["sid"], "quote": s["text"]}]
                        + [{"kind": "ref", "key": k} for k in s["keys"]],
            "evidence_role": role,
            "work_ids": ["W_" + k for k in s["keys"]],
            "polarity": "negate" if L.has_negation(s["text"]) else "affirm",
            "modality": "hedged" if L.has_hedge(s["text"]) else "asserted",
            "numbers": L.numbers_in(s["text"]),
            "instantiated": True,
        })

    # ---- C3 空白
    gap_pick = pick_sentences(sentences, gap_roles,
                              L.GAP_CUES, limit=40)
    for s, hits in gap_pick[:10]:
        op = "uncovered_setting"
        for name, pats in GAP_OPS:
            if L.cue_hits(s["text"], pats):
                op = name
                break
        premises = [{"ref_key": k, "work_id": "W_" + k,
                     "limitation": (cards.get(k) or {}).get("limitations"),
                     "described_as": (cards.get(k) or {}).get("described_as", [])[:1]}
                    for k in s["keys"]]
        # 首创声明（据我们所知/第一个）：不是从别人缺口推出，单独标类
        self_novelty = bool(re.search(
            r"(to the best of our knowledge|we are the first|the first \w+ model|"
            r"据我们所知|本文首次|首次提出)", s["text"], re.I))
        claims.append({
            "claim_id": None, "type": "gap",
            "gap_kind": "self_novelty" if self_novelty else "derived",
            "contrast_groups": [g["group_id"] for g in groups] if self_novelty else [],
            "seed": s["text"], "sid": s["sid"], "pid": s["pid"], "page": s["page"],
            "evidence": [{"kind": "quote", "pid": s["pid"], "page": s["page"],
                          "sid": s["sid"], "quote": s["text"]}]
                        + [{"kind": "ref", "key": k} for k in s["keys"]],
            "evidence_role": "primary",
            "operation": op, "premises": premises,
            "polarity": "negate" if L.has_negation(s["text"]) else "affirm",
            "modality": "asserted" if self_novelty else (
                "hedged" if L.has_hedge(s["text"]) else "asserted"),
            "numbers": L.numbers_in(s["text"]),
            "instantiated": True,
        })

    # ---- C4 贡献
    contrib_pick = pick_sentences(sentences, ctr_roles,
                                  contribution_cues(), limit=60)
    # 收紧：贡献句必须带第一人称/本文立场，或（摘要/结论里）带具体数值结果。
    # 否则"have been established as state of the art"这类背景句会被误当贡献。
    FIRST_PERSON = re.compile(r"\b(we|our|us)\b|本文|我们|笔者", re.I)
    filtered = []
    for s, hits in contrib_pick:
        if META_ONLY.search(s["text"]):
            continue          # "本文贡献有三点"这类元句子不进贡献条目
        if FIRST_PERSON.search(s["text"]):
            filtered.append((s, hits))
            continue
        if FLAT and re.match(r"^\s*(结果|实验|评测)\s*[:：]", s["text"]) \
                and L.numbers_in(s["text"]):
            filtered.append((s, hits))  # 事实底稿显式标注的本工作结果
            continue
        if s["role"] in ("abstract", "conclusion") and L.numbers_in(s["text"]) and \
                re.search(r"\b(achiev|reach|obtain|improv|outperform|state[- ]of[- ]the[- ]art)\b",
                          s["text"], re.I):
            filtered.append((s, hits))
    contrib_pick = filtered
    if not contrib_pick:
        contrib_pick = pick_sentences(sentences, ctr_roles,
                                      [r"\bwe\b", r"我们", r"本文"], limit=6)
    kept_texts = []
    for s, hits in contrib_pick[:16]:
        words = set(L.content_words(s["text"]))
        if words and any(
                len(words & set(L.content_words(t))) / float(len(words)) >= 0.7
                for t in kept_texts):
            continue          # 摘要/引言/结论里的同一贡献只留一次（按包含度，不按 Jaccard）
        kept_texts.append(s["text"])
        kind, needs = classify_contribution(s["text"])
        _quant = bool(L.numbers_in(s["text"]))
        ev = [{"kind": "quote", "pid": s["pid"], "page": s["page"],
               "sid": s["sid"], "quote": s["text"]}]
        seen_ptr = set()
        for p in resolve_pointers(s["text"], paper) + resolve_by_concept(s["text"], paper):
            sig = (p.get("kind"), p.get("target") or p.get("value"))
            if sig in seen_ptr:
                continue
            seen_ptr.add(sig)
            ev.append(p)
        claims.append({
            "claim_id": None, "type": "contribution", "kind_hint": kind,
            "needs": needs,
            "quantitative_quote": _quant,
            "seed": s["text"], "sid": s["sid"], "pid": s["pid"], "page": s["page"],
            "evidence": ev, "evidence_role": "primary",
            "polarity": "negate" if L.has_negation(s["text"]) else "affirm",
            "modality": "hedged" if L.has_hedge(s["text"]) else "asserted",
            "numbers": L.numbers_in(s["text"]),
            "instantiated": True, "cue": hits[:2],
        })

    # ---- 编号 + 准入
    for i, c in enumerate(claims, 1):
        c["claim_id"] = f"K{i:03d}"
    for c in claims:
        verdict, reason = admit(c, cards, paper, refs_out, sentences)
        c["status"] = verdict
        c["reject_reason"] = reason
        if verdict == "rejected":
            rejected.append({"claim_id": c["claim_id"], "type": c["type"],
                             "seed": L.short(c["seed"], 100), "reason": reason})
    return claims, rejected


def classify_contribution(text):
    # 带具体数值的“达到/提升/优于”等结果声明是实证贡献；不能因同句出现
    # model/architecture 就在同分情况下误标为 method。
    if L.numbers_in(text) and re.search(
            r"\b(achiev\w*|reach(?:es|ed)?|obtain\w*|improv\w*|outperform\w*|"
            r"state[- ]of[- ]the[- ]art)\b|达到|提升|优于|^(结果|实验|评测)\s*[:：]",
            text, re.I):
        return "empirical", list(CONTRIB_KINDS["empirical"]["needs"])
    best, best_hits, needs = "method", 0, ["section", "equation"]
    for name, spec in CONTRIB_KINDS.items():
        hits = len(L.cue_hits(text, spec["cues"]))
        if hits > best_hits:
            best, best_hits, needs = name, hits, spec["needs"]
    return best, needs


def resolve_pointers(text, paper):
    """把句子里的 'Section 3.2' / 'Figure 2' / 'Table 1' 解析成真实存在的指针。"""
    out = []
    secs = {str(s.get("title") or ""): s for s in (paper.get("sections") or [])}
    sec_nums = {}
    for s in (paper.get("sections") or []):
        m = re.match(r"^(\d+(?:\.\d+)*)", str(s.get("title") or ""))
        if m:
            sec_nums[m.group(1)] = s
    figs = {str(f.get("aid") or ""): f for f in (paper.get("figures") or [])}
    tabs = {str(t.get("aid") or ""): t for t in (paper.get("tables") or [])}
    fig_nums = {}
    for f in (paper.get("figures") or []):
        m = re.search(r"(\d+)", str(f.get("aid") or "") + " " + str(f.get("caption") or ""))
        if m:
            fig_nums.setdefault(m.group(1), f)
    tab_nums = {}
    for t in (paper.get("tables") or []):
        m = re.search(r"(\d+)", str(t.get("aid") or "") + " " + str(t.get("caption") or ""))
        if m:
            tab_nums.setdefault(m.group(1), t)
    for m in L.XREF_RE.finditer(text):
        sec, fig, tab, eq, sec_cn, fig_cn, tab_cn = m.groups()
        raw = m.group(0)
        if sec:
            tgt = sec_nums.get(sec)
            out.append({"kind": "section", "target": f"§{sec}", "raw": raw,
                        "resolved": bool(tgt),
                        "title": (tgt or {}).get("title"),
                        "sid": (tgt or {}).get("sid")})
        elif fig:
            tgt = fig_nums.get(fig)
            out.append({"kind": "figure", "target": f"Fig.{fig}", "raw": raw,
                        "resolved": bool(tgt), "aid": (tgt or {}).get("aid"),
                        "page": (tgt or {}).get("page")})
        elif tab:
            tgt = tab_nums.get(tab)
            out.append({"kind": "table", "target": f"Table {tab}", "raw": raw,
                        "resolved": bool(tgt), "aid": (tgt or {}).get("aid"),
                        "page": (tgt or {}).get("page")})
        elif eq:
            out.append({"kind": "equation", "target": f"Eq.({eq})", "raw": raw,
                        "resolved": any(e.get("aid") for e in paper.get("equations") or [])})
        elif sec_cn:
            out.append({"kind": "section", "target": f"§{sec_cn}", "raw": raw,
                        "resolved": bool(sec_nums.get(sec_cn))})
        elif fig_cn:
            out.append({"kind": "figure", "target": f"图{fig_cn}", "raw": raw,
                        "resolved": bool(fig_nums.get(fig_cn))})
        elif tab_cn:
            out.append({"kind": "table", "target": f"表{tab_cn}", "raw": raw,
                        "resolved": bool(tab_nums.get(tab_cn))})
    return out


def admit(claim, cards, paper, refs_out, sentences):
    """准入：事实论断必须有证据；二手/仅有书目信息的转述不得升级为结论。"""
    kind = claim["type"]
    quotes = [e for e in claim["evidence"] if e["kind"] == "quote"]
    if not quotes:
        return "rejected", "没有原文 quote 锚点"
    for q in quotes:
        if not q.get("quote"):
            return "rejected", "quote 为空"
    if kind == "related":
        roles = [ (cards.get(k) or {}).get("evidence_role")
                  for k in (e["key"] for e in claim["evidence"] if e["kind"] == "ref") ]
        if roles and all(r == "bibliography_only" for r in roles):
            has_desc = any((cards.get(k) or {}).get("described_as") for k in
                           (e["key"] for e in claim["evidence"] if e["kind"] == "ref"))
            if not has_desc:
                return "rejected", ("该工作只有书目信息（bibliography_only），"
                                    "材料里没有任何对它的描述；不得生成结论/条件/局限")
    if kind == "contribution":
        needs = claim.get("needs") or []
        ptrs = [e for e in claim["evidence"] if e["kind"] in
                ("section", "figure", "table", "equation", "result_sentence", "number")]
        resolved = [p for p in ptrs if p.get("resolved")]
        # 事实底稿没有章节号/图表号：此时"贡献句自己带着可回溯的数值"就是它的证据，
        # 依据写进 evidence_basis，避免为了满足指针要求而编造 §/Fig 引用。
        if not resolved and claim.get("quantitative_quote"):
            claim["evidence_basis"] = ("材料为事实底稿（无章节/图表编号），"
                                       "贡献句自带可回溯数值，以该句 pid+quote 为证据")
            resolved = [{"kind": "quote", "resolved": True,
                         "basis": "factsheet_self_evident"}]
        if needs and not resolved:
            return "rejected", (f"贡献句没有可解析的证据指针（需要 {'/'.join(needs)}）；"
                                f"按题面「对得上」要求，未对齐的贡献不得当作已完成贡献")
    if kind == "gap":
        premises = claim.get("premises") or []
        if claim.get("gap_kind") == "self_novelty":
            # "据我们所知，我们是第一个…" 这类首创声明不是从别人缺口推出来的，
            # 必须显式标注，且要求存在可核查的对照路线
            if not claim.get("contrast_groups"):
                return "rejected", "首创声明没有可对照的路线组，无法核查「首次」的边界"
            return "admitted", ""
        if not premises:
            return "rejected", "空白句没有引用任何已引文献，推不出空白"
        if not any(p.get("ref_key") for p in premises):
            return "rejected", "空白句的 premises 为空"
    return "admitted", ""


# ------------------------------------------------------------------ 路线分组
def build_groups(sentences, cards, refs_out):
    """候选组来自目标论文自己的 related/intro 描述句（一题一文的真实分组依据）。

    材料没有这些章节时（事实底稿/要点清单）退到"任何带引用点的正文句"，
    否则相关工作会一个字都出不来。
    """
    seeds = []
    for s in sentences:
        if not s["keys"]:
            continue
        if s["role"] not in ("related", "intro"):
            continue
        seeds.append(s)
    if not seeds:
        for s in sentences:
            if not s["keys"] or s["role"] in EXCL_ROLES:
                continue
            if re.search(r"参考文献|references?|bibliography",
                         s.get("section_title") or "", re.I):
                continue
            if TASK_TITLE_RE.match((s.get("section_title") or "").strip()):
                continue
            seeds.append(s)
    groups = []
    for s in seeds:
        placed = False
        for g in groups:
            if set(g["member_keys"]) & set(s["keys"]):
                for k in s["keys"]:
                    if k not in g["member_keys"]:
                        g["member_keys"].append(k)
                g["sentences"].append({"sid": s["sid"], "pid": s["pid"],
                                       "page": s["page"], "quote": s["text"],
                                       "keys": list(s["keys"])})
                placed = True
                break
        if not placed:
            groups.append({"member_keys": list(s["keys"]),
                           "sentences": [{"sid": s["sid"], "pid": s["pid"],
                                          "page": s["page"], "quote": s["text"],
                                          "keys": list(s["keys"])}]})
    # 合并：成员重合度 ≥ 50% 的组
    merged = True
    while merged and len(groups) > 1:
        merged = False
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                a, b = set(groups[i]["member_keys"]), set(groups[j]["member_keys"])
                if not a or not b:
                    continue
                if len(a & b) / float(min(len(a), len(b))) >= 0.5:
                    groups[i]["member_keys"] += [k for k in b if k not in a]
                    groups[i]["sentences"] += groups[j]["sentences"]
                    groups.pop(j)
                    merged = True
                    break
            if merged:
                break

    # 同段落里的"限制/难点"句：常常不带引用编号（"This makes it more difficult…"），
    # 但它就是该路线的局限。取同段内紧跟在路线句之后的那一句，不要串到别的路线。
    pids = {s["pid"] for g in groups for s in g["sentences"]}
    ctx_by_pid = {}
    for s in sentences:
        if s["pid"] not in pids or s["keys"]:
            continue
        if L.cue_hits(s["text"], L.LIMIT_CUES) or \
                L.cue_hits(s["text"], [r"more difficult", r"however", r"remains?",
                                       r"precludes?", r"limit", r"grows in", r"cost",
                                       r"难以", r"受限于", r"瓶颈"]):
            ctx_by_pid.setdefault(s["pid"], []).append(
                {"sid": s["sid"], "pid": s["pid"], "page": s["page"],
                 "quote": s["text"]})
    for g in groups:
        ctx = []
        for s in g["sentences"]:
            cand = [c for c in ctx_by_pid.get(s["pid"], []) if c["sid"] > s["sid"]]
            cand.sort(key=lambda c: c["sid"])
            for c in cand[:1]:
                if c["sid"] not in [x["sid"] for x in ctx]:
                    ctx.append(c)
        g["context_limitation_sentences"] = ctx

    out = []
    for idx, g in enumerate(groups, 1):
        members = []
        for k in g["member_keys"]:
            c = cards.get(k) or {}
            members.append({"ref_key": k, "work_id": "W_" + k,
                            "label": c.get("label"), "year": (c.get("metadata") or {}).get("year"),
                            "evidence_role": c.get("evidence_role"),
                            "described": bool(c.get("described_as")),
                            "limitations": bool(c.get("limitations"))})
        text_blob = " ".join(x["quote"] for x in g["sentences"])
        title_blob = " ".join((cards.get(k) or {}).get("metadata", {}).get("title") or ""
                              for k in g["member_keys"])
        dim, dim_scores = classify_dimension(text_blob, title_blob)
        label = label_group(g["member_keys"], cards, text_blob, g["sentences"])
        if len(g["member_keys"]) == 1:
            # 只有一篇工作的"组"不是一个路线，用工作名当标签，不要从单句里造短语
            only = cards.get(g["member_keys"][0]) or {}
            title = (only.get("metadata") or {}).get("title") or ""
            label = L.short(title, 60).rstrip(".") or only.get("label") or "single work"
            dim = "single_work"
        cross = [x for x in g["sentences"]
                 if len(x.get("keys") or []) >= 2 or count_keys_in(x["quote"]) >= 2 or re.search(
                     r"\b(all of (these|which)|both|whereas|while|compared (to|with)|"
                     r"unlike|in contrast)\b", x["quote"], re.I)]
        out.append({
            "group_id": f"G{idx:02d}", "label": label, "dimension": dim,
            "dimension_scores": dim_scores,
            "label_candidates": label_candidates(g["member_keys"], cards,
                                                 text_blob, g["sentences"]),
            "label_source": "deterministic",
            "member_keys": g["member_keys"],
            "members": members,
            "sentences": g["sentences"],
            "cross_work_sentences": cross,
            "n_members": len(members),
            "n_with_description": sum(1 for m in members if m["described"]),
            "has_cross_work_comparison": bool(cross),
            "context_limitation_sentences": g.get("context_limitation_sentences") or [],
            "status": ("ok" if len(members) >= 2 and cross else
                       ("single_work" if len(members) < 2 else "needs_comparison")),
        })
    # 未被任何组覆盖的被引工作
    grouped = {k for g in out for k in g["member_keys"]}
    ungrouped = [k for k in (r["key"] for r in refs_out["items"]) if k not in grouped]
    return out, ungrouped


def count_keys_in(text):
    """句子里出现了几个不同的引用编号（用于判"跨工作比较句"）。"""
    nums = set()
    for m in L.CITE_NUM_RE.finditer(text or ""):
        for part in re.split(r"[,;]", m.group(1)):
            part = part.strip()
            if part.isdigit():
                nums.add(part)
            else:
                rng = re.match(r"^(\d+)\s*[-\u2013]\s*(\d+)$", part)
                if rng and 0 < int(rng.group(2)) - int(rng.group(1)) <= 60:
                    for i in range(int(rng.group(1)), int(rng.group(2)) + 1):
                        nums.add(str(i))
    return len(nums)


def classify_dimension(text_blob, title_blob):
    scores = {}
    blob = f"{text_blob} {title_blob}".lower()
    for name, kws in L.DIMENSIONS.items():
        scores[name] = sum(blob.count(k.lower()) for k in kws)
    best = max(scores.items(), key=lambda kv: kv[1])[0] if scores else "method_route"
    return best, scores


def label_group(keys, cards, text_blob, group_sentences=None):
    """组标签：从组内描述句里抽「反复出现的名词短语」，题名里也出现的优先。"""
    titles = [((cards.get(k) or {}).get("metadata", {}).get("title") or "").lower()
              for k in keys]
    blob = " ".join([text_blob or ""] +
                    [s.get("quote") or "" for s in (group_sentences or [])] +
                    [(cards.get(k) or {}).get("metadata", {}).get("title") or ""
                     for k in keys])
    toks = re.findall(r"[A-Za-z][A-Za-z\-]+", blob)

    def ok(tok):
        low = tok.lower()
        if len(low) < 4 or low in L.DEFAULT_STOPWORDS or low in GENERIC_TERMS:
            return False
        if low in BAD_PHRASE_HEAD:
            return False
        return True

    n_sent = max(1, len(group_sentences or []))
    first_sent = ((group_sentences or [{}])[0].get("quote") or "").lower()
    freq = {}
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            gram = toks[i:i + n]
            if not ok(gram[0]) or not all(ok(t) for t in gram):
                continue
            phrase = " ".join(t.lower() for t in gram)
            hits = sum(1 for s in (group_sentences or [])
                       if phrase in (s.get("quote") or "").lower())
            n_titles = sum(1 for t in titles if phrase in t)
            if hits == 0 and n_titles < 2:
                continue          # 只在一处出现 → 是某个成员的专名，不是路线名
            score = n * (1 + hits) + (2 * n if n_titles >= 2 else 0) \
                + (n if phrase in first_sent else 0)
            if score > freq.get(phrase, 0):
                freq[phrase] = score
    if not freq:
        return "未命名路线"
    ranked = sorted(freq.items(), key=lambda kv: (-kv[1], -len(kv[0].split())))
    lab = ranked[0][0]
    # 去掉尾部的功能词（"computational efficiency through" → "computational efficiency"）
    words = lab.split()
    while words and words[-1].lower() in (L.DEFAULT_STOPWORDS | BAD_PHRASE_HEAD):
        words.pop()
    return " ".join(words) or lab


def label_candidates(keys, cards, text_blob, group_sentences, top=5):
    titles = [((cards.get(k) or {}).get("metadata", {}).get("title") or "").lower()
              for k in keys]
    blob = " ".join([text_blob or ""] +
                    [s.get("quote") or "" for s in (group_sentences or [])] +
                    [(cards.get(k) or {}).get("metadata", {}).get("title") or ""
                     for k in keys])
    toks = re.findall(r"[A-Za-z][A-Za-z\-]+", blob)
    cand = {}

    def ok(tok):
        low = tok.lower()
        return (len(low) >= 4 and low not in L.DEFAULT_STOPWORDS
                and low not in GENERIC_TERMS and low not in BAD_PHRASE_HEAD)

    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            gram = toks[i:i + n]
            if not ok(gram[0]) or not all(ok(t) for t in gram):
                continue
            phrase = " ".join(t.lower() for t in gram)
            hits = sum(1 for s in (group_sentences or [])
                       if phrase in (s.get("quote") or "").lower())
            n_titles = sum(1 for t in titles if phrase in t)
            score = n * (1 + hits) + (2 * n if n_titles >= 2 else 0)
            if score > cand.get(phrase, 0):
                cand[phrase] = score
    return [p for p, _ in sorted(cand.items(), key=lambda kv: (-kv[1], -len(kv[0])))[:top]]


# ------------------------------------------------------------------ 空白链
def build_gap_chains(claims, cards, groups, sentences=None):
    """空白链 = 已引文献的实际限制（premises）+ 推理操作 + 本文哪条贡献回应。

    两个来源：
      a) 目标论文里直接的空白句（可能带引用，也可能只是首创声明）；
      b) 由路线组推导出来的空白：该组多位成员的描述句里都出现了限制线索，
         即"这条路线共同受限于 X"——这是题面要求的"由已引文献的缺口推出"。
    """
    gaps, contribs = [], [c for c in claims if c["type"] == "contribution"
                          and c["status"] == "admitted"]

    def best_response(seed):
        cw = set(L.content_words(seed))
        best, best_score = None, 0.0
        for k in contribs:
            kw = set(L.content_words(k["seed"]))
            if not cw or not kw:
                continue
            score = len(cw & kw) / float(len(cw | kw))
            if score > best_score:
                best, best_score = k, score
        return best, best_score

    for c in claims:
        if c["type"] != "gap":
            continue
        premises = []
        for p in c.get("premises") or []:
            card = cards.get(p["ref_key"]) or {}
            premises.append({
                "ref_key": p["ref_key"], "work_id": p["work_id"],
                "work_label": card.get("label"),
                "limitation": card.get("limitations"),
                "has_limitation_quote": bool(card.get("limitations"))})
        best, best_score = best_response(c["seed"])
        is_self = c.get("gap_kind") == "self_novelty"
        if is_self:
            st = "ok" if (c.get("contrast_groups") and best) else "needs_response"
        else:
            st = (c["status"] if c["status"] == "rejected" else
                  ("ok" if premises and best else "needs_response"))
        gaps.append({
            "gap_id": "P" + c["claim_id"][1:], "claim_id": c["claim_id"],
            "source": "paper_gap_sentence", "gap_kind": c.get("gap_kind"),
            "needs_scope_bound": is_self,
            "statement": c["seed"], "sid": c["sid"], "pid": c["pid"], "page": c["page"],
            "operation": c.get("operation"),
            "operation_label": {"shared_limitation": "共同限制",
                                "uncovered_setting": "未覆盖场景",
                                "conflicting_results": "结论冲突"}.get(
                                    c.get("operation"), c.get("operation")),
            "premises": premises, "n_premises": len(premises),
            "n_premises_with_limitation": sum(1 for p in premises
                                              if p["has_limitation_quote"]),
            "response_contribution_ids": [best["claim_id"]] if best else [],
            "response_score": round(best_score, 3),
            "status": st,
            "contrast_groups": c.get("contrast_groups") or [],
        })

    # b) 由路线组推导空白
    for g in groups:
        lim_members = []
        for m in g["members"]:
            card = cards.get(m["ref_key"]) or {}
            lim = card.get("limitations")
            (lim_members.append({"ref_key": m["ref_key"], "work_id": m["work_id"],
                                 "work_label": card.get("label"),
                                 "limitation": lim,
                                 "has_limitation_quote": bool(lim)})
             if lim else lim_members.append({
                 "ref_key": m["ref_key"], "work_id": m["work_id"],
                 "work_label": card.get("label"), "limitation": None,
                 "has_limitation_quote": False}))
        n_lim = sum(1 for x in lim_members if x["has_limitation_quote"])
        ctx = g.get("context_limitation_sentences") or []
        if g["n_members"] < 2:
            continue
        if n_lim == 0 and not ctx:
            continue
        seed = "；".join(
            [f"{p['work_label']}：{L.short((p['limitation'] or {}).get('quote') or '', 120)}"
             for p in lim_members if p["has_limitation_quote"]] +
            [L.short(c["quote"], 120) for c in ctx])
        best, best_score = best_response(seed or g["label"])
        gaps.append({
            "gap_id": f"P{len(gaps) + 1:03d}", "claim_id": None,
            "source": "route_derived", "gap_kind": "derived",
            "statement": (f"路线组 {g['group_id']}（{g['label']}）在原文描述中附带"
                          f"{n_lim} 条成员局限与 {len(ctx)} 条路线级限制"),
            "sid": None, "pid": None, "page": None,
            "operation": "shared_limitation", "operation_label": "共同限制",
            "premises": lim_members, "n_premises": len(lim_members),
            "n_premises_with_limitation": n_lim,
            "route_limitation_sentences": ctx,
            "group_id": g["group_id"],
            "response_contribution_ids": [best["claim_id"]] if best else [],
            "response_score": round(best_score, 3),
            "status": "ok" if ((n_lim or ctx) and best) else "needs_response",
            "contrast_groups": [g["group_id"]],
        })
    return gaps


def build_contribution_matrix(claims, paper, sentences):
    """贡献 × 证据：章节/图/表/公式/结果句，逐条对得上。"""
    out = []
    for c in claims:
        if c["type"] != "contribution":
            continue
        ptrs = [e for e in c["evidence"] if e["kind"] in
                ("section", "figure", "table", "equation")]
        # 结果句：结果/讨论章节里与贡献句共享 ≥2 个内容词、且带数字的句子
        cw = set(L.content_words(c["seed"]))
        result_sents = []
        for s in sentences:
            if s["role"] not in ("result", "discussion", "conclusion"):
                continue
            if not L.numbers_in(s["text"]):
                continue
            sw = set(L.content_words(s["text"]))
            if len(cw & sw) >= 2:
                result_sents.append({"sid": s["sid"], "pid": s["pid"], "page": s["page"],
                                     "quote": s["text"],
                                     "numbers": L.numbers_in(s["text"])[:6]})
            if len(result_sents) >= 3:
                break
        kinds = sorted({p["kind"] for p in ptrs if p.get("resolved")})
        if c.get("evidence_basis") == ("材料为事实底稿（无章节/图表编号），"
                                       "贡献句自带可回溯数值，以该句 pid+quote 为证据"):
            kinds.append("quote")
        if result_sents:
            kinds.append("result_sentence")
        out.append({
            "claim_id": c["claim_id"], "kind_hint": c.get("kind_hint"),
            "needs": c.get("needs") or [],
            "statement": c["seed"],
            "sid": c["sid"], "pid": c.get("pid"), "page": c["page"],
            "pointers": ptrs,
            "evidence_basis": c.get("evidence_basis"),
            "result_sentences": result_sents,
            "satisfied_kinds": kinds,
            "aligned": bool((set(c.get("needs") or []) & set(kinds))
                            or c.get("evidence_basis")),
            "status": ("aligned" if set(c.get("needs") or []) & set(kinds)
                       else ("partial" if kinds else "unaligned")),
        })
    return out


# ------------------------------------------------------------------ 覆盖闭环
def close_coverage(plan, claims, groups, cards, refs_out):
    admitted = [c for c in claims if c["status"] == "admitted"]
    by_type = {}
    for c in admitted:
        by_type.setdefault(c["type"], []).append(c)
    if by_type.get("background"):
        for it in plan["items"]:
            if it["kind"] == "part" and it["id"] == "background":
                it["status"] = "covered"
                it["reason"] = f"{len(by_type['background'])} 条背景/问题论断有原文锚点"
    if by_type.get("related") or groups:
        for it in plan["items"]:
            if it["kind"] == "part" and it["id"] == "related":
                ok = [g for g in groups if g["status"] == "ok"]
                it["status"] = "covered" if ok else "partial"
                it["reason"] = (f"{len(groups)} 个路线组，其中 {len(ok)} 组满足"
                                f"「≥2 工作 + 跨工作比较」")
    if by_type.get("gap"):
        for it in plan["items"]:
            if it["kind"] == "part" and it["id"] == "gap":
                it["status"] = "covered"
                it["reason"] = f"{len(by_type['gap'])} 条空白论断，均有引用前提"
    if by_type.get("contribution"):
        for it in plan["items"]:
            if it["kind"] == "part" and it["id"] == "contribution":
                it["status"] = "covered"
                it["reason"] = f"{len(by_type['contribution'])} 条贡献论断进入准入"
    # 工作覆盖：以参考文献全集为分母
    used = refs_out["checks"]["used_by"]
    grouped = {k for g in groups for k in g["member_keys"]}
    for it in plan["items"]:
        if it["kind"] != "work":
            continue
        k = it["id"]
        if k in grouped:
            it["status"] = "covered"
            it["reason"] = "已进入某一路线组"
        elif k in used:
            it["status"] = "covered"
            it["reason"] = "在目标论文中被引用，但未进入路线分组（可在稿中作为"
            it["reason"] += "背景引用或明确排除）"
        else:
            it["status"] = "excluded"
            it["reason"] = "目标论文正文没有引用点（uncited）；不纳入相关工作"
    for it in plan["items"]:
        if it["kind"] == "scope" and it["status"] == "pending":
            it["status"] = "partial"
            it["reason"] = "case.json 点名的范围项；请在稿中显式覆盖或说明排除原因"
    total = [it for it in plan["items"] if it["status"] in ("covered", "partial", "missing", "excluded")]
    plan["summary"] = {
        "total": len(total),
        "covered": sum(1 for it in total if it["status"] == "covered"),
        "partial": sum(1 for it in total if it["status"] == "partial"),
        "missing": sum(1 for it in total if it["status"] == "missing"),
        "excluded": sum(1 for it in total if it["status"] == "excluded"),
    }
    return plan


# ------------------------------------------------------------------ 证据包
def build_evidence_pack(meta, claims, cards, groups, gaps, matrix, plan, budget=18000):
    L_ = []
    L_.append("# 证据包（给写作模型的最小输入；只含可核验素材）")
    L_.append("")
    L_.append(f"- 目标论文：{meta['title']}（{meta['year'] or '年份未取到'}）"
              f" 引用风格={meta['style']}  句子数={meta['n_sentences']}")
    L_.append(f"- 被引工作 {len(cards)} 条；路线组 {len(groups)} 个；准入论断 "
              f"{sum(1 for c in claims if c['status'] == 'admitted')} 条；"
              f"被拒 {sum(1 for c in claims if c['status'] == 'rejected')} 条")
    L_.append("")
    L_.append("## 硬规则（违反即被 gate 拦下）")
    for r in ["只能使用本包里的 quote 与 ref key；不得新增文献、数字或结论。",
              "evidence_role=bibliography_only 的工作只能被「列出」，"
              "不得描述其结论/条件/局限。",
              "evidence_role=secondary 的转述只能说「本文如此描述」，"
              "不得写成「已核对原文」。",
              "原文 hedged（may/suggest）不得写成 asserted（does/proves）；"
              "原文 correlates/associated 不得写成 causes。",
              "每条贡献必须挂一条已解析指针（§/Fig./Table/公式）或结果句。"]:
        L_.append(f"- {r}")
    L_.append("")
    L_.append("## Agent 写作任务（正式稿必须执行，不要只运行脚本）")
    for r in [
        "读取本包后，直接把证据约束下的自由成稿写入 /app/work/agent_draft.md；"
        "不要复制本说明，不要增加文件级标题、前言或写作过程。",
        "正文只用四个二级标题：## 1 研究背景、## 2 相关工作、"
        "## 3 研究空白、## 4 贡献；标题也可使用 case 指定的目标语言。",
        f"目标语言={meta.get('language') or '按 case.json'}；"
        f"引用风格={meta.get('style')}；受众={meta.get('audience') or '按 task.md'}。",
        "每个事实句末尾挂 ⟦Kxxx⟧；涉及他人工作时挂 ⟦Kxxx@Rxx,Ryy⟧。"
        "不要手写原论文的 [n]，compose 会按稿内首次出现顺序生成可见引用。",
        "纯连接句或明确的作者判断可以不挂标记；不得用无标记句承载新事实。"
        "无效 K/R 会触发 H15，引用未出现在正文会触发 H16。",
        "重新组织与改写，不连续复制种子句。背景落到具体问题与约束；"
        "相关工作按下列路线分组并作同维度比较；空白从限制推出并连接贡献；"
        "贡献逐条对应指针，不夸大结论。",
        "路线小标题写成行首 **路线名。**；写完运行 compose.py → export_draft.py → gate.py，"
        "按 verify_report.md 只修具名问题句。",
    ]:
        L_.append(f"- {r}")
    L_.append("")
    L_.append("## 路线、空白与贡献地图（优先覆盖，不得省略贡献）")
    for g in groups:
        L_.append(f"- {g['group_id']} [{g.get('dimension')}] {g.get('label')}: "
                  f"members={','.join(g.get('member_keys') or [])}; "
                  f"cross_work={g.get('has_cross_work_comparison')}")
    for g in gaps:
        L_.append(f"- {g.get('gap_id')} [{g.get('status')}] operation={g.get('operation')}; "
                  f"premises={','.join(p.get('ref_key') or '' for p in g.get('premises') or [])}; "
                  f"response={','.join(g.get('response_contribution_ids') or []) or '未匹配'}; "
                  f"statement={L.short(g.get('statement'), 180)}")
    for m in matrix:
        ptrs = [str(p.get("target") or p.get("value")) for p in m.get("pointers") or []
                if p.get("resolved")]
        L_.append(f"- {m.get('claim_id')} [{m.get('kind_hint')}] aligned={m.get('aligned')}; "
                  f"pointers={','.join(ptrs) or '见结果句'}; "
                  f"statement={L.short(m.get('statement'), 180)}")
    L_.append("")
    for c in claims:
        if c["status"] != "admitted":
            continue
        L_.append(f"### {c['claim_id']} [{c['type']}] role={c['evidence_role']} "
                  f"pol={c['polarity']} mod={c['modality']}")
        L_.append(f"seed: {c['seed']}")
        for e in c["evidence"]:
            if e["kind"] == "quote":
                L_.append(f"  quote({e['pid']} p.{e['page']}): {L.short(e['quote'], 220)}")
            elif e["kind"] == "ref":
                card = cards.get(e["key"]) or {}
                L_.append(f"  ref {e['key']} = {card.get('label')} "
                          f"[{card.get('evidence_role')}] "
                          f"{L.short((card.get('metadata') or {}).get('title'), 80)}")
            else:
                L_.append(f"  {e['kind']} {e.get('target') or e.get('value')} "
                          f"resolved={e.get('resolved')}")
        L_.append("")
        if sum(len(x) for x in L_) > budget:
            L_.append("[证据包按字符预算截断；完整内容见 claims.json]")
            break
    if len(L_) < 40:
        L_.append("## 路线组")
        for g in groups:
            L_.append(f"- {g['group_id']} {g['label']} [{g['dimension']}] "
                      f"成员={','.join(g['member_keys'])} status={g['status']}")
    return "\n".join(L_) + "\n"


def main(argv=None):
    L.reconfigure_stdio()
    ap = argparse.ArgumentParser(description="工作卡 + 论断准入 + 分组 + 空白链 + 贡献对照 + 覆盖")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args(argv)
    w = args.work

    lib = L.load_json(os.path.join(w, "library.json"))
    if not lib:
        L.log("缺少 library.json；先跑 ingest.py", "cards")
        return 2
    if lib.get("status") == "failed":
        L.log("library.json 为 failed，本步无法继续", "cards")
        return 2
    mid = lib.get("primary")
    mat = next((m for m in lib["materials"] if m["mid"] == mid), None)
    paper = L.load_json(os.path.join(w, "mats", mid, "paper.json"), {}) if mat else {}
    refs_out = L.load_json(os.path.join(w, "refs.json"), {}) or {"items": [], "checks": {}}
    insp = L.load_json(os.path.join(w, "sentences.json"), {}) or {"items": []}
    sentences = insp.get("items") or []

    cards = build_work_cards(lib, paper, refs_out, sentences)
    groups, ungrouped = build_groups(sentences, cards, refs_out)
    claims, rejected = build_claims(lib, paper, refs_out, sentences, cards, groups)
    gaps = build_gap_chains(claims, cards, groups, sentences)
    matrix = build_contribution_matrix(claims, paper, sentences)
    plan = close_coverage(lib.get("coverage_plan") or {"items": [], "denominator": {}},
                          claims, groups, cards, refs_out)

    case_seen = L.load_json(os.path.join(w, "case_seen.json"), {}) or {}
    case_info = L.case_meta(case_seen)
    meta = {"title": (paper.get("meta") or {}).get("title"),
            "year": (paper.get("meta") or {}).get("year"),
            "style": refs_out.get("style"),
            "language": case_info.get("language"),
            "audience": case_info.get("audience"),
            "n_sentences": len(sentences),
            "n_refs": refs_out.get("count"),
            "primary": mid}

    out = {"schema": "intro-related-work/claims/v1",
           "meta": meta, "claims": claims, "rejected": rejected,
           "work_cards": cards, "groups": groups, "ungrouped": ungrouped,
           "gap_chains": gaps, "contribution_matrix": matrix,
           "coverage": plan,
           "stats": {
               "claims_total": len(claims),
               "admitted": sum(1 for c in claims if c["status"] == "admitted"),
               "rejected": len(rejected),
               "by_type": {t: sum(1 for c in claims
                                  if c["type"] == t and c["status"] == "admitted")
                           for t in L.PART_IDS},
               "works": len(cards),
               "works_primary": sum(1 for c in cards.values()
                                    if c["evidence_role"] == "primary"),
               "works_secondary": sum(1 for c in cards.values()
                                      if c["evidence_role"] == "secondary"),
               "works_bibliography_only": sum(1 for c in cards.values()
                                              if c["evidence_role"] == "bibliography_only"),
               "groups": len(groups),
               "groups_ok": sum(1 for g in groups if g["status"] == "ok"),
               "gaps": len(gaps),
               "gaps_ok": sum(1 for g in gaps if g["status"] == "ok"),
               "contributions": len(matrix),
               "contributions_aligned": sum(1 for m in matrix if m["aligned"]),
               "coverage": plan.get("summary"),
           }}
    L.save_json(os.path.join(w, "claims.json"), out)
    L.save_text(os.path.join(w, "evidence_pack.md"),
                build_evidence_pack(meta, claims, cards, groups, gaps, matrix, plan))

    # 人读件
    md = ["# 论断准入台账", "",
          f"- 论断 {len(claims)}，准入 {out['stats']['admitted']}，"
          f"被拒 {len(rejected)}",
          f"- 工作卡 {len(cards)}：primary {out['stats']['works_primary']} / "
          f"secondary {out['stats']['works_secondary']} / "
          f"bibliography_only {out['stats']['works_bibliography_only']}",
          f"- 路线组 {len(groups)}（满足跨工作比较 {out['stats']['groups_ok']}）",
          f"- 空白链 {len(gaps)}（成立 {out['stats']['gaps_ok']}）",
          f"- 贡献 {len(matrix)}（已对齐证据 {out['stats']['contributions_aligned']}）", ""]
    if rejected:
        md += ["## 被拒论断（准入未通过，不进入正文）", ""]
        for r in rejected:
            md.append(f"- `{r['claim_id']}` [{r['type']}] {r['reason']}")
            md.append(f"  - 种子句：{r['seed']}")
        md.append("")
    md += ["## 路线组", ""]
    for g in groups:
        md.append(f"### {g['group_id']} {g['label']} · {g['dimension']} · {g['status']}")
        md.append(f"成员：{', '.join(g['member_keys'])}；跨工作比较句 {len(g['cross_work_sentences'])} 条")
        for s in g["sentences"][:4]:
            md.append(f"- ({s['sid']} p.{s['page']}) {L.short(s['quote'], 160)}")
        md.append("")
    if ungrouped:
        md += ["## 未进入任何路线组的工作（不计入相关工作）", "",
               "- " + ", ".join(ungrouped), ""]
    md += ["## 空白链", ""]
    for g in gaps:
        md.append(f"### {g['gap_id']} [{g['operation_label']}] {g['status']}")
        md.append(f"- 空白句：{L.short(g['statement'], 200)}")
        md.append(f"- 前提：{', '.join(p['ref_key'] for p in g['premises']) or '（无）'}"
                  f"（其中 {g['n_premises_with_limitation']} 条有明确局限句）")
        md.append(f"- 回应贡献：{', '.join(g['response_contribution_ids']) or '（未匹配）'}")
        md.append("")
    L.save_text(os.path.join(w, "claims.md"), "\n".join(md) + "\n")

    print(json.dumps(out["stats"], ensure_ascii=False))
    L.log(f"claims admitted={out['stats']['admitted']} rejected={len(rejected)} "
          f"groups={len(groups)} gaps={len(gaps)} contribs={len(matrix)}", "cards")
    return 0


if __name__ == "__main__":
    sys.exit(main())
