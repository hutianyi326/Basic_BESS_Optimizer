# Basic BESS Optimizer 软件设计

## 1. 设计目标

系统采用轻量级 Python 脚本结构，将参数配置、数据读取、优化求解、结果聚合和 Excel 导出串联为一个可重复执行的储能套利仿真流程。

当前设计优先保证：

- 模型逻辑集中、便于研究人员核对；
- 三种优化策略共享参数、数据和导出结构；
- 输入数据只读；
- 输出结果可直接用于 Excel 分析。

## 2. 当前模块结构

```text
SRC/
├── main.py                    # 参数配置与运行入口
└── Single_day_OPT_COST.py     # 数据处理、MILP、汇总与导出
```

### `main.py`

职责：

- 定义 `BESS_CONFIG`；
- 创建 `BessOptimizer`；
- 读取 Excel 输入；
- 调用 `run_annual`；
- 调用 `export_result`。

当前入口直接在模块顶层执行，导入 `main.py` 也会触发计算。后续建议封装为 `main()` 并增加 `if __name__ == "__main__":` 入口保护。

### `Single_day_OPT_COST.py`

职责：

- 合并默认参数和外部配置；
- 读取、清洗和排序输入数据；
- 构建并求解单日、跨日和全局 MILP；
- 将模型结果转换为统一的日度字典；
- 聚合月度、全周期指标；
- 生成格式化 Excel 结果文件。

## 3. 运行数据流

```mermaid
flowchart LR
    A["main.py / BESS_CONFIG"] --> B["BessOptimizer 初始化"]
    C["DATA Excel 输入"] --> D["read_file 读取与清洗"]
    B --> D
    D --> E{"选择运行策略"}
    E --> F["run_annual / 单日独立"]
    E --> G["run_multi_annual / 跨日启发式"]
    E --> H["run_global_annual / 全局优化"]
    F --> I["统一日度结果字典"]
    G --> I
    H --> I
    I --> J["export_result 聚合"]
    J --> K["OUTPUTS Excel 结果"]
```

当前 `main.py` 默认调用 `run_annual`。其他策略需要在入口代码中显式切换。

## 4. 配置设计

`BESS_CONFIG` 分为四组：

```python
{
    "system": {
        "p_max": 100000,
        "battery_hour": 4,
        "dod": 0.95,
        "eff_charge": 0.92,
        "eff_discharge": 0.92,
        "price_spread_threshold": 0.15,
        "charging_cost": 0.0,
    },
    "time_range": {
        "starting_date": None,
        "end_date": None,
    },
    "price": {
        "grid_usage_fee_rate": 0.0,
        "profit_discount_rate": 1.0,
    },
    "file": {
        "input_file": "...",
        "input_sheet": "Input-山西吕梁",
        "output_dir": "...",
    },
}
```

初始化器只自动读取 `system` 分组。日期、价格后处理参数和文件参数由 `main.py` 在调用相应方法时传入。

`max_cross_day_soc_ratio` 没有在当前 `main.py` 中配置，因此使用优化器默认值 0.8。

### 4.1 运行依赖

根据当前导入和输入输出实现，运行环境至少需要：

- Python 3；
- `pandas`、`numpy`；
- `pulp` 及可用的 CBC 求解器；
- `openpyxl`，用于读取 `.xlsx`；
- `xlsxwriter`，用于导出和格式化 `.xlsx`；
- `matplotlib`，当前由 `main.py` 导入但尚未实际使用。

项目现在通过根目录下的 `requirements.txt` 声明 Python 运行依赖。T4 报告生成器使用工作区提供的 Node.js `@oai/artifact-tool` 运行时，不写入项目依赖清单。

## 5. 核心类接口

