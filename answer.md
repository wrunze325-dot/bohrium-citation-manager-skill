# 写作08｜引言与相关工作写作 · Skill v1.8.0

本目录是可安装 Skill，不是三个固定案例的预制答案。`examples/` 只含明确标注的合成材料；平台评测时读取实际 `/input/case.json`、`task.md` 与论文材料，重新生成稿件及证据链。

## 最短执行路径

```bash
# 1. 先落可恢复的早期稿与证据包，防止后续中断导致无交付
python3 scripts/run_all.py --input /input --work /app/work --out /app/output \
  --case /input/case.json --force-tier-a --budget-s 780

# 2. Agent 阅读 /app/work/evidence_pack.md，自由成稿到 /app/work/agent_draft.md
#    只写四个部分；事实句后挂 ⟦K001⟧，他人工作挂 ⟦K001@R03⟧。
# 3. 读回 Tier-B、导出并核验
python3 scripts/compose.py --work /app/work
python3 scripts/export_draft.py --work /app/work --out /app/output --case /input/case.json
python3 scripts/gate.py --work /app/work --out /app/output --case /input/case.json
```

正式稿默认执行一次 Tier-B 自由成稿与至多一轮局部修订；写文件、读回或模型调用失败时保留 Tier-A，并记录 `tier_b_not_completed`，不进行无界重试。完整入口、输入形态与失败处理见 `SKILL.md`，日常调用见 `docs/USAGE.md`。

## 五维 16 个计分点逐项核验

以下与 `result.json.rubric_selfcheck` 同口径。状态描述证据，不是预估得分；平台固定案例和基础 Agent 白板未提供。

| 维度与评分点 | 状态 | 可核对证据 |
|---|---|---|
| 实际效果·任务完成度 15 | 逐案例判定 | `sections` 四部分、`introduction_related_work.md`、`contract_mapping`；缺任一部分即 H03/partial |
| 实际效果·结果正确性 15 | 机械核验 | `verification.checks` 与 `verification_summary`；quote、引用、数字、证据角色和贡献指针逐项列出 |
| 实际效果·结果完整性 5 | 逐案例判定 | `coverage`、`citation_audit.checks`、四部分正文与全部合同字段 |
| 实际效果·结果可核验性 5 | 已实现 | `sentence_map.csv`、`group_matrix.md`、`gap_map.md`、`contribution_map.csv` 分别保留句源、分组、推导与贡献证据 |
| 使用增益·质量增益 15 | **未做官方基础 Agent 对照** | `docs/GAIN.md` 给出同材料同判据协议和反例；不据此声称人工质量增益 |
| 使用增益·效率增益 5 | 本地实测 | 下表列出 Attention/ResNet 耗时；证据包约 17.4k/18.6k 字符；流水线自身 0 次模型请求 |
| 使用增益·增益可验证性 5 | 协议与机器报告可用 | `docs/GAIN.md` + `tests/selftest_report.json`；固定白板仍由平台生成 |
| 创新增益·新增能力 5 | 已实现并有缺陷测试 | `⟦K…@R…⟧` 自由成稿回绑；H15/H16；自测 P11–P20/P25、D15–D17 |
| 创新增益·方法改进 5 | 已实现 | 两遍制、论断准入、写作与核验分离、按贡献类型选择证据；见 `SKILL.md` Workflow/Validation |
| 创新增益·创新证据 5 | 本地验证 | 合成 Tier-B 与公开 Attention 真实读回均为 H0；不是固定案例成绩 |
| 可靠体验·调用与易用性 3 | 已实现 | `SKILL.md` When to use + 最短命令；完整论文与扁平事实底稿同一入口 |
| 可靠体验·运行稳定性 4 | 本地验证 | 54 项回归、9 项独立红队复测、重复读回一致性、双栏 PDF、中文直接成稿与译文层 |
| 可靠体验·异常处理 3 | 已实现并实测 | 错误 JSON 类型有诊断、合同名冲突不覆盖、子步骤失败落盘、空材料 failed、无效草稿有界回退；见 Failure modes |
| 生态贡献·文档完整性 3 | 已提供 | `README.md`、USAGE、METHOD、QA、LIMITS、SELFTEST、GAIN；含依赖、版本、适用范围和维护入口 |
| 生态贡献·资源可复用性 4 | 已提供 | 15 个 Python 脚本、5 个资源文件、合成 fixture 与 17 类缺陷注入均可复用 |
| 生态贡献·分享推广价值 3 | 本地材料，不虚构推广 | `examples/README.md` 与公开论文验证记录；未添加无法核验的 GitHub 加分叙述 |

## 本版相对 v1.5.0 的实质变化

