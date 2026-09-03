"""T8/T9 项目配置和求解状态测试。"""

import importlib.util
import os
import sys
import types
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch


SRC_DIR = Path(__file__).resolve().parents[1] / "SRC"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from project_config import build_bess_config, get_project_root  # noqa: E402


HAS_PULP = importlib.util.find_spec("pulp") is not None
if not HAS_PULP:
    sys.modules.setdefault("pulp", types.ModuleType("pulp"))


class ProjectConfigTests(unittest.TestCase):
    """验证 T8 默认路径和环境变量覆盖。"""

    def test_defaults_use_project_relative_directories(self):
        """默认输入和输出路径应位于当前项目根目录。"""

        config = build_bess_config()
        root = get_project_root()

        self.assertEqual(Path(config["file"]["input_file"]), root / "DATA" / "山西吕梁_Input.xlsx")
        self.assertEqual(Path(config["file"]["output_dir"]), root / "OUTPUTS")

    def test_environment_variables_override_paths(self):
        """环境变量应能覆盖输入文件、工作表和输出目录。"""

        with patch.dict(
            os.environ,
            {
                "BESS_INPUT_FILE": "custom/input.xlsx",
                "BESS_INPUT_SHEET": "CustomSheet",
                "BESS_OUTPUT_DIR": "custom/output",
            },
            clear=False,
        ):
            config = build_bess_config()

        self.assertEqual(Path(config["file"]["input_file"]), Path("custom/input.xlsx"))
        self.assertEqual(config["file"]["input_sheet"], "CustomSheet")
        self.assertEqual(Path(config["file"]["output_dir"]), Path("custom/output"))

    def test_optimizer_output_path_uses_configured_directory(self):
        """优化结果必须写入配置目录本身，不能误写到该目录的上一级。"""

        from Single_day_OPT_COST import resolve_output_file_path

        with tempfile.TemporaryDirectory() as temp_dir:
            configured_dir = Path(temp_dir) / "nested-output"
            resolved = Path(resolve_output_file_path(configured_dir, "result.xlsx"))

            self.assertEqual(resolved, configured_dir.resolve() / "result.xlsx")
            self.assertTrue(configured_dir.exists())


class InputFormatTests(unittest.TestCase):
    """验证标准三列日期、小时、电价输入可以直接进入优化器。"""

    @patch("Single_day_OPT_COST.pd.read_excel")
    def test_three_column_price_sheet_is_normalized(self, read_excel):
        """三列输入应自动补齐月份和日期字段，并使用 C 列电价。"""

        import pandas as pd
        from Single_day_OPT_COST import BessOptimizer

        dates = pd.date_range("2026-01-01", periods=24, freq="h")
        read_excel.return_value = pd.DataFrame(
            {
                "日期": dates.normalize(),
                "小时": dates.hour,
                "小时平均电价（元/千瓦时）": [0.2] * 24,
            }
        )
        optimizer = BessOptimizer({"system": {"p_max": 100, "battery_hour": 4}})
        data = optimizer.read_file("input.xlsx", "Sheet2")

        self.assertEqual(len(data["Date"]), 24)
        self.assertEqual(data["Load_month"][0], 1)
        self.assertEqual(data["Load_day"][0], 1)
        self.assertEqual(data["Load_hour"][23], 23)
        self.assertAlmostEqual(float(data["Price_all"][0]), 0.2)
        self.assertEqual(optimizer.last_price_column, "C")

    @patch("Single_day_OPT_COST.pd.read_excel")
    def test_legacy_input_with_numpy_charge_price_is_normalized(self, read_excel):
        """旧版多列输入的可选充电价格列应兼容 NumPy 数组返回值。"""

        import pandas as pd
        from Single_day_OPT_COST import BessOptimizer

        dates = pd.date_range("2026-01-01", periods=24, freq="h")
        read_excel.return_value = pd.DataFrame(
            {
                0: dates,
                1: [1] * 24,
                2: [1] * 24,
                3: list(range(24)),
                4: [100] * 24,
                5: [1] * 24,
                6: [0.2] * 24,
                7: [1000] * 24,
                8: [1000] * 24,
                9: [1] * 24,
                10: [0.1] * 24,
            }
        )
        optimizer = BessOptimizer({"system": {"p_max": 100, "battery_hour": 4}})
        data = optimizer.read_file("input.xlsx", "Input")

        self.assertEqual(len(data["charging_price"]), 24)
        self.assertAlmostEqual(float(data["charging_price"][0]), 0.1)
        self.assertEqual(optimizer.last_price_column, "G")