| 方法 | 输入 | 输出 | 作用 |
| --- | --- | --- | --- |
| `BessOptimizer(config, **kwargs)` | 配置字典或参数 | 实例 | 初始化系统参数 |
| `read_file(file_path, sheet_name)` | Excel 路径、工作表 | 数据字典 | 读取、清洗、排序并记录日期范围 |
| `optimize_day(price, charge_price_seq)` | 24 点价格 | 单日结果字典 | 单日独立 MILP |
| `optimize_multi_day(...)` | 当日价、次日价、前日末 SOC | 单日结果字典 | 跨日启发式 MILP |
| `optimize_global(...)` | `24 × N` 点价格 | 全周期数组结果 | 连续全局 MILP |
| `run_annual(start_date, end_date)` | 日期范围 | 日度结果字典 | 逐日调用单日模型 |
| `run_multi_annual(start_date, end_date)` | 日期范围 | 日度结果字典 | 逐日调用跨日模型 |
| `run_global_annual(...)` | 日期范围、SOC 选项 | 日度结果字典 | 构建并拆分全局结果 |
| `export_result(...)` | 日度结果、输出路径、费率 | 输出文件路径 | 聚合并导出 Excel |

## 6. 内部数据结构

### 6.1 读取后的数据

`read_file` 将 DataFrame 转换为包含 NumPy 数组的字典：

```text
Date, Year, Load_month, Load_day, Load_hour,
Price_all, data_day_check, charging_price,
LP_times, day_actual
```

只有长度与记录数一致的数组参与统一过滤和排序。

`read_file` 同时兼容旧版至少 7 列位置格式和标准 3 列日期/小时/电价格式。标准 3 列格式自动从日期生成 `Load_month`、`Load_day`，并将价格来源记录为 C 列。

### 6.3 欧洲日前电价整理数据流

`SRC/nordic_price_processing.py` 读取 `DATA/Finland` 和 `DATA/Sweden` 下的年度源工作簿，解析区间起点，按本地日期/小时聚合，并将 EUR/MWh 转为 EUR/kWh。`SRC/build_nordic_price_inputs.mjs` 使用工作区表格工具分别导出芬兰和瑞典工作簿；每个工作簿包含小时主表、质量检查和说明三个工作表。`DATA` 保持只读，中间 JSON 和最终 Excel 均写入 `OUTPUTS`。

### 6.2 日度结果契约

三种年度运行方法均返回以顺序日编号为键的字典：

```python
{
    day_num: {
        "day_num": int,
        "date": "YYYY/MM/DD",
        "year": int,
        "month": int,
        "day": int,
        "profit": float,
        "income": float,
        "cost": float,
        "q_charge": float,
        "q_discharge": float,
        "daily_use_cycle": float,
        "soc_rate": np.ndarray,
        "soc_energy": np.ndarray,
    }
}
```

跨日策略还会在内部保留 `final_soc` 和 `cross_day_expectation`。导出器忽略不认识的附加字段，因此保持兼容。

## 7. 求解器设计

每个模型由以下组件构成：

- 连续变量：充电功率、放电功率、可用 SOC；
- 二元变量：充电状态、放电状态；
- 目标：最小化充电成本减放电收入；
- 约束：SOC 递推、SOC 范围、功率范围、充放电互斥、可选日内非负收益；
- 求解器：`PuLP.PULP_CBC_CMD(msg=0)`。

公式和收益口径详见 `Methodology.md`。

## 8. 输出设计

输出文件名结构为：

```text
YYYYMMDD_HHMMSS_<功率MW>_<容量MWh>_<输入工作表>.xlsx
```

导出工作簿包含：

| 工作表 | 内容 |
| --- | --- |
| `Summary_<MW>_<MWh>` | 全周期总计和月度汇总 |
| `月度循环次数` | 年月 × 日矩阵 |
| `月度充电量` | 年月 × 日矩阵 |
| `月度放电量` | 年月 × 日矩阵 |
| `月度充电成本` | 年月 × 日矩阵 |
| `月度放电收入` | 年月 × 日矩阵 |
| `月度利润` | 年月 × 日矩阵 |
| `Detail` | 每日指标和 24 小时 SOC 序列 |

输入文件位于 `DATA`，不得被修改。项目约定输出目录为 `OUTPUTS`；`project_config.py` 根据 `__file__` 解析项目根目录，入口参数和 `BESS_*` 环境变量可覆盖默认路径。

## 9. 异常处理

当前已实现：

- Excel 读取失败时抛出带上下文的 `RuntimeError`；
- 日期不可用、空时段、非整日全局序列时抛出 `ValueError`；
- 日期范围越界时自动裁剪；
- 不完整日和非法月份输出警告并跳过；
- 输出目录不存在时尝试创建；
- Excel 导出失败时打印错误和目标路径。

后续应补充：

