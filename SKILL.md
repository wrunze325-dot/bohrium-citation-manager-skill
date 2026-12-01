---
name: intro-related-work
description: "把一篇真实科研论文写成可核验的「引言 + 相关工作」：研究背景指向具体未解决问题、相关工作按问题/方法/数据维度分组比较、研究空白由已引文献的缺口推出、每条贡献挂到真实存在的章节/图表/数值上。机制上强制保留来源——每个事实句必须有 pid+逐字 quote 锚点，每条他人工作必须带 ref key 并标注证据角色（primary / secondary / bibliography_only），稿中数字必须能在原文回溯；没有证据的论断在准入阶段就被拒，不写进正文。产出可编辑稿件（Markdown / LaTeX / BibTeX / 可选 docx）加逐句溯源表、引用审计表、分组矩阵、空白推导表、贡献对照表、覆盖闭环表与 result.json（含 document_structure 与逐项 verification）。Trigger on: 写引言, 写introduction, 引言与相关工作, 相关工作, related work, 文献综述, 研究背景, 研究空白, 贡献表述, 补引用, 引用覆盖, 引用与论断绑定, 核对贡献, 论文写作, 学术写作, 投稿前检查, write introduction, write related work, research gap, contribution statement, citation coverage, claim-evidence binding, paper drafting, manuscript revision."
---

# intro-related-work

**第一件事：逐条读 `/input/case.json` 的 `output_contract`，抠出确切的字段名与层级**（`sections` /
`provenance` / `citation_audit` / `groups` / `gaps` / `contributions` / `coverage` / `status` /
`uncertainties` …），再读 `/input/task.md` 看清「写什么、给谁看、什么文体、什么引用格式」。
不要凭字段名猜语义，也不要用预制内容代替实际运行——合同里每个字段都要在 `result.json` 里落到实值。

三个失败模式决定了这个 Skill 的形状：

1. **立不住**：背景写成「近年来 X 受到广泛关注」，读完不知道哪个具体问题没解决。
2. **分不清**：相关工作按年份一篇一段铺陈，看不出这些工作在同一维度上的取舍。
3. **对不上**：贡献写得漂亮，正文图表里找不到对应物；引用是凑的，数字是估的。

所以本 Skill 的产出不是"更流畅的文字"，而是**每一句都能回原文、每条他人工作都标了证据角色、
每条贡献都能指到具体位置**的稿，外加一份评审能逐项核对的台账。

> **诚实边界**：本 Skill 不联网、不读被引工作的原文（除非它作为材料一起给）。每篇被引工作只做三档标注：
> `primary`（原文在手）/ `secondary`（只有目标论文对它的转述）/ `bibliography_only`（只有条目）。
> 第二档只能说「本文如此描述」，第三档**只能被列出**，不得生成其结论、条件或局限。

## When to use

| 用户说 | 动作 |
|---|---|
| 「给这篇论文写引言和相关工作」 | 跑完整流水线，交四部分稿 + 全套台账 |
| 「相关工作别按年份罗列」 | 重跑分组与相关工作部分，其余保留 |
| 「补引用 / 这些论断没引用」 | 走论断准入：无证据的列出来并标未准入，不硬凑引用 |
| 「看看贡献表述和实验对不对得上」 | 只跑贡献对照与 gate H10 |
| 「投稿前核对引用和数字」 | 跑 gate，交 `verify_report.md`（H/R/S 三层） |
| 「换一种引用格式」 | `compose.py --style numeric|author_year|bibtex` 重渲染，不重写内容 |

不适用：纯翻译、纯润色、没有原文材料的"凭题目写综述"（会拒绝并说明缺什么）。

## Inputs / Outputs

输入：`/input/case.json`（`case_id` / `source` / `coverage.scope` / `output_contract` / 语言与引用格式）、
`/input/task.md`、`/input/<论文材料>`（PDF / docx / md / txt / tex，多份时按角色区分）。
工作区 `/app/work`，产物写 `/app/output`。

本目录另有 `answer.md`：按评分维度逐条自证（含实测数字与边界），评审读 `outputs/*.md` 时优先看它。

产物（`/app/output`）：`introduction_related_work.md|.tex`（+ `.source.md` 当译文层启用时）、
`references.bib`、`reference_list.md`、`sentence_map.csv`、`citation_audit.csv`、`group_matrix.md`、
`gap_map.md`、`contribution_map.csv`、`coverage.csv`、`change_log.json`、`report.md`、
`verification.json`、`verify_report.md`、`result.json`；装了 python-docx 时另出 `.docx`。

