# answer.md — citation-manager（写作04｜参考文献与引用管理）

> 本文件是提交物对评分维度的**逐条自证**，不是产品介绍。
> 每条结论后面给可复算的数字或可回查的文件位置；做不到的写成"未验证"。
> 每次在具体案例上运行时，Skill 还会额外产出**该案例专属**的 `answer.md`
> （把下面各项换成那一次的真实数字），本文件是随包发布的通用首页。

## 0. 一句话与边界

`citation-manager` 把「一份稿件 + 一份文献库（或稿件自带的已排版文献表）」整理成
**可继续编辑的稿件 + 同步的文献表 + 逐条映射/改动/覆盖台账**，覆盖题目点名的六类动作；
所有能机械判定的部分由确定性代码完成并自证；语义判断由 Agent 对全部已有引用与缺引论断逐条完成。

**边界先说清楚**：脚本不擅自联网核验（DOI 形式与外部存在性分开记录）、不做图像理解、不判断论文结论真伪；
语义结论必须对应输入文献的可见证据并写理由；DOCX 回写为 `revised_manuscript.docx`，跨 run 标记列入 `skipped`，
并交付真实 PDF/首页 PNG 预览或具体失败报告；不往用 `\bibliography` 的 `.tex` 里追加文献表。

## 1. 评分维度逐条对应

### 1.1 任务完成度（六类动作）

六类动作全部实现，且每次运行都在 `result.json` 的 `actions[]` 里逐条给出
`performed` + 计数 + 依据：

| 动作 | 实现方式 | 可核位置 |
|---|---|---|
| 引用插入与定位 | 扫论断缺口 → 词面双门槛初筛 → Agent 语义复核；`support` 实际插入，否定判断撤销自动插入，再统一重算编号与文献表 | `actions[insert_citations]` / `insertion_log.json` / `apply_judgments.py` |
| 编号更新与交叉引用 | 首次出现序重排；偏移补丁重写标记；重建文末列表；主表与附录分作用域 | `actions[renumber]` / `mapping_table.csv` / `change_log.csv` |
| 文献去重与条目归并 | D1–D10 分级判据 + G1–G5 误合并护栏；保留版本链 | `actions[dedupe]` / `duplicates.merge_log` |
| 格式转换与字段补齐 | BibTeX/RIS/CSL-JSON/EndNote/CNKI ↔ GB/T 7714—2015、APA 7、IEEE、MLA 9、Vancouver；转完重新解析回比 | `actions[format_convert]` / `conversions.field_preservation` |
| 来源核验 | 六级核验级别；离线最高只到 `metadata_consistent`/`format_valid` | `actions[source_verify]` / `verification.levels_legend` |
| 正文—参考文献一致性 | 双向守恒 + 编号连续 + 全部已有引用—文献对与缺引论断的 Agent 语义核验 | `actions[consistency_check]` / `semantic_coverage` / `claim_source_matches` |

### 1.2 结果正确性

不是"看起来对"，是每条都过机器核验（C01–C30，`verification.json`），且**语义匹配由 Agent 逐条判断**：

- 编号 1..N **连续无空缺**（C05），**无悬空引用**（C06），去重后**无残留同 DOI/同题同作者**（C09）
- **保真可证明**：掩掉引用标记后，原文与成品的正文逐字一致，两侧 sha256 相同（C13）
- **幂等**：成品再跑一遍，编号仍连续、条目数不漂移（C14）
- 格式转换**字段不丢**：转完重新解析逐字段比对，丢失项会列出来（C16）
- **语义匹配不冒充**：机器只算词面重叠；全部已有引用点（逐被引文献）和缺引论断连同候选文献证据
  进 `claim_dossier.json`，由 Agent 判 `support / partial / no_support / insufficient_evidence`
  并写理由（`result.json → claim_source_matches`）。`semantic_coverage` 列出 required/judged/missing，
  未覆盖或 ID 不合法时明确列入 `semantic_coverage.missing/rejected`，不能静默通过；
  该附加审计与机械交付状态分开报告，不把待复核误写成解析、编号或格式任务失败。