- Tier-B 从可选增强改为正式成稿主路径；先保存 Tier-A，再由 Agent 写作、读回、导出、复核。
- 解析中英文四个部分与行内路线标签；去除前言污染和 Markdown 残留；英文句号后紧跟标记时仍逐句切分。
- 证据标记继承 quote、pid、refs、路线和贡献指针；引用按目标风格进入正文，而非只留 provenance。
- 实证结果优先绑定数值重合度最高的结果句；事实底稿的“结果：…”进入实证贡献而非背景，并以真实 `pid` 记录证据。
- 作者—年份表面转换为 numeric/BibTeX；同句两篇工作形成跨工作比较；显式限制进入空白段。
- 新增 H15（未解析 K/R）与 H16（引用未显示）；每次导出和 gate 均强制刷新合同字段，直接目标语言写作时清除陈旧源稿。
- v1.7.0 将 Tier-B 限为一次成稿、至多一轮局部修；无效草稿保留 Tier-A 并显式记录，空材料根部状态修正为 `failed`。
- v1.7.0 新增 16 点 `rubric_selfcheck`、重复读回一致性与空输入回归；英文交付的标题、四部分标题和参考文献表随目标语言本地化；未测的基础 Agent 质量增益保持 `not_measured`。
- v1.8.0 经独立红蓝对抗修复错误 JSON 类型、合同字段名归一化冲突与子步骤异常；失败时生成带原始 `case_id`、合同字段和失败映射的 `result.json`，且不采用旧结果冒充本次成功。

## 已执行的本地验证

| 验证 | 实测结果 |
|---|---|
| 合成完整论文完整回归 | **54/54 通过**（37 项正向 + 17 项缺陷注入），7.93 s；干净稿 H0 / R1 / S0 |
| 独立红队复测 | **9/9 防线通过**；v1.7.0 的 5 个可复现突破均关闭，4 个既有防线未回退 |
| 六种 `output_contract` 结构 | list / required / fields-as-keys / properties / nested / 中文字段名均全部 satisfied，`case_status=complete` |
| 可靠性与映射 | 16 点映射无空证据、质量增益为 not_measured；重复读回一致；无效草稿回退；空材料 failed |
| 合成中文 Tier-B 读回 | 7 段、18 句，H0 / R12 / S0；可见引用、贡献指针、合同刷新与无陈旧源稿均有独立断言 |
| 合成中文事实底稿 | 结果句归责、实证贡献、跨工作比较、限制保留及 7 个合同字段均通过；H0 |
| 真实 Attention 论文 Tier-A | 2.12 s；H0 / R3 / S1；40 条参考文献；合同满足 |
| 真实 ResNet 双栏论文 Tier-A | 3.82 s；H0 / R8 / S1；参考文献 26→50，dangling 109→1；合同满足 |
| 真实 Attention 论文 Tier-B 读回 | 7 段、18 句；H0 / R10 / S1；合同满足 |

复跑：`python3 scripts/selftest.py --out /tmp/selftest`。机器报告见 `tests/selftest_report.json`。这些数字来自合成 fixture 和公开真实论文，不是平台固定案例成绩。

## 最终产物与合同

`result.json` 原样保留 `case_id`，包含 `sections` 四部分正文、根部 `answer` 镜像、`artifacts`、逐句 `provenance`、`citation_audit`、`work_cards`、`groups`、`gaps`、`contributions`、`coverage`、`contract_mapping`、`uncertainties`、`conflicts`、`document_structure`、逐项 `verification`、16 点 `rubric_selfcheck` 与 `handoff`。合同要求的顶层字段另行生成 Markdown，并在终稿后强制覆盖。

可编辑正文为 Markdown / LaTeX，另附 BibTeX、参考文献表、CSV 审计表和修改记录；安装 `python-docx` 时可生成 docx。正文仍为主产物。

## 示例与边界

```bash
mkdir -p /tmp/rw-input
cp examples/sample_source.md /tmp/rw-input/sample_source.md
cp examples/case.example.json /tmp/rw-input/case.json
python3 scripts/run_all.py --input /tmp/rw-input \
  --work /tmp/rw-work --out /tmp/rw-out --case /tmp/rw-input/case.json \
  --lang en --force-tier-a
python3 scripts/selftest.py --out /tmp/selftest
```

`examples/sample_source.md`、`factsheet.example.md` 与 `agent_draft.example.md` 均为合成示例，正式运行不得照搬。只有书目信息的工作不得生成结论；只有目标论文转述时保留转述归属。机器只能验证锚点、引用、数字、合同及有限语言线索；转述等价性、路线合理性和空白成立性仍须人工复核。`status=success` 仅表示机械硬门通过，不证明语义质量或平台增益。
