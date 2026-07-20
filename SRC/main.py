"""储能优化命令行入口。"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Optional

from project_config import build_bess_config


BESS_CONFIG = build_bess_config()


def build_parser() -> argparse.ArgumentParser:
    """创建储能优化入口的命令行参数解析器。"""

    parser = argparse.ArgumentParser(description="运行 Basic BESS Optimizer")
    parser.add_argument("--input", type=Path, help="输入电价 Excel 文件；默认使用 DATA 配置")
    parser.add_argument("--sheet", help="输入工作表；默认使用配置值")
    parser.add_argument("--output-dir", type=Path, help="输出目录；默认使用 OUTPUTS")
    parser.add_argument("--start-date", help="优化开始日期，缺省使用全部数据")
    parser.add_argument("--end-date", help="优化结束日期，缺省使用全部数据")
    parser.add_argument(
        "--skip-price-analysis",
        action="store_true",
        help="仅运行储能优化，不生成电价分析报告",
    )
    parser.add_argument(
        "--price-analysis-output",
        type=Path,
        help="电价分析报告路径；缺省时写入与本次优化结果同目录",
    )
    parser.add_argument("--node", default="node", help="生成电价分析 Excel 使用的 Node.js 可执行文件")
    parser.add_argument(
        "--node-modules",
        default=os.environ.get("NODE_PATH"),
        help="包含 @oai/artifact-tool 的 node_modules 路径",
    )
    parser.add_argument(
        "--strategy",
        choices=["run_annual", "run_multi_annual", "run_global_annual"],
        default="run_annual",
        help="优化策略，默认 run_annual",
    )
    return parser


def run_optimizer(config: dict, strategy: str = "run_annual") -> str:
    """按配置运行指定策略并导出结果，非 Optimal 求解状态会直接抛出错误。"""

    try:
        from Single_day_OPT_COST import BessOptimizer
    except ImportError as exc:
        raise RuntimeError("运行优化器需要安装 requirements.txt 中的 PuLP 及 CBC 依赖") from exc

    optimizer = BessOptimizer(config)
    input_file = config["file"]["input_file"]
    input_sheet = config["file"]["input_sheet"]
    optimizer.read_file(file_path=input_file, sheet_name=input_sheet)
    start_date = config["time_range"]["starting_date"]
    end_date = config["time_range"]["end_date"]

    if strategy == "run_annual":
        result = optimizer.run_annual(start_date=start_date, end_date=end_date)
    elif strategy == "run_multi_annual":
        result = optimizer.run_multi_annual(start_date=start_date, end_date=end_date)
    elif strategy == "run_global_annual":
        result = optimizer.run_global_annual(start_date=start_date, end_date=end_date)
    else:
        raise ValueError(f"不支持的优化策略: {strategy}")

    return optimizer.export_result(
        result=result,
        file_path=config["file"]["output_dir"],
        grid_usage_fee=config["price"]["grid_usage_fee_rate"],
        profit_discount=config["price"]["profit_discount_rate"],
        input_sheet_name=input_sheet,
        optimization_strategy=strategy,
    )


def run_price_analysis(
    config: dict,
    optimizer_result_path: str,
    output_path: Optional[Path] = None,
    node_executable: str = "node",
    node_modules_path: Optional[str] = None,
) -> Path:
    """读取同一输入数据，并将本次 MILP 结果路径自动传给电价分析。"""

    from price_analysis import export_price_analysis_report, load_price_data

    optimizer_output = Path(optimizer_result_path)
    report_output = output_path or optimizer_output.with_name(
        f"Price_Analysis_{optimizer_output.stem}.xlsx"
    )
    dataset = load_price_data(
        config["file"]["input_file"],
        sheet_name=config["file"]["input_sheet"],
        start_date=config["time_range"]["starting_date"],
        end_date=config["time_range"]["end_date"],
    )
    return export_price_analysis_report(
        dataset,
        report_output,
        optimizer_result_path=optimizer_output,
        node_executable=node_executable,
        node_modules_path=node_modules_path,
    )


def main(argv: Optional[list[str]] = None) -> int:
    """解析路径和策略参数，运行储能优化并返回进程状态码。"""

    args = build_parser().parse_args(argv)
    config = build_bess_config(
        input_file=args.input,
        input_sheet=args.sheet,
        output_dir=args.output_dir,
    )
    if args.start_date is not None:
        config["time_range"]["starting_date"] = args.start_date
    if args.end_date is not None:
        config["time_range"]["end_date"] = args.end_date
    output_path = run_optimizer(config, strategy=args.strategy)
    print(f"优化结果已生成: {output_path}")
    if not args.skip_price_analysis:
        analysis_output = run_price_analysis(
            config,
            output_path,
            output_path=args.price_analysis_output,
            node_executable=args.node,
            node_modules_path=args.node_modules,
        )
        print(f"电价分析报告已生成: {analysis_output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
