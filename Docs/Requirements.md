# Basic BESS Optimizer 需求说明

## 1. 文档目的

本文档定义 Basic BESS Optimizer 当前版本的业务目标、功能需求、输入输出要求、验收标准和范围边界。具体数学模型见 `Methodology.md`，软件结构见 `Design.md`。

## 2. 项目目标

系统基于小时级电价序列，通过混合整数线性规划（MILP）计算电池储能系统（BESS）的充放电计划，并汇总日度、月度和全周期的理论套利收益，为储能项目的市场套利空间评估提供依据。

## 3. 当前范围

当前版本覆盖：

- 电能量价格套利，不包含调频、备用等辅助服务；
- 24 个小时为一个完整日的输入数据；
- 单日独立优化、跨日启发式优化和全时段全局优化；
- 充放电效率、功率上限、可用容量、充电附加成本和充放电互斥约束；
- 指定日期范围运行；
- Excel 输入和 Excel 结果导出。

当前版本不包含：

- 电池衰减、寿命成本和循环次数上限；
- 负荷、变压器容量、并网功率和爬坡约束；
- 中长期、日前、实时市场的联合结算；
- 调频辅助服务容量与里程收益；
- 不确定性、滚动预测和实时再优化。

### 3.1 电价分析冻结需求基线

2026-07-19 将初始开发步骤转写为稳定需求编号。`T1`～`T9` 仅表示开发任务和执行顺序；任务可以重排，但下列 `REQ-PA-*` 编号、内容和验收标准不得被覆盖。新增或延期需求必须通过 `CR-PA-*` 变更记录确认。

| 需求编号 | 初始任务 | 冻结需求 | 验收编号 |
| --- | --- | --- | --- |
| `REQ-PA-001` | T1 | 明确分析口径、价格来源、单位、统计周期和套利公式 | `AC-PA-001` |
| `REQ-PA-002` | T2 | 读取 Excel，识别工作表和价格列，完成日期与小时标准化 | `AC-PA-002` |
| `REQ-PA-003` | T3 | 检查缺失日期、重复小时、非法或异常价格以及非 24 小时数据 | `AC-PA-003` |
| `REQ-PA-004` | T4 | 输出日度、月度和年度价格统计及趋势指标 | `AC-PA-004` |
| `REQ-PA-005` | T5 | 输出 0～23 点平均曲线、小时变化矩阵和热力图数据 | `AC-PA-005` |
| `REQ-PA-006` | T6 | 输出纯价差、有效价差、最优充放电窗口和可套利统计 | `AC-PA-006` |
| `REQ-PA-007` | T7 | 导出 Excel，并在需要时生成趋势或热力图图表 | `AC-PA-007` |
| `REQ-PA-008` | T8 | 覆盖单元测试、边界测试和结果对账 | `AC-PA-008` |
| `REQ-PA-009` | T9 | 审查公式、单位、数据和输出结构，形成 Review 报告并更新状态 | `AC-PA-009` |

需求—设计—代码—测试—输出的当前状态统一记录在 `Traceability_Matrix.md`。未通过对应验收标准的需求只能标记为“部分完成”或“未完成”。

### 3.2 后续扩展需求

当前开发过程新增了参数化收益对账、优化结果元数据、优化器收益口径统一、运行配置和求解保护。这些内容分别记录为 `EXT-PA-001`、`EXT-PA-002`、`EXT-OPT-001`、`EXT-OPS-001` 和 `EXT-OPT-002`，用于增强可比性和运行可靠性，不替代 `REQ-PA-001`～`REQ-PA-009`。

## 4. 用户与使用场景

主要用户为储能投资分析、市场研究和模型开发人员。典型场景包括：

1. 输入一段历史或预测电价，测算指定储能参数下的理论套利收益；
2. 比较不同功率、时长、效率和交易成本参数；
3. 对比单日独立、跨日和全局优化策略；
4. 输出可用于进一步财务分析的日度、月度和总计结果。

## 5. 功能需求

### FR-01 参数配置

系统应支持以下储能参数：

