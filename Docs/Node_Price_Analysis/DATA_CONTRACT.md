# 数据契约与字段字典

## 标准长表（设计）

价格：source_file、sheet、source_row、node_id、node_name、region、market_type、delivery_date、interval_start、interval_end、timezone、interval_minutes、price、price_unit、available_at、version、quality_status。

披露：保留上述来源和时空字段，并增加 raw_field、raw_value、metric、unit、scope、device_id、endpoint、direction、forecast_issued_at、available_at、version、definition_status。缺少元信息时置空并标记 unknown，不猜测。

字段字典每个映射记录中文含义、源/目标单位、时间粒度、发布日期、适用交付日期、空间范围、包含/排除电源、方向、确认依据、确认日期和状态。下表仅为对话识别的初始清单，未替代实际工作簿审计。

| 输入类型 | 对话描述的字段/粒度 | 待确认项 |
| --- | --- | --- |
| 日前/节点电价 | 节点名称/ID、96个价格列 | 价格单位、起止标签、市场/结算口径 |
| 统调负荷 | 全区域及五省，15分钟 | 功率单位、负荷边界、储能充电包含关系 |
| 新能源总出力 | energy01—energy07，15分钟 | 每列含义、预测版本、是否可加总 |
| 非市场化机组总出力 | energy，15分钟 | 单位、电源包含范围、是否固定边界 |
| 非市场机组电源不含新能源预测 | tEnergy/yEnergy，15分钟 | 两列含义、日期及预测/实际版本 |
| 发电总出力 | exchange=南网、tEnergy/yEnergy | 区域边界、单位、版本 |
| 区外联络线 | 设备、送受端，15分钟 | 设备映射、符号、区域净进口及端点去重 |
| 水电出力 | output，每省每日一个值 | MW/MWh、日均/日量、批次、与非市场出力重叠 |

## 质量门槛

- 原文件只读，运行元数据记录路径、工作表、文件哈希、读取时间和配置；缓存放 OUTPUTS。
- 检查时间标签属于区间起点还是终点，包括 24:00 归属；中国数据时区设为 Asia/Shanghai，但源标签仍需核验。
- 主键包含节点或设备、交付区间、市场类型及版本；重复不静默取平均，修订版本按可用时点选择。
- 15分钟完整日通常96点、小时完整日24点；缺失不自动补值，极端价不自动删除。不同粒度先明确聚合规则。
- 价格未知单位允许展示原始分布并标注单位未知，但阻断收益换算。未知披露字段保存原值，禁止参与供需算术。
- 数据无日期交集：NO_DATE_OVERLAP；空间不可比：SCOPE_MISMATCH；口径未知：UNKNOWN_DEFINITION；预测时点不可用：UNAVAILABLE_AT_CUTOFF。
- 不可计算的收益、归因和预测填空并给原因，不填0。只有实际选择不交易时，策略收益可为0。
- 水电日级背景可按日期关联，但保持其日级身份；预测时须检查当时是否已发布。

## 每次运行产物（待实现）

OUTPUTS/node_price_analysis/<run_id>/ 下保存 run_manifest.json、data_quality.json、标准化长表、指标工作簿和 report.md。manifest 包含参数、程序/规则版本、输入哈希、模块状态与所有显式假设。