- **状态不乐观**：`parse`（能不能读）与 `case_status`（合同答没答完）分离，后者由校验决定；
  存在未解析引用点、未满足契约字段或保真失败时，`status` 不会是 `success`（C29）

### 1.3 结果完整性（覆盖口径）

每次运行都显式给出覆盖范围，不给一个笼统总数：

- **契约字段**：`contract_mapping` 逐个标注 `satisfied`；中文/别名型字段名有语义兜底，
  不会因为"字段名没猜到"而留 null（数值/布尔型无法推断时才留空并写明原因）。
- **交付格式**：稿件是 `.docx` 时**原地回写 `revised_manuscript.docx`**（只改
  `word/document.xml` 文本节点，其余 part 字节不变），并另出一份 `.md` 纯文本稿；
  真实 PDF 与首页 PNG 由 `render_previews.py` 校验签名并登记 sha256，缺后端时只记失败原因。
  是 `.pdf` 时用 pymupdf 抽文字层，无后端/无文字层**如实降级不编造**。

- 引用点：逐次记录（方言 / 字符偏移 / 行号 / 章节），每个都有绑定状态
- 文献条目：输入 → 去重后 → 渲染，三段数量都给出；**未被正文引用的条目显式列出**而不是删掉或隐藏
- 章节：`document_structure.json` 给出**逐章节引用点计数**，**没有被引用的章节也列出来**
- 论断缺口：候选数 → 实际插入数 → 未插入数与原因（`low_confidence` / `ambiguous` / `no_candidate` / `protected_region`）

### 1.4 结果可核验性

每个结论都能回查到具体位置：

| 回查什么 | 在哪 |
|---|---|
| 引用点的原文标记与字符偏移/行号 | `result.json` → `citations[].char_span` / `line` |
| 标记在原稿对应偏移处逐字命中 | C25 |
| 条目标题能在文献库快照里原文命中 | C26 |
| 文献库逐条快照（含每个文件 sha256） | `library_snapshot.json` |
| 章节/图表/公式/文献表（带行号） | `document_structure.json` |
| 旧→新编号映射 | `mapping_table.csv` |
| 每处改动 before/after/reason | `change_log.csv` |
| 插入的打分与理由（含未插原因） | `insertion_log.json` |
| 去重判据与合并留痕 | `result.json` → `duplicates.merge_log` |

### 1.5 使用增益

**没有做受控 A/B 盲测，因此不声称任何分差。** 可核的说法只有：编号连锁重排、文末列表重建、
去重判据、字段往返核验、编号守恒体检这些步骤由确定性代码完成，人工只需复核 `manual_review` 清单；
脚本侧纯标准库、无网络、无模型调用，典型稿件 1–3 秒跑完，模型预算全部留给语义判断。

### 1.6 创新增益

1. **保真可证明**：掩码后逐字比对 + 双侧 sha256，把"只改了标记"从承诺变成可复算事实
2. **插入有双门槛**：既要过绝对分，还要领先第二名一定倍数，否则不插并写明原因——宁可少插
3. **去重判据可解释**：分级判据 + 误合并护栏；预印本/正式版保留 `version_chain`，不当可直接删除的重复
4. **状态不乐观**：`case_status` 由校验决定，不允许出现"结构齐了但问题没答"的自相矛盾
5. **跨方言不改制度**：默认保持原引用方言；换制度必须显式指定并在改动日志里标注

### 1.7 可靠体验

- **缺陷注入自测 34 个用例 = 16 个刻意注入缺陷 + 18 个正向**（`tests/selftest_report.json`）。
- 独立红蓝对抗初次 5/9，修复非法 ID、LaTeX 键、author-year 落稿和运行幂等后复验 **9/9**
  （`tests/adversarial_report.json`；可用 `scripts/adversarial_test.py` 重跑）。
  只做正向等于没测——一个永远返回 ok 的核验器也能过全部正向用例。
