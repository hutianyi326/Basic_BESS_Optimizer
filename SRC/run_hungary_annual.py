"""使用 run_annual 对匈牙利小时 EUR/kWh 电价执行年度逐日 MILP。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from Single_day_OPT_COST import BessOptimizer


def build_config(input_path: Path, output_dir: Path, args: argparse.Namespace) -> dict:
    """构建匈牙利 MILP 的容量、价格单位和输出配置。"""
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
            "currency_code": "EUR",
            "price_unit": "EUR/kWh",
        },
        "file": {
            "input_file": str(input_path),
            "input_sheet": "Input-Hungary-DAM",
            "output_dir": str(output_dir),
        },
        "price": {
            "grid_usage_fee_rate": args.grid_usage_fee,
            "profit_discount": args.profit_discount,
        },
    }


def run_annual_model(config: dict, start_date: str | None, end_date: str | None) -> tuple[Path, dict]:
    """读取输入并明确调用 run_annual，导出 EUR 口径的结算结果。"""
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
        profit_discount=config["price"]["profit_discount"],
        input_sheet_name=config["file"]["input_sheet"],
        optimization_strategy="run_annual",
        run_metadata={
            "currency_code": "EUR",
            "price_unit": "EUR/kWh",
            "source_price_unit": "EUR/kWh",
            "price_limit": config["system"]["price_spread_threshold"],
            "nominal_power_mw": optimizer.p_max / 1000.0,
            "nominal_capacity_mwh": optimizer.p_max * optimizer.battery_hour / 1000.0,
        },
        currency_code="EUR",
        price_unit="EUR/kWh",
    )
    summary = {
        "result_path": str(output_path),
        "days": len(daily_result),
        "total_profit_eur": sum(float(row["profit"]) for row in daily_result.values()),
        "total_income_eur": sum(float(row["income"]) for row in daily_result.values()),
        "total_cost_eur": sum(float(row["cost"]) for row in daily_result.values()),
        "total_charge_kwh": sum(float(row["q_charge"]) for row in daily_result.values()),
        "total_discharge_kwh": sum(float(row["q_discharge"]) for row in daily_result.values()),
        "skipped_incomplete_days": int((pd.Timestamp(end_date) - pd.Timestamp(start_date)).days + 1 - len(daily_result)),
    }
    return Path(output_path), summary


def build_parser() -> argparse.ArgumentParser:
    """创建单个容量版本的年度运行参数解析器。"""
    parser = argparse.ArgumentParser(description="Run Hungary DAM annual BESS optimization")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--start-date", default="2024-01-01")
    parser.add_argument("--end-date", default="2026-07-27")
    parser.add_argument("--p-max", type=float, required=True)
    parser.add_argument("--battery-hour", type=float, required=True)
    parser.add_argument("--dod", type=float, default=0.95)
    parser.add_argument("--eff-charge", type=float, default=0.92)
    parser.add_argument("--eff-discharge", type=float, default=0.92)
    parser.add_argument("--charging-cost", type=float, default=0.0, help="实际充电附加成本，每kWh；计入收益扣减")
    parser.add_argument("--price-lim", type=float, default=0.01)
    parser.add_argument("--max-cross-day-soc-ratio", type=float, default=0.8)
    parser.add_argument("--grid-usage-fee", type=float, default=0.0)
    parser.add_argument("--profit-discount", type=float, default=1.0)
    return parser


def main() -> None:
    """解析参数、运行单个容量版本并输出机器可读摘要。"""
    args = build_parser().parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    config = build_config(args.input, args.output_dir, args)
    _, summary = run_annual_model(config, args.start_date, args.end_date)
    summary["config"] = config
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