| 参数 | 含义 | 单位/范围 |
| --- | --- | --- |
| `p_max` | 最大充电或放电功率 | kW，正数 |
| `battery_hour` | 额定储能时长 | h，正数 |
| `dod` | 放电深度 | 0～1 |
| `eff_charge` | 充电效率 | 0～1 |
| `eff_discharge` | 放电效率 | 0～1 |
| `price_spread_threshold` | 仅用于优化的每kWh充电量价差惩罚，不扣结算收益 | RMB/kWh，非负，默认0.15 |
| `charging_cost` | 实际单位充电附加成本，扣结算收益 | RMB/kWh，非负，默认0 |
| `max_cross_day_soc_ratio` | 跨日策略允许保留的最大可用 SOC 比例 | 0～1，默认 0.8 |

系统还应支持起止日期、输入文件、输入工作表、输出目录、电网使用费率和收益折扣率配置。

### FR-02 输入数据读取

系统应从 Excel 工作表读取数据。当前代码按列位置读取下列字段：

| Excel 列 | 字段 | 是否由当前优化器使用 | 要求 |
| --- | --- | --- | --- |
| A | 日期 | 是 | 可转换为日期 |
| B | 月 | 是 | 1～12 |
| C | 日 | 是 | 1～31 |
| D | 时 | 是 | 0～23 |
| E | 负荷 | 否 | 预留 |
| F | 峰谷标识 | 否 | 预留 |
| G | 执行/放电电价 | 是 | 数值，RMB/kWh |
| H | 容量/需量 | 否 | 预留 |
| I | 变压器容量 | 否 | 预留 |
| J | 数据日标识 | 否，代码会自行重建有效标识 | 预留 |
| K | 可选充电价格 | 可选 | 数值；全 0 或空时忽略 |

有效记录必须同时具有数值型小时和电价。读取后应删除无效记录，并按日期、小时升序排列。

为兼容已整理的小时电价工作簿，优化器同时支持标准 3 列输入：A 列日期、B 列小时、C 列电价。该格式下月份和日期由日期列自动生成，且不提供独立充电价格列。

欧洲日前电价整理还应支持按国家目录读取多个年度工作簿，将小时和 15 分钟源数据统一聚合为日期/小时/电价三列，输出单位为 EUR/kWh，并记录源单位换算、日期覆盖和夏令时缺失/重复小时处理结果。

### FR-03 数据完整性检查

系统应：

- 报告原始记录数、日期范围、清洗后记录数和删除记录数；
- 仅对每天恰好 24 条记录的日期执行优化；
- 跳过数据不完整或月份非法的日期并输出警告；
- 在日期为空、无法解析或没有完整日时抛出明确错误；
- 将超出数据范围的起止日期裁剪到可用范围。

### FR-04 单日独立优化

系统应为每个完整日建立 24 时段 MILP，计算充电功率、放电功率、可用 SOC、收益、充放电量和等效循环次数。每日初始可用 SOC 按 0 处理。

### FR-05 跨日启发式优化

系统应允许前一日末 SOC 传递到下一日，并根据次日前 12 小时平均价格判断是否保留电量。日末保留电量不得超过 `max_cross_day_soc_ratio` 对应的上限。

### FR-06 全局优化

系统应支持将所选日期范围内所有完整日拼接为一个连续优化区间，保证 SOC 跨日连续。系统应支持：

- 配置初始 SOC；
- 可选配置最终 SOC；
- 可选启用逐日非负收益约束；
- 返回与单日年度运行兼容的日度结果结构。

### FR-07 收益计算与汇总

系统应输出：

- 实际电能购电成本、充电市场费用、含费用充电总成本、放电收入和模型利润；
- 充电量、放电量和等效循环次数；
- 月平均充电价、月平均放电价和平均价差；
- 收益折扣后的收益、电网使用费和调整后套利收益；
- 单位平均充放电量的套利收益。

必须区分三类口径：

