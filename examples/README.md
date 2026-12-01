# examples — 最小调用示例（全部为**合成**内容）

> **本目录不是正式案例，也不是平台测试材料。**
> 作者、刊物、DOI、数值全部虚构，仅用于说明输入格式、调用方式与输出结构。
> 真实案例由评测平台提供，参赛者不自带测试材料。

## 文件

| 文件 | 说明 |
|---|---|
| `case.example.json` | 演示 `case_id` 与 `output_contract` 的写法 |
| `manuscript.example.md` | 合成稿件：6 条已排版文献表、3 种方言标记、1 处重复条目、1 处论断缺口 |
| `library.example.bib` | 合成文献库：7 条，含"同一条的重复导出""同一篇的预印本""同作者不同论文" |
| `result.example.json` | 上面三者跑出来的**示例输出**（已裁剪，保留结构与关键证据） |

## 怎么跑

```bash
python3 ../scripts/run_all.py \
        --input  . \
        --work   /tmp/example_work \
        --out    /tmp/example_out \
        --target-style gbt7714-2015 \
        --mode first_appearance
```

## 这份合成材料刻意埋的问题

| # | 埋了什么 | 期望 Skill 怎么处理 |
|---|---|---|
| 1 | `[2]` 与 `[4]` 是同一篇文献的两条记录 | 归并为一条（判据 D4：归一标题一致），编号从 6 条降到 5 条 |
| 2 | 库里同一条文献有第三个导出（多带 DOI） | 与上面并成一组，DOI 进 `alternate_ids` |
| 3 | 库里还有该篇的预印本（带 arXiv，无卷期页） | 并为一组但保留 `version_chain`（`preprint` + `published`） |
| 4 | 同作者同年但有**不同 DOI**的另一篇 | **不合并**（护栏 G1），两条都在 |
| 5 | `[6]` 用上标方言，其余用方括号 | 各自保持方言，不强行统一 |
| 6 | 第 2 段"据统计……"需要来源但无引用 | 进 `manual_review` 的论断缺口清单，附行号与建议 |
| 7 | 文献表后面有一段编号说明列表 | **不得**被当成文献条目（靠类型码/年份/作者+出处三选一闸门挡掉） |

## 示例输出要点（摘自 `result.example.json`）

```json
{
 "status": "success",
 "duplicates": {"input_entries": 13, "output_entries": 6, "merged_groups": 4,
                "by_rule": {"D4": 2, "D5": 1, "D1": 1}},
 "consistency": {"numbering_consecutive": true, "cited_but_not_listed": []},
 "contract_unmet": []
}
```

引用点示例（旧标记 `[4]` 与 `[2]` 指向同一篇，去重后同为 `2`）：

```json
{"occ_id": "OC0003", "raw_marker": "[4]", "dialect": "numeric-bracket",
 "new_numbers": [2], "record_ids": ["rec0002"], "status": "bound"}
```

> 上面这些数字只对这份**合成**材料成立，不要当基准值引用。
