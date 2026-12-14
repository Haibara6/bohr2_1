# 最小调用示例（示意，非正式案例结果）

本目录用一组 6 行的合成脏表演示完整流程。**所有输入与输出均为示例，不含任何正式案例数据或答案。**

## 输入

`data/table.csv`（已含 4 类故障：重复行、`-999` 缺失、`ND` 未检测、`μg/mL` 与 `mg/L` 单位混写、`1234.5` 疑似越界）+ `dictionary.md`。

## 清洗要点（按 SKILL.md 规则）

1. 快照 `table.csv`（记录 SHA-256）。
2. 主键归一化后：S01 两行重复 → 保留 1 行，记 `merge_duplicate`。
3. `conc`：`-999` → `entry_missing` 置空；`ND` → `not_detected` 置空；`0.5 μg/mL` → 换算 `0.5 mg/L`（系数 1.0，留映射）；`1234.5` 超出 `[0,500]` → 保留并标记 `kept_unresolved`。
4. 生成 `cleaned/table.csv`、`rules.json`、`change_log.jsonl`，再运行 finalize 对账。

## 调用方式

```bash
python3 /skills/weekly-skill/scripts/finalize.py \
  --case /input/case.json \
  --payload /app/work/payload.json \
  --cleaned /app/work/cleaned \
  --rules /app/work/rules.json \
  --changes /app/work/change_log.jsonl \
  --out /app/output
```

## 示意输出（节选，标明为示例）

`result.json`：

```json
{
  "case_id": "example-001",
  "status": "success",
  "summary": {"tables_cleaned": 1, "rows_in": 6, "rows_out": 5},
  "change_records": {"total": 5, "file": "change_log.jsonl"},
  "example_note": "示意输出，非正式案例结果"
}
```

`quality_report.md` 中的缺失率、重复组数、转换条数均由 `cleaned/table.csv` 重算得出，与结果表一致。