1. 优化目标使用 `EnergyCost + ChargingMarketFee`，其中 `charging_cost` 作为单位充电市场费用；
2. `Detail` 的 `cost`/`total_cost` 和 `profit` 使用含市场费用总成本，保持与优化目标一致；
3. `Monthly Charge Cost` 和平均充电电价只使用实际 `EnergyCost`，市场费用和含费用总成本单独列示；导出阶段再单独应用收益折扣和电网使用费。

### FR-08 结果导出

系统应生成带时间戳、储能功率、储能容量和输入工作表名称的 Excel 文件。输出至少包括：

- 总计及月度汇总；
- 月度循环次数矩阵；
- 月度充电量、放电量、实际购电成本、充电市场费用、含费用总成本、放电收入和利润矩阵；
- 日度 `Detail` 明细，包括日期、收益、充放电量、循环次数和 24 小时 SOC。

#### FR-08.1 T7 收益口径一致性

优化器的 `cost`/`total_cost`、`Income` 和 `Profit` 应与目标函数使用一致的充电价格和 `charging_cost`；同时必须输出 `energy_cost` 和 `charging_market_fee`。电网使用费和收益折扣属于导出调整项，必须单独列示，不得覆盖原始模型收益字段。单日、跨日和全局优化的日度结果应遵循同一口径。

#### FR-08.2 T8 运行配置与依赖

系统默认应基于项目根目录解析输入和输出路径：输入为 `DATA`，输出为 `OUTPUTS`。入口应支持命令行参数和环境变量覆盖，不得依赖特定用户目录。项目应提供 `requirements.txt`，覆盖数据处理、Excel 读写、绘图和 MILP 求解依赖。

#### FR-08.3 T9 求解状态保护

单日、跨日和全局优化在读取决策变量、计算收益或导出结果前，必须检查求解状态为 `Optimal`。`Infeasible`、`Unbounded`、`Undefined` 或其他状态应抛出明确错误，并禁止继续使用结果。

### FR-09 独立电价分析

系统应提供独立的电价分析流程。电价分析不得依赖或自动触发储能优化流程；即使优化器未运行，也必须能够完成趋势、小时变化和理论套利空间分析。

电价分析默认使用配置的输入工作表和价格列。当前项目默认来源为 `Input-山西吕梁` 工作表的 G 列执行电价，具体来源、单位和日期范围必须写入输出报告。

电价分析应包含：

- 日度、月度价格趋势；
- 0～23 点小时价格统计和小时变化；
- 每日最高 2 个小时与最低 2 个小时的平均价格差；
- 每日连续最高 2 小时与连续最低 2 小时的平均价格差；
- 可选的效率、充电成本和电网使用费调整后价差；
- 可选的储能优化结果对比。

#### FR-09.1 非连续 2 小时价差

对每天 24 个小时的价格进行排序，分别选取价格最高的 2 个不同小时和价格最低的 2 个不同小时。指标定义为：

```text
DailyTop2Spread
= 平均(最高2小时价格)
- 平均(最低2小时价格)
```

两个小时不要求连续。系统应同时输出两个小时的小时编号、平均价格和价差。

#### FR-09.2 连续 2 小时价差

只允许在同一自然日内部形成连续 2 小时窗口：

```text
0-1, 1-2, ..., 22-23
```

不允许使用 `23-0` 的跨日窗口。每个窗口使用 2 个小时的平均价格，指标定义为：

```text
DailyConsecutive2HSpread
= 最高连续2小时窗口平均价
- 最低连续2小时窗口平均价
```

系统应同时输出最高窗口和最低窗口的起止小时、平均价格及价差。

#### FR-09.3 可选优化模型对比

优化模型结果对比是可选功能，不得成为电价分析的前置条件。没有优化结果时，比较字段必须使用状态值而不是 0：

| 状态 | 含义 |
| --- | --- |
| `NOT_CONFIGURED` | 未配置优化结果文件 |
| `NOT_FOUND` | 配置的结果文件不存在 |
| `INVALID` | 文件存在但字段、日期或价格来源不匹配 |
| `NO_MATCH` | 文件有效但没有日期匹配 |
| `AVAILABLE` | 可以进行完整对比 |
| `PARTIAL` | 仅部分日期可以对比 |

