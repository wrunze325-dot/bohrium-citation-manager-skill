# QA — 自查、复核与验收

## 1. 30 秒交付前自查

```bash
python3 - <<'PY'
import json
r = json.load(open('/app/output/result.json', encoding='utf-8'))
v = json.load(open('/app/output/verification.json', encoding='utf-8'))
print('case_id      ', r.get('case_id'))
print('status       ', r.get('status'), '|', (r.get('status_reason') or '')[:80])
print('verify       ', v.get('status'), f"{v.get('checks_passed')}/{v.get('checks_total')}")
print('blocking     ', len(v.get('blocking_failures') or []))
print('open issues  ', v.get('open_citation_issues'))
print('contract     ', 'unmet=' + str(r.get('contract_unmet')))
print('citations    ', len(r.get('citations') or []), '| references', len(r.get('references') or []))
print('manual review', len(r.get('manual_review') or []))
PY
```

**通过标准**

1. `case_id` 与 `case.json` 一致；
2. `status` 与 `verification.json.status` 不矛盾（failed↔failed，partial↔partial，success↔pass）；
3. `blocking_failures` 为空；
4. `status=success` 时 `contract_unmet` 为空、`open_citation_issues` 全为 0；
5. 每条 `citations[].status` 都不是 `unresolved`；
6. `uncertainties` 里没有 `fidelity_violation`。

## 2. 逐项复核清单（人工审阅时用）

| 序号 | 复核什么 | 怎么核 |
|---|---|---|
| 1 | 编号连续性 | `mapping_table.csv` 的 `new_number` 列应是 1..N 无跳号 |
| 2 | 正文—列表一致 | 正文出现的最大编号 == 文献表条目数（顺序编码制） |
| 3 | 改动范围 | `change_log.csv` 的 `before/after` 应全部是引用标记；出现正文文字即异常 |
| 4 | 保真证明 | `report.md §4` 两侧掩码 sha256 相同 |
| 5 | 去重判据 | `duplicates.merge_log[].rule` + `relation`；每条都能说出为什么 |
| 6 | 护栏是否生效 | `duplicates.pairs` 里 `matched=false` 的 `evidence.blocked_by` |
| 7 | 未引用条目 | `plan.notes` 的 `uncited_entries_*` + `report.md §5` |
| 8 | 核验诚实度 | `summary.verification_levels` 不应出现 `verified_external` |
| 9 | 契约完整 | `contract_mapping` 每项 `satisfied`；`false` 的必须带 reason |
| 10 | 攻击面 | 代码块/URL 里的 `[0]` 未被当成引用（`citations` 里不应有这些） |

## 3. 机械核验 C01–C30 速查

| 级别 | 编号 | 失败意味着 |
|---|---|---|
| blocking | C01, C01b | 输入没读到 / 扫描器空转 |
| blocking | C02 | `case_id` 没拿到 |
| blocking | C03, C04 | 引用点或文献条目有对象没状态（没处理完） |
| blocking | C05 | 编号不连续 |
| blocking | C06 | 有悬空引用 |
| blocking | C13 | 正文被改了不该改的地方 |
| blocking | C16 | 格式转换丢字段 |
| blocking | C18 | 核验级别不诚实 |
| blocking | C19 | 歧义被默默改号 |
| blocking | C22 | 有记录追不回来源 |
| blocking | C24 | 结果不可序列化 |
| blocking | C25 | 引用点标记无法在原稿对应偏移处逐字命中 |
| blocking | C29 | `case_status` 比证据更乐观，或降级却没写原因 |
| major | C07, C08 | 悬空/孤儿没报告 |
| major | C09, C10 | 有残留重复 / 元数据不全 |
| major | C11, C12 | DOI/arXiv 形式非法 |
| major | C14 | 不幂等 |
| major | C17 | 论断候选没状态 |
| major | C20 | 改动缺记录 |
| major | C21 | 文献表没重建 |
| major | C26 | 某条文献题名在原始材料里回溯不到 |
| major | C27 | 六类动作有的没有执行记录 |
| major | C28 | 文档结构清单缺失（无法证明"全部章节"被覆盖） |
| minor | C15, C23 | 方言记录 / 语种字段矛盾 |

## 4. 常见 FAIL 的处理顺序

1. **C13（保真）失败** → 先看 `fidelity.first_diff_at` 与两侧 `context`。
   最常见原因：稿件里有非常规引用标记没被识别，被当成了正文。
   处理：把该标记形态加进 `resources/citation_markers.json` 与 `scan_manuscript.py`。
2. **C05（编号不连续）失败** → 看 `plan.notes` 的 `old_number_contested`；
   通常是原稿编号本身错乱（同一号指两篇），需人工定。
3. **C06（悬空）失败** → 看 `binding_notes` 的 `orphan_numbers` / `dangling_key`；
   要么补条目，要么删标注。
4. **C16（字段丢失）失败** → 看 `conversions.field_preservation.lost`；
   通常是某种库格式的字段没映射到（补 `resources/formats.json` 与对应 writer）。
5. **C18（核验不诚实）失败** → 说明代码里凭空产生了 `verified_external`，必须改代码。

## 5. 回归测试

```bash
python3 /skills/weekly-skill/scripts/selftest.py --out /tmp/st
# 期望：37/37 passed（positive 20/20, defect 17/17）
python3 /skills/weekly-skill/scripts/selftest.py --json
python3 /skills/weekly-skill/scripts/adversarial_test.py --out /tmp/citation_adversarial
# 独立红蓝对抗期望：9/9 PASS，0 INVALID
```

自测覆盖的缺陷类型见 `docs/SELFTEST.md`。**每次改判据、改正则、改渲染模板后必须重跑。**

## 6. 与他人复核的接口

想把结果交给第二个人核对，只需要三个文件：

| 文件 | 作用 |
|---|---|
| `revised_manuscript.*` + 原稿 | 直接 diff，确认只有标记变化 |
| `mapping_table.csv` | 逐个编号核对旧↔新 |
| `duplicates.merge_log`（在 `result.json`） | 逐条核对合并理由 |

不需要重跑脚本就能完成审阅——这是"可核验"的实际含义。

## 7. 不确定性怎么写才不算编造

| 情况 | 正确写法 | 错误写法 |
|---|---|---|
| 无 DOI，无法确认来源 | `verification_level=unverified_offline` + note「无标识符，离线无法确认」 | `format_valid` / `verified` |
| 有 DOI 但没联网 | `format_valid` + note「形式合法；未联网核验存在性」 | `verified_external` |
| 两个来源 DOI 冲突 | `metadata_mismatch` + `warnings[doi_conflict_after_merge]` | 静默选一个 |
| 论断与所引文献主题可能不符 | `manual_review` 里列原句 + `suggest` | 直接断言"不匹配" |
| 材料里没写卷期页 | 留空，进 `metadata_status.recommended_missing` | 猜一个 |
