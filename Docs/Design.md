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
        "charging_cost": 0.15,
    },
    "time_range": {
        "starting_date": None,
        "end_date": None,
    },
    "price": {
        "grid_usage_fee_rate": 0.0244,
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

项目当前没有依赖清单。建议后续增加 `requirements.txt` 或 `pyproject.toml`，并固定经过验证的主要依赖版本。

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

输入文件位于 `DATA`，不得被修改。项目约定输出目录为 `OUTPUTS`；当前 `main.py` 中配置为 `OUTPUT`，后续应统一。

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

1. 输入输出使用绝对 Windows 路径，无法直接跨机器运行；
2. 入口脚本含未使用的 `pandas`、`numpy`、`pulp`、`matplotlib` 和 `os` 导入；
3. `main.py` 顶层执行，不利于测试和复用；
4. `BessOptimizer` 同时承担读取、建模、汇总和导出职责，后续扩展时会继续膨胀；
5. 单日、跨日、全局模型存在重复建模代码，修改公式时容易产生口径漂移；
6. 当前日度 `profit` 与优化目标、独立充电价格和附加成本的口径未完全统一；
7. 尚无自动化测试保护核心约束和汇总结果。
8. 尚无依赖清单，新的运行环境无法直接复现已验证的软件组合。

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