只有价格来源、单位、日期范围和储能参数一致时，才允许计算优化收益与理论空间的捕获率。缺少优化结果时，理论电价分析仍应正常输出。

#### FR-09.4 T2 输入数据接口

系统应提供独立的 `load_price_data` 接口，完成 Excel 价格数据读取、字段标准化、日期筛选、完整日筛选和质量摘要生成。

默认字段映射为：

```text
sheet_name="Input-山西吕梁"
date_column="日期"
hour_column="时"
price_column="执行电价"
price_unit="RMB/kWh"
```

接口也应支持使用零基列号指定字段。标准化数据只保留 `date`、`hour`、`price` 三列，并按日期、小时升序排列。

质量摘要至少应包含：原始行数、有效行数、分析行数、完整日数、排除日数、无效日期/小时/价格行数、日期筛选排除行数、缺失小时、重复小时、排除日期和有效日期范围。

无效记录、不完整日和重复小时日应被排除并记录，不应导致其他完整日期的分析失败。接口不得修改输入 Excel，也不得调用储能优化器。

#### FR-09.5 T3 电价分析指标接口

系统应提供以下独立分析函数：

```text
analyze_daily_trend
analyze_monthly_trend
analyze_hourly_profile
analyze_hourly_change
analyze_arbitrage_space
analyze_price_dataset
```

函数接收 T2 `PriceDataset`，返回 Pandas DataFrame；不得重新读取 Excel 或调用储能优化器。`analyze_price_dataset` 应一次性返回日趋势、月趋势、小时画像、小时变化和套利空间五类结果。

#### FR-09.6 T4 电价分析报告导出

系统应提供独立的报告入口，将 T3 五类分析结果和数据质量摘要导出为 Excel。报告至少包含 `Run_Info`、`Data_Quality`、`Daily_Trend`、`Monthly_Trend`、`Hourly_Profile`、`Hourly_Change`、`Arbitrage_Space`、`Top_Opportunities` 和 `Optimization_Comparison` 九个工作表。报告输出到 `OUTPUTS`，不得修改 `DATA`。

2026-07-20 经 `CR-PA-004` 最终确认的图表口径为：不生成长区间日度折线图；保留月度和年度趋势；0～23点使用原生五数分布折线图，并支持按年月、跨年月份、工作日、法定节假日、普通双休日及合并非工作日筛选。五数图必须同时展示 `min`、`Q1`、`median`、`Q3` 和 `max`，其中中位数最突出，统计表作为权威结果。报告同时输出价格热力图、相邻小时变化热力图、两类两小时价差图；可比时，T5 理论收益与 MILP 原始收益使用簇状柱形图，简单现货套利参考比值使用独立折线图。

`Hourly_Distribution_Stats` 必须按无歧义时间组合和日期类别预计算0～23点的 `count/min/Q1/median/Q3/max`。时间组合只允许“具体年月/月为 ALL”“年月为 ALL/具体月份”或“两者均为 ALL”；空样本的价格统计保持为空，不得填0。收益柱形图和比值折线图必须使用完全相同的日期集合，仅纳入 `READY_COMPARABLE` 和 `READY_REFERENCE_DIFFERENT_CHARGE_PRICE` 且三项数值有限的记录。独立充电价格必须显式标识，参考比值不得表述为严格捕获率或理论上界捕获率。

正常运行时 `main.py` 必须在 MILP 导出成功后直接把本次结果路径、相同输入文件、工作表和日期范围传给电价分析，不得要求用户再次输入结果文件名或地址。独立电价分析入口仍可保留用于调试。

日期分类应使用可识别中国法定节假日和调休补班的日历依赖；超出依赖支持年份时必须输出不可支持状态，不得仅按星期静默猜测。

#### FR-09.7 T4 可选优化结果适配器

系统应能读取现有优化结果 `Detail` 工作表中的日度收益、收入、成本、充放电量和循环次数，并按日期与电价分析结果匹配。优化结果文件未提供、不存在、字段不完整或日期不匹配时，报告仍应成功生成并显示状态。只有优化结果元数据足以验证储能参数和原始现货套利收益语义时，才允许计算对账比值；否则比值字段必须保持为空并显示不可用原因。MILP 使用独立充电价格时不要求 price analysis 改用该价格，但必须输出价格源差异标识。