- 参数范围统一校验；
- 求解状态非 `Optimal` 时停止结果计算；
- 结果字典结构校验；
- 日度、月度、总计之间的自动对账；
- 日志系统替代零散 `print`。

## 10. 当前设计风险

1. `BessOptimizer` 同时承担读取、建模、汇总和导出职责，后续扩展时会继续膨胀；
2. 单日、跨日、全局模型存在重复建模代码，修改公式时容易产生口径漂移；
3. T5 是固定两小时机会基准，不检查窗口时序、重叠、初末 SOC、多循环或跨日调度，不能解释为 MILP 严格理论上界；
4. 优化器已有独立充电价格 CBC 回归测试，但核心 SOC、跨日策略和完整汇总对账测试仍不足；
5. 初始电价分析需求中的年度趋势、小时变化矩阵/热力图、显式有效价差和图表尚未实现；
6. PuLP 4.0 将调整部分当前 API，升级前需处理现有弃用警告。

## 11. 建议的演进结构

当下一阶段开始增加多市场模型时，建议逐步拆分为：

```text
SRC/
├── main.py
├── config.py
├── data_loader.py
├── models/
│   ├── base.py
│   ├── daily.py
│   ├── rolling.py
│   └── global_model.py
├── reporting.py
└── validation.py
```

近期无需为了结构而重构；应先统一收益口径并建立最小测试集，再按新增市场功能逐步拆分。

## 12. 电价分析子系统设计（T1）

### 12.1 独立性原则

电价分析应作为独立流程实现，不导入、不调用 `BessOptimizer`，也不因优化器缺少依赖、未运行或结果文件不存在而失败。

建议新增：

```text
SRC/
├── price_analysis.py          # 电价清洗、统计和套利空间指标
└── price_analysis_main.py     # 电价分析入口和报告导出
```

电价分析可以复用相同的输入文件和配置，但不能复用会触发 MILP 求解的入口流程。

### 12.2 输入契约

默认输入为：

```text
文件：DATA/山西吕梁_Input.xlsx
工作表：Input-山西吕梁
日期列：A
小时列：D
价格列：G
```

价格来源必须可配置，并在报告的 `Run_Info` 中记录文件、工作表、价格列、单位和日期范围。只有每天包含 0～23 共 24 个小时的记录，才计算日度和两小时指标。

### 12.3 两小时指标接口

分析器应输出以下日度字段：

```text
daily_top2_avg_price
daily_bottom2_avg_price
daily_top2_hours
daily_bottom2_hours
daily_top2_spread
daily_consecutive_high_2h_avg_price
daily_consecutive_high_2h_start
daily_consecutive_high_2h_end
daily_consecutive_low_2h_avg_price
daily_consecutive_low_2h_start
daily_consecutive_low_2h_end
daily_consecutive_2h_spread
```

非连续指标从当天 24 个小时中选取最高和最低的两个不同小时；连续指标只计算 `0-1` 至 `22-23` 共 23 个窗口，不计算 `23-0`。两类价差均为两个平均价格之差，单位为 RMB/kWh。

### 12.4 可选优化结果适配器

优化模型比较不属于电价分析核心模块。建议使用可选适配器读取已有优化结果：

```text
price_analysis.py
    └── optional optimizer result adapter
```

适配器应先完成以下匹配检查：

- 输入价格来源是否一致；
- 日期范围是否一致；
- 单位是否一致；
- 储能功率、容量、效率和费用参数是否一致；
- 结果字段是否完整。

适配器状态定义为：

```text
NOT_CONFIGURED
NOT_FOUND
INVALID
NO_MATCH
AVAILABLE
PARTIAL
```

若状态不是 `AVAILABLE`，电价分析仍正常输出，优化收益和捕获率应为空或显示不可用原因，不得当作零收益。`NO_MATCH` 表示结果文件有效但没有日期匹配。

### 12.5 电价分析输出工作簿

建议输出至：

```text
OUTPUTS/Price_Analysis_<sheet>_<timestamp>.xlsx
```

工作表建议为：

