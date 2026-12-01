# SELFTEST — 缺陷注入自测说明与结果

## 1. 这是什么

`scripts/selftest.py` 是一组**缺陷注入**用例：每个用例都构造一份已知"有毛病"或"已知正确"的
输入，然后断言 Skill 必须做出正确的处理（改对，或如实报告）。

**它不是正式案例结果，也不是平台评分。** 输入是本地合成的虚构稿件与虚构文献（虚构作者、虚构数值），
只用于证明判定逻辑与异常路径成立。

```bash
python3 /skills/weekly-skill/scripts/selftest.py --out /tmp/st          # 人读
python3 /skills/weekly-skill/scripts/selftest.py --json                 # 机器读
# 退出码 0 = 全过；1 = 有失败（明细在 /tmp/st/selftest_report.json）
```

## 2. 最近一次运行结果

| 项 | 值 |
|---|---|
| 用例总数 | **38** |
| 通过 | **38** |
| 失败 | 0 |
| 正向用例 | 20 / 20 |
| 缺陷用例 | 18 / 18 |
| 退出码 | 0 |

## 3. 正向用例（正确输入必须得到正确结果）

| ID | 断言什么 |
|---|---|
| `P01_basic_renumber` | 编号 1..N 连续；保真自检通过；blocking 为空；重复条目确实被合并 |
| `P02_marker_dialects` | 同一稿里的方括号 / 上标 / `\cite{}` / 全角方括号都被识别；全角风格被保留 |
| `P03_no_reference_list` | 原稿没有文献表时**新建**而不是崩，也不误判保真 |
| `P04_author_year_mode` | 从 `task.md` 识别 APA-7 + 著者-出版年制，标记不被误改成数字 |
| `P05_idempotent` | 成品再跑一次，编号仍连续、条目数不漂移 |
| `P06_range_compression` | `[1,2,3]` 压缩成 `[1-3]` |
| `P07_format_roundtrip` | BibTeX → 记录 → BibTeX 往返不丢字段；五种样式都能渲染 |
| `P08_docx_superscript` | 真 `.docx` 的上标 run 被读成 `^[n]^` 并识别为引用；保真通过 |
| `P09_gap_insertion` | 有强匹配时**真的把引用插进去**：位置在句末标点前、留打分与匹配依据、插入后保真仍通过 |
| `P10_structure_and_actions` | `document_structure` 章节都带行号、逐章节覆盖统计存在；`actions` 恰好 6 条且都已执行 |
| `P11_semantic_workflow` | 论断—文献语义匹配闭环：`claim_dossier.json` 有候选全文证据，`merge_judgments.py` 能合并 Agent 的判断到 `result.json → claim_source_matches` |
| `P12_docx_roundtrip` | 交付可编辑 DOCX；仅授权文本节点变化，其余 ZIP part 逐字节不变 |
| `P13_pdf_input` | 有文字层 PDF 可抽取正文、扫描引用并解析文献表 |
| `P14_full_semantic_coverage` | 全部已有引用—文献对与缺引论断均进入底稿；合并后覆盖完整且报告同步 |
| `P15_real_pdf_png_preview` | 平台已生成真实 PDF 时校验文件签名、生成真实首页 PNG 并登记 sha256 |
| `P16_nested_output_contract` | 嵌套契约生成真实嵌套对象；点号兼容键与嵌套值一致，无未满足字段 |
| `P17_semantic_audit_status_decoupled` | 语义缺失/拒绝可见，但不覆盖已通过的机械交付状态 |
| `P18_agent_decisions_change_manuscript` | `apply_judgments.py` 将 support 实际插入、no_support 撤销自动插入；保真通过 |
| `P19_docx_gap_insertion_and_refs` | DOCX 强匹配补引同时写入 MD/DOCX；文献表同步，附录、段落属性及非文档 part 保留 |
| `P20_docx_inserted_dialect_runs` | 新增上标为真实 `vertAlign` run；author-year 与同段多偏移插入正确 |

## 4. 缺陷用例（错误输入必须被识别，不能静默通过）