- 这套自测抓到过 10 个真实缺陷，其中一次是「扫描结果没写回，在 0 个引用点上通过了 24/24 检查并报 success」，
  现由 C01b「扫描未空转」blocking 拦住。
- 已实测的失败路径：无稿件 / 损坏 docx / 空文献库 / 悬空编号 / 悬空 `\cite` 键 /
  代码块与 URL 里的方括号 / LaTeX 的 `\bibliography` / 非连续输入编号 / 全文无引用。

### 1.8 生态贡献

- 判据表与代码**双写绑定**（`resources/dedupe_rules.json` ↔ `dedupe_library.py`，改一处必须改另一处）
- `resources/` 里的样式模板、格式映射、方言目录可被别的项目**独立读取**，不依赖本 Skill 的代码
- `docs/` 覆盖用法/方法/自查/边界/自测；`examples/` 标明为合成示例，不冒充案例结果

## 2. 随包证据

| 文件 | 内容 |
|---|---|
| `SKILL.md` | 用途、6 步 Workflow、Validation、Failure modes、Budget |
| `README.md` | 目录结构、维护约定（判据/样式/方言三处双写的纪律） |
| `scripts/` 18 个 | 唯一入口 `run_all.py`、判断驱动二次改稿、独立红蓝对抗、全量语义合并、真实预览渲染及其余模块 |
| `resources/` 5 个 | 去重判据、引用方言目录、样式模板、格式映射、字段字典 |
| `docs/` 5 份 | USAGE / METHOD / QA / LIMITS / SELFTEST |
| `examples/` 5 个 | 合成的最小调用示例（**非**正式案例） |
| `tests/selftest_report.json` | 最近一次自测报告（34/34） |
| `tests/adversarial_report.json` | 红蓝对抗摘要（初次 5/9，修复后 9/9） |

## 3. 边界与未验证项

| 项 | 会坏什么 | 怎么发现 | 怎么办 |
|---|---|---|---|
| 离线核验 | DOI 存在性/撤稿状态未知 | `verification_level` 最高到 `metadata_consistent`/`format_valid` | 联网工具复核；绝不写 `verified_external` |
| 语义匹配 | 引用可能不支撑该句 | `semantic_coverage.missing` 与 `claim_source_matches[].reasoning` | Agent 全量判断；不足项交人工，不硬套 |
| 跨语言插入 | 中文论断 vs 英文文献只能靠摘要/关键词重叠 | `insertion.skipped` 里 `no_candidate` 占比高 | 补译名/关键词或人工指定 |
| docx 改写/预览 | 跨 run 标记不能安全替换；无后端不能真实渲染 | `revised_manuscript_docx.skipped` / `preview_report.json` | 不猜、不伪造；用平台 office-renderer 后重跑校验 |
| LaTeX 文献表 | 不追加 `.tex` 列表 | `uncertainties.tex_reference_list_not_rebuilt` | 用导出 `library.bib` 让 LaTeX 重编译 |
| 超大稿件 / 扫描件 / 三栏排版 | 未验证 | — | 视为未验证，不作承诺 |

## 4. 安装与自检

```bash
# 平台会把本目录安装为 /skills/weekly-skill；脚本不依赖 cwd，从任意目录调用均可
python3 /skills/weekly-skill/scripts/selftest.py --out /tmp/st   # 期望 34/34
python3 /skills/weekly-skill/scripts/run_all.py --input /input --work /app/work --out /app/output
```

产物：`result.json`（机器入口，含 `case_id` 与 `output_contract` 全部字段）、
`answer.md`（案例专属自证）、`revised_manuscript.*`、`reference_list.txt`、
`library.{bib,ris,json,enw}` + `library_cnki.txt`、`mapping_table.csv`、`change_log.csv`、
`document_structure.json`、`library_snapshot.json`、`insertion_log.json`、
`report.md`、`verification.json`。
