# QA — 复核清单（人读）

复核一份产出，按这个顺序走，20 分钟内能核完。每条都给出"看哪、判什么、不合格怎么办"。

## A. 30 秒体检

```bash
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
v = json.load(open('/app/output/verification.json', encoding='utf-8'))
print('case_id', r.get('case_id'), '| status', r.get('status'), '|', r.get('status_reason'))
print('verify', v.get('status'), v.get('summary'))
print('parts', {k: len(x.get('text') or '') for k, x in (r.get('sections') or {}).items()})
print('contract', {k: x.get('satisfied') for k, x in (r.get('contract_mapping') or {}).items()})
PY
```

- [ ] `case_id` 与 `/input/case.json` 一致
- [ ] 四部分字数都 > 0
- [ ] `verification.summary.blocking == 0`
- [ ] `contract_mapping` 全部 `satisfied: true`（未识别字段应在 reason 里写明）

## B. 逐句溯源（题面「结果可核验性」）

看 `sentence_map.csv`：每行一句，带 `prov_kind` / `claims` / `refs` / `pid` / `page` / `quote`。

- [ ] 每行 `prov_kind` ∈ {paper_fact, cited_claim, author_judgment}（不许空）
- [ ] `paper_fact` / `cited_claim` 的行都有 `pid` 与 `quote`
- [ ] **抽查 5 行**：把 `quote` 复制回原 PDF 搜一次，能逐字找到
- [ ] `author_judgment` 的行确实是连接句或推理句，不是被伪装成推理的事实句

不合格怎么办：`quote` 找不到 → 说明这一句被改写过了，改成 `author_judgment` 或换回原文措辞。

## C. 引用覆盖与元数据（题面「引用覆盖」）

看 `citation_audit.csv`：

- [ ] `in_draft=yes` 的行，`number_in_draft` 连续（numeric 风格应为 1,2,3…）
- [ ] `missing` 非空的行，在稿里没有被写成完整引用（缺作者/年份时不该出现"某某等, 2019"）
- [ ] `classes` 包含 `cited_by_target` 的关键工作，是否都进了某条路线组（或明确排除）
- [ ] `refs.json.checks.dangling` 为 0；不为 0 时稿里那些位置是否原样保留

不合格怎么办：缺字段的条目 → 从原文首页/出版页补齐后再投稿；dangling → 找原文对应条目，别猜。

## D. 相关工作是不是"比较"而不是"罗列"（题面「分得清」）

看 `group_matrix.md`：

- [ ] 每组 `status=ok`（≥2 篇工作 + ≥1 条跨工作比较句）
- [ ] 组名是能在原文找到的措辞，不是自造术语
- [ ] 每组的"材料里的局限"列不为空（否则这条路线推不出空白）
- [ ] 没有按年份升序一篇一段的段落（gate S21 会提示）

不合格怎么办：`single_work` 的组只能写单工作评述并说明范围；不要为了让组变大硬塞。

## E. 空白是否成立（题面「说得实」）

看 `gap_map.md`：

- [ ] 每条空白都有 ≥1 条已引前提（带 quote）
- [ ] `operation` 明确（共同限制 / 未覆盖场景 / 结论冲突）
- [ ] `response_contribution_ids` 非空：能说出"本文哪条贡献回应它"
- [ ] `self_novelty` 类的表述带范围限定（"在本文所引文献范围内"），没有写成"学界从未研究"

不合格怎么办：前提为空 → 这条空白不是推出来的，删掉或降级为"本文关注的问题"。

## F. 贡献是否对得上（题面「对得上」）

看 `contribution_map.csv`：

- [ ] 每条 `aligned=true`
- [ ] `pointers` 里的 §/Fig./Table 真的存在于论文（去原文翻一次）
- [ ] `needs` 与 `satisfied_kinds` 有交集（method 类挂的是 §，empirical 类挂的是图/表/数值）
- [ ] 稿里每条贡献句后的 `(§x / 表 y)` 注解与原文相符

不合格怎么办：没有指针的贡献 → 要么补一条真实指针，要么把表述降级（"我们探索了…"而不是"我们证明…"）。

## G. 事实转述有没有越级

看 `work_cards`

- [ ] `evidence_role=bibliography_only` 的工作，稿里只出现在"被列出"的位置
- [ ] `secondary` 的工作，稿里没有"该文证明了…"这种口气（应为"本文将其描述为…"或直接引用目标论文原句）

这是 gate H08 的人工补位项：机器只查关键词共现，语义口气要人看。

## H. 语言与格式

- [ ] `task.language` 与稿件语言一致；要求 zh 时 `draft.translation.applied` 应等于句数、`missing=0`
- [ ] 缺译时 `status` 必须是 `partial`（gate H13），不能报 success
- [ ] 抽样 3 句译文，对照 `sentence_map.csv` 的 `source_sentence` 与 `quote`：**语义有没有被扩大**
- [ ] 译文里的数字与引用编号是否与原文一一对应（gate H14 只查这两项）
- [ ] `citation_style` 与要求的格式一致；`references.bib` 能被 LaTeX 直接读
- [ ] `\cite{}` 的 key 与 `references.bib` 的 key 一一对应

## I. 不确定性与冲突

- [ ] `uncertainties` 里每条都有 `reason`（不是只写"有不确定"）
- [ ] `conflicts` 里的条目，稿中没有擅自选一边
- [ ] `change_log.json.human_review_required` 的条目都被人看过（不是自动放行）

## J. 什么时候必须交 partial / failed

| 情况 | 状态 | 理由 |
|---|---|---|
| 四部分齐、硬门过、合同满足 | `success` | |
| 某部分材料不足（如只有一篇工作、推不出空白） | `partial` | 写清哪部分为什么不足 |
| 有硬门未过（quote 不逐字、数字找不到、贡献无证据） | `partial` | 修不了就不要谎报 |
| 材料不可解析（扫描件/加密/损坏） | `failed` | 写 OCR/人工录入的接管建议，不写正文 |
| 参考文献切不出来 | `partial` | 引用覆盖无法评估，不能声称已覆盖 |
