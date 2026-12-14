# 示例数据字典（示意，非正式案例）

- 主键：`sample_id + timestamp`；`sample_id` 归一化（去首尾空白、小写）。
- `conc`：数值，目标单位 `mg/L`；物理范围 `[0, 500]`；允许 0。
- 缺失哨兵：`-999`=未录入（entry_missing）；`ND`=未检测（not_detected）。
- 单位映射：`μg/mL → mg/L` 系数 `1.0`。
- 重复保留：最新 `timestamp` > 非空字段最多；本条示例中 S01 两行完全相同，保留一条。
- `1234.5` 超出物理上限：疑似小数点错位，无工单依据时保留原值并标记 `flag_outlier`（不删除），写入 uncertainty。
