# 最小调用示例（示意，非正式案例结果）

本目录用一组 6 行的合成脏表演示完整流程。**所有输入与输出均为示例，不含任何正式案例数据或答案。**

## 输入

`data/table.csv`（已含故障：重复行、`-999` 缺失、`ND` 未检测、`μg/mL` 与 `mg/L` 单位混写、`1234.5` 疑似越界）+ `dictionary.md`。

## 按字典写 config.json（主轨）

本目录已给出 `config.json`（对应 `data/table.csv` 的字段级规则），把 `dictionary.md` 的语义映射成 `clean.py` 的配置。关键点：

- 主键 `sample_id + timestamp`，归一化 `lower_strip`（`s02 ` 的尾随空格被归一化）。
- `conc` 的单位在独立 `unit` 列：用 `unit_column="unit"` + `unit_map`（`mg/L→1.0`、`μg/mL→1.0`），脚本按行换算/统一单位；`unit` 列本身 `role=ignore` 保留原始值。
- `conc`：`physical_max=500`，`missing_sentinels={"-999":"entry_missing","ND":"not_detected"}`，`outlier_method="physical_only"`（越界只标记、不删除）。
- `output_contract` 用内置占位符 `@rows` 等让脚本自动填清洗后的统计量。

## 调用方式（端到端）

```bash
python3 /skills/weekly-skill/scripts/clean.py \
  --config /app/work/config.json \
  --case /input/case.json \
  --out /app/output
```

脚本自动：快照原始表（SHA-256）→ 探测编码/分隔符 → 缺失分类（不插补）→ 异常标记（不删除）→ 主键去重 → 单位换算 → 生成 `cleaned/`、`rules.json`、`change_log.jsonl`、`quality_report.md/json`、`result.json`，并对账（非零退出表示失败）。

## 示意输出（节选，标明为示例）

`result.json`：

```json
{
  "case_id": "example-001",
  "status": "success",
  "cleaned_row_count": 5,
  "missing_cell_count": 2,
  "change_records": {"total": 5, "file": "change_log.jsonl"},
  "example_note": "示意输出，非正式案例结果"
}
```

`quality_report.md` 中的缺失率、重复组数、转换条数均由 `cleaned/table.csv` 重算得出，与结果表一致。

## 备轨（config 表达不了的特例）

手写清洗产出 `cleaned/`、`rules.json`、`change_log.jsonl`、`payload.json`，再 `python3 scripts/finalize.py --case ... --payload ... --cleaned ... --rules ... --changes ... --out ...` 收尾对账。