| ID | 注入的缺陷 | 期望行为 |
|---|---|---|
| `D01_orphan_number` | 正文 `[9]` 但文献表只到 `[2]` | 报 `orphan_numbers`，`status != success` |
| `D02_dangling_citekey` | `\cite{nokey}` 不在库中 | 报 `dangling_key`，`status != success` |
| `D03_unreadable_manuscript` | 损坏的 `.docx`（假 ZIP） | `status=failed` + 原因，**不编造文献条目** |
| `D04_empty_library` | 空 `.bib` + 有文献表 | 不崩；如实记录空库 |
| `D05_false_duplicate_guard` | 同作者不同 DOI 的两篇 | **不合并**（护栏 G1/G4 生效），两个 DOI 都保留 |
| `D06_translation_duplicate` | 中文题名 + 英文题名（英文条目带 `original-title`） | 识别为 `translation_duplicate` 并合并为 1 条 |
| `D07_preprint_version` | 预印本 + 正式版（同标题，一有 arXiv 一有 DOI） | 合并并保留 `version_chain`，含 `preprint` 状态 |
| `D08_code_fence_not_citation` | 代码块 `x = [1,2,3]`、URL `.../a[0]` | 里面的方括号**不**当成引用；只识别真正的 `[1]` |
| `D09_nonconsecutive_input` | 输入编号 `[1][3][5]` | 重排为 `1,2,3`；正文不再出现越界号 |
| `D10_contract_unmet_honest` | 契约要求一个不存在的字段 | 占位 + `satisfied=false` + 进 `uncertainties`；不冒充满足 |
| `D11_verification_honesty` | 离线运行 | `verification_levels` 里**不得**出现 `verified_external` |
| `D12_no_manuscript` | 只有文献库 | `status=failed` + 说明"未找到稿件" |
| `D13_uncited_entry` | 文献表有正文从未引用的条目 | 显式列出 + 进人工确认清单 |
| `D14_fullwidth_and_cnki` | CNKI 字段式导出 + 全角 `［1］` | 题名解析正确；全角标记被识别 |
| `D15_result_serializable` | — | `result.json` 可重新解析且含全部契约字段与 `case_id` |
| `D16_tex_no_list_append` | LaTeX 用 `\bibliography{}` | **不往 .tex 追加文献表**（会破坏文档）；`\end{document}` 保留；如实说明文献表由 `.bib` 生成 |
| `D17_docx_unmapped_insertion_honest` | 新增引用落在复杂 run，无法安全映射 | 写入 `skipped + uncertainty`，状态降级，不静默报 success |
| `D18_unexpected_exception_still_delivers` | 主流程被注入未预期 `RuntimeError` | 仍落盘 `case_id`、完整契约、失败原因和日志；`status=failed`，入口不崩溃 |

## 5. 这套自测抓到过的真实缺陷（保留记录）

| 缺陷 | 表现 | 修复 |
|---|---|---|
| 扫描结果未写回上下文 | 0 个引用点 → 在空数据上通过 27/27 检查 → 报 success | 补 `ctx["occurrences"] = occurrences`；新增 C01b「扫描未空转」blocking 检查 |
| 去重原地改写了输入记录的 `id` | 后续按 pre-dedupe id 查映射时命中错误记录，编号整体错位 | 去重改为返回副本 + `_pre_id`；映射在重编号前建立 |
| `id_map` 被应用两次 | 已解析的最终 id 又被当作 pre-id 查一次，编号错位 | 单点解析：`ref_entries` 存最终 id，`build_binding` 传 `id_map=None` |
| 保真比对把文献表也算进去 | 原稿无文献表→新建一个时误判为"改了正文" | 改为只比正文段；文献表变化由 change_log 说明 |
| 中英互认被标题差异护栏挡掉 | 中英题名归一后毫不相似，D6 永远不触发 | 跨语言互认**先于**护栏判定 |
| URL/代码块被当成引用 | `x = [1,2,3]` 产生 3 个假引用点 | 增加保护区（代码/URL/注释/公式） |
| 未解析引用点仍报 success | `\cite{nokey}` 却成功 | 未解析/歧义/契约缺口一律降级为 partial |
| 文献表后的编号说明被当条目 | `1. 先看……` 被解析成第 7 条文献，C10 失败 | 区间加分隔线/附录为界 + "像不像文献"闸门（类型码/年份/作者+出处） |
| 元数据文件被当成文献库 | `case.example.json` 被当作 CSL-JSON 解析出 3 条空记录 | 材料发现阶段排除 case/task/readme/result 等元数据文件 |
| 向 `.tex` 追加 Markdown 文献表 | 成品 .tex 出现 `## 参考文献`，文档被破坏 | tex 且用 `\bibliography` 时默认不重建文献表，并写明理由 |

## 6. 复现

```bash
cd <skill_dir>
python3 /skills/weekly-skill/scripts/selftest.py --out /tmp/st
cat /tmp/st/selftest_report.json
```

## 7. 独立红蓝对抗

```bash
python3 /skills/weekly-skill/scripts/adversarial_test.py --out /tmp/citation_advant
```

红队初次实测 **5 PASS / 4 FAIL**；蓝队修复后使用同一独立脚本复验 **9 PASS / 0 FAIL / 0 INVALID**。
四个修复为：非法 record_id 不再误撤基线插入；LaTeX 正文与 BibTeX 共用原键；
author-year 新增引用实际落稿；`answer.md` 不再嵌入可变耗时。所有夹具均为合成机制测试，
不用于证明真实文献语义支持。摘要见 `tests/adversarial_report.json`，完整证据由上述命令生成。

后续 DOCX 专项红队另行证实：v5/v8 均会把自动新增引用写进 MD 却漏出 DOCX，且仍报 success。
蓝队新增原偏移到段落/run 的安全映射、真实上标 run 和文献表逐段同步；修复后独立探针确认
MD/DOCX 均含新增 `[1]`，文献表同步成功，既有编号/上标控制组不回退。复杂或歧义结构由 D17
验证为显式跳过与状态降级。

