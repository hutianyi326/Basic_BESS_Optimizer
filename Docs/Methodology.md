# Basic BESS Optimizer 方法说明

## 1. 方法概述

当前模型使用 PuLP 建立混合整数线性规划，并由 CBC 求解器求解。时间粒度固定为 1 小时。模型通过低价充电、高价放电，在满足功率、容量、效率和互斥约束的条件下最小化净购电成本，等价于最大化结算收益减优化阈值惩罚；结算收益单独计算。

代码提供三种运行方法：

1. 单日独立优化：每天单独求解，SOC 不跨日传递；
2. 跨日启发式优化：逐日求解，但允许保留部分日末 SOC；
3. 全局优化：将完整日期范围建立为一个连续 MILP，SOC 全周期连续。

## 2. 符号和参数

对时段 \(t\)：

| 符号 | 含义 | 单位 |
| --- | --- | --- |
| \(P_t^c\) | 充电功率 | kW |
| \(P_t^d\) | 放电功率 | kW |
| \(u_t^c\) | 充电状态，0/1 | - |
| \(u_t^d\) | 放电状态，0/1 | - |
| \(E_t\) | 高于最低 SOC 的可用电量 | kWh |
| \(\lambda_t^d\) | 放电/执行电价 | RMB/kWh |
| \(\lambda_t^c\) | 可选独立充电电价；缺省时等于 \(\lambda_t^d\) | RMB/kWh |
| \(c\) | 实际充电附加成本 `charging_cost`，默认0 | RMB/kWh |
| \(\theta\) | 优化阈值 `price_spread_threshold`，默认0.15，不作实际成本 | RMB/kWh |
| \(P^{max}\) | 最大充放电功率 | kW |
| \(H\) | 额定储能时长 | h |
| \(DOD\) | 放电深度 | - |
| \(\eta_c\) | 充电效率 | - |
| \(\eta_d\) | 放电效率 | - |

额定容量与可用容量为：

\[
E^{rated}=P^{max}H
\]

\[
E^{max}=P^{max}H\times DOD
\]

## 3. 基础 MILP

### 3.1 目标函数

当前模型最小化：

\[
\min \sum_t \left[P_t^c(\lambda_t^c+c+\theta)-P_t^d\lambda_t^d\right]
\]

其中，若没有有效的独立充电价格列，则 \(\lambda_t^c=\lambda_t^d\)。

### 3.2 SOC 递推

\[
E_t=E_{t-1}+\eta_c P_t^c-\frac{P_t^d}{\eta_d}
\]

第一时段使用给定初始可用 SOC：

\[
E_0=E^{initial}+\eta_c P_0^c-\frac{P_0^d}{\eta_d}
\]

容量约束为：

\[
0\le E_t\le E^{max}
\]

代码中的 `soc_energy` 表示高于最低 SOC 的可用电量。输出的 SOC 比例按下式转换：

\[
SOC_t=\frac{E_t}{E^{rated}}+(1-DOD)
\]

因此，\(E_t=0\) 对应 \(SOC_t=1-DOD\)，\(E_t=E^{max}\) 对应 100%。

### 3.3 充放电互斥

\[
u_t^c+u_t^d\le 1
\]

\[
0\le P_t^c\le u_t^cP^{max}
\]

\[
0\le P_t^d\le u_t^dP^{max}
\]

二元变量使模型成为 MILP，并确保同一小时不能同时充电和放电。

### 3.4 日内非负收益约束

单日模型以及启用 `enforce_daily_profit` 的全局模型要求：

\[
\sum_{t\in d}\left[P_t^d\lambda_t^d-P_t^c(\lambda_t^c+c+\theta)\right]\ge 0
\]

`optimize_day` 必须为目标函数、单日非负收益约束和 `Detail` 收益统计使用同一充电价格回退逻辑：独立充电价格有效时使用独立充电价格，否则使用执行/放电电价。当前代码中的差异由 Developer 按此规则修复。

## 4. 三种优化策略

### 4.1 单日独立优化