| 工作表 | 内容 |
| --- | --- |
| `Run_Info` | 数据源、单位、日期范围和运行参数 |
| `Data_Quality` | 记录数、完整日、缺失和重复数据 |
| `Daily_Trend` | 日度价格和趋势指标 |
| `Monthly_Trend` | 月度统计和趋势 |
| `Hourly_Profile` | 0～23 点平均、最高、最低和波动 |
| `Hourly_Change` | 相邻小时变化 |
| `Arbitrage_Space` | 两类 2 小时价差和有效价差 |
| `Top_Opportunities` | 最高/最低窗口明细 |
| `Optimization_Comparison` | 可选优化结果对比和状态 |

### 12.6 T1 交付标准

T1 完成的标志是：

1. 两类 2 小时指标公式已写入 `Methodology.md`；
2. 连续窗口明确限制为 0-1 至 22-23；
3. 两类价差统一使用平均价格差；
4. 优化模型对比明确为可选输入；
5. 无优化结果时的状态和空值规则已定义；
6. 输出字段和工作表已定义；
7. Modeler、Researcher、Developer、Reviewer 的职责边界明确；
8. Manager 完成范围确认后，才能进入 T2 数据接口开发。

### 12.7 T2 已实现接口

T2 在 `SRC/price_analysis.py` 中提供以下数据结构：

```text
PriceDataset
├── data              # 标准化 DataFrame：date/hour/price
├── quality           # PriceQualitySummary
├── source_file
├── source_sheet
└── price_unit
```

主要接口为：

```python
load_price_data(
    file_path,
    sheet_name="Input-山西吕梁",
    date_column="日期",
    hour_column="时",
    price_column="执行电价",
    price_unit="RMB/kWh",
    start_date=None,
    end_date=None,
)
```

接口行为：

- 使用 `pandas.read_excel` 只读加载指定工作表；
- 支持列名或零基列号；
- 将日期、小时和价格转换为标准类型；
- 删除无效日期、无效小时和无效价格记录；
- 按闭区间应用可选日期范围；
- 按日期和小时检查缺失及重复；
- 只保留完整 24 小时且无重复小时的日期；
- 将所有清洗和排除信息写入 `PriceQualitySummary`；
- 不调用 `BessOptimizer`，不写回输入文件。

T2 测试位于 `TEST/test_price_analysis.py`，覆盖完整日保留、缺失小时、重复小时、无效值、日期筛选和零基列号字段映射。

### 12.8 T3 已实现分析接口

`price_analysis.py` 在 T2 标准化数据之上提供以下分析函数：

| 函数 | 返回结果 |
| --- | --- |
| `analyze_daily_trend` | 日期、日均价、最高价、最低价、价差和标准差 |
| `analyze_monthly_trend` | 年月、完整日数、样本数、均价、极值和波动 |
| `analyze_hourly_profile` | 0～23 点跨日平均价、极值和波动 |
| `analyze_hourly_change` | 每日 0-1 至 22-23 的相邻小时变化 |
| `analyze_arbitrage_space` | 非连续和连续 2 小时平均价差及窗口 |
| `analyze_price_dataset` | 一次性返回上述五类 DataFrame |

T3 的实现特征：

- 所有函数接收 `PriceDataset`，不重新读取输入文件；
- 所有函数只分析完整 24 小时日；
- 相邻小时变化不包含 23-0；
- 连续 2 小时套利窗口只包含 0-1 至 22-23；
- 并列价格使用价格优先、小时编号升序的稳定排序；
- 两类 2 小时价差均为平均价格之差；
- T3 只返回内存中的 DataFrame，报告导出由 T4 入口负责。

T3 测试共 7 项通过；真实输入数据生成 365 行日趋势、12 行月趋势、24 行小时画像、8395 行相邻小时变化和 365 行套利空间结果。

### 12.9 T4 已实现报告与可选对比接口

T4 将数据分析和 Excel 编排分为 Python 与 Node.js 两层：

| 文件 | 职责 |
| --- | --- |
| `SRC/price_analysis.py` | 优化结果读取、日期匹配、报告 JSON 载荷和导出调度 |
| `SRC/price_analysis_main.py` | 命令行参数、默认输入和输出路径 |
| `SRC/price_analysis_report.mjs` | 使用工作簿工具创建并格式化 Excel 工作表 |

报告在原有工作表基础上增加 `Annual_Trend`、`Hourly_Distribution`、`Hourly_Distribution_Stats`、`Price_Heatmap` 和 `Hourly_Change_Heatmap`。正常流程由 `main.py` 在 MILP 导出后直接传入返回路径；`price_analysis_main.py --optimizer-result` 只作为独立调试入口。

