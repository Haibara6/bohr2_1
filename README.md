# bohr2_1

Bohrium Playground 科研挑战赛作品集。

## 作品列表

| 挑战 | 目录 | 内容 |
|-|-|-|
| 科研数据清洗与处理（`challenge-a0e888fa`） | [`scientific-data-cleaning/`](scientific-data-cleaning/) | 可复核科研数据清洗 Skill：数据字典驱动、五类处理、逐条变更审计、报告与结果表对账 |

## 关于 scientific-data-cleaning

面向科研表格的清洗 Skill。按数据字典与清洗工单处理缺失值、异常值、重复记录、格式与单位转换，生成字段级质量报告，并交付含 `case_id` 与完整 `output_contract` 的 `result.json`。核心约束：不插补缺失、不推断总体统计、原始文件只读、每次改动留痕、报告数字由结果表重算。

入口：[`scientific-data-cleaning/SKILL.md`](scientific-data-cleaning/SKILL.md) · 规则表：[`references/cleaning-rules.md`](scientific-data-cleaning/references/cleaning-rules.md) · 对账脚本：[`scripts/finalize.py`](scientific-data-cleaning/scripts/finalize.py)