#### FR-09.8 T5 参数化收益对账

系统应将两小时电价空间换算为最简单的现货套利理论收益，并可选地与优化器日度 `raw_objective_profit` 对账。T5 只考虑放电售电收入和充电购电成本，参数契约为：

```text
power_kw                       # kW
nominal_capacity_kwh           # kWh
dod                            # 0～1
usable_capacity_kwh            # kWh，可由 nominal_capacity_kwh × dod 推导
charge_efficiency              # 0～1
discharge_efficiency           # 0～1
charging_cost                  # RMB/kWh
opportunity_metric             # 两类两小时窗口之一
```

其中 `opportunity_metric` 只能选择 `daily_top2_spread` 或 `daily_consecutive_2h_spread`。计算公式为：

```text
usable_capacity_kwh = nominal_capacity_kwh × dod
E_charge = min(power_kw × 2, usable_capacity_kwh / charge_efficiency)
E_discharge = E_charge × charge_efficiency × discharge_efficiency
simple_spot_theoretical_profit
    = p_high × E_discharge - (p_low + charging_cost) × E_charge
```

T5 理论收益不得扣除 `discharge_cost_per_kwh`、`grid_usage_fee_per_kwh` 或 `profit_discount`。这些参数可以继续用于其他业务汇总，但不得进入 T5 简单现货套利公式。

参数按以下优先级解析：

1. 提供 MILP 结果且 `Run_Metadata` 完整、自洽时，以元数据中的 `power_kw`、`capacity_kwh`、`usable_capacity_kwh`/`dod`、`eff_charge`、`eff_discharge` 和 `charging_cost` 为准；
2. 没有 MILP 结果时，默认使用 `power_kw=100000`、`nominal_capacity_kwh=200000`、`dod=0.95`、`charge_efficiency=0.92`、`discharge_efficiency=0.92`；用户可显式覆盖这些独立分析参数。`charging_cost` 可显式配置，未配置时沿用现有 T5 中性默认值 `0.0 RMB/kWh`，且所有参数必须记录来源；
3. 提供 MILP 结果但元数据缺失、无效或关键字段不完整时，不得猜测 MILP 参数。系统可继续使用独立 T5 默认参数输出理论收益，但不得计算对账比值。

对账比值的首选字段名为 `simple_spot_arbitrage_ratio`：

```text
simple_spot_arbitrage_ratio
    = optimizer_raw_objective_profit / simple_spot_theoretical_profit
```

为兼容现有输出，可以保留 `capture_rate` 作为相同数值的兼容别名，但报告必须将其标记为 `deprecated_alias`，不得称为严格理论上界捕获率。T5 忽略窗口时序、重叠、SOC、多循环和跨日约束，因此该比值可能大于 100%。

只有理论收益为正、优化收益存在、日期匹配，且关键元数据状态为 `MATCHED` 时，才允许计算比值。`NOT_CHECKED`、`PRESENT`、`MISSING`、`MISMATCH` 或 `INVALID` 均不得自动计算。若 `price_mode=separate_charging_price`，独立充电价格只触发 `independent_charge_price_present=true` 和参考性状态，不触发 `MISMATCH`，比值仍可计算，但必须标记为 `READY_REFERENCE_DIFFERENT_CHARGE_PRICE`。

#### FR-09.9 T6 优化结果元数据与自动可比性检查

储能优化器导出的结果文件应包含 `Run_Metadata` 工作表，至少记录：

```text
input_file
input_sheet
price_column
price_unit
price_mode
optimization_strategy
result_start_date
result_end_date
power_kw
capacity_kwh
usable_capacity_kwh
battery_hour
dod
eff_charge
eff_discharge
charging_cost
grid_usage_fee_per_kwh
profit_discount
detail_profit_semantics
detail_profit_includes_charging_cost
detail_profit_includes_grid_usage_fee
detail_profit_includes_discount
```