class SolverStatusTests(unittest.TestCase):
    """验证 T9 的求解状态保护。"""

    def test_optimal_status_is_accepted(self):
        """Optimal 状态应正常返回。"""

        from Single_day_OPT_COST import validate_solver_status

        self.assertEqual(validate_solver_status("Optimal", "测试模型"), "Optimal")

    def test_non_optimal_status_raises(self):
        """非 Optimal 状态应阻止读取结果。"""

        from Single_day_OPT_COST import validate_solver_status

        with self.assertRaisesRegex(RuntimeError, "Infeasible"):
            validate_solver_status("Infeasible", "测试模型")


class CostMetricTests(unittest.TestCase):
    """验证实际购电成本与充电市场费用的拆分口径。"""

    def test_charge_cost_components_do_not_mix_market_fee_into_energy_price(self):
        """实际购电成本应只使用电价，市场费用单独计入含费用总成本。"""

        import numpy as np
        from Single_day_OPT_COST import calculate_profit_metrics

        metrics = calculate_profit_metrics(
            price=np.array([0.0, 0.5]),
            power_charge=np.array([10.0, 0.0]),
            power_discharge=np.array([0.0, 8.0]),
            charging_cost=0.2,
        )

        self.assertAlmostEqual(metrics["energy_cost"], 0.0)
        self.assertAlmostEqual(metrics["charging_market_fee"], 2.0)
        self.assertAlmostEqual(metrics["total_cost"], 2.0)
        self.assertAlmostEqual(metrics["cost"], metrics["total_cost"])
        self.assertAlmostEqual(metrics["profit"], 2.0)

    def test_export_reports_raw_average_charge_price(self):
        """月度导出应将实际购电成本用于平均充电电价。"""

        import numpy as np
        import pandas as pd
        from Single_day_OPT_COST import BessOptimizer

        optimizer = BessOptimizer(
            {
                "system": {
                    "p_max": 10,
                    "battery_hour": 2,
                    "charging_cost": 0.2,
                }
            }
        )
        optimizer.data = {"Price_all": np.array([0.0])}
        optimizer.last_input_sheet_name = "Test"
        result = {
            1: {
                "year": 2026,
                "month": 1,
                "day": 1,
                "date": "2026/01/01",
                "profit": 2.0,
                "income": 4.0,
                "cost": 2.0,
                "energy_cost": 0.0,
                "charging_market_fee": 2.0,
                "total_cost": 2.0,
                "q_charge": 10.0,
                "q_discharge": 8.0,
                "daily_use_cycle": 1.0,
                "soc_rate": np.zeros(1),
                "soc_energy": np.zeros(1),
            }
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = optimizer.export_result(
                result,
                temp_dir,
                grid_usage_fee=0.0,
                profit_discount=1.0,
                input_sheet_name="Test",
            )
            with pd.ExcelFile(output_path) as workbook:
                summary_sheet = workbook.sheet_names[0]
            monthly = pd.read_excel(output_path, sheet_name=summary_sheet, skiprows=5)

        self.assertAlmostEqual(monthly.loc[0, "Monthly Charge Cost (RMB)"], 0.0)
        self.assertAlmostEqual(monthly.loc[0, "Monthly Charging Market Fee (RMB)"], 2.0)
        self.assertAlmostEqual(monthly.loc[0, "Monthly Total Charging Cost (RMB)"], 2.0)
        self.assertAlmostEqual(monthly.loc[0, "Monthly Average Charging Price (RMB/kWh)"], 0.0)


@unittest.skipUnless(
    HAS_PULP,
    "当前环境未安装 PuLP，跳过需要实际求解器的 T9 烟雾测试",
)
class OptimizerSmokeTests(unittest.TestCase):
    """在安装 PuLP 时运行单日模型最小烟雾测试。"""

    def _build_optimizer(self):
        """创建效率为 1 的小型储能模型，使充电价格口径便于精确核算。"""

        from Single_day_OPT_COST import BessOptimizer

        return BessOptimizer(
            {
                "system": {
                    "p_max": 10,
                    "battery_hour": 2,
                    "dod": 1.0,
                    "eff_charge": 1.0,
                    "eff_discharge": 1.0,
                    "charging_cost": 0.1,
                }
            }
        )

    def _assert_result_uses_charge_price(self, result, execution_price, expected_charge_price, used):
        """由实际调度重建 Cost/Profit，验证 Detail 使用指定有效充电价格。"""

        import numpy as np

        power_out = np.asarray(result["power_out"], dtype=float)
        charge = np.clip(-power_out, 0.0, None)
        discharge = np.clip(power_out, 0.0, None)
        effective_price = np.asarray(expected_charge_price, dtype=float)
        expected_cost = float(np.sum((effective_price + 0.1) * charge))
        expected_income = float(np.sum(np.asarray(execution_price, dtype=float) * discharge))

        self.assertEqual(result["exit_status"], "Optimal")
        self.assertEqual(result["independent_charge_price_used"], used)
        np.testing.assert_allclose(result["effective_charge_price"], effective_price)
        self.assertAlmostEqual(result["cost"], expected_cost, places=6)
        expected_energy_cost = float(np.sum(effective_price * charge))
        expected_market_fee = 0.1 * float(np.sum(charge))
        self.assertAlmostEqual(result["energy_cost"], expected_energy_cost, places=6)
        self.assertAlmostEqual(result["charging_market_fee"], expected_market_fee, places=6)
        self.assertAlmostEqual(result["total_cost"], expected_cost, places=6)
        self.assertAlmostEqual(result["income"], expected_income, places=6)
        self.assertAlmostEqual(result["profit"], expected_income - expected_cost, places=6)
        self.assertGreaterEqual(result["profit"], -1e-7)

    def test_single_day_solver_returns_optimal(self):
        """最小单日价格序列应返回 Optimal 和完整结果字段。"""

        import numpy as np
        from Single_day_OPT_COST import BessOptimizer

        optimizer = BessOptimizer(
            {
                "system": {
                    "p_max": 10,
                    "battery_hour": 2,
                    "dod": 0.9,
                    "eff_charge": 0.9,
                    "eff_discharge": 0.9,
                    "charging_cost": 0.1,
                }
            }
        )
        result = optimizer.optimize_day(np.array([1.0] * 12 + [3.0] * 12))

        self.assertEqual(result["exit_status"], "Optimal")
        self.assertEqual(len(result["power_out"]), 24)
        self.assertAlmostEqual(result["profit"], result["income"] - result["cost"])

    def test_lower_independent_charge_price_changes_profit_consistently(self):
        """独立充电价低于执行价时应生效，并提高同一价型下的套利收益。"""

        import numpy as np

        optimizer = self._build_optimizer()
        execution_price = np.array([2.0] * 12 + [8.0] * 12)
        # 低价时段仅小幅下调，叠加 charging_cost 后仍不形成同价段内额外循环。
        independent_price = np.array([1.95] * 12 + [8.0] * 12)
        baseline = optimizer.optimize_day(execution_price)
        result = optimizer.optimize_day(execution_price, independent_price)

        self._assert_result_uses_charge_price(result, execution_price, independent_price, True)
        self.assertGreater(result["q_charge"], 0.0)
        self.assertLess(result["cost"], baseline["cost"])
        self.assertGreater(result["profit"], baseline["profit"])

    def test_higher_independent_charge_price_changes_profit_consistently(self):
        """独立充电价高于执行价时应生效，并降低同一价型下的套利收益。"""

        import numpy as np

        optimizer = self._build_optimizer()
        execution_price = np.array([2.0] * 12 + [8.0] * 12)
        independent_price = np.array([3.0] * 12 + [9.0] * 12)
        baseline = optimizer.optimize_day(execution_price)
        result = optimizer.optimize_day(execution_price, independent_price)

        self._assert_result_uses_charge_price(result, execution_price, independent_price, True)
        self.assertGreater(result["q_charge"], 0.0)
        self.assertGreater(result["cost"], baseline["cost"])
        self.assertLess(result["profit"], baseline["profit"])

    def test_profit_constraint_uses_independent_charge_price(self):
        """独立低充电价应形成正收益；若盈利约束误用执行价，本场景会被迫零调度。"""

        import numpy as np

        optimizer = self._build_optimizer()
        execution_price = np.full(24, 10.0)
        independent_price = np.full(24, 1.0)
        result = optimizer.optimize_day(execution_price, independent_price)

        self._assert_result_uses_charge_price(result, execution_price, independent_price, True)
        self.assertGreater(result["q_charge"], 0.0)
        self.assertGreater(result["q_discharge"], 0.0)
        self.assertGreater(result["profit"], 1000.0)

    def test_all_zero_independent_charge_price_falls_back_for_optimize_day(self):
        """全零独立充电价应整体回退执行价，调度和收益应与未传入时一致。"""

        import numpy as np

        optimizer = self._build_optimizer()
        execution_price = np.array([2.0] * 12 + [8.0] * 12)
        baseline = optimizer.optimize_day(execution_price)
        result = optimizer.optimize_day(execution_price, np.zeros(24))

        self._assert_result_uses_charge_price(result, execution_price, execution_price, False)
        np.testing.assert_allclose(result["power_out"], baseline["power_out"], atol=1e-7)
        self.assertAlmostEqual(result["cost"], baseline["cost"], places=6)
        self.assertAlmostEqual(result["profit"], baseline["profit"], places=6)

    def test_nan_independent_charge_price_falls_back_for_optimize_day(self):
        """任一 NaN 应触发整段回退执行价，不能把缺失价格当作零价格。"""

        import numpy as np

        optimizer = self._build_optimizer()
        execution_price = np.array([2.0] * 12 + [8.0] * 12)
        invalid_price = execution_price - 1.0
        invalid_price[5] = np.nan
        baseline = optimizer.optimize_day(execution_price)
        result = optimizer.optimize_day(execution_price, invalid_price)

        self._assert_result_uses_charge_price(result, execution_price, execution_price, False)
        np.testing.assert_allclose(result["power_out"], baseline["power_out"], atol=1e-7)
        self.assertAlmostEqual(result["cost"], baseline["cost"], places=6)
        self.assertAlmostEqual(result["profit"], baseline["profit"], places=6)

    def test_wrong_length_independent_charge_price_falls_back_for_optimize_day(self):
        """长度不是 24 的独立充电价应整体回退执行价。"""

        import numpy as np

        optimizer = self._build_optimizer()
        execution_price = np.array([2.0] * 12 + [8.0] * 12)
        baseline = optimizer.optimize_day(execution_price)
        result = optimizer.optimize_day(execution_price, np.ones(23))

        self._assert_result_uses_charge_price(result, execution_price, execution_price, False)
        np.testing.assert_allclose(result["power_out"], baseline["power_out"], atol=1e-7)
        self.assertAlmostEqual(result["cost"], baseline["cost"], places=6)
        self.assertAlmostEqual(result["profit"], baseline["profit"], places=6)
