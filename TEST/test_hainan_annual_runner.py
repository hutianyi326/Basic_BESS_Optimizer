"""海南平和站年度运行脚本的参数和策略选择测试。"""

import argparse
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


SRC_DIR = Path(__file__).resolve().parents[1] / "SRC"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from run_hainan_annual import build_config, run_annual_model  # noqa: E402


class HainanAnnualRunnerTests(unittest.TestCase):
    """验证本次运行的参数映射和 run_annual 调用契约。"""

    def _args(self) -> argparse.Namespace:
        """构造一组与本次运行一致的测试参数。"""
        return argparse.Namespace(
            p_max=50000.0,
            battery_hour=4.0,
            dod=0.95,
            eff_charge=0.92,
            eff_discharge=0.92,
            price_lim=0.1,
            max_cross_day_soc_ratio=0.8,
            grid_usage_fee=0.0244,
            profit_discount=1.0,
        )

    def test_config_maps_50mw_200mwh_and_price_limit(self):
        """50 MW/200 MWh 与 0.1 元/kWh 阈值应进入模型配置。"""
        config = build_config(Path("input.xlsx"), "Input-海南平和站220kV", Path("output"), self._args())
        self.assertEqual(config["system"]["p_max"], 50000.0)
        self.assertEqual(config["system"]["battery_hour"], 4.0)
        self.assertEqual(config["system"]["price_spread_threshold"], 0.1)

    @patch("run_hainan_annual.BessOptimizer")
    def test_run_annual_model_calls_run_annual_only(self, optimizer_class):
        """年度运行必须调用 run_annual，不得调用全局优化方法。"""
        optimizer = optimizer_class.return_value
        optimizer.run_annual.return_value = {
            1: {"profit": 1.0, "income": 2.0, "cost": 1.0, "q_charge": 3.0, "q_discharge": 2.0}
        }
        optimizer.export_result.return_value = "output/result.xlsx"
        config = build_config(Path("input.xlsx"), "Input-海南平和站220kV", Path("output"), self._args())
        run_annual_model(config, "2026-01-01", "2026-01-01")
        optimizer.run_annual.assert_called_once_with(start_date="2026-01-01", end_date="2026-01-01")
        self.assertFalse(getattr(optimizer, "run_global_annual").called)


if __name__ == "__main__":
    unittest.main()
