# USAGE — 怎么用（人读）

## 0. 60 秒上手

```bash
python3 /skills/weekly-skill/scripts/run_all.py \
        --input /input --work /app/work --out /app/output --case /input/case.json \
        --force-tier-a --budget-s 780
```

上式先保存早期兜底稿并生成证据包；正式稿必须继续完成第 2 节的 Tier-B 自由成稿、读回与核验。跑完看三样：

1. `/app/output/introduction_related_work.md` —— 稿子本身；
2. `/app/output/verify_report.md` —— 机器挑出的问题（H 硬门 / R 语义复核 / S 风格）；
3. `/app/output/result.json` —— `status` 与 `contract_mapping`。

## 1. 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--input` | `/input` | 输入目录（`case.json` / `task.md` / 材料） |
| `--work` | `/app/work` | 中间产物目录（可复查、可断点续跑） |
| `--out` | `/app/output` | 最终交付目录 |
| `--case` | `/input/case.json` | 合同与约束来源；不存在时回退到 `--work/case_seen.json` |
| `--style` | `auto` | `numeric` / `author_year` / `bibtex`；`auto` 用 `cite_ledger` 的判定 |
| `--ocr` | `auto` | 扫描件才需要 `on`（默认不开，避免拖慢主流程） |
| `--max-pages` | `0` | 只读前 N 页（0=全部） |
| `--strict` | 关 | 语义复核项也当阻断（默认不当，因为机器判不准语义） |
| `--force-tier-a` | 关 | 忽略 `agent_draft.md`，强制用确定性基线 |
| `--budget-s` | `780` | 墙钟预算，超时降级 |

## 2. Agent 自由成稿（Tier-B，正式任务默认）

先读 `/app/work/evidence_pack.md` 中的目标语言、受众、路线/空白/贡献地图与全部准入论断，再直接写 `/app/work/agent_draft.md`。正文只用四个二级标题：研究背景、相关工作、研究空白、贡献；不要加入文件标题、示例说明或写作过程。

```bash
# ① 第一遍已生成 evidence_pack.md，并保存可恢复的 Tier-A 稿
python3 scripts/run_all.py --input /input --work /app/work --out /app/output \
  --case /input/case.json --force-tier-a

# ② Agent 写 agent_draft.md。事实句后挂证明标记：
#    "……这一路线通常要求充分标注。⟦K014@R03,R07⟧"
#    格式：⟦claim_id[,claim_id]@ref_key[,ref_key]⟧
#    路线小标题写成行首 **路线名。**；不要手写原论文的 [n]。

# ③ 读回、生成正文可见引用、导出终稿并复核
python3 scripts/compose.py --work /app/work
python3 scripts/export_draft.py --work /app/work --out /app/output --case /input/case.json
python3 scripts/gate.py --work /app/work --out /app/output --case /input/case.json
```

规则：

- 每个事实句必须绑定 `Kxxx`；涉及他人工作必须同时给出 `@Rxx`。compose 继承 quote、pid、refs、路线和贡献指针，并按稿内首次出现重编号。
- 无效标记触发 H15；引用只进入台账而正文不可见触发 H16；贡献句没有绑定已准入论断触发 H12。
- 纯连接句或明确的作者判断可以不挂标记，但不得借此承载新事实；Tier-B 的无锚点相关工作句进入 R20。
- 想改路线组名：写 `/app/work/group_labels.json` → `{"G01": "recurrent sequence models"}`；名字必须能在原文找到该措辞。
- 每次局部修订后重跑 compose → export → gate，局部修订最多一轮；只有明确记录 `tier_b_not_completed` 时才保留 Tier-A 兜底。

## 3. 中文输出 / 双语（目标语言 ≠ 材料语言）

Agent 能直接写目标语言时，直接在 `agent_draft.md` 写中文（或其他目标语言），不要使用译文层；此时不生成 `.source.md`，并清理上一轮遗留源稿。只有选择“先写源语言稿再翻译”时才使用下述覆盖流程。

`quote` 必须逐字保留原文（复核者要拿原 PDF 搜），所以译文不是"把稿子整体翻译"，
而是一层**可控的译文覆盖**：