电价分析读取优化结果时，应在日期匹配之外检查来源、单位、储能参数和 Detail 收益语义。元数据状态至少包括 `MATCHED`、`MISMATCH`、`MISSING`、`INVALID` 和 `PRESENT`。`MISMATCH` 或 `MISSING` 不阻断其他报告输出，但不得计算对账比值。

下列缺失、不一致或内部不自洽必须阻止对账：输入文件/工作表/分析价格列、价格单位、功率、额定容量、可用容量/DOD、充放电效率、`charging_cost`、`detail_profit_semantics=raw_objective_profit`，以及原始收益必须包含 `charging_cost` 且不包含电网费和收益折扣。`grid_usage_fee_per_kwh` 和 `profit_discount` 继续保留用于运行审计和其他汇总，但其数值不进入 T5。`price_mode=separate_charging_price` 是唯一的价格源例外：只标识 MILP 使用了独立充电价格，不阻止参考性简单现货套利收益比值。

## 5.1 电价分析输出字段

电价分析至少应提供以下字段：

| 字段 | 含义 |
| --- | --- |
| `daily_top2_avg_price` | 当日最高 2 个小时平均价格 |
| `daily_bottom2_avg_price` | 当日最低 2 个小时平均价格 |
| `daily_top2_hours` | 最高 2 个小时 |
| `daily_bottom2_hours` | 最低 2 个小时 |
| `daily_top2_spread` | 非连续最高/最低 2 小时平均价差 |
| `daily_consecutive_high_2h_avg_price` | 连续最高 2 小时窗口平均价格 |
| `daily_consecutive_high_2h_start` | 连续最高窗口开始小时 |
| `daily_consecutive_high_2h_end` | 连续最高窗口结束小时 |
| `daily_consecutive_low_2h_avg_price` | 连续最低 2 小时窗口平均价格 |
| `daily_consecutive_low_2h_start` | 连续最低窗口开始小时 |
| `daily_consecutive_low_2h_end` | 连续最低窗口结束小时 |
| `daily_consecutive_2h_spread` | 连续最高/最低 2 小时平均价差 |
| `optimizer_comparison_status` | 优化结果对比状态 |
| `optimizer_profit` | 可用时的优化器收益 |
| `simple_spot_theoretical_profit` | T5 简单现货套利理论收益，RMB |
| `simple_spot_arbitrage_ratio` | 优化器原始现货收益与 T5 理论收益的参考性比值 |
| `comparison_status` | 逐日对账状态 |
| `parameter_source` | `MILP_METADATA`、`STANDALONE_DEFAULT` 或 `USER_CONFIG` |
| `independent_charge_price_present` | MILP 是否使用独立充电价格 |
| `price_source_note` | 独立充电价格或其他价格源差异说明 |
| `capture_rate` | 兼容旧工作簿的别名，值等于 `simple_spot_arbitrage_ratio`，不得解释为严格捕获率 |
| `theoretical_opportunity_profit` | 兼容旧工作簿的别名，值等于 `simple_spot_theoretical_profit` |
| `capture_rate_status` | 兼容旧工作簿的别名，值映射自 `comparison_status` |

`comparison_status` 至少支持：

| 状态 | 含义 | 是否输出比值 |
| --- | --- | --- |
| `THEORETICAL_ONLY_DEFAULTS` | 无 MILP 结果，按默认或用户配置计算独立 T5 理论收益 | 否 |
| `METADATA_MISSING` | 有 MILP 结果但缺少 `Run_Metadata` 或关键字段 | 否 |
| `METADATA_INVALID` | 元数据结构无效或额定/可用容量与 DOD 不自洽 | 否 |
| `PARAMETER_MISMATCH` | 数据源、单位、容量、效率、`charging_cost` 或收益语义不一致 | 否 |
| `OPTIMIZER_PROFIT_MISSING` | 当日没有可用优化器原始收益 | 否 |
| `NON_POSITIVE_THEORETICAL` | 当日 T5 理论收益小于等于 0 | 否 |
| `READY_COMPARABLE` | 关键参数和价格模式可比较 | 是，仍为参考性比值 |
| `READY_REFERENCE_DIFFERENT_CHARGE_PRICE` | MILP 使用独立充电价格，T5 使用分析低价窗口 | 是，仅供参考 |

