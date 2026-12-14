---
name: scientific-data-cleaning
description: 科研数据清洗与处理。当任务要求读取数据字典与清洗工单、按字段语义处置缺失值/异常值/重复记录、做无损格式与单位转换、生成与结果表逐项一致的数据质量报告，并交付可复核的 result.json 时使用。触发词：数据清洗、数据字典、缺失值、异常值、去重、单位换算、数据质量报告、科研数据、清洗工单。不用于统计建模与假设检验、图表美化、数据库运维、实验设计或论文写作。
---

# 科研数据清洗与处理（Scientific Data Cleaning）

把一个「脏」的科研表格按**数据字典 + 单位/QC 规则 + 清洗工单**处理成可直接复核、可直接支撑下游统计的干净数据，并交付结构化结果。本 Skill 的价值是把「做对一次」变成「每次做对、且别人能核对」。

## 硬性约束（不可违反，除非任务书明确豁免）

1. **先读字典，再动数据。** 不得在未读数据字典、字段语义、单位/QC 规则和清洗工单前写任何清洗代码。
2. **禁止推断与造假。** 不得插补缺失值或无效源值（均值/中位数/模型填充一律禁止）；不得推断总体统计量；不得编造缺失的软件状态、科学数据或运行日志。
3. **原始文件只读。** 清洗前对全部输入做快照（复制 + SHA-256），清洗结果写入新文件，绝不覆盖原始文件。
4. **每一次改动都要留痕。** 每条变更记录「表、行、列、旧值、新值、动作、理由、规则 ID」，规则外置为可读配置。
5. **报告数字必须与结果表逐项一致。** 质量报告中的缺失率、异常条数、重复组数、转换条数必须由清洗后的结果表重新计算得出，不得凭印象填写。
6. **区分「未检测 / 低于检出限 / 录入缺失 / 真值 0」。** 四者语义不同，不得混为一谈，尤其不得把「未检测」改成 0。
7. **格式与单位转换必须无损、可逆。** 保留有效数字，保留映射表，不得静默丢精度，不得把日期转成文本后再比较。

## 输入与输出

运行时环境（Linux）固定路径：

- 输入：`/input/case.json`（含 `case_id` 与材料位置）、`/input/task.md`（任务说明 + 清洗工单 + `output_contract`）；数据文件、数据字典、单位/QC 规则按 `task.md` 或 `/input` 下的清单定位。
- 工具清单：`environment/resources.yaml`（若有）。
- 工作目录：`/app/work`。
- 最终输出目录：`/app/output`。

## 适用范围与限制

**适用**：以表格或转录数据为主、且提供数据字典或清洗工单的科研数据清洗；需要逐字段留据、报告与结果表对账、跨表主键对齐、或对 SQL/CSV 查询结果做复核的任务。

**不适用**：原始实验重做、统计建模与假设检验、出版级排版、数据库运维与权限治理、实验方案设计、论文写作。这些任务即便调用本 Skill，也只应完成其中的数据准备部分，并在 `uncertainty` 说明未覆盖的范围。

**已知限制**：

- 无数据字典且工单未定义字段语义时，只做格式层面处理与标记，不做任何基于猜测的填补或换算。
- 单表处理假定整表可读入内存；超出时按表分块并在 `run.log` 记录分块边界。
- 输出固定为 UTF-8；输入编码无法判定时停止该表的数值换算，保留原始字节位置并报告。
- 若 `output_contract` 的字段名与 `case_id`/`status`/`summary`/`artifacts`/`sources`/`uncertainty`/`change_records`/`quality_checks` 冲突，脚本会判 `contract_field_collision` 失败，须在 payload 中改名或改为嵌套。

## 完整工作流

### 第 0 步：勘察（≤ 3 次工具调用）

1. `ls /input /app /skills/weekly-skill`（或读 `environment/resources.yaml`），列出所有材料。
2. 读 `/input/case.json`，提取 `case_id` 与材料路径。
3. 读 `/input/task.md`，重点提取：**清洗工单（workorder）**、**输出契约（output_contract 的字段名）**、允许/禁止的操作。

**优先级**：清洗工单（workorder）是最高优先级——它规定步骤顺序、必做动作与交付文件；数据字典规定字段语义与主键；单位/QC 规则规定每个指标的量纲与约束。三者冲突时以工单为准，并在 `change_log` 记录差异与理由。

### 第 1 步：读数据字典与规则

逐字段读数据字典，建立「字段 → 语义 / 单位 / 量纲 / 允许范围 / 缺失哨兵 / 主键角色」的映射。字典未写明的，如实记为「未知」，不得猜测后当事实使用。记录字典文件路径与页/行号作为依据。若案例给出数据库（SQLite/CSV 表）及查询需求，同样先读字段字典，再对查询结果做清洗与复核。

### 第 2 步：快照与加载

- 把全部输入文件复制到 `/app/work/snapshot/`，记录每个文件的 SHA-256、字节数。
- 用最稳健的方式读表（见 `references/cleaning-rules.md` 的「加载」一节）：先探测编码（UTF-8/BOM/GBK/Latin-1）、分隔符（逗号/制表符/分号）、引号与空行；识别数字与文本混排、科学计数法、千分位逗号、单位后缀。

### 第 3 步：按工单顺序清洗（五类处理都要覆盖）

