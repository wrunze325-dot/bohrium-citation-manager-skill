# 四部分骨架与段落任务（section_template）

这不是"填句模板"。它只规定**每段要承担的修辞任务**与**必须挂证据的位置**；
句子怎么写由 Tier-A 组装或 Tier-B 模型自由成段决定，gate 只校验任务是否完成、证据是否在。

每个段落槽位字段：`part / role / purpose / must_have / evidence_rule / 失败的典型样子`。

## 1 研究背景（background）

| 槽位 | purpose | must_have | evidence_rule |
|---|---|---|---|
| `problem_and_scope` | 交代任务与具体技术约束，指向真实未解决问题 | 至少 1 条带锚点的任务/约束句；不出现"近年来受到广泛关注"式空转 | 每句 `prov_kind=paper_fact` 且 pid+quote 可回原文 |

- 允许：句子直接取自原文（最稳）；也允许模型改写，但改写后必须仍能指回同一 pid。
- 失败样子：从半截论证开始（没有任务交代）；把摘要里的结果/贡献句当背景；背景里出现本稿的推断却标成 fact。

## 2 相关工作（related）

| 槽位 | purpose | must_have | evidence_rule |
|---|---|---|---|
| 每个路线一段 | 同一维度上比较 ≥2 篇工作，并给出该路线的共同限制 | 段落带路线名（`lead_in`，须能在原文找到该措辞）；至少 1 条跨工作比较句；至少 1 条限制句 | 描述句 `cited_claim` + ref key；限制句可 `paper_fact`（同段上下文） |

- 分组维度只用四种：`problem_setting` / `method_route` / `data_and_eval` / `result_regime`。
- 失败样子：按年份逐篇铺陈（S21）；把只有书目信息的工作写出结论（H08）；路线名是自造术语。

## 3 研究空白（gap）

| 槽位 | purpose | must_have | evidence_rule |
|---|---|---|---|
| `gap_derivation` | 从已引文献的限制推出本文要解决的问题 | 每条空白有 ≥1 条已引前提（带限制句）；明确"本文哪条贡献回应它" | 推导句是 `author_judgment`，但必须挂 `basis_premises`（ref keys）与 quote |

- `self_novelty`（据我们所知/首次）必须带范围限定："在本文所引文献范围内"。
- 失败样子：没有引用就宣称空白；把"材料里没找到"写成"学界从未研究"；空白和方法章节对不上。

## 4 贡献（contribution）

| 槽位 | purpose | must_have | evidence_rule |
|---|---|---|---|
| `contributions` | 每条贡献压缩成一句，并在句后标出支撑它的位置 | 每条贡献至少 1 条已解析指针（§/Fig./Table/公式/同数值结果句） | 类型不同要求不同：method→section/equation；empirical→figure/table/number/result_sentence |

- 失败样子：贡献写成了领域主张；贡献句与自己引的图表不对应；把审稿式评价（"显著优于"）当贡献。

## 段落之间的承接（不能省）

1. 背景末句 → 点出具体未解决问题；
2. 相关工作末段 → 给出路线级共同限制；
3. 空白段 → 用这些限制推出本文问题；
4. 贡献段 → 每条都能对回方法/图表/结果。

gate 的 H03 只查四部分是否都非空；承接是否成立属于**语义复核**（R17/R18），机器只列清单。
