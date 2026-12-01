# USAGE — 完整调用说明

## 1. 依赖与安装

- 核心解析与改写仅使用 Python 标准库；PDF 文字层读取可使用 PyMuPDF/pdfplumber/pypdf，PDF 栅格化可使用 PyMuPDF 或 `pdftoppm`。
- 无网络依赖，**脚本不调用任何模型 API**（语义判断由调用本 Skill 的 Agent 提供）。
- DOCX 的真实 PDF/PNG 预览需要平台 office-renderer 或 LibreOffice；缺失时保留 `preview_report.json`，不伪造预览。

安装：把整个目录放到 `/skills/weekly-skill`（平台约定），或任意路径后用绝对路径调用。

```bash
export SKILL_DIR=/skills/weekly-skill
python3 --version   # >= 3.9
```

## 2. 输入约定

`/input` 至少包含：

| 文件 | 必需 | 说明 |
|---|---|---|
| `case.json` | 推荐 | `case_id`；可选 `output_contract`、`manuscript`、`library`/`bibliography`、`materials` |
| `task.md` | 推荐 | 说明目标规范与编号制；本 Skill 从中提取 `GB/T 7714 / APA / IEEE / MLA / Vancouver` 与 `顺序编码制 / 著者-出版年制` |
| 稿件 | **必需** | `.md` `.markdown` `.txt` `.tex` `.latex` `.docx` `.html` `.pdf`（PDF 须有文字层，否则先用平台 OCR） |
| 文献库 | 可选 | `.bib` `.ris` `.json(CSL-JSON)` `.enw` `.txt(CNKI)` `.csv` `.tsv` |

稿件自带已排版文献表也可以单独工作——本 Skill 会**反向解析**它。
`case.json` 里显式声明的材料优先于目录扫描。

## 3. 一条命令跑完

```bash
python3 "$SKILL_DIR/scripts/run_all.py" \
        --input /input \
        --work  /app/work \
        --out   /app/output
```

可选参数：

| 参数 | 取值 | 作用 |
|---|---|---|
| `--target-style` | `gbt7714-2015` `apa-7` `ieee` `mla-9` `vancouver` | 目标样式；缺省从 `task.md`/`case.json` 推断，再缺省为 GB/T 7714 |
| `--mode` | `first_appearance` `alphabetical` `preserve` | 编号模式；缺省按样式定 |
| `--uncited` | `keep_at_end`（默认） `drop` | 未被正文引用的条目如何处置 |
| `--target-dialect` | `numeric-bracket` `numeric-superscript` 等 | 显式要求换引用制度时才用；默认保持原方言 |
| `--no-rebuild-list` | — | 只改正文编号，不重建文末文献表 |
| `--dry-run` | — | 只体检、不改写（用于先看问题再决定） |
| `--judgments` | Agent JSONL | 二次运行时按语义判断插入或撤销引用；通常改用 `apply_judgments.py` 一次完成 |

Agent 判断后实际改稿：

```bash
python3 "$SKILL_DIR/scripts/apply_judgments.py" --input /input \
    --work /app/work --out /app/output --judgments /app/work/claim_judgments.jsonl
```

`support` 可覆盖自动词面门槛并实际插入；`no_support/insufficient_evidence` 撤销相应自动插入；
`partial` 保留人工复核。已有引用的否定判断不自动删除。

退出码：0 表示跑完（不代表 success，看 `result.json.status`）。

## 4. 分步调用（需要中间产物时）

```bash
S="$SKILL_DIR/scripts"
python3 "$S/run_all.py" --input /input --out /tmp/o1 --dry-run      # ① 先体检
python3 "$S/run_all.py" --input /input --out /tmp/o2 \
        --target-style apa-7 --mode alphabetical                     # ② 换规范重跑
```

`--dry-run` 会输出完整的 `report.md` 与 `verification.json`（包含所有悬空、孤儿、歧义、
论断缺口），但不改稿件。适合先判断"这份稿子值得改还是该退回作者"。

## 5. 输出与怎么读