`optimize_day` 每次处理 24 个小时，初始可用 SOC 为 0。`run_annual` 按日期逐日调用，并将结果汇总。

特点：

- 模型规模小，适合快速年度仿真；
- 每日彼此独立，无法利用跨午夜价差；
- 当前没有显式要求日末 SOC 回到 0；一般正电价下目标函数会抑制无收益的剩余电量，但负电价等特殊情形可能产生日末库存。

### 4.2 跨日启发式优化

`optimize_multi_day` 将前一日末可用 SOC 作为下一日初始值。模型计算次日前 12 小时平均电价：

\[
\bar{\lambda}_{next} = \frac{1}{12}\sum_{t=0}^{11}\lambda_{next,t}
\]

效率损失比例为：

\[
L=1-\eta_c\eta_d
\]

当次日早间均价高于当日最高价，且价差满足：

\[
\bar{\lambda}_{next}-\max(\lambda_{today})>L\bar{\lambda}_{next}
\]

目标函数加入日末电量的次日预期价值：

\[
V_{cross}=E_{23}\bar{\lambda}_{next}\eta_d
\]

并最小化“当日成本减次日预期价值”。日末可用 SOC 还受到：

\[
E_{23}\le E^{max}r_{cross}
\]

其中 \(r_{cross}\) 默认为 0.8。该方法属于启发式前瞻，不等同于严格的两日联合最优。

### 4.3 全局优化

`optimize_global` 对所选完整日期范围的 \(T=24N\) 个时段建立单一 MILP。SOC 从第一个时段连续递推至最后一个时段。

该策略支持：

- `initial_soc`：全周期初始可用 SOC；
- `final_soc`：可选的末时段可用 SOC 等式约束；
- `enforce_daily_profit`：是否对每 24 小时增加非负收益约束。

全局策略可以捕捉跨日价差，但二元变量数量随时段数线性增加，年度级问题可能产生较大的求解时间和内存占用。

## 5. 数据处理方法

1. 从指定 Excel 工作表读取数据；
2. 将日期转换为日期类型，将小时和电价转换为数值；
3. 删除小时或电价无效的行；
4. 按日期和小时排序；
5. 按指定日期范围筛选；
6. 仅保留每天恰好 24 条记录的完整日；
7. 根据策略执行逐日、跨日或全局优化。

输入表可采用旧版 7 列格式，也可采用三列小时电价格式（日期、小时、电价）；三列格式的月份和日期由日期字段派生，缺少独立充电价格时使用执行电价。

如果 K 列存在、长度与数据一致、且不为全 0/全空，则作为独立充电价格；否则使用 G 列执行电价同时作为充电和放电价格。

### 5.1 芬兰和瑞典日前电价小时聚合

芬兰和瑞典目录内的源工作簿按年份读取：2024 年源文件为小时粒度，2025～2026 年源文件为 15 分钟粒度。区间文本的起点作为本地日期和小时归属，先对同一国家、日期和小时内的源电价做算术平均，再执行单位换算：

\[
Price_{EUR/kWh}=\frac{mean(Price_{EUR/MWh})}{1000}
\]

春季夏令时不存在的本地小时不补值；秋季冬令时重复的本地小时保留为一个小时，并对全部源点求算术平均。输出主表统一为日期、小时、电价（EUR/kWh）三列，源文件、粒度和 DST 质量摘要写入同一工作簿的辅助工作表。

## 6. 结果指标

当前代码的基础指标为：

\[
EnergyCost=\sum_t \lambda_t^c P_t^c
\]

充电市场费用与含费用总成本分别为：

\[
ChargingMarketFee=\sum_t cP_t^c
\]

\[
TotalCost=EnergyCost+ChargingMarketFee
\]

\[
Income=\sum_t \lambda_t^d P_t^d
\]

\[
GrossProfit=Income-TotalCost
\]