```bash
# ① 跑一遍：会生成 work/translation_todo.json（逐句 key + 原文）
python3 scripts/run_all.py --input /input --work /app/work --out /tmp/out --case /input/case.json

# ② 把 todo 里的每句译好，写进 /app/work/translations.json：
#    {"sentences": {"S0001": "……", ..., }, "lead_ins": {"LEAD_G01": "循环编码器"}}

# ③ 重跑：正文换成译文，sentence_map 里保留原文与 quote
python3 scripts/run_all.py --input /input --work /app/work --out /app/output --case /input/case.json
```

产物：

- `introduction_related_work.md` —— 目标语言正文（引用编号已渲染）；
- `introduction_related_work.source.md` —— 原文语言版本，供人工核对语义等价；
- `sentence_map.csv` —— `sentence`（译文）+ `source_sentence`（原文）+ `quote`（逐字原文）。

规则（gate 会查）：

| 情况 | 结果 |
|---|---|
| 选择译文层但没有 `translations.json` | **H13 硬门**，`status=partial`，不谎报 success |
| 有一句没译 | H13，缺译清单在 `translation_todo.json` |
| 译文丢了原文数字 | **H14 硬门**（数字必须逐字保留，不能换算或省略） |
| 译文丢了引用编号 | H14 硬门 |
| 译文语义是否等价 | **机器不判**，只确认数字与引用保真；等价性需人工 |

`--lang auto`（默认）读 `case.json` 的 `language`；也可显式 `--lang zh` / `--lang en`。
示例数据见 `examples/translations.example.json`。

## 4. 只重跑某一步

```bash
python3 scripts/ingest.py    --input /input --work /app/work         # 材料变了才需要
python3 scripts/workcards.py --work /app/work                        # 阈值/词表改了
python3 scripts/compose.py   --work /app/work --style author_year    # 换引用风格
python3 scripts/export_draft.py --work /app/work --out /app/output --case /input/case.json
python3 scripts/gate.py      --work /app/work --out /app/output --case /input/case.json
```

## 5. 中间产物怎么读

| 文件 | 读它解决什么问题 |
|---|---|
| `work/library.json` | 材料有几份、哪份是 target、为什么这么判（`role_basis`）、覆盖计划的分母 |
| `work/sentences.json` | 目标论文的句子级索引：每句的 pid/页码/章节角色/绑定引用点 |
| `work/refs.json` | 参考文献结构化结果 + 审计（dangling / uncited / 顺序 / 重复 / 缺字段） |
| `work/claims.json` | **论断准入台账**：哪些论断被准入、哪些被拒、路线组、空白链、贡献对照 |
| `work/claims.md` | 上面这份台账的人读版 |
| `work/evidence_pack.md` | 给模型的最小证据包（字符预算 18000），含写作任务、路线/空白/贡献地图与逐条 claim 的 quote |
| `work/draft.json` | 逐段逐句、带 provenance 的稿；`gate` 与 `export` 都读它 |
| `work/verification.json` | 机器可读的核验结果 |
| `work/run_summary.json` | 每步 rc / 耗时 / 预算剩余 |

## 6. 常见改法

| 想改什么 | 改哪里 |
|---|---|
| 空转垫话词表 | `resources/anti_patterns.json`（同时同步 `rwlib.DEFAULT_FILLER`） |
| 分组维度关键词 | `resources/group_dimensions.json` + `rwlib.DIMENSIONS` |
| 贡献类型 → 必需证据 | `workcards.CONTRIB_KINDS` |
| 问题/空白/限制线索词 | `rwlib.PROBLEM_CUES` / `GAP_CUES` / `LIMIT_CUES` |
| 四部分骨架与必须挂证据的位置 | `resources/section_template.md` |
| 新增 output_contract 字段别名 | `rwlib.CONTRACT_ALIASES` |

改完**必须**跑 `python3 scripts/selftest.py --out /tmp/selftest`：54 个用例（37 项正向 + 17 项缺陷注入）里任何一个变红，都说明口径或回归出现问题。机器报告写入 `tests/selftest_report.json`。
