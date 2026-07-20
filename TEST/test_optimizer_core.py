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