其中 \(\lambda_t^c\) 为可选独立充电价格；未提供时使用执行/放电电价，\(c\) 为 `charging_cost`。MILP 目标另加 `OptimizationPenalty=θ×Qᶜ`；`Detail` 利润仅扣实际 `TotalCost`；导出中的实际平均充电电价使用 `EnergyCost/Q^c`，市场费用单独列示，不再混入实际电价。电网使用费和收益折扣仍不进入原始模型利润。

充放电量为：

\[
Q^c=\sum_t P_t^c,\qquad Q^d=\sum_t P_t^d
\]

代码中的日等效循环次数为：

\[
Cycle_d=\frac{Q_d^d}{P^{max}H\times DOD\times\eta_c}
\]

导出阶段的月度调整后收益为：

\[
Profit_{discount}=GrossProfit\times r_{discount}
\]

\[
GridFee=Q^c\times r_{grid}
\]

\[
ArbitrageProfit=Profit_{discount}-GridFee
\]

单位平均充放电量收益为：

\[
ProfitPerKWh=\frac{ArbitrageProfit}{(Q^c+Q^d)/2}
\]

## 8. 电价分析指标与口径

### 8.1 分析对象

设某个完整自然日为 (d)，小时集合为：

\[
H_d=\{0,1,2,\ldots,23\}
\]

小时价格记为 (p_{d,h})，单位为 RMB/kWh。只有同时包含 0～23 共 24 个小时的日期，才进入日度小时分析和两小时指标计算。日期不完整时应标记为不可分析，不应使用插值或自动补 0 参与价差计算。

### 8.2 价格趋势指标

日度基础指标包括：

\[
AvgPrice_d=\frac{1}{24}\sum_{h\in H_d}p_{d,h}
\]

\[
MaxPrice_d=\max_{h\in H_d}p_{d,h}
\]

\[
MinPrice_d=\min_{h\in H_d}p_{d,h}
\]

\[
Range_d=MaxPrice_d-MinPrice_d
\]

月度指标以完整日的日度结果为基础汇总。趋势分析可以增加标准差、分位数和线性趋势，但必须保留样本数量和日期范围。

### 8.3 0～23 点小时指标

逐日小时价格矩阵增加 `year_month`、月份和日期类型字段。日期类型由 `chinesecalendar` 判定：调休补班归入 `WORKDAY`，法定节假日归入 `HOLIDAY`，普通周六日归入 `WEEKEND`；后两者同时映射为 `HOLIDAY_OR_WEEKEND`。超出日历支持年份时返回 `UNSUPPORTED`，不按星期推断调休。

0～23点分布采用预计算的五数概括口径，每个小时按年月、跨年月份和日期类型组合统计完整日对应小时电价。对排序后的小时样本 \(x_{(1)},\ldots,x_{(n)}\)，分位数使用 Excel `QUARTILE.INC` 等价的线性插值：对 \(p\in\{0.25,0.5,0.75\}\)，位置为 \(r=(n-1)p\)，在相邻样本之间按 \(r\) 的小数部分插值，分别得到 \(Q1\)、中位数和 \(Q3\)。

每个统计组合和小时输出 `count/min/Q1/median/Q3/max`。当 \(n=0\) 时五个价格字段为空；当 \(n=1\) 时五数均为唯一价格；当 \(n=2\) 或 \(n=3\) 时继续使用上述线性插值，不提前舍入。`Hourly_Distribution_Stats` 的统计表是报告中的权威结果；回退版本不在工作簿内创建动态图表或交互筛选器。

价格热力图使用逐日×小时矩阵，相邻小时变化热力图使用 `price(hour)-price(hour-1)`，只计算日内1～23点，不构造23～0点跨日变化。

对小时 (h) 的跨日平均价格定义为：

\[
AvgHour_h=\frac{1}{N_h}\sum_{d\in D_h}p_{d,h}
\]

其中 (D_h) 为包含小时 (h) 的完整日期集合，(N_h=|D_h|)。

相邻小时变化为：

\[
\Delta p_{d,h}=p_{d,h+1}-p_{d,h},\quad h=0,1,\ldots,22
\]

