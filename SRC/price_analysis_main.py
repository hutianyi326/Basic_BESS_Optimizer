"""电价分析 Excel 报告命令行入口。"""

from __future__ import annotations

import argparse
from datetime import datetime
import os
from pathlib import Path

from price_analysis import CaptureRateConfig, export_price_analysis_report, load_price_data


def build_parser() -> argparse.ArgumentParser:
    """创建电价分析报告的命令行参数解析器。"""

    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="生成小时电价趋势、变动和套利空间分析报告")
    parser.add_argument(
        "--input",
        default=project_root / "DATA" / "山西吕梁_Input.xlsx",
        type=Path,
        help="输入电价 Excel 文件路径",
    )
    parser.add_argument("--sheet", default="Input-山西吕梁", help="输入工作表名称")
    parser.add_argument("--output", type=Path, help="报告输出路径；缺省时写入 OUTPUTS")
    parser.add_argument("--optimizer-result", type=Path, help="可选储能优化结果 Excel 文件")
    parser.add_argument(
        "--opportunity-metric",
        choices=["daily_top2_spread", "daily_consecutive_2h_spread"],
        default="daily_consecutive_2h_spread",
        help="用于理论收益换算的两小时价差指标",
    )
    parser.add_argument("--power-kw", type=float, help="储能额定功率；缺省为 100000 kW")
    parser.add_argument("--capacity-kwh", type=float, help="储能额定容量；缺省为 200000 kWh")
    parser.add_argument("--usable-capacity-kwh", type=float, help="可用容量，必须等于额定容量乘 DOD")
    parser.add_argument("--dod", type=float, help="放电深度；缺省为 0.95")
    parser.add_argument("--charge-efficiency", type=float, help="单向充电效率；缺省为 0.92")
    parser.add_argument("--discharge-efficiency", type=float, help="单向放电效率；缺省为 0.92")
    parser.add_argument(
        "--charging-cost",
        "--charge-cost-per-kwh",
        dest="charging_cost",
        type=float,
        help="单位充电附加成本；缺省为 0 RMB/kWh",
    )
    parser.add_argument("--discharge-cost-per-kwh", type=float, default=0.0, help=argparse.SUPPRESS)
    parser.add_argument("--grid-usage-fee-per-kwh", type=float, default=0.0, help=argparse.SUPPRESS)
    parser.add_argument("--profit-discount", type=float, default=1.0, help=argparse.SUPPRESS)
    parser.add_argument("--node", default="node", help="Node.js 可执行文件路径")
    parser.add_argument(
        "--node-modules",
        default=os.environ.get("NODE_PATH"),
        help="包含 @oai/artifact-tool 的 Node.js node_modules 路径",
    )
    return parser


def main() -> int:
    """读取电价数据并生成分析报告。"""

    args = build_parser().parse_args()
    output = args.output
    if output is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output = args.input.resolve().parents[1] / "OUTPUTS" / f"Price_Analysis_{timestamp}.xlsx"

    dataset = load_price_data(args.input, sheet_name=args.sheet)
    capture_rate_config = None
    user_overrides = any(
        value is not None
        for value in (
            args.power_kw,
            args.capacity_kwh,
            args.usable_capacity_kwh,
            args.dod,
            args.charge_efficiency,
            args.discharge_efficiency,
            args.charging_cost,
        )
    )
    deprecated_overrides = (
        args.discharge_cost_per_kwh != 0
        or args.grid_usage_fee_per_kwh != 0
        or args.profit_discount != 1
    )
    if user_overrides or deprecated_overrides or args.opportunity_metric != "daily_consecutive_2h_spread":
        capture_rate_config = CaptureRateConfig(
            power_kw=args.power_kw,
            capacity_kwh=args.capacity_kwh,
            usable_capacity_kwh=args.usable_capacity_kwh,
            dod=args.dod,
            opportunity_metric=args.opportunity_metric,
            charge_efficiency=args.charge_efficiency,
            discharge_efficiency=args.discharge_efficiency,
            charging_cost=args.charging_cost,
            discharge_cost_per_kwh=args.discharge_cost_per_kwh,
            grid_usage_fee_per_kwh=args.grid_usage_fee_per_kwh,
            profit_discount=args.profit_discount,
        )
    report = export_price_analysis_report(
        dataset,
        output,
        optimizer_result_path=args.optimizer_result,
        capture_rate_config=capture_rate_config,
        node_executable=args.node,
        node_modules_path=args.node_modules,
    )
    comparison_status = "NOT_CONFIGURED" if args.optimizer_result is None else "CONFIGURED"
    print(f"报告已生成: {report}")
    print(f"分析日期: {dataset.quality.min_date} 至 {dataset.quality.max_date}")
    print(f"优化结果对比: {comparison_status}")
    print("T5 简单现货理论收益: ENABLED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