## 6. 非功能需求

### NFR-01 可复现性

同一输入数据、参数、模型版本和求解器版本应得到一致或数值容差内一致的结果。

### NFR-02 可审计性

模型公式、收益口径、输入字段和输出字段必须在文档中定义；关键假设不得只存在于代码中。

### NFR-03 可维护性

所有函数应有说明；复杂算法应记录公式；新增功能应只增加必要测试，并同步更新 `STATUS.md` 和 `DECISION_LOG.md`。

### NFR-04 数据安全

`DATA` 目录只读。程序不得覆盖或修改输入工作簿。

### NFR-05 可移植性

目标状态下，输入与输出路径应支持相对项目根目录配置，避免依赖特定 Windows 用户目录。

### NFR-06 环境可复现性

项目应提供机器可读的 Python 依赖清单，至少覆盖数据处理、Excel 读写、MILP 建模和求解器依赖，并记录经过验证的 Python 版本。

## 7. 验收标准

当前基线的最低验收标准为：

1. 给定至少一个完整 24 小时日，模型返回 `Optimal`；
2. 每个时段充电和放电不同时发生；
3. 充放电功率不超过 `p_max`；
4. 可用 SOC 始终位于 0 与 `p_max × battery_hour × dod` 之间；
5. SOC 递推满足充放电效率关系；
6. 启用逐日收益约束时，每日模型口径收益不小于允许的数值误差；
7. 日期筛选和不完整日跳过行为符合要求；
8. 导出的总计等于月度汇总，月度汇总等于日度明细加总；
9. 输入文件在运行前后保持不变。
10. 对完整 24 小时日，非连续 2 小时指标等于最高两个小时平均价减最低两个小时平均价；
11. 连续 2 小时指标只从 0-1 至 22-23 的窗口中计算，不包含 23-0；
12. 没有优化结果文件时，电价分析仍成功完成，且对比状态不是 `AVAILABLE`；
13. 缺少或不一致的优化结果不得被填充为 0 收益。
14. 报告导出应包含九个规定工作表，且无优化结果时 `Optimization_Comparison` 状态为 `NOT_CONFIGURED`。
15. 无 MILP 结果时，T5 默认参数应得到 `usable_capacity_kwh=190000`、`E_charge=200000` 和 `E_discharge=169280`，并标记 `THEORETICAL_ONLY_DEFAULTS`。
16. T5 理论收益必须严格等于 `p_high × E_discharge - (p_low + charging_cost) × E_charge`，不得包含放电成本、电网费或收益折扣。
17. 优化器结果包含完整、自洽的 `Run_Metadata` 时，T5 应优先使用其功率、容量、DOD、效率和 `charging_cost`；元数据缺失、无效或关键字段不一致时，比值必须为空且不得猜测 MILP 参数。
18. 单日、跨日和全局优化的目标函数、非负收益约束及 `Detail` Cost/Profit 必须使用同一充电价格回退规则，并均计入 `charging_cost`；电网费和折扣字段仍单独保留。
19. MILP 使用独立充电价格时，T5 仍使用 price analysis 的低价窗口，输出 `independent_charge_price_present=true` 和 `READY_REFERENCE_DIFFERENT_CHARGE_PRICE`；该差异不得单独阻止参考性比值计算。
20. 在无特定当前工作目录时，优化器仍能解析项目根目录下的默认 DATA/OUTPUTS 路径。
21. 非 `Optimal` 求解状态不得生成或导出日度优化结果；无 PuLP 环境时，烟雾测试应明确跳过并说明原因。
22. `REQ-PA-001`～`REQ-PA-009` 必须在追踪矩阵中具有设计、代码、测试、输出和状态映射。
23. Reviewer 必须输出独立审查报告，并明确阻止合并项、延期项和复审条件。

## 8. 当前已知差距