严格按工单顺序执行，逐字段记录规则。完整决策表见 `references/cleaning-rules.md`。要点：

1. **缺失值**：识别哨兵（空串、空白、`-999`、`NA`、`ND`、`<LOD`、`null` 等），按字典判定其语义（未检测 / 低于检出限 / 录入缺失），**标记而不插补**；真值 0 保留为 0。
2. **异常值**：结合物理上下限 + 分布诊断（IQR / MAD / Z 分数），区分「真实高值」「加样失误」「录入错误」；对每条给出保留/剔除/盖帽的明确理由，绝不静默删除。
3. **重复记录**：用真实主键（样品编号、时间戳、受试者标识）识别精确重复；对大小写、空格、单位写法不一致做归一化后识别近似重复；写清保留哪一条及依据（最新时间戳 / 信息最完整 / 数据字典规定）。
4. **格式与单位**：编码、分隔符、日期时区、数值文本混排、科学计数法、单位换算、有效数字，全部保留映射表；换算后保留原始值列或映射表，保证可逆。
5. **数据质量报告**：字段级问题清单（缺失率、异常条数、重复组、转换记录）+ 处理动作 + 影响范围；所有数字由结果表重新计算。
6. **跨表对齐**：同一主键在多张表中出现、且同一指标单位不一致（如 `mg/L` 与 `μg/mL`）时，先按字典统一主键口径与目标单位，再合并比较；保留每张表的原始值与换算映射，不静默覆盖。
7. **统计假设留痕**：异常判定的方法选择（IQR / MAD / Z 分数）本身是一条统计假设，写进 `rules.json` 并注明理由与参数。

### 第 4 步：输出结果

推荐流程：先在 `/app/work` 写好 `cleaned/`、`rules.json`、`change_log.jsonl` 与 `payload.json`（模板见 `assets/payload.template.json`），再运行 `scripts/finalize.py` 自动生成质量报告、`result.json` 并做对账。在 `/app/output/` 下交付（文件名以任务书为准，无规定时用下列默认名）：

- `result.json`：**必须包含 `case_id` + `task.md` 中 `output_contract` 的全部字段**，另加 `status`、`summary`、`artifacts`、`sources`、`uncertainty`、`change_records`、`quality_checks`。结构见 `references/output-contract.md`。
- `cleaned/`：清洗后的表格（CSV，UTF-8）。
- `rules.json`：本案例实际应用的字段级规则与依据。
- `change_log.jsonl`：逐条变更记录。
- `quality_report.md` + `quality_report.json`：字段级问题清单与报告。
- `run.log`：执行的步骤、依赖版本、随机种子（若用）。

### 第 5 步：一致性自检（必须执行）

用脚本对账：`python3 /skills/weekly-skill/scripts/finalize.py ...`。若该路径不存在（安装目录不同），先 `find /skills -name finalize.py` 或 `ls /skills/weekly-skill` 定位，再以其实际路径调用。至少验证：

1. `result.json` 含 `case_id` 与 `output_contract` 全部字段；
2. 质量报告中的缺失率/异常条数/重复组数/转换条数与 `cleaned/` 结果表逐项相等；
3. `change_log.jsonl` 每行都能定位到真实的表、行、列；
4. 无原始文件被覆盖。

### 第 6 步：诚实收尾

- `status` 只能取 `success` / `partial` / `failed` 之一，如实填写。
- 缺失、异常、失败查询、无法解释的结果、需人工确认项，全部写入 `uncertainty` 或 `change_records`，不得静默掩盖。
- 部分完成时必须写明边界（哪些做了、哪些没做、为什么）。
- 每个关键决定（为什么这样填补/判异常/去重/换算）在会话中留下 decision 痕迹，并与 `rules.json` 对应，保证轨迹可核验。

## 异常与失败处理

| 情形 | 处置 |
|-|-|
| 空表 | `status=partial`，报告「0 行、0 列」，不清洗，不编造数据 |
| 全列缺失 | 标记，不插补；报告缺失率 100% 并说明 |
| 编码乱码 | 用 `references/cleaning-rules.md` 的编码探测流程重试；仍失败则记录原始字节与错误，不猜测 |
| 单位不明 | 记为「未知」，不做换算；`uncertainty` 说明 |
| 主键冲突 | 不静默去重；列出冲突组，按字典规则保留，否则标记待人工确认 |
| 文件损坏 / 权限不足 | 记录错误与文件路径，`status=partial`，不编造内容 |
| 工单与字典矛盾 | 以工单为准，并在 `change_records` 记录差异 |

## 最小调用示例（示例，非正式案例）

输入 `data/table.csv`（示意，含 3 行、3 处故障：编码、`-999` 缺失、单位混写）与 `dictionary.md`；调用：

```bash
python3 /skills/weekly-skill/scripts/finalize.py \
  --case /input/case.json --payload /app/work/payload.json \
  --cleaned /app/work/cleaned --rules /app/work/rules.json \
  --changes /app/work/change_log.jsonl --out /app/output
```

示意输出 `result.json`（节选，标明为示例）：

```json
{"case_id": "example-001", "status": "success", "example_note": "示意输出，非正式案例结果"}
```

依赖：Python 3.8+；`pandas` 可选（缺失时回退标准库 `csv`/`json`），无网络依赖。完整说明见 `references/` 与 `scripts/finalize.py --help`。