`Hourly_Distribution` 使用 Excel 表保存 `year_month`、月份、`day_type`、`day_group`、节日名称、日历状态和0～23点逐日价格，作为原始可审计数据源。`Hourly_Distribution_Stats` 预计算无歧义的年月/跨年月份、日期类别和小时组合，输出 `count/min/Q1/median/Q3/max`；统计表为权威结果。回退版本保留历史候选项和辅助数据区，但不创建多选控制器、动态图表或图表模式。`chinesecalendar` 负责调休识别，超出支持年份时写入 `UNSUPPORTED_YEAR`。

`Capture_Rate_Reconciliation` 保留两个 READY 状态、理论收益、MILP收益和参考比值等逐日数据及历史辅助数据区。独立充电价格在字段中显式标识；参考比值不得解释为严格捕获率或理论上界捕获率。回退版本不在该表内创建动态图表。

优化对比以 `Detail` 工作表的 `Date` 和 `Profit (RMB)` 为必要字段，其余收益、成本、充放电量和循环次数为可选字段。对比结果按分析日期左连接，缺失日期保留为空，并输出状态。由于当前两小时理论价差是 RMB/kWh，而优化结果收益是 RMB，T4 不直接计算捕获率，避免单位不一致造成误导。

### 12.10 T5 参数化收益对账接口

T5 在 T4 日期匹配结果之上提供参数化简单现货套利理论收益。接口应保留现有 `CaptureRateConfig` 和 `analyze_capture_rate` 的兼容入口，但内部参数模型和输出语义按本节更新。

理论收益换算为：

```text
usable_capacity_kwh = nominal_capacity_kwh × dod
E_charge = min(power_kw × 2, usable_capacity_kwh / charge_efficiency)
E_discharge = E_charge × charge_efficiency × discharge_efficiency
simple_spot_theoretical_profit
    = p_high × E_discharge - (p_low + charging_cost) × E_charge
simple_spot_arbitrage_ratio
    = optimizer_raw_objective_profit / simple_spot_theoretical_profit
```

`discharge_cost_per_kwh`、`grid_usage_fee_per_kwh` 和 `profit_discount` 不进入 T5 公式。兼容入口若暂时保留这些参数，应忽略并发出弃用说明，不得悄然影响结果。

`opportunity_metric` 支持：

| 参数值 | 高价/低价来源 |
| --- | --- |
| `daily_top2_spread` | 当日非连续最高/最低 2 小时平均价 |
| `daily_consecutive_2h_spread` | 当日连续最高/最低 2 小时窗口平均价 |

`Capture_Rate_Reconciliation` 工作表保留以兼容现有报告，展示逐日理论收益、优化收益、参考性比值、参数来源、独立充电价格标识和状态。首选字段为 `simple_spot_theoretical_profit`、`simple_spot_arbitrage_ratio` 和 `comparison_status`；现有 `theoretical_opportunity_profit`、`capture_rate` 和 `capture_rate_status` 作为兼容别名。没有优化收益、理论收益非正或关键元数据未通过时，比值为空；这些情况不影响其他电价分析工作表生成。

参数解析顺序为：

1. 有完整、自洽的 MILP `Run_Metadata`：使用元数据值，`parameter_source=MILP_METADATA`；
2. 无 MILP 结果：使用 100 MW/200 MWh、DOD 95%、双向单程效率各 92% 的默认值，`parameter_source=STANDALONE_DEFAULT`；用户显式覆盖时使用 `parameter_source=USER_CONFIG`；
3. 有 MILP 结果但元数据缺失或无效：仍按独立默认/用户配置生成 T5 理论收益，但禁止比值，且不得把默认值标为 MILP 参数。

### 12.11 T6 优化结果元数据与可比性检查

`BessOptimizer.export_result` 在原有汇总和 `Detail` 工作表之外写入 `Run_Metadata` 键值表。元数据使用稳定的 `Parameter`、`Value` 两列，避免改变既有 `Detail` 字段，兼容已有结果读取逻辑。

电价分析的 `load_optimizer_comparison` 在读取 `Detail` 后读取 `Run_Metadata`，并将元数据检查结果附加到 `OptimizerComparison`：