- `main.py` 已改为项目根目录和命令行配置；历史外部调用仍可能传入旧的绝对路径；
- 电价分析测试已建立，T5 与独立充电价格关键路径已有真实 CBC 回归测试；储能优化流程仍缺少更完整的 SOC、跨日和汇总自动化测试；
- 已增加 `requirements.txt`；PuLP/CBC 已安装，实际单日 CBC 烟雾测试已通过；
- 已增加统一求解状态校验，非 Optimal 状态不会继续使用结果；
- 单日优化在提供独立充电价格时，目标函数、盈利约束和结果统计已统一使用同一有效充电价格回退逻辑；
- README 所述策略数量与当前代码中三种运行方式需要进一步统一。
- T6 已完成优化结果元数据写入和电价分析自动匹配；T7 已统一新生成结果的 Detail 收益与目标函数口径，历史结果仍需重新生成后才具备该保证。
- 年度趋势、小时变化矩阵和两类热力图数据已补齐；显式有效价差和完整可套利统计仍未完成；
- 当前 Excel 导出器不支持可靠的原生 `BoxWhisker`、OHLC 箱体代理和 `Combo`；`CR-PA-004` 已确认改用可筛选五数分布折线图、簇状收益柱形图和独立参考比值折线图，相关图表验收已关闭；
- T5 已按可用容量/DOD 和简化现货套利公式实现；放电成本、电网费和收益折扣不再影响该理论收益；
- 自动对账比值已收紧为仅允许关键元数据 `MATCHED`，独立充电价格仅作为显式标识的参考性例外；
- 2026-07-19 Reviewer 复审已关闭原三个 High 问题；报告当前恢复为 CR-PA-005 之前的静态工作表版本，静态报告结构测试与核心 T1～T9 测试继续保留。

## 节点电价分析扩展（NPA，2026-09-16）

新增需求使用 NPA-00～08 编号，详见 `Node_Price_Analysis/WORK_PLAN.md`。本次完成目录及 Agent 规范；八类适配、原生粒度统计、非 MILP 时序套利、驱动证据与预测分阶段实施。该范围不覆盖或替代既有 REQ-PA 冻结基线。


## 2026-10-21：优化阈值与实际结算成本分离

- `system.price_spread_threshold`：默认0.15元/kWh，仅用于优化目标及日内非负目标收益约束，按充电量计惩罚。它不是逐笔买卖报价差的硬约束；效率仍影响实际交易门槛。
- `system.charging_cost`：默认0，专指实际每kWh充电附加成本。目标函数同时包含实际成本和阈值惩罚；结算输出只扣实际成本。
- `price.grid_usage_fee_rate` 及未显式传参的 `export_result` 电网费均默认0；`profit_discount` 默认1。
- 结算收益 `profit = income - energy_cost - charging_market_fee`；`charging_market_fee = charging_cost × q_charge`。
- `optimization_penalty = price_spread_threshold × q_charge`；`objective_profit = profit - optimization_penalty`。跨日启发式另有期末库存预期价值，objective_profit不含该估值项；全局模型的daily_profit_check仍检查扣阈值的优化口径。
- 日/月/全周期Profit统一为结算收益；Detail新增Optimization Penalty和Objective Profit，Run_Metadata升级1.2并记录分离语义，Simulation Price Limit显示优化阈值。
- 旧配置迁移：原先以 `charging_cost=0.15` 表达阈值的配置，必须改为 `price_spread_threshold=0.15, charging_cost=0.0`；不会自动把实际成本猜测成阈值。历史输出保持原样，重新运行才使用新口径。
- 海南/匈牙利脚本 `--price-lim` 映射至优化阈值；新增 `--charging-cost` 指定实际成本。项目默认不扣电网费，显式非零费用仍支持。
- 电价分析兼容旧raw_objective_profit及新settlement_profit元数据；新元数据必须明确阈值不进入结算收益，分析实际费用读取charging_cost。
- 本次为用户指定建模口径变更，不新增官方市场规则，不代表海南现行收费标准；历史已知价格优化属于事后测算。