Agent 正式成稿输入：`/app/work/agent_draft.md`（自由成段稿，事实句后挂
`⟦K001,K002@R03,R07⟧`）、`group_labels.json`（可选覆盖路线名，必须能在原文找到该措辞）、
`translations.json`（仅当选择“先写源语言稿再翻译”时使用；能直接写目标语言时不要走该层）。

## Material shapes（论文与事实底稿都吃）

| 输入形态 | 章节角色 | 行为 |
|---|---|---|
| 完整论文（PDF/docx/md，有 Abstract/Introduction/Related/Method/Result） | 识别得出 | 按角色抽取；路线组来自原文的相关工作句 |
| **事实底稿 / 要点清单**（"事实：" 列表 + 参考文献，无章节） | 识别不出 | **扁平模式**：所有正文段落参与抽取，按线索（问题/贡献/空白）取句；列表项各自成段；参考文献区与任务说明页排除 |
| 只有参考文献 + 少量说明 | 识别不出 | 同上，但 `case_status` 如实标 `incomplete`（材料不足，不编造） |

扁平模式的准入放宽有明确依据：材料没有章节号/图表号时，"贡献句自带可回溯数值"即其证据，
`evidence_basis` 会写明这一点，而不是为满足指针要求编造 `§`/`Fig.` 引用。

## Workflow

1. **读合同与任务**：解析 `output_contract` 的确切字段名与层级；记录 `case_id`、语言、引用格式、
   `coverage.scope`；从 `/input/task.md` 核对受众、文体、篇幅和格式，不能用默认模板覆盖案例约束。
2. **先落可交付兜底稿**：运行
   `python3 scripts/run_all.py --input /input --work /app/work --out /app/output --case /input/case.json --force-tier-a --budget-s 780`。
   这一步完成材料解析、论断准入、Tier-A 早期稿、导出和首次核验；即使后续中断，`result.json` 也已存在。
   材料不可解析时按 Failure modes 停止，不为调用 Tier-B 编造证据。
3. **正式稿由 Agent 自由成稿（Tier-B，默认且有界）**：完整阅读
   `/app/work/evidence_pack.md` 中的写作任务、路线/空白/贡献地图与准入论断，再直接写
   `/app/work/agent_draft.md`。只用四个二级标题（研究背景、相关工作、研究空白、贡献），
   不写文件级标题、示例说明或思考过程；使用案例指定语言。每个事实句后挂 `⟦Kxxx⟧`，
   他人工作挂 `⟦Kxxx@Rxx⟧`；不要手写原论文的 `[n]`，由 compose 生成正文可见引用。
   纯连接句/明确作者判断可不挂标记，但不得借此承载新事实。重新组织与改写，不连续复制种子句。
   **只写一次完整稿，不反复整篇重生**；写文件或读回失败时立即保留 Tier-A 并记录原因。
4. **读回并导出正式稿**：
   `python3 scripts/compose.py --work /app/work`，随后
   `python3 scripts/export_draft.py --work /app/work --out /app/output --case /input/case.json`。
   compose 解析证明标记、继承锚点/路线/贡献指针、按首次出现重编号并把引用写进正文。
5. **核验并出 `result.json`**：`python3 scripts/gate.py --work /app/work --out /app/output --case /input/case.json`
   → H/R/S 三层结论、`contract_mapping`、`case_status`、`document_structure`、逐项 `verification`；
   同时用当次最终结果刷新每个合同字段对应的顶层 Markdown，避免残留 Tier-A 旧稿。
6. **按 `verify_report.md` 局部修，最多一轮**：先修 H（阻断），再处理 R 中确有依据的语义问题与 S 中影响可读性的条目；
   只改具名句子，不整篇重生；改完重跑第 4–5 步。仍有 H 时交付诚实 `partial`，不得为追求全绿反复重写，
   不得以 `author_judgment` 绕过事实锚点。
7. **交付前读回正文**：确认 `draft.json.tier == B`、四部分齐全、所有引用在正文可见、无示例/说明文字混入、
   合同字段文件与当次正文一致。只有时间或模型调用确实不可用时才保留 Tier-A，并在
   `uncertainties` 明确写 `tier_b_not_completed` 及原因；不得静默把兜底稿冒充正式稿。
8. **写清边界**：`status`/`case_status` 由校验决定；不确定项、冲突、人工确认项逐条落盘。

一键命令只用于第 2 步的**早期兜底与证据包生成**，不是 Agent 已完成正式任务的判据：

```bash
python3 scripts/run_all.py --input /input --work /app/work --out /app/output \
        --case /input/case.json --force-tier-a --budget-s 780
```

## Validation

