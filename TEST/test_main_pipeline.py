"""验证 MILP 完成后自动把本次结果传给电价分析。"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SRC_DIR = Path(__file__).resolve().parents[1] / "SRC"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import main as optimizer_main  # noqa: E402


class MainPipelineTests(unittest.TestCase):
    """验证默认自动串联及显式跳过行为。"""

    @patch("main.run_price_analysis")
    @patch("main.run_optimizer", return_value="OUTPUTS/optimizer-result.xlsx")
    def test_main_runs_price_analysis_with_current_optimizer_result(self, run_optimizer, run_analysis):
        """默认运行必须直接传递本次优化输出路径，不搜索或要求手工输入。"""

        run_analysis.return_value = Path("OUTPUTS/Price_Analysis_optimizer-result.xlsx")
        exit_code = optimizer_main.main([])

        self.assertEqual(exit_code, 0)
        run_optimizer.assert_called_once()
        self.assertEqual(run_analysis.call_args.args[1], "OUTPUTS/optimizer-result.xlsx")

    @patch("main.run_price_analysis")
    @patch("main.run_optimizer", return_value="OUTPUTS/optimizer-result.xlsx")
    def test_main_can_explicitly_skip_price_analysis(self, _run_optimizer, run_analysis):
        """只有显式指定跳过参数时才不生成电价分析报告。"""

        exit_code = optimizer_main.main(["--skip-price-analysis"])

        self.assertEqual(exit_code, 0)
        run_analysis.assert_not_called()

    @patch("price_analysis.export_price_analysis_report")
    @patch("price_analysis.load_price_data")
    def test_pipeline_reuses_input_context_and_result_path(self, load_data, export_report):
        """分析必须复用 MILP 的输入、工作表、日期区间和结果文件路径。"""

        dataset = object()
        load_data.return_value = dataset
        export_report.return_value = Path("OUTPUTS/analysis.xlsx")
        config = {
            "file": {
                "input_file": "DATA/input.xlsx",
                "input_sheet": "Input",
                "output_dir": "OUTPUTS",
            },
            "time_range": {"starting_date": "2025-01-01", "end_date": "2025-12-31"},
        }

        result = optimizer_main.run_price_analysis(
            config,
            "OUTPUTS/optimizer-result.xlsx",
            node_executable="node-test",
            node_modules_path="node-modules-test",
        )

        self.assertEqual(result, Path("OUTPUTS/analysis.xlsx"))
        load_data.assert_called_once_with(
            "DATA/input.xlsx",
            sheet_name="Input",
            start_date="2025-01-01",
            end_date="2025-12-31",
        )
        self.assertEqual(
            export_report.call_args.kwargs["optimizer_result_path"],
            Path("OUTPUTS/optimizer-result.xlsx"),
        )


if __name__ == "__main__":
    unittest.main()