默认不将 23 点和次日 0 点作为同一日的相邻小时。跨日变化可以作为后续独立指标，但不能混入本期连续 2 小时价差。

### 8.4 每日非连续最高/最低 2 小时价差

将当天 24 个小时价格按价格排序，令 (T_d) 为价格最高的 2 个不同小时，(B_d) 为价格最低的 2 个不同小时：

\[
Top2Avg_d=\frac{1}{2}\sum_{h\in T_d}p_{d,h}
\]

\[
Bottom2Avg_d=\frac{1}{2}\sum_{h\in B_d}p_{d,h}
\]

每日非连续 2 小时平均价差为：

\[
Spread^{top2}_d=Top2Avg_d-Bottom2Avg_d
\]

两个小时不要求连续，但每个小时只能被选一次。若发生价格并列，应使用稳定的小时排序规则，并在输出中保留实际选中的小时编号。

### 8.5 每日连续最高/最低 2 小时价差

连续窗口起点只允许为 (s=0,1,\ldots,22)，窗口为：

\[
W_{d,s}=\{s,s+1\}
\]

窗口平均价格为：

\[
WindowAvg_{d,s}=\frac{p_{d,s}+p_{d,s+1}}{2}
\]

连续最高和最低窗口分别为：

\[
HighWindow_d=\arg\max_{s\in\{0,\ldots,22\}}WindowAvg_{d,s}
\]

\[
LowWindow_d=\arg\min_{s\in\{0,\ldots,22\}}WindowAvg_{d,s}
\]

每日连续 2 小时平均价差为：

\[
Spread^{consecutive2h}_d=\max_s(WindowAvg_{d,s})-\min_s(WindowAvg_{d,s})
\]

本指标严格不包含 23-0 窗口。23-0 属于跨日调度问题，应由跨日或全局优化模型处理。

### 8.6 有效价差

价格分析可以在纯价格价差之外，提供参数化有效价差：

\[
EffectiveSpread=p_{discharge}-\frac{p_{charge}}{\eta_c\eta_d}-c-r_{grid}
\]

其中 (c) 为充电附加成本，(r_{grid}) 为电网使用费率。有效价差仅作为理论筛选指标，不等同于 MILP 优化器最终收益。

### 8.7 可选优化模型对比

电价分析主流程不调用优化器。若用户提供优化结果文件，则读取 `Detail` 工作表并按日期匹配收益、收入、成本、充放电量和循环次数；价格来源、单位和储能参数仍需作为报告中的可比性检查项。

对比状态采用：

```text
NOT_CONFIGURED, NOT_FOUND, INVALID, NO_MATCH, AVAILABLE, PARTIAL
```

状态不是 `AVAILABLE` 时，优化收益、捕获率等字段应为空或明确标记为不可用，不得填充为 0。

可比条件满足时，参考性简单现货套利收益比值定义为：

\[
SimpleSpotArbitrageRatio=\frac{OptimizerRawObjectiveProfit}{SimpleSpotTheoreticalProfit}
\]

其中理论空间必须明确采用非连续 2 小时窗口或连续 2 小时窗口，不能混用。8.6 节的参数化有效价差仍可作为独立价格筛选指标，但不得作为 T5 对账分母。

T4 只负责优化结果日期匹配和报告展示。T5 使用储能功率、额定/可用容量、DOD、充放电效率、`charging_cost` 和理论空间指标，将价格空间换算为 RMB 理论收益。无 MILP 结果时使用独立默认参数；有 MILP 结果但关键元数据不完整时仍可输出独立理论收益，但比值必须为空。

T5 的换算公式为：

\[
Capacity_{usable}=Capacity_{nominal}\times DOD
\]

\[
E_{charge}=\min(P\times 2,\frac{Capacity_{usable}}{\eta_c})
\]

\[
E_{discharge}=E_{charge}\times\eta_c\times\eta_d
\]

\[
P_{simple}=p_{high}E_{discharge}-(p_{low}+c)E_{charge}
\]

