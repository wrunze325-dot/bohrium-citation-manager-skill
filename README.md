# citation-manager — 参考文献与引用管理 Skill

把一份真实稿件与一份真实文献库整理成可交付的引用体系：**挂得对、编得顺、收得净、对得上**。

- 入口：`SKILL.md`（YAML frontmatter `name: citation-manager`）
- 一键运行：`python3 /skills/weekly-skill/scripts/run_all.py --input /input --work /app/work --out /app/output`
- 核心依赖：Python ≥3.9 标准库；PDF 读取/栅格化可使用运行环境的 PyMuPDF 或 `pdftoppm`；DOCX 预览使用平台 office-renderer 或 LibreOffice。后端不可用时如实降级并记录原因。

## 目录

```
SKILL.md                       Skill 本体（用途/调用/字段/核验/异常/限制）
scripts/
  run_all.py                   唯一入口：完整流水线，任何阶段失败都落诚实 partial
  cite_lib.py                  规范记录模型 + 归一化 + 五种样式渲染
  cite_parse.py                六种库格式解析 + 已排版文献表反向解析 + 多种稿件读取
  scan_manuscript.py           引用点扫描（五方言 + 保护区）、论断缺口、编号体检
  structure.py                 文档结构盘点（章节树/图表题注/公式，带行号）+ 论断缺口的真实引用插入（打分+双门槛）
  dedupe_library.py            去重 D1–D10 判据 + G1–G5 护栏 + 版本链
  renumber.py                  编号方案 + 偏移补丁重写 + 文献表重建 + 保真/守恒自检
  convert_format.py            五种库导出 + 样式渲染 + 字段保留核验
  verify_citation.py           C01–C30 机械核验 + 覆盖面台账
  assemble_result.py           按 output_contract 投影 result.json
  docio.py                     PDF 文字层读取 + DOCX 安全回写
  render_previews.py           实际 Office PDF/首页 PNG 渲染与文件签名校验
  semantic.py                  全量已有引用/缺引论断的证据底稿与语义覆盖台账
  apply_judgments.py           Agent 判断驱动二次改稿：support 插入、否定撤销、统一重算
  adversarial_test.py          独立红蓝对抗：非法判断、LaTeX/APA、保护区、幂等、多文献
  merge_judgments.py           仅校验并合并 Agent 判断，同步刷新报告（不改稿）
  selftest.py                  正向 + 缺陷注入自测
resources/                     判据表、样式模板、字段字典、格式映射、标记目录
docs/                          USAGE / METHOD / QA / LIMITS / SELFTEST
examples/                      合成的最小调用示例（非正式案例）
tests/                         selftest 最近一次运行报告
```

## 三十秒上手

```bash
python3 /skills/weekly-skill/scripts/run_all.py --input /input --work /app/work --out /app/output
open /app/output/result.json      # 机器入口
open /app/output/report.md        # 人读报告
```

常用参数：`--target-style {gbt7714-2015,apa-7,ieee,mla-9,vancouver}`、
`--mode {first_appearance,alphabetical,preserve}`、`--uncited {keep_at_end,drop}`、
`--dry-run`（只体检不改稿）。

## 它到底做了什么（可验证的部分）

| 能力 | 可验证证据 |
|---|---|
| 编号连锁更新 | `mapping_table.csv` 旧→新逐条；编号 1..N 连续（C05）；悬空 0（C06） |
| 正文"只改了标记" | 掩码后两侧 `sha256` 相同（C13 + `report.md §4`） |
| 幂等 | 成品再跑一遍编号不变（C14） |
| 去重可解释 | 每对 `rule/strength/evidence/relation`，弱判据不自动合并（C09） |
| 格式不丢字段 | 往返比对 `title/year/doi/volume/issue/pages/container/arxiv`（C16） |
| 来源诚实 | 六级核验级别；离线**绝不**产生 `verified_external`（C18） |
| 覆盖面完整 | 每个引用点/条目/论断都有状态；有未解析项时 `status != success` |
| 六类动作可见 | `actions` 逐条 `performed` + 计数 + 依据；没做的写明"无事可做"的原因 |
| 全部章节被看过 | `document_structure` 逐章节带行号与引用点计数，未被引用的章节也列出 |
| 引用插入有依据 | `insertion_log.json`：插入位置(字符偏移+行号)、选中文献、打分、共享词、第二名分数、未插原因 |
| 状态不乐观 | `parse`（能不能读）与 `case_status`（合同答没答完）分开；后者由校验决定 |

## 边界（详见 `docs/LIMITS.md`）

- 不判断论文结论真伪，不做图像理解；
- 不联网核验 DOI 存在性/撤稿状态；
- 不凭标题猜内容来断言"支撑/不支撑"，只给候选与清单；
- DOCX 交付 `revised_manuscript.docx`，并尽可能由真实 Office 渲染器生成 PDF 与首页 PNG；跨 run 无法安全定位的标记列入 `skipped`；
- 主流程即使出现未预期异常，也会落盘 `status=failed` 的 `result.json`、完整契约字段与原因；入口正常返回只代表失败结果已保存；
- 语义正确性由 Agent 对全部已有引用—文献对和缺引论断逐条复核，覆盖不足会列入 `semantic_coverage.missing`。

## 自测

```bash
python3 /skills/weekly-skill/scripts/selftest.py --out /tmp/st
# 当前随包报告：38/38（20 个正向 + 18 个缺陷注入）
python3 /skills/weekly-skill/scripts/adversarial_test.py --out /tmp/advant
# 独立红蓝对抗：9/9（初次 5/9 → 修复后 9/9）
```

自测与对抗均是本地合成机制夹具，**不是平台评分，也不是正式案例结果**。最近一次结果见
`tests/selftest_report.json`、`tests/adversarial_report.json` 与 `docs/SELFTEST.md`。

## 版本

- `1.0.0`
- 判据/样式/方言三处"双写"约定：改 `scripts/*.py` 必须同步改 `resources/*.json`，
  否则规则表与行为会分叉（详见 `docs/USAGE.md §9 维护`）。
