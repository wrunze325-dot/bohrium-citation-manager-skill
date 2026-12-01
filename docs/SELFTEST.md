# SELFTEST — 可复跑的验证与缺陷注入

## 一条命令

```bash
python3 scripts/selftest.py --out /tmp/selftest
```

最新报告：**54/54 通过**，其中 37 项正向、17 项缺陷注入；总耗时 7.93 s。原始机器报告为 `tests/selftest_report.json`，同时在 `--out` 下保留各测试工作区和导出件。

## 测试材料

- `examples/sample_source.md`：合成论文，含研究背景、相关工作、方法、结果、结论和参考文献；用于完整流水线及中英文合同测试。
- `examples/agent_draft.example.md`：合成 Tier-B 自由成稿，含 `⟦K…@R…⟧` 证明标记与行内路线标签。
- `examples/factsheet.example.md`：合成中文扁平事实底稿，无常规章节与图表编号；用于结果归责、作者—年份引用和贡献证据回退。
- `examples/baseline_style_draft.md`：合成无约束反例，用于 `docs/GAIN.md` 的同判据对照。

这些材料均不是平台固定案例，也不包含平台答案。

## 37 项正向验证

| 范围 | 用例 | 验证内容 |
|---|---|---|
| 原始流水线 | P01–P10 | 材料解析、参考文献、逐字 quote、工作角色、路线分组、空白链、贡献对齐、引用审计、默认合同字段与状态 |
| Tier-B 读回 | P11–P20 | 实际读取 Agent 草稿、前言清理、可见引用、稿内引用顺序、贡献指针、路线标签、干净稿硬门、合同字段刷新、陈旧源稿清理 |
| 映射与幂等 | P27–P28、P31 | 16 点评分映射且证据非空、质量增益不虚报；重复 compose 正文一致；英文稿标题与元信息本地化 |
| 有界失败 | P29–P30 | 无效 Agent 草稿回退并记录 `tier_b_not_completed`；空材料落盘 `failed` 与原因 |
| 红队回归 | P32–P37 | 非对象 case/constraints 有诊断；数组型 group_labels/translations 不崩溃；`a b` 与 `a_b` 合同字段及文件名均不覆盖；子步骤失败覆盖陈旧结果并生成 16 点失败映射 |
| 英文边界 | P25 | 句号后紧跟 `⟦K…⟧` 时仍逐句切分 |
| 中文事实底稿 | P21–P24、P26 | 结果句不进入背景、结果句成为实证贡献、硬门为零、7 个合同字段满足、双工作比较与限制保留 |

干净合成 Tier-A 稿为 H0 / R1 / S0；干净合成 Tier-B 稿为 H0 / R12 / S0。R 层是留给人工的语义复核清单，不是已失败断言。

## 17 项缺陷注入

| 编号 | 注入缺陷 | 预期识别 |
|---|---|---|
| D01 | 改写 quote | H04 blocking |
| D02 | 删除事实句锚点 | H05 blocking |
| D03 | 引用不存在的 ref key | H06 blocking |
| D04 | 对只有书目信息的工作生成结论/局限 | H08 blocking |
| D05 | 加入材料外数字 | H09 blocking |
| D06 | 删除贡献部分 | H03 blocking |
| D07 | `may` 升级为 `demonstrates` | R11 review |
| D08 | `correlates` 改写为 `causes` | R12 review |
| D09 | 删除否定 | R13 review |
| D10 | 加入空转开场 | S20 style，不阻断 |
| D11 | 引文与论断内容不对应 | R14 review |
| D12 | 合同出现未识别字段 | 按原名镜像、有值、有 `_unmapped_field` 说明 |
| D13 | 译文丢数字 | H14 blocking |
| D14 | 选择译文层但缺译 | H13 blocking |
| D15 | 贡献句不绑定论断 | H12 blocking |
| D16 | Tier-B 使用无效 K/R | H15 blocking |
| D17 | 引用只进 provenance、正文不可见 | H16 blocking |

缺陷测试同时记录其他联动检查，不以“只出现目标码”为通过条件；关键是目标码和严重级别确实触发。

## 真实公开论文复验

本机另以公开 Attention 与 ResNet 论文验证，不纳入平台成绩：

- Attention Tier-A：2.12 s，H0 / R3 / S1，40 条参考文献，合同满足。
- Attention Tier-B 读回：7 段、18 句，H0 / R10 / S1，合同满足。
- ResNet 双栏 Tier-A：3.82 s，H0 / R8 / S1；参考文献 26→50，dangling 109→1，合同满足。

## 结论边界

自测证明代码路径可执行、已编码规则会触发、合同字段可落盘。它不证明转述语义等价、路线符合领域共识、研究空白必然成立，也不证明相对基础 Agent 的人工评分增益。上述事项保留在 `verify_report.md` 与人工复核清单中。