| 文件 | 先看什么 |
|---|---|
| `result.json` | `status`、`status_reason`、`contract_unmet`、`coverage.counts`、`semantic_coverage` |
| `report.md` | §2 核验表（哪条 FAIL）、§3 改动明细、§4 保真、§5 人工清单 |
| `mapping_table.csv` | 旧号→新号→记录→题名→是否改动（审阅时按这张表核） |
| `change_log.csv` | 每处改动的 offset/before/after/reason |
| `revised_manuscript.*` | 成品稿；与原件 diff 应只落在引用标记上 |
| `reference_list.txt` | 按目标样式渲染的文献表 |
| `library.*` | 规范库的五种导出（同一份事实，可回灌任一工具） |
| `verification.json` | C01–C30 机器可读结果 |
| `claim_dossier.json` / `claim_judgments.jsonl` | 全部已有引用与缺引论断的证据 / Agent 逐条判断（后者在 `/app/work`） |
| `preview_report.json` | DOCX 真实 PDF/PNG 预览的后端、状态、错误与文件哈希 |

### 四个典型读法

1. **只想知道有没有坑**：看 `report.md §2` 的 FAIL 行 + `§5 人工确认清单`。
2. **要审编号对不对**：拿 `mapping_table.csv`，检查 `changed=yes` 的行。
3. **要审稿件改没改别的**：`report.md §4` 的掩码 sha256 两侧相同即证明正文逐字未变。
4. **要喂给别的系统**：`library.bib` / `library.json`(CSL-JSON) 直接导入 Zotero/EndNote。

## 6. 常见组合

```bash
# 期刊投稿：GB/T 7714 顺序编码制，未引用条目保留在末尾待人工决定
python3 "$S/run_all.py" --input /in --out /out --target-style gbt7714-2015

# 学位论文：著者-出版年制（APA 7），按字母序重排
python3 "$S/run_all.py" --input /in --out /out --target-style apa-7 --mode alphabetical

# 会议论文：IEEE，未引用条目直接剔除（原记录仍保留在 library.*）
python3 "$S/run_all.py" --input /in --out /out --target-style ieee --uncited drop

# 稿件里有作者-年标记但要改成顺序编码制
python3 "$S/run_all.py" --input /in --out /out \
        --target-style gbt7714-2015 --target-dialect numeric-bracket
# 注意：此模式改动较大，务必人工复核 change_log.csv
```

## 7. 与其他工具的衔接

| 场景 | 做法 |
|---|---|
| 从 Zotero 导出 | 导出 CSL-JSON 或 BibTeX 放 `/input`，本 Skill 直接读 |
| 从 EndNote 导出 | 导出 `.enw` 或 RIS |
| 从 CNKI 导出 | 用"导出/参考文献"的 RefWorks 或字段式 txt |
| 回写 LaTeX | 用输出的 `library.bib` 替换原 `.bib`；正文 `\cite{}` 键保持不变 |
| 回写 Word | 已交付 `revised_manuscript.docx`；检查 `deliverables.revised_manuscript_docx.skipped`，并用真实 PDF/PNG 预览复核 |

## 8. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| `status=failed`，`no_manuscript` | 没找到稿件 | 看 `source.unknown_files`，确认扩展名或改用 `--input` 指向正确目录 |
| `status=failed`，`no_text_layer` | 扫描件 PDF / 加密 docx | 先 OCR 或解密；本 Skill 不会凭空生成正文 |
| `occurrences` 为 0 但正文明明有 `[1]` | 标记在代码块/URL/公式里被保护 | 看 `report.md §3`；确实是引用的地方需移出代码块 |
| `binding_notes` 里有 `orphan_numbers` | 正文编号在文献表中不存在 | 补条目或删标注，人在回路决定 |
| 去重没合上 | 触发了护栏 G1–G5 | 看 `duplicates.pairs` 里 `matched=false` 的 `evidence.blocked_by` |
| `old_number_contested` | 一个旧编号被解析到不同记录 | 说明原稿编号本身已错乱；按 `mapping_table.csv` 人工定 |

## 9. 维护

- 改判据：同时改 `scripts/dedupe_library.py` 与 `resources/dedupe_rules.json`。
- 改样式：同时改 `scripts/cite_lib.py` 的 `_render_*` 与 `resources/styles.json`。
- 加方言：同时改 `scripts/scan_manuscript.py` 的识别正则与 `render_marker` 的重写模板。
- 每次改动后跑 `python3 /skills/weekly-skill/scripts/selftest.py --out /tmp/st`，当前必须 38/38；再跑 `python3 /skills/weekly-skill/scripts/adversarial_test.py --out /tmp/advant`，当前必须 9/9。新增用例后同步更新 `tests/` 报告与本文数量。