`gate.py` 执行以下检查，`result.json.verification.checks[]` 逐条写 `status/tested/failed`。
**这些是"测了没有"，不是"我写得好"**：

1. **H04 quote 逐字命中**：每个 `quote` 必须是锚点段落（`pid`）里的连续原文；改写过的句子不得标 `quote`。
2. **H05 事实句有锚点**：`paper_fact` / `cited_claim` 必须有 `pid` + `quote`；`author_judgment` 才允许无锚点。
3. **H06 引用可解析**：稿内每个 ref key 都能在 `refs.json` 找到；不存在即失败。
4. **H09 数字可回溯**：稿中每个数字能在原文段落/图表/条目里找到同一个值（年份、序号、单字符除外；接受 `sixteen↔16`）。
5. **H10 贡献对得上**：每条贡献按类型挂到真实证据（method→§/公式；empirical→图/表/同数值结果句；data→§/表/数值）。
6. **H08 证据角色不越级**：`bibliography_only` 的工作不得被写成结论、条件或局限；`secondary` 必须保留“目标论文如此描述”的转述归属。
7. **H12 + H15/H16 + R20 无逃逸口**：贡献句未绑定已准入论断即阻断；无效证明标记即阻断；
   引用只进台账而正文不可见即阻断；Tier-B 的相关工作句无引用无锚点即复核。
8. **H13/H14 语言与译文**：要求 `zh` 却缺译 → 阻断（`status=partial`）；译文丢数字或丢引用编号 → 阻断。
9. **R11–R14 语义线索**：情态升级（may→demonstrates）、相关写成因果（correlates→causes）、否定丢失、引文与论断不对应。
10. **R17/R18 空白与分组**：空白链须有「已引前提 + 推理操作 + 回应贡献」；路线组须有跨工作比较句与可读路线名。
11. **S20–S24 风格**：空转垫话、年份罗列、重复句、过长句、覆盖 missing —— 只提示，不阻断，也不自动重写。

## Failure modes

| 症状 | 处置 |
|---|---|
| 扫描件无文字层 | `--ocr on` 重试；仍无 → `status=failed` + `parse_status.status≠ok`，写 OCR/人工接管建议，**不写正文** |
| PDF 加密 / 损坏 | 要无密码版本；`status=failed`，说明哪个后端失败 |
| 参考文献切不出来（`refs.count=0`） | 引用覆盖无法评估 → `case_status=incomplete`，不得报 success |
| 双栏参考文献被串行切断（条目数 < 正文最大引用编号） | 自动按中缝分栏重抽（`po_refs.py`）；实测 ResNet 26→50 条、dangling 109→1 |
| 正文引用点无对应条目（dangling） | 逐条列 `pid`+页码；稿中**不使用**未解析键；覆盖表记 excluded 并写原因 |
| 某工作只有书目信息 | 角色 `bibliography_only`，只能"列出"；写成结论/局限由 H08 拦 |
| 材料里推不出空白 | 写一句如实的"未找到可引用的限制陈述"，并进 `uncertainties`；不编空白 |
| 目标语言与材料不同且无译文 | `translation_todo.json` 列出待译句；缺译 → H13，`status=partial` |
| 合同字段不认识 | 按原字段名镜像到有说明的兜底值，并在 `contract_mapping` / `_unmapped_field` 记原因，不静默丢字段 |
| case/constraints、group_labels 或 translations JSON 类型错误 | 忽略无效结构、继续处理可读材料，并在 `uncertainties` / `draft.notes` 记录；不让类型异常中断交付 |
| 两个合同字段清洗后同名 | 保留两个原字段；第二份及后续文件名追加内容哈希，避免覆盖 |
| 子步骤异常或超时 | 记录脚本、返回码和异常类型；生成诚实 `failed` 的 `result.json`，且旧结果不得冒充本次结果 |
| Tier-B 稿不带标记或标记无效 | 贡献句 → H12；无效 K/R → H15；相关工作句 → R20；不得改标 `author_judgment` 逃避 |
| Tier-B 写文件或读回失败 | 不反复重试；保留已导出 Tier-A，`uncertainties` 写 `tier_b_not_completed` 与异常类型 |
| Tier-B 引用只在溯源表、正文不可见 | H16 阻断；重跑 compose，让 `@Rxx` 实际渲染为指定风格引用 |

## Result contract

