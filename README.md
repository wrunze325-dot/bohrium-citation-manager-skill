# intro-related-work v1.8.0 — 提交包说明

本目录是参赛 Skill 本体，不是固定案例的预制答案。平台将本目录安装为 `/skills/weekly-skill`，读取实际 `/input/case.json`、`task.md` 与论文材料，产物写 `/app/output/result.json`。

## 目录

| 路径 | 内容 |
|---|---|
| `SKILL.md` | Skill 入口：触发条件、两遍制工作流、硬门、失败模式与结果合同 |
| `answer.md` | 按评分维度给出的核验入口、实测结果与边界 |
| `scripts/` | 5 个入口脚本、版面内核、双栏参考文献重抽、共用库与自测 |
| `resources/` | 字段字典、引用风格、四部分骨架、分组维度与反模式词表 |
| `examples/` | 明确标注的合成论文、事实底稿、Tier-B 草稿、译文与反例 |
| `docs/` | USAGE / METHOD / QA / LIMITS / SELFTEST / GAIN |
| `tests/selftest_report.json` | 54 项机器自测的原始报告 |

## 正式任务的两遍制

```bash
# 第一遍：保存早期可交付稿并生成证据包
python3 /skills/weekly-skill/scripts/run_all.py \
  --input /input --work /app/work --out /app/output \
  --case /input/case.json --force-tier-a --budget-s 780
```

Agent 随后完整阅读 `/app/work/evidence_pack.md`，自由成稿到 `/app/work/agent_draft.md`。只写研究背景、相关工作、研究空白、贡献四个部分；事实句后挂 `⟦K001⟧`，涉及他人工作时挂 `⟦K001@R03⟧`。

```bash
# 第二遍：读回 Agent 正文、生成可见引用、导出终稿并复核
python3 /skills/weekly-skill/scripts/compose.py --work /app/work
python3 /skills/weekly-skill/scripts/export_draft.py \
  --work /app/work --out /app/output --case /input/case.json
python3 /skills/weekly-skill/scripts/gate.py \
  --work /app/work --out /app/output --case /input/case.json
```

解析、准入、导出与核验均为确定性本地脚本，不调用模型；模型预算集中用于 Tier-B 成稿和局部修订。快速预览可只跑 Tier-A，但正式任务不得静默省略 Tier-B。

## 自测证据（不是平台案例成绩）

- 完整回归 **54/54**：37 项正向 + 17 项缺陷注入，7.93 s；干净合成稿 H0 / R1 / S0。
- 独立红队脚本对 v1.7.0 找到 5 个可复现突破；修复后以同一脚本复测 v1.8.0，**9/9 防线通过**。
- 每次 `result.json` 含五维 16 点 `rubric_selfcheck`；未做基础 Agent 对照的质量增益明确标为 `not_measured`。
- 新增错误 JSON 类型、合同名冲突、子步骤失败与陈旧结果隔离测试。
- 六种 `output_contract` 写法均通过：字段识别数与 satisfied 数一致，`case_status=complete`。
- 覆盖 Tier-B 标记解析、引用顺序、贡献指针、合同刷新、陈旧源稿清理、英文逐句切分，以及中文事实底稿的结果归责和限制保留。
- 真实公开 Attention 论文：Tier-A 2.12 s，H0；真实 Tier-B 读回 18 句，H0。
- 真实公开 ResNet 双栏论文：3.82 s，H0；参考文献 26→50，dangling 109→1，剩余项如实列出。

复跑：`python3 scripts/selftest.py --out /tmp/selftest`。测试证明已编码规则会触发，不证明转述、分组和空白在语义上必然正确。

## 边界

本 Skill 不联网，也不把参考文献条目当作已读原文。每条被引工作标为 `primary` / `secondary` / `bibliography_only`；只有书目信息时只能列出，只有目标论文转述时保留转述归属。材料不足、缺译、未解析引用、合同未满足和 Tier-B 未完成均须显式记录。`status=success` 只表示机械硬门通过，不表示高质量判定或平台增益。
