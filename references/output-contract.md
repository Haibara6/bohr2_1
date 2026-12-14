# 输出契约（Output Contract）

本 Skill 的最终结构化结果是 `/app/output/result.json`。评测器要求它包含 `case_id` 与任务书 `output_contract` 中声明的**全部字段**；其余字段是本 Skill 约定，用于「可复核 + 诚实状态」。`scripts/clean.py` 与 `scripts/finalize.py` 都会生成该结构并做一致性自检。

## result.json 结构

```json
{
  "case_id": "来自 /input/case.json 的 case_id（字符串）",
  "<output_contract 字段1>": "任务书要求的字段，名称与取值严格按 task.md",
  "<output_contract 字段2>": "……逐一包含，不得遗漏",

  "status": "success | partial | failed",
  "summary": {
    "tables_cleaned": 3,
    "rows_in": 120,
    "rows_out": 117,
    "rows_dropped": 3,
    "missing_cells": 5,
    "changes": 12
  },
  "artifacts": [
    {"path": "cleaned/table1.csv", "role": "cleaned_table", "sha256": "……"},
    {"path": "quality_report.md", "role": "report", "sha256": "……"},
    {"path": "quality_report.json", "role": "report_json", "sha256": "……"},
    {"path": "rules.json", "role": "rules", "sha256": "……"},
    {"path": "change_log.jsonl", "role": "audit", "sha256": "……"},
    {"path": "run.log", "role": "log", "sha256": "……"}
  ],
  "sources": [
    {"path": "/input/case.json", "role": "case_input"},
    {"path": "/input/dictionary.md", "role": "data_dictionary", "used_at": "L12,L18"},
    {"path": "/input/task.md", "role": "workorder"}
  ],
  "uncertainty": [
    "字段 X 单位字典未写明，未做换算，保留原值"
  ],
  "change_records": {
    "total": 12,
    "file": "change_log.jsonl"
  },
  "quality_checks": [
    {"id": "cleaned_tables_nonempty", "status": "pass", "detail": "N table(s) cleaned"},
    {"id": "change_log_valid", "status": "pass", "detail": "M change records"},
    {"id": "report_recomputed_from_cleaned", "status": "pass", "detail": "rows_in/rows_out/missing/changes 由 cleaned/ 重算"}
  ]
}
```

## output_contract 字段：用 @builtin 占位符自动填

`clean.py` 的 config 里，契约字段值可用占位符引用清洗后的统计量，脚本确定性替换：

| 占位符 | 含义 |
|-|-|
| `@rows_in` / `@rows` / `@rows_dropped` | 输入行 / 输出行 / 删除行 |
| `@tables` / `@cells` | 表数 / 单元格数 |
| `@missing` / `@missing_rate` | 缺失单元格数 / 缺失率 |
| `@changes` | 变更记录总数 |
| `@outliers` / `@duplicates` / `@conversions` / `@missing_flagged` | 分类计数 |

非占位符值原样写入。契约字段名不得与保留键冲突（`case_id`/`status`/`summary`/`artifacts`/`sources`/`uncertainty`/`change_records`/`quality_checks`），冲突时脚本非零退出。

## 状态取值（诚实原则）

- `success`：工单全部步骤完成，自检通过。
- `partial`：部分完成或有明确边界（缺数据、失败查询、需人工确认）。
- `failed`：无法产出有效结果（空输入、文件损坏、依赖缺失等），但 `result.json` 仍要写，并说明失败原因与已做尝试。

## change_log.jsonl（每行一条 JSON）

```json
{"table":"table1.csv","row_index":3,"column":"conc","old_value":"-999","new_value":null,"action":"flag_entry_missing","reason":"dictionary.md L12: -999 为未录入哨兵","rule_id":"R1"}
```

- `row_index` 是清洗前原始快照行号（0-based，全表统一，`run.log` 注明）；对照 `/app/work/snapshot/` 的原始文件可逐条还原。
- `new_value` 为 `null` 表示该单元格被置空/标记，不等于「删除」。

### 动作（action）语义

| action | 含义 | 是否改值 |
|-|-|-|
| `flag_entry_missing` | 录入缺失哨兵（空、`-999`、`NA`…） | 置空并标记 |
| `flag_not_detected` | 未检测（`ND`） | 置空并标记 |
| `flag_below_lod` | 低于检出限（`<LOD`、`<0.01`） | 置空并标记 |
| `flag_outlier` | 统计/物理范围异常 | **保留原值，不删除** |
| `flag_unparseable` | 数值不可解析 | 保留原文，不猜测 |
| `merge_duplicate` | 主键重复，保留一条 | 删除重复行 |
| `convert_unit` | 单位换算（系数非 1） | 换算 |
| `normalize_numeric` | 去掉单位文本 / 规范化数字形式 | 规范化 |
| `significant_figures` | 有效数字修约 | 修约 |

真值 0 保留为 0，不与缺失哨兵混淆。

## 文件命名与格式

- 表格统一 CSV（UTF-8，无 BOM），首行为列名。
- 报告用 Markdown + 同名 JSON。
- 所有交付物文本化；需图表时输出 PNG/PDF 预览（运行时产物可为二进制，不计入 Skill 资源限额）。

## 与平台的关系

`output_contract` 的字段名随案例不同，Agent **必须先读 task.md 提取字段清单**，再逐个填入 `result.json`（用 `@builtin` 自动填或显式取值），不能凭本模板硬套。模板中的 `<...>` 与 `summary` 等为本 Skill 附加约定，不会与契约字段冲突。