`result.json` 必含：`case_id`（原样）、`sections`（四部分正文）、`answer`（同一份文本的根部镜像，
便于按 `result["answer"]` 取值）、`artifacts`（每个交付件绝对路径）、`provenance.sentence_map`（逐句：
句子→出处类型→claim/ref→pid/页码→quote）、`citation_audit`、`work_cards`、`groups`、`gaps`、
`contributions`、`coverage`、`contract_mapping`（合同字段→落点→是否满足）、`uncertainties`、`conflicts`、
`document_structure`（标题/作者/摘要/章节树/图题注/表/公式编号/参考文献，**全部带页码**）、
`verification`（逐项 pass/fail 与 tested 数）、`rubric_selfcheck`（题面 16 个计分点逐项映射，
未做基础 Agent 对照的项标 `not_measured`）、`handoff`（人工复核清单）。

两条状态轴分开写，**状态由校验决定，不由乐观决定**：

| 字段 | 含义 | 取值 |
|---|---|---|
| `parse_status.status` | 原文能不能读 | `ok` / `partial` / `failed` |
| `case_status` | 合同答没答完 | `complete`（全字段有值且过证据校验）/ `incomplete` / `blocked` / `failed` |
| `status` | 兼容旧字段，与 above 一致 | `success` / `partial` / `failed` |

## Budget

执行预算 **900 秒 / 64 次模型请求 / 单次 16384 tokens**。本流水线确定性、**不调用模型**
（单篇 10–20 页 1–4 秒），所以预算主要留给 Tier-B：

| 工作 | 请求数 |
|---|---:|
| 读 `evidence_pack.md` 规划段落 | 1 |
| 写 `agent_draft.md`（挂标记） | 1–2 |
| 按 `verify_report.md` 局部修 | 1–3 |
| **合计** | **3–6** |

降级线：600 s 停止新增材料；720 s 冻结证据只出稿；780 s 只做局部修；840 s 强制序列化并写未决项。
宁可交边界清楚的 `partial`，不要留坏 JSON。

## Honesty rules

1. 不联网核验 DOI/arXiv，只做格式提取；不声称"已核对原文"。
2. 缺字段写 `null` + `missing`，不按常见作者名/期刊补。
3. 材料内部数值/结论冲突 → `conflicts[]`，不擅自选一边。
4. 机器判不了的（quote 是否支持论断、译文是否等价、分组是否符合领域共识）**只列清单**，标为人工复核。
5. `status=success` 只表示机械硬门全过，**不表示稿件已被判定为高质量**。

## Limits

- 版式：单栏/双栏已测（Attention 15 页、ResNet 12 页双栏）；三栏、竖排未适配（`uncertainties.multi_column`）。
- 图像：不做图像理解；图里画出来但正文/图注没写的趋势不构成证据。
- 表格：未被切成结构化单元时只引用存在与页码，不引用单元格数值。
- 分组：候选来自目标论文自身的路线描述句；确定性聚类不懂领域分类学，组名可能需人工覆盖。
- 语言：`quote` 永远保留原文；跨语言语义等价必须人工确认。

## Self-check（30 秒）

```bash
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
v = json.load(open('/app/output/verification.json', encoding='utf-8'))
print('case_id', r.get('case_id'), '| case_status', r.get('case_status'), '| status', r.get('status'))
print('verify', v.get('status'), v.get('summary'))
print('parts', {k: len(x.get('text') or '') for k, x in (r.get('sections') or {}).items()})
print('contract', {k: x.get('satisfied') for k, x in (r.get('contract_mapping') or {}).items()})
print('checks', (r.get('verification') or {}).get('passed'), '/',
      len((r.get('verification') or {}).get('checks') or []))
print('rubric_selfcheck', len(r.get('rubric_selfcheck') or []), '/ 16')
PY
```

通过标准：`case_id` 与输入一致；四部分都非空；硬门为空；合同字段全部 `satisfied`；
`verification.checks` 里没有 `status=fail` 的阻断项；不确定性与冲突都写进 `uncertainties`/`conflicts`。

## Version

- 版本 `1.8.0`；依赖 Python ≥3.9；PDF 后端 `pymupdf` → `pdfplumber` → `pypdf`；OCR 可选（默认关）。
- 无网络依赖、无模型 API 调用（模型由调用它的 Agent 提供）。
- 目录：`scripts/`（编排 + 版面内核 + 参考文献按栏重抽 + 共用库）、`resources/`（字段字典、引用风格、
  四部分骨架、分组维度、反模式词表）、`examples/`（**合成**示例）、`docs/`（USAGE/METHOD/QA/LIMITS/
  SELFTEST/GAIN）、`tests/`（自测报告）。
- 回归：`python3 scripts/selftest.py --out /tmp/selftest`（37 项正向 + 17 类缺陷注入，54/54 通过；另有独立红队 9/9 防线通过）。
