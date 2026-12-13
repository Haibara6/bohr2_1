# 输出契约（Output Contract）

本 Skill 的最终结构化结果是 `/app/output/result.json`。评测器要求它包含 `case_id` 与任务书 `output_contract` 中声明的**全部字段**；其余字段是本 Skill 约定，用于「可复核 + 诚实状态」。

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
    "rows_dropped": 0,
    "cells_flagged_missing": 5,
    "cells_flagged_outlier": 2,
    "duplicate_groups_merged": 1
  },
  "artifacts": [
    {"path": "cleaned/table1.csv", "role": "cleaned_table", "sha256": "……"},
    {"path": "quality_report.md", "role": "report", "sha256": "……"},
    {"path": "rules.json", "role": "rules", "sha256": "……"},
    {"path": "change_log.jsonl", "role": "audit", "sha256": "……"}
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
    {"id": "report_matches_cleaned", "status": "pass", "detail": "缺失率/异常/重复/转换 四项与 cleaned/ 一致"},
    {"id": "contract_fields_present", "status": "pass", "detail": "output_contract 字段全部包含"}
  ]
}
```

## 状态取值（诚实原则）

- `success`：工单全部步骤完成，自检通过。
- `partial`：部分完成或有明确边界（缺数据、失败查询、需人工确认）。
- `failed`：无法产出有效结果（空输入、文件损坏、依赖缺失等），但 `result.json` 仍要写，并说明失败原因与已做尝试。

## change_log.jsonl（每行一条 JSON）

```json
{"table":"table1.csv","row_index":3,"column":"conc","old_value":"-999","new_value":null,"action":"flag_entry_missing","reason":"dictionary.md L12: -999 为未录入哨兵","rule_id":"R1"}
```

- `row_index` 用清洗前原始行号（0-based 或 1-based 全表统一，并在 run.log 注明）。
- `new_value` 为 `null` 表示该单元格被置空/标记，不等于「删除」。

## 文件命名与格式

- 表格统一 CSV（UTF-8，无 BOM），首行为列名。
- 报告用 Markdown + 同名 JSON。
- 所有交付物文本化；需图表时输出 PNG/PDF 预览（运行时产物可为二进制，不计入 Skill 资源限额）。

## 与平台的关系

`output_contract` 的字段名随案例不同，Agent **必须先读 task.md 提取字段清单**，再逐个填入 `result.json`，不能凭本模板硬套。模板中的 `<...>` 与 `summary` 等为本 Skill 附加约定，不会与契约字段冲突。