| 状态 | 含义 |
| --- | --- |
| `MATCHED` | 关键元数据完整、自洽，且可用于 T5 参数统一 |
| `MISMATCH` | 至少一个来源、单位、储能参数或收益语义不一致 |
| `MISSING` | 结果文件没有 `Run_Metadata` |
| `INVALID` | 元数据表结构无法解析 |
| `PRESENT` | 元数据存在，但当前没有可比较参数 |

日期匹配状态和元数据状态分开保存：日期仍可用于展示部分优化结果，但只有元数据状态为 `MATCHED` 时，T5 才允许计算比值。关键校验字段为数据源、价格单位、功率、额定/可用容量、DOD、效率、`charging_cost` 和 `raw_objective_profit` 收益语义。放电成本、电网费和收益折扣不进入 T5 校验。`price_mode=separate_charging_price` 只设置 `independent_charge_price_present=true`，不导致 `MISMATCH`；逐日状态使用 `READY_REFERENCE_DIFFERENT_CHARGE_PRICE`。

### 12.12 T7 优化器收益口径统一

三种优化路径通过 `calculate_profit_metrics` 统一计算结果字段：

```text
charge_price = 独立充电价格（存在时）或执行/放电电价
EnergyCost = Σ[charge_price × power_charge]
ChargingMarketFee = Σ[charging_cost × power_charge]
TotalCost = EnergyCost + ChargingMarketFee
Income = Σ[discharge_price × power_discharge]
Profit = Income - TotalCost
```

该函数由单日、跨日和全局日度拆分共同调用，避免同一参数在不同策略中产生不同收益口径。结果字典中的 `cost` 保留为含市场费用的 `TotalCost`，而 `energy_cost`、`charging_market_fee` 和 `total_cost` 分别提供拆分字段。`export_result` 的实际平均充电电价和月度价差只使用 `EnergyCost`，不会把市场费用伪装成电价；电网使用费和收益折扣仍只作用于月度/调整后汇总字段，原始 `Detail` 利润保持可审计的模型收益。

单日模型的非负收益约束必须调用或复用同一充电价格回退结果，不得直接使用执行电价替代已生效的独立充电价格。目标函数、非负收益约束和 `calculate_profit_metrics` 三处应使用同一 `effective_charge_price` 序列。

### 12.13 T8/T9 运行配置与求解状态

T8 将入口拆分为配置和运行两层：

| 文件 | 职责 |
| --- | --- |
| `SRC/project_config.py` | 解析项目根目录、默认 DATA/OUTPUTS 和环境变量覆盖 |
| `SRC/main.py` | 解析命令行、选择 run_annual/run_multi_annual/run_global_annual 并运行 |
| `requirements.txt` | 声明 Python 运行依赖 |

T9 由 `solve_and_validate` 统一调用 CBC，并由 `validate_solver_status` 要求状态为 `Optimal`。任何非 Optimal 状态会在变量读取前抛出 `RuntimeError`。实际 PuLP/CBC 烟雾测试使用 `TEST/test_optimizer_core.py`，未安装 PuLP 时自动跳过并保留明确原因。

### 12.14 初始需求与当前任务映射

初始 `T1`～`T9` 是开发任务，不作为稳定需求编号。2026-07-19 起使用 `REQ-PA-001`～`REQ-PA-009` 追踪原始范围，当前任务重排如下：

| 初始任务范围 | 当前实现位置 | 状态 |
| --- | --- | --- |
| T1 需求与指标 | 当前 T1 文档 | 完成 |
| T2 输入数据接口 | 当前 T2 `load_price_data` | 完成 |
| T3 数据质量 | 当前 T2 质量摘要 | 部分完成 |
| T4 日/月/年度趋势 | 当前 T3 趋势函数 | 完成；长区间不生成日度折线图 |
| T5 小时变化 | 当前 T3 小时画像、统计表和矩阵 | 完成；已输出五数统计和两类热力图数据 |
| T6 套利空间 | 当前 T3 套利函数和 T5 参数化收益 | 部分完成，缺显式有效价差和汇总统计 |
| T7 报告输出 | 当前 T4 报告生成器 | 完成静态 Excel 表格、热力图数据和收益对账输出 |
| T8 测试 | 分布于 T2～T7 和当前 T9 | 部分完成；图表、CBC和自动传递已覆盖，仍随显式有效价差缺口保留后续测试 |
| T9 审查与集成 | 状态文档和最终审查报告 | 完成；原三个 High 已关闭，本轮 CR-PA-004 最终复审无 High、Medium 或 Low 问题 |

