# Basic BESS Optimizer

本项目用于储能电能量现货套利测算与电价研究。现有 Python 工具提供 MILP 调度、收益汇总及小时电价分析；新增节点电价分析 Agent 工作规范，规划多节点、日前披露和非 MILP 时序套利研究。

## 功能与当前状态

| 功能 | 状态 |
| --- | --- |
| 单日独立、跨日启发式、全局连续 SOC 优化 | 已实现 |
| 购电成本、充电市场费用及含费用总成本分列 | 已实现 |
| 日/月/年度统计、小时分布、热力图数据、两小时价差 | 已实现，静态工作表报告 |
| 优化结果元数据与可选收益对账 | 已实现；比较须满足来源及参数校验 |
| 节点电价分析 Agent、字段契约与三阶段计划 | 已建立（NPA-00） |
| 八类披露适配、多节点原生粒度分析、时序套利、归因与预测 | 待开发（NPA-01～08） |

既有两小时机会指标不保证充放电顺序及 SOC 可行性，不是严格收益上界。节点分析 Agent 目前是仓库内工作规范，没有独立服务或新增命令行入口。

## 项目目录

```text
AGENTS.md                         项目开发规则和任务路由
SRC/                              现有优化与分析代码
  node_price_analysis/            新节点分析模块预留
TEST/                             自动化测试
  node_price_analysis/            新模块验收计划
Docs/                             需求、设计、方法及审查记录
  Roles/NodePriceAnalyst.md        节点电价分析 Agent 规范
  Node_Price_Analysis/             数据契约、计划和报告模板
DATA/                             用户原始输入，Agent 只读
OUTPUTS/                          派生数据、运行结果和报告
STATUS.md                         当前状态与验证记录
DECISION_LOG.md                   决策及口径变更记录
```

## 环境与现有工具运行

在项目根目录安装 Python 依赖：

```text
python -m pip install -r requirements.txt
```

MILP 需要 PuLP/CBC；电价 Excel 报告另需 Node.js 和工作区提供的 `@oai/artifact-tool`，该组件不由 requirements.txt 安装，可通过 `--node`、`--node-modules` 配置。中国法定节假日分类依赖固定版本 chinesecalendar；超出支持年份标记 UNSUPPORTED_YEAR。

运行优化并自动生成同次电价报告：

```text
python SRC/main.py --input "DATA/输入.xlsx" --sheet "Input" --strategy run_annual
```

策略可选 `run_annual`、`run_multi_annual`、`run_global_annual`。可通过 `--start-date`、`--end-date`、`--output-dir` 调整范围和输出；`--skip-price-analysis` 仅运行优化。输入工作表须满足既有读取接口，不能直接把新披露表交给该入口。

独立小时电价分析：

```text
python SRC/price_analysis_main.py --input "DATA/输入.xlsx" --sheet "Input"
```

可选 `--optimizer-result "OUTPUTS/optimizer.xlsx"` 读取已有优化结果。缺少 Run_Metadata 或关键元数据不一致时，保留独立分析但不计算对账比值。T5 只比较放电收入减购电及 charging_cost 的简单套利收益；独立充电价格差异须显式标识。

## 节点电价与披露文件如何准备

由用户放入 DATA，建议按区域和批次分开：

```text
DATA/节点电价分析/广东/2026-09/
  电价/日前节点电价.xlsx
  披露信息/统调负荷.xlsx
  披露信息/新能源出力.xlsx
  披露信息/区外联络线.xlsx
```

保留平台原始文件即可，不要求固定文件名。尽量提供同日期电价与披露，并说明单位、时间标签、字段含义及预测版本。套利测算另需电站功率、容量、效率和费用。DATA 不由 Agent 创建、搬迁或改写；派生数据存入 `OUTPUTS/node_price_analysis/<run_id>/`。

在本项目对话中直接输入：

> 请按 Docs/Roles/NodePriceAnalyst.md 工作，读取 DATA/节点电价分析/广东/2026-09/，先检查字段、单位、时间粒度、日期交集和区域口径，再列出可执行分析及待确认事项。目标为电价统计、节点对比、非 MILP 套利及披露驱动分析。

首次使用需结合真实文件完成 NPA-01 数据适配开发，再实现后续模块。字段改名或换序通常只更新映射；单位、粒度、版本或业务含义变化时更新数据契约、转换及必要测试。未知字段保留原值，不能自动猜测；没有日期交集时停止联合归因，仍可开展独立电价统计。

## 文档导航与后续计划

- [节点电价分析入口](Docs/Node_Price_Analysis/README.md) 与 [Agent 规范](Docs/Roles/NodePriceAnalyst.md)
- [三阶段实施计划](Docs/Node_Price_Analysis/WORK_PLAN.md) 与 [数据契约](Docs/Node_Price_Analysis/DATA_CONTRACT.md)
- [项目需求](Docs/Requirements.md)、[软件设计](Docs/Design.md)、[计算方法](Docs/Methodology.md)
- [需求追踪](Docs/Traceability_Matrix.md)、[当前状态](STATUS.md)、[决策记录](DECISION_LOG.md)

下一阶段优先完成八类 Excel 适配、数据质量检查、统计及非 MILP 时序套利；同日期和口径确认后再做驱动分析，最后开展滚动预测、结构情景及定价资源证据核验。旧版有效价差和汇总套利统计缺口继续独立追踪。

## 验证

```text
python -m unittest discover -s TEST -p test_optimizer_core.py -v
python -m unittest discover -s TEST -v
```

2026-09-16 目录及 Agent 规范变更后，核心回归16项通过。历史全量测试结论与环境限制见 STATUS；该核心结果不代表新的节点分析算法已通过验收。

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
