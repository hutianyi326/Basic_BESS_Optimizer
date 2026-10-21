"""使用 run_annual 对海南平和站 220 千伏小时电价执行年度独立日优化。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from Single_day_OPT_COST import BessOptimizer


def build_config(input_path: Path, sheet_name: str, output_dir: Path, args: argparse.Namespace) -> dict:
    """构建本次运行的储能、价格和输出配置。"""
    return {
        "system": {
            "p_max": args.p_max,
            "battery_hour": args.battery_hour,
            "dod": args.dod,
            "eff_charge": args.eff_charge,
            "eff_discharge": args.eff_discharge,
            "price_spread_threshold": args.price_lim,
            "charging_cost": getattr(args, "charging_cost", 0.0),
            "max_cross_day_soc_ratio": args.max_cross_day_soc_ratio,
        },
        "file": {
            "input_file": str(input_path),
            "input_sheet": sheet_name,
            "output_dir": str(output_dir),
        },
        "price": {
            "grid_usage_fee_rate": args.grid_usage_fee,
            "profit_discount_rate": args.profit_discount,
        },
    }


def run_annual_model(config: dict, start_date: str | None, end_date: str | None) -> tuple[Path, dict]:
    """读取输入、明确调用 run_annual，并导出结算结果。"""
    optimizer = BessOptimizer(config)
    optimizer.read_file(
        file_path=config["file"]["input_file"],
        sheet_name=config["file"]["input_sheet"],
    )
    daily_result = optimizer.run_annual(start_date=start_date, end_date=end_date)
    output_path = optimizer.export_result(
        result=daily_result,
        file_path=config["file"]["output_dir"],
        grid_usage_fee=config["price"]["grid_usage_fee_rate"],
        profit_discount=config["price"]["profit_discount_rate"],
        input_sheet_name=config["file"]["input_sheet"],
        optimization_strategy="run_annual",
    )
    summary = {
        "result_path": str(output_path),
        "days": len(daily_result),
        "total_profit_rmb": sum(float(row["profit"]) for row in daily_result.values()),
        "total_income_rmb": sum(float(row["income"]) for row in daily_result.values()),
        "total_cost_rmb": sum(float(row["cost"]) for row in daily_result.values()),
        "total_charge_kwh": sum(float(row["q_charge"]) for row in daily_result.values()),
        "total_discharge_kwh": sum(float(row["q_discharge"]) for row in daily_result.values()),
    }
    return Path(output_path), summary


def build_parser() -> argparse.ArgumentParser:
    """创建年度运行参数解析器。"""
    parser = argparse.ArgumentParser(description="Run Hainan Pinghe 220kV annual BESS optimization")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--sheet", default="Input-海南平和站220kV")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--start-date", default="2026-01-01")
    parser.add_argument("--end-date", default="2026-07-22")
    parser.add_argument("--p-max", type=float, default=50000.0)
    parser.add_argument("--battery-hour", type=float, default=4.0)
    parser.add_argument("--dod", type=float, default=0.95)
    parser.add_argument("--eff-charge", type=float, default=0.92)
    parser.add_argument("--eff-discharge", type=float, default=0.92)
    parser.add_argument("--charging-cost", type=float, default=0.0, help="实际充电附加成本，每kWh；计入收益扣减")
    parser.add_argument("--price-lim", type=float, default=0.15)
    parser.add_argument("--max-cross-day-soc-ratio", type=float, default=0.8)
    parser.add_argument("--grid-usage-fee", type=float, default=0.0)
    parser.add_argument("--profit-discount", type=float, default=1.0)
    return parser


def main() -> None:
    """解析参数、运行年度模型并输出机器可读摘要。"""
    args = build_parser().parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    config = build_config(args.input, args.sheet, args.output_dir, args)
    _, summary = run_annual_model(config, args.start_date, args.end_date)
    summary["config"] = config
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