当前 T5～T9 的参数化收益、元数据校验、收益口径统一、运行配置和求解保护属于扩展需求，不能用于替代上述初始需求。完整映射和验收状态见 `Traceability_Matrix.md`。

### 12.15 T5 对账设计边界

T5 只基于固定两小时高低价格窗口计算机会基准，不建立 SOC 决策变量，也不调用 MILP。该结果可能忽略低价与高价窗口顺序、窗口重叠、初末 SOC、多次循环和跨日调度，因此不是 MILP 最优收益的严格上界。

只有数据源、价格单位、额定容量、可用容量、DOD、效率、`charging_cost` 和收益语义通过检查，且元数据状态为 `MATCHED` 时，才允许自动计算对账比值。MILP 独立充电价格与 price analysis 低价窗口不一致时允许输出参考性比值，但必须显式标识。当前代码已满足这些条件并通过 Reviewer 复审；该比值仍只表示简单现货套利参考对账，不是严格理论上界捕获率。

### 12.16 已完成的 Developer 实现清单

1. 扩展 T5 参数结构：增加 `dod`、`nominal_capacity_kwh`、`usable_capacity_kwh` 和参数来源；默认值固定为 100000 kW、200000 kWh、0.95、0.92、0.92，独立分析未配置 `charging_cost` 时使用 0.0 并记录来源。
2. 新增单一参数解析函数：完整 MILP 元数据优先；无结果时使用默认值；结果存在但元数据不完整时只生成独立理论收益，不生成比值。
3. 将 T5 公式改为 `p_high × E_discharge - (p_low + charging_cost) × E_charge`；删除放电成本、电网费和折扣对 T5 的影响。
4. 验证 `usable_capacity_kwh ≈ nominal_capacity_kwh × dod`；所有容量统一为 kWh，功率统一为 kW，价格统一为 RMB/kWh。
5. 将自动比值门槛收紧为关键元数据 `MATCHED`、日期匹配、优化收益存在且理论收益大于 0；`NOT_CHECKED`、`PRESENT`、`MISSING`、`MISMATCH` 和 `INVALID` 均禁止比值。
6. 检测 `price_mode=separate_charging_price`，输出 `independent_charge_price_present=true`、价格源说明和 `READY_REFERENCE_DIFFERENT_CHARGE_PRICE`，但不阻止参考性比值。
7. 新增首选字段 `simple_spot_theoretical_profit`、`simple_spot_arbitrage_ratio`、`comparison_status`、`parameter_source`、`independent_charge_price_present` 和 `price_source_note`；旧字段作为同值兼容别名。
8. 修复单日 MILP：目标函数、非负收益约束和 `Detail` 收益统计统一使用 `effective_charge_price = independent_charge_price if valid else execution_price`。
9. 增加测试：默认参数应得到可用容量 190000 kWh、充电量 200000 kWh、放电量 169280 kWh；放电成本、电网费和折扣变化不得改变 T5 结果；完整元数据应覆盖默认参数；缺失/冲突元数据应阻止比值；独立充电价格应允许带标识的参考比值。
10. 增加 MILP 回归测试：独立充电价低于执行价、独立充电价高于执行价，以及独立充电价无效时回退执行价，三种情况下目标函数、非负收益约束和 `Detail` 必须一致。

以上 10 项已于 2026-07-19 完成，Reviewer 独立复跑完整测试 31 项并关闭原三个 High 问题。

## 节点电价分析独立工作区（2026-09-16）

新增 `SRC/node_price_analysis/`、`TEST/node_price_analysis/`、`Docs/Node_Price_Analysis/`。采用一个主 Agent 加六个确定性模块，规范见 `Roles/NodePriceAnalyst.md`。目前仅目录和设计准备，无新增运行入口；标准化中间数据与结果写入 `OUTPUTS/node_price_analysis/<run_id>/`，DATA 只读。旧小时级模块不直接承担96点时序调度。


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