当 \(P_{simple}>0\)、优化器原始收益可用且关键元数据通过校验时：

\[
SimpleSpotArbitrageRatio=\frac{OptimizerRawObjectiveProfit}{P_{simple}}
\]

其中 \(p_{high}\) 和 \(p_{low}\) 可来自非连续最高/最低 2 小时平均价，或当天内部连续最高/最低 2 小时窗口平均价；\(c\) 为 `charging_cost`。理论收益和优化收益均以 RMB 表示。T5 不扣除放电成本、电网使用费或现货捕获率/收益折扣系数。

#### 8.7.1 从电价差到理论收益

两小时电价差的单位是 RMB/kWh，不能直接与优化器输出的 RMB 收益比较。T5 先确定一个固定的两小时充电窗口和两小时放电窗口，再将功率换算为电量：

1. `nominal_capacity_kwh × dod` 得到可用容量；
2. `power_kw × 2 h` 给出两小时功率约束允许的最大输入电量；
3. `usable_capacity_kwh / charge_efficiency` 给出容量约束允许的最大电网侧充电电量；
4. 两者取最小值得到 \(E_{charge}\)；
5. 经过充、放电效率后得到可售电量 \(E_{discharge}\)；
6. 高价放电收入减去低价购电成本和 `charging_cost`，得到 \(P_{simple}\)。

| 项目 | 单位 |
| --- | --- |
| \(p_{high},p_{low},c\) | RMB/kWh |
| \(E_{charge},E_{discharge}\) | kWh |
| 各价格与电量乘积 | RMB |
| \(P_{simple}\)、`optimizer_raw_objective_profit` | RMB |

因此 T5 的本质是把“价格机会”投影到一台给定功率、容量和效率的储能设备上，而不是再次求解调度问题。

#### 8.7.2 T5 与 MILP 的本质区别

| 对比项 | T5 两小时机会基准 | MILP 储能优化 |
| --- | --- | --- |
| 决策方式 | 直接选定最高和最低价格窗口 | 在全部时段联合优化充电、放电和 SOC |
| 时间耦合 | 不建立逐小时 SOC 递推 | 每小时 SOC 连续递推，可跨日连接 |
| 运行约束 | 简化功率、容量、效率和费用 | 包含功率、可用容量、DOD、互斥、初末 SOC 等约束 |
| 循环次数 | 固定为一次两小时充电和一次两小时放电机会 | 可以在约束范围内安排多次充放电 |
| 时序可行性 | 不保证低价窗口先于高价窗口，也不排除窗口重叠 | 调度必须在时间顺序和 SOC 约束下可行 |
| 结果含义 | 参数化机会基准 | 给定模型和信息条件下的最优可行收益 |

因此 T5 不是 MILP 最优收益的严格上界，`optimizer_raw_objective_profit / P_simple` 可能大于 100%。报告和文档必须将其称为“简单现货套利收益比值”或“两小时机会基准比值”，不能解释为模型对理论最优收益的严格捕获比例。

#### 8.7.3 参数来源和默认值

无 MILP 结果时，T5 使用以下默认值：

| 参数 | 默认值 |
| --- | ---: |
| `power_kw` | 100000 kW（100 MW） |
| `nominal_capacity_kwh` | 200000 kWh（200 MWh） |
| `dod` | 0.95 |
| `charge_efficiency` | 0.92 |
| `discharge_efficiency` | 0.92 |
| `charging_cost` | 0.0 RMB/kWh，除非用户另行配置 |

因此默认计算为：

\[
Capacity_{usable}=200000\times0.95=190000\text{ kWh}
\]

\[
E_{charge}=\min(100000\times2,190000/0.92)=200000\text{ kWh}
\]

\[
E_{discharge}=200000\times0.92\times0.92=169280\text{ kWh}
\]

