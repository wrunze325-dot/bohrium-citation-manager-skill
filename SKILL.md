---
name: citation-manager
description: "把一份真实稿件与一份真实文献库整理成可交付的引用体系：定位需要来源的论断句并插入引用，重排正文编号并同步文末列表（编号连续、上标样式一致、跨表/附录同一映射），合并同一文献的中英题名/预印本/正式版/多库导出重复并给出可解释合并判据，在 BibTeX/RIS/CSL-JSON/EndNote/CNKI 与 GB/T 7714—2015、APA 7、IEEE、MLA 9、Vancouver 之间转换且不丢 DOI/卷期页/文献类型标识，分级核验来源真实性（离线绝不冒充已联网核验），并逐句判定正文论断与所引文献是否对应、证据不足的句子标记出来。所有改动逐条留痕，正文除标记外逐字不变由机械比对证明。Trigger on: 参考文献, 引用管理, 引文, 引用插入, 编号更新, 编号重排, 交叉引用, 文献去重, 条目归并, 参考文献格式, 格式转换, GB/T 7714, APA, IEEE, MLA, Vancouver, BibTeX, RIS, CSL-JSON, EndNote, CNKI 导出, DOI 核验, 来源核验, 正文参考文献一致性, citation management, reference list, bibliography dedupe, citation renumbering, in-text citation placement, provenance verification."
---

# citation-manager — 参考文献与引用管理

把「稿件 + 文献库」整理成**可继续编辑的稿件 + 同步文献表 + 逐条映射/改动/覆盖台账**。
机器做确定性部分（解析/去重/编号/格式/保真自证），**语义判断（哪条文献真的支撑这句话）由 Agent 做**——两者缺一不可。

**边界**：不联网核验（DOI 只查形式）、不做图像理解、不判断论文结论真伪、不编造文献。

## Workflow（按顺序做；使用评测安装路径，不依赖当前目录）

1. **先读契约与原材料**：`/input/case.json` 的 `output_contract`（确切字段名/类型）、
   `/input/task.md` 的目标规范与编号制，并列出 `/input` 实际文件。不得按文件名猜科学内容。

2. **跑确定性流水线**：
   ```bash
   python3 /skills/weekly-skill/scripts/run_all.py --input /input --work /app/work --out /app/output
   ```
   该命令会尽早落盘诚实 partial，再产出 `result.json`、可编辑稿、同步文献表、映射/改动/覆盖台账、
   `claim_dossier.json` 与核验报告。若命令失败，读 `/app/output/result.json` 和错误原因继续交付部分结果。

3. **Office 成品必须有真实预览**：输入为 DOCX 时，流水线已回写
   `/app/output/revised_manuscript.docx` 并尝试生成 `revised_manuscript.pdf` 与
   `revised_manuscript_page1.png`。若 `preview_report.json` 不是 `status=rendered`，使用平台提供的
   `office-renderer` 渲染**这个实际 DOCX**，将 PDF 保存为 `/app/output/revised_manuscript.pdf`，再执行：
   ```bash
   python3 /skills/weekly-skill/scripts/render_previews.py \
       --source /app/output/revised_manuscript.docx --out /app/output
   ```
   脚本会校验 PDF/PNG 文件签名并更新结果。不得把纯文本另存为 PDF 冒充 Office 渲染；无后端时保留失败报告。

4. **逐条做语义核验（机器词面分不能代替你的判断）**：读 `/app/output/claim_dossier.json`。
   底稿覆盖两类对象，必须全部处理：
   - `subject_type=existing_citation`：每个已有引用点及其每条 `cited_record_ids` 都要判断；
     同一引用点有 N 条文献就写 N 行，`record_id` 必须是该点实际引用的记录。
   - `subject_type=uncited_claim`：每个缺引论断写一行；只有候选证据真的支持时才给 `support`，
     否则用 `partial`、`no_support` 或 `insufficient_evidence`。不要把标题沾边当成结论支持。

   一次性批量写 `/app/work/claim_judgments.jsonl`，不必每条判断消耗一次模型请求：
   ```json
   {"claim_id":"OC0001","verdict":"support","record_id":"rec0003","reasoning":"原句主张X；该记录摘要明确报告X，研究对象与条件一致","confidence":0.9}
   ```
   合法 verdict：`support | partial | no_support | insufficient_evidence`。理由必须指出句子主张与
   文献证据的对应关系；`record_id` 只能取自该条目的 `top_candidates`，已有引用只能取实际被引记录。
   证据优先级为 `/input` 中对应原论文全文（可用平台 pdf-text-tool）＞文献库摘要＞关键词＞题名；
   `source_ids`/`origin_file` 用于定位原文。只有题名可见时，不得据此确认实验结果、数值或因果结论；
   底稿过大时按 `claims` 分批读取和判断，不能因上下文长度而跳过对象。

5. **先合并语义审计**（保留 v5 的单次主流程，避免无条件二次改稿）：
   ```bash
   python3 /skills/weekly-skill/scripts/merge_judgments.py --work /app/work \
       --out /app/output --judgments /app/work/claim_judgments.jsonl
   ```
   随后比较判断与 `machine_disposition`。**只有判断要求改变缺引论断的实际插入时才运行**
   `apply_judgments.py`：例如对未插入候选判 `support`，或对词面自动插入判
   `no_support/insufficient_evidence`。没有这类差异时不要重跑。
   ```bash
   python3 /skills/weekly-skill/scripts/apply_judgments.py --input /input \
       --work /app/work --out /app/output --judgments /app/work/claim_judgments.jsonl
   ```
   二次入口从原始输入重算插入、编号、文献表、DOCX、预览与保真，再合并同一判断。
   已有引用的否定判断只进入人工复核，不自动删除；`partial` 始终保留人工复核。

