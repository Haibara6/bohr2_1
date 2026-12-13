# scientific-data-cleaning

面向科研表格的**可复核数据清洗 Skill**：把「脏」表按 **数据字典 + 单位/QC 规则 + 清洗工单** 处理成可直接支撑下游统计的干净数据，并交付字段级质量报告与逐条变更审计。

作品提交：Bohrium Playground · 科研数据清洗与处理（`challenge-a0e888fa`）。

## 解决什么问题

科研数据进入分析前常要经过一段脏路：仪器导出的宽表列名是缩写；缺失值有的写成空白、有的写成 `-999`；同一样品在多张表中重复出现，单位一处 `mg/L`、一处 `μg/mL`；异常值可能是真实高值，也可能是加样失误；质量报告的数字与清洗后的表对不上。

通用 Agent 的典型失败是：不读数据字典就给脚本；按列均值填缺失，把「未检测」当 0；只删整行完全相同的记录；转换丢精度或把日期转成文本；报告靠自然语言描述、数字与表不符；失败时覆盖原文件。

本仓库用**硬性规则 + 确定性脚本**把这几类失败逐条堵住。

## 目录结构

```
SKILL.md                      Skill 本体：流程、硬约束、异常处理
SUBMISSION.md                 作品说明（好任务 / 好作品 / 好效果）
references/
  cleaning-rules.md           缺失/异常/重复/格式单位/报告 + 跨表对齐的逐条决策表
  output-contract.md          result.json 结构、状态语义、change_log 格式
scripts/
  finalize.py                 确定性收尾：重算报告、组装 result.json、一致性自检
assets/
  dictionary.template.md      数据字典模板
  payload.template.json       finalize.py 的输入模板
examples/minimal/             最小调用示例（合成数据，非正式案例）
```

## 快速开始

运行环境为 Linux 容器时，Skill 安装在 `/skills/<skill-name>/`：

```bash
python3 scripts/finalize.py \
  --case /input/case.json \
  --payload /app/work/payload.json \
  --cleaned /app/work/cleaned \
  --rules /app/work/rules.json \
  --changes /app/work/change_log.jsonl \
  --out /app/output
```

参数含义：

| 参数 | 含义 |
|-|-|
| `--case` | 案例输入（`/input/case.json`），提供 `case_id` |
| `--payload` | Agent 填写的业务载荷：`output_contract` 字段值、`status`、`summary`、`sources`、`uncertainty` |
| `--cleaned` | 清洗后的表目录（CSV） |
| `--rules` | 字段级规则与依据（`rules.json`） |
| `--changes` | 逐条变更日志（`change_log.jsonl`） |
| `--out` | 输出目录（`/app/output`） |

脚本行为：从 `--cleaned` 与 `--changes` **重新计算**质量报告的每个数字，组装 `result.json`，执行一致性自检；任一项不通过则非零退出，迫使修正而非交差。

产物：`result.json`、`quality_report.md`、`quality_report.json`、`rules.json`、`change_log.jsonl`、`cleaned/*.csv`、`run.log`。

## 输入与输出契约

- 输入：`/input/case.json`（含 `case_id`）、`/input/task.md`（清洗工单 + `output_contract`），以及任务书列出的数据表、数据字典、单位/QC 规则。
- 输出：`/app/output/result.json`，必含 `case_id` 与 `output_contract` 的全部字段，另附 `status`、`summary`、`artifacts`、`sources`、`uncertainty`、`change_records`、`quality_checks`。

## 五类处理的规则要点

1. **缺失值**：只标记、不插补；区分「未检测 / 低于检出限 / 录入缺失 / 真值 0」，真值 0 不当缺失。
2. **异常值**：物理上下限 + 分布诊断（IQR/MAD/Z），逐条给出保留/剔除/盖帽理由，不静默删除。
3. **重复记录**：用真实主键；大小写、空白、单位写法归一化后识别近似重复；写明保留哪条及依据。
4. **格式与单位**：编码、分隔符、日期时区、数值文本混排、科学计数法、单位换算、有效数字；保留映射表，可逆。
5. **质量报告**：字段级缺失率、异常条数、重复组、转换条数，全部由结果表重算。

另有**跨表对齐**（同一主键多表、单位不一致）与**统计假设留痕**（异常判据写进 `rules.json`）。

完整决策表见 [`references/cleaning-rules.md`](references/cleaning-rules.md)。

## 适用与不适用

- 适用：以表格/转录数据为主、有数据字典或清洗工单的科研数据清洗；需要逐字段留据与报告对账的场景。
- 不适用：原始实验重做、统计建模与假设检验、出版级排版、数据库运维、实验设计、论文写作。

## 依赖

- Python 3.8+。
- `pandas` 可选：可用则用它读表，不可用则回退到标准库 `csv`/`json`，功能不受影响。
- 无第三方网络依赖，无随机性（除非工单要求，此时在 `run.log` 记录种子）。

## 可复现性与边界

- 原始输入只读并做 SHA-256 快照；清洗结果写入新文件，不覆盖源文件。
- 每条改动写入 `change_log.jsonl`（表、行、列、旧值、新值、动作、理由、规则 ID）。
- 报告中任一数字都可从 `cleaned/` 与 `change_log.jsonl` 复算。
- `examples/minimal/` 中的数据为**合成示例**，用于说明接口，不代表任何正式案例结果。

## 维护

规则与脚本集中在 `references/cleaning-rules.md` 与 `scripts/finalize.py`；新增字段类型时，先在决策表加规则，再在模板与脚本中同步，最后用 `examples/minimal/` 回归。