有 MILP 结果且 `Run_Metadata` 完整、自洽时，T5 必须优先读取 `power_kw`、`capacity_kwh`、`usable_capacity_kwh`/`dod`、`eff_charge`、`eff_discharge` 和 `charging_cost`。`usable_capacity_kwh` 与 `capacity_kwh × dod` 同时存在时必须在数值容差内一致；不一致视为元数据错误。元数据缺失、无效或缺少任一关键字段时，不得用默认值冒充 MILP 参数，只能以 `STANDALONE_DEFAULT` 身份继续独立理论分析。

#### 8.7.4 自动对账条件与独立充电价格

只有以下条件全部满足时才可计算自动对账比值：

- 输入文件、工作表、价格列和价格单位一致；
- 功率、额定容量、可用容量、DOD 和效率一致；
- `charging_cost` 一致；
- 优化收益字段为 `raw_objective_profit`，包含 `charging_cost`，且不包含电网使用费和收益折扣；
- 优化元数据状态为 `MATCHED`。

放电成本、电网使用费和 `profit_discount` 不属于 T5 校验字段，因为它们不参与 T5 或 `raw_objective_profit` 的简单现货收益。其值不得影响 T5 理论收益。

若 MILP 元数据的 `price_mode=separate_charging_price`，price analysis 仍使用自身分析价格的低价窗口，不要求改用 MILP 独立充电价格。系统必须输出：

```text
independent_charge_price_present = true
comparison_status = READY_REFERENCE_DIFFERENT_CHARGE_PRICE
price_source_note = MILP 使用独立充电价格，T5 使用 price analysis 低价窗口
```

该差异不阻止参考性比值计算，但使结果不属于严格同价源对账。其他任一阻断条件不满足时，应保留理论价格分析，比值字段为空并输出原因。

T6 要求优化结果同时携带运行元数据。捕获率计算前应确认：

- 输入文件、工作表和价格单位一致；
- 功率、额定/可用容量、DOD、效率和 `charging_cost` 一致；
- `Detail` 收益字段为包含 `charging_cost`、不含电网费和折扣的 `raw_objective_profit`；
- 优化结果日期与电价分析日期已匹配。

旧结果没有 `Run_Metadata` 时只能进行日期层面的展示和独立 T5 理论分析，不能自动判定收益可比性，也不能据此计算比值。T7 后新结果将 Detail 的 `Profit (RMB)` 标记为 `raw_objective_profit`，并显式记录其是否包含 charging_cost、电网使用费和收益折扣。

## 9. 核心假设

- 每行代表 1 小时，因此功率数值直接按 1 小时换算为电量；
- 电价单位为 RMB/kWh，功率为 kW，电量为 kWh；
- 充放电效率为常数；
- 最大充放电功率相同；
- 不考虑自放电、待机损耗、衰减、可用率和故障；
- 不考虑负荷或并网点约束；
- 模型拥有完整区间电价信息，属于事后理论最优或完美预测情景；
- CBC 返回的数值在求解容差范围内满足约束。

## 10. 方法局限与后续改进

建议依次完成：

1. 保持目标函数、日内盈利约束和 `Detail` 基础收益的有效充电价格与费用口径一致，并用回归测试防止漂移；
2. 进一步明确 `charging_cost` 是交易费用、循环成本还是最低套利价差；
3. 对所有策略补充一致的初末 SOC 政策测试；求解状态校验已实现；
4. 增加循环寿命成本、日循环次数和累计吞吐量约束；
5. 增加负荷、并网功率、变压器容量和市场交易规则；
6. 使用滚动窗口或情景优化处理预测误差；
7. 在现货模型稳定后扩展调频辅助服务联合优化；
8. 保持电价分析与储能优化结果对比为可选适配器，不让电价分析依赖优化器运行状态。

## 节点电价分析方法扩展（2026-09-16）

新模块的时间步长、单位、SOC 方程、现金流和证据边界见 `Node_Price_Analysis/WORK_PLAN.md`；字段门槛见 `Node_Price_Analysis/DATA_CONTRACT.md`。该设计待实现，不改变既有 T5 的计算结果。新时序搜索必须校验充放电顺序、功率和初末 SOC，旧排序窗口不能冒充时序可行收益。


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