6. **复核后交付**：`result.json` 的 `case_id` 与输入一致；`contract_unmet` 为空；
   `verification.mechanical_checks.blocking_failures` 为空；六类动作都有执行记录。
   `semantic_coverage` 必须如实显示 judged/missing/rejected，不能省略未完成项；语义审计是独立质量层，
   不把“待语义复核”误写成“机械改稿失败”，也不把未复核声称为科学内容已核验。
   DOCX 案例还须有真实 PDF + 首页 PNG，或具体渲染失败原因。材料、编号或契约失败时保留 partial。

## 判断时不许做的事

- **不许编造文献**：`record_id` 必须来自 `library_snapshot.json` / `claim_dossier.json`。
- **不许把"沾边"写成 support**：给 `partial` 或 `insufficient_evidence` 并写清原因。
- **数字/引用必须可回原文**：答案里的每个数字都要能在原稿或文献库里找到原文。
- **拿不准就写 insufficient_evidence**：比硬套一条错文献好。

## Validation（交付前自检）

1. 六类动作（插入/编号/去重/格式转换/来源核验/一致性）全部 `performed`（`result.json → actions`）。
2. 编号 1..N 连续、无悬空、无孤儿；未被引用的条目显式列出而非隐藏。
3. 保真：掩掉引用标记后正文逐字一致（`verification → C13`）。
4. `parse`（能不能读）与 `case_status`（合同答没答完）分离，后者由校验决定，不比证据乐观。
5. 离线脚本绝不出现 `verified_external`；Agent 若另行使用平台检索工具，必须保存真实 URL、返回元数据与访问时间。
6. `semantic_coverage` 完整呈现 judged/missing/rejected；缺引判断与机械插入不一致时才按需运行 `apply_judgments.py`。
7. DOCX 中新增引用数、跳过数和文献表同步状态必须与 `deliverables.revised_manuscript_docx` 一致；
   有未映射插入或文献表同步失败时不得保持 success。真实预览失败须有 `preview_report.json`。
8. 改动 Agent 改稿逻辑后，运行独立红蓝对抗：
   `python3 /skills/weekly-skill/scripts/adversarial_test.py --out /tmp/citation_adversarial`，要求 9/9 PASS。

## Failure modes（症状 → 动作）

| 症状 | 动作 |
|---|---|
| 找不到稿件 / 无文字层 / docx 损坏 | `status=failed` 并写原因；不编造正文 |
| 编号悬空（正文有、表里无） | 记 `binding_notes`，不擅自补条目 |
| `\cite` 键不存在 / 一条引用命中多条 | 记 `dangling_key` / `ambiguous` 并留痕，交人工 |
| 去重没合上 | 查 `duplicates.pairs[].evidence.blocked_by`（护栏） |
| 插入候选分数不够 | 进 `insertion.skipped` 写原因，不硬插 |
| 保真比对失败 | C13 blocking，`case_status` 降级，不得写 success |
| 主流程出现未预期异常 | 紧急写入 `result.json`（`status=failed`、case_id、契约字段、原因）和 `run_log.txt`；入口返回 0 只表示失败结果已落盘 |
| LaTeX 用 `\bibliography` | 不往 `.tex` 追加文献表，只更新 `.bib` 与绑定 |

## 输入与交付格式（别把"可编辑的稿件"降级成纯文本）

| 输入 | 脚本怎么读 | 交付什么 |
|---|---|---|
| `.md` / `.txt` / `.html` | 直接读 | `revised_manuscript.md` |
| `.tex` | 读 `\cite{}` 等 | 改后的 `.tex`（`\bibliography` 场景不追加文献表）+ `library.bib` |
| `.docx` | 纯标准库读 OOXML（保留上标/脚注，丢弃已删除修订） | **`revised_manuscript.docx`（只改 `word/document.xml`，其余 part 字节不变）** + `.md` 纯文本稿 + 真实 PDF/首页 PNG 预览 |
| `.pdf` | pymupdf 抽文字层（无后端/无文字层 **如实降级，不编造**） | `.md` 纯文本稿 + 明确说明"PDF 无法原地回写" |

`.docx` 回写边界（都记在 `result.json → deliverables.revised_manuscript_docx`）：
- 已有标记只在可安全定位的 run 内替换；新增引用按原抽取偏移唯一定位到段落/run，
  新增上标使用真实 `w:vertAlign`；文献表条目段同步增删与重排，尾部/附录不动；
- 复杂 run、歧义偏移或不安全的文献表结构逐项列入 `skipped` 并降级，不猜不硬拼；
- 回写后重新解析 `document.xml`，其余 ZIP part 逐字节校验不变；段落数只能因文献表显式增删而变化。

## Budget

脚本确定性部分无网络、无模型调用，典型稿件数秒。把 64 次请求 / 900 秒主要用于第 4 步：
在一次或少数几次响应中批量写完全部 JSONL 判断，不要为每条判断单独调用模型，也不要铺开重读全文。

## 详细文档

字段语义、C01–C30 核验表、去重判据 D1–D10 + 护栏 G1–G5、样式模板、格式映射见 `docs/`
与 `resources/`；合成示例见 `examples/`（不是正式案例）。
