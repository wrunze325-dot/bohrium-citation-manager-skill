# examples — 合成示例（不是任何正式案例）

这里的材料是人造的，包含虚构作者、论文、方法与数值（27.9 BLEU、1.8×、34.1→36.5 等）。它们只用于说明输入形态、接口与验证流程，不得当作固定案例答案或成绩。

## 文件

| 文件 | 用途 |
|---|---|
| `sample_source.md` | 合成论文：7 条参考文献、3 条路线、贡献列表和结果数值 |
| `case.example.json` | 合成 `case.json`：case_id、source、scope、output_contract、语言与引用格式 |
| `translations.example.json` | 合成论文的中文译文，演示“先写源语言稿再翻译”的可选译文层 |
| `agent_draft.example.md` | 合成中文 Tier-B 自由成稿，句后挂 `⟦Kxxx⟧` / `⟦Kxxx@Rxx⟧` |
| `factsheet.example.md` | 合成中文扁平事实底稿，供自测验证结果归责、双工作比较和限制保留 |
| `baseline_style_draft.md` | 合成反例：空转开场、按年份罗列、无引用绑定和材料外数字 |
| `result.example.json` | 一次真实示例运行的结构化结果；为控制体积，sentence_map 仅保留前 6 条 |

## 可执行示例

以下命令均从 Skill 根目录执行，使用独立临时目录，不修改包内材料。

### 1. 英文 Tier-A 快速预览

```bash
mkdir -p /tmp/rw-en
cp examples/sample_source.md /tmp/rw-en/sample_source.md
cp examples/case.example.json /tmp/rw-en/case.json
python3 scripts/run_all.py --input /tmp/rw-en --work /tmp/rw-en-work \
  --out /tmp/rw-en-out --case /tmp/rw-en/case.json --lang en --force-tier-a
```

### 2. 中文 Tier-A 译文层

```bash
mkdir -p /tmp/rw-zh /tmp/rw-zh-work
cp examples/sample_source.md /tmp/rw-zh/sample_source.md
cp examples/case.example.json /tmp/rw-zh/case.json
cp examples/translations.example.json /tmp/rw-zh-work/translations.json
python3 scripts/run_all.py --input /tmp/rw-zh --work /tmp/rw-zh-work \
  --out /tmp/rw-zh-out --case /tmp/rw-zh/case.json --force-tier-a
```

目标语言为中文且选择译文层时，缺译触发 H13；译文丢数字或引用触发 H14。能直接写中文时应采用下一条 Tier-B 路径，而不是制造翻译任务。

### 3. 中文 Tier-B 正式读回

先按第 1 步运行早期兜底，再执行：

```bash
cp examples/agent_draft.example.md /tmp/rw-en-work/agent_draft.md
python3 scripts/compose.py --work /tmp/rw-en-work
python3 scripts/export_draft.py --work /tmp/rw-en-work \
  --out /tmp/rw-en-tierb-out --case /tmp/rw-en/case.json
python3 scripts/gate.py --work /tmp/rw-en-work \
  --out /tmp/rw-en-tierb-out --case /tmp/rw-en/case.json
```

草稿本身是中文，compose 检测后不要求译文层。预期 `tier=B`、硬门 0；R23 列出需要人工确认语义等价的改写句。

### 4. 完整验证

```bash
python3 scripts/selftest.py --out /tmp/selftest
```

该命令自动构造干净输入、Tier-B 和事实底稿目录，不依赖上述临时路径。

## 溯源与重编号

原文引用表面会在成稿时按首次出现重编号；`cite_order.json` 保存新编号与稳定 ref key 的映射。`sentence_map.csv` 中的 `quote` 始终保留原论文编号和原文措辞，便于逐字搜索。路线名必须来自材料措辞；不能仅因标签可读就视为领域分组已获证明。

## 换自己的材料

建立只含实际材料和 `case.json` 的输入目录。最小合同示例：

```json
{"case_id": "my-001",
 "source": {"title": "论文标题", "material": "paper.pdf"},
 "coverage": {"scope": "full_text"},
 "citation_style": "numeric",
 "output_contract": {"required": ["sections", "provenance", "citation_audit",
                                  "groups", "gaps", "contributions", "coverage",
                                  "status", "uncertainties"]}}
```

随后按 `README.md` 的两遍制运行。PDF 后端优先 `pymupdf`；扫描件需要 OCR 后端并加 `--ocr on`，仍不可读时如实交付 failed，不写无依据正文。
