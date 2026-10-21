"""项目级路径和储能优化默认配置。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Union


def get_project_root() -> Path:
    """返回项目根目录，不依赖运行命令时的当前工作目录。"""

    return Path(__file__).resolve().parents[1]


def _environment_or_default(name: str, default: Union[str, Path]) -> str:
    """读取环境变量，未设置时返回指定默认路径或值。"""

    return os.environ.get(name, str(default))


def build_bess_config(
    input_file: Optional[Union[str, Path]] = None,
    input_sheet: Optional[str] = None,
    output_dir: Optional[Union[str, Path]] = None,
) -> dict:
    """构建使用项目相对目录的 BESS 配置，并允许环境变量或参数覆盖路径。"""

    root = get_project_root()
    default_input = root / "DATA" / "山西吕梁_Input.xlsx"
    default_output = root / "OUTPUTS"
    resolved_input = input_file or _environment_or_default("BESS_INPUT_FILE", default_input)
    resolved_sheet = input_sheet or _environment_or_default("BESS_INPUT_SHEET", "Input-山西吕梁")
    resolved_output = output_dir or _environment_or_default("BESS_OUTPUT_DIR", default_output)
    return {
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
            "starting_date": os.environ.get("BESS_START_DATE"),
            "end_date": os.environ.get("BESS_END_DATE"),
        },
        "price": {
            "grid_usage_fee_rate": 0.0,
            "profit_discount_rate": 1.0,
        },
        "file": {
            "input_file": str(Path(resolved_input).expanduser()),
            "input_sheet": resolved_sheet,
            "output_dir": str(Path(resolved_output).expanduser()),
        },
    }
