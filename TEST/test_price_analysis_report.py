"""验证回退版电价分析报表的静态工作表结构和可审计辅助数据。"""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

import pandas as pd


ROOT_DIR = Path(__file__).resolve().parents[1]
REPORT_BUILDER = ROOT_DIR / "SRC" / "price_analysis_report.mjs"


def _runtime_paths():
    """读取报表测试使用的 Node 和 artifact-tool 依赖路径。"""

    node = os.environ.get("BESS_NODE_EXECUTABLE")
    node_modules = os.environ.get("BESS_NODE_MODULES") or os.environ.get("NODE_PATH")
    if not node or not Path(node).exists() or not node_modules or not Path(node_modules).exists():
        return None, None
    return node, node_modules


def _payload():
    """构造覆盖回退版静态报告各工作表的最小载荷。"""

    dates = ["2025-07-01", "2025-07-02"]
    hourly_rows = []
    for index, date in enumerate(dates):
        row = {
            "date": date,
            "year": 2025,
            "year_month": "2025-07",
            "month": 7,
            "day_type": "WORKDAY",
            "day_group": "WORKDAY",
            "holiday_name": None,
            "calendar_status": "SUPPORTED",
        }
        row.update({f"hour_{hour:02d}": 0.1 * (index + 1) + hour / 100 for hour in range(24)})
        hourly_rows.append(row)
    stats_rows = [
        {
            "year_month_filter": "ALL",
            "month_filter": "ALL",
            "day_filter": "WORKDAY",
            "hour": hour,
            "count": 2,
            "min_price": 0.1 + hour / 100,
            "q1_price": 0.15 + hour / 100,
            "median_price": 0.2 + hour / 100,
            "q3_price": 0.25 + hour / 100,
            "max_price": 0.3 + hour / 100,
        }
        for hour in range(24)
    ]
    arbitrage_rows = [
        {
            "date": date,
            "daily_top2_avg_price": 0.8,
            "daily_bottom2_avg_price": 0.2,
            "daily_top2_hours": [18, 19],
            "daily_bottom2_hours": [2, 3],
            "daily_top2_spread": 0.6,
            "daily_consecutive_high_2h_avg_price": 0.75,
            "daily_consecutive_high_2h_start": 18,
            "daily_consecutive_high_2h_end": 19,
            "daily_consecutive_low_2h_avg_price": 0.2,
            "daily_consecutive_low_2h_start": 2,
            "daily_consecutive_low_2h_end": 3,
            "daily_consecutive_2h_spread": 0.55,
        }
        for date in dates
    ]
    comparison_rows = [
        {
            "date": date,
            "optimizer_profit": 100.0,
            "optimizer_income": 150.0,
            "optimizer_cost": 50.0,
            "optimizer_q_charge": 200.0,
            "optimizer_q_discharge": 180.0,
            "optimizer_daily_use_cycle": 0.8,
        }
        for date in dates
    ]
    capture_rows = [
        {
            "date": date,
            "opportunity_metric": "daily_top2_spread",
            "high_avg_price": 0.8,
            "low_avg_price": 0.2,
            "price_spread": 0.6,
            "power_kw": 100000,
            "nominal_capacity_kwh": 200000,
            "usable_capacity_kwh": 190000,
            "dod": 0.95,
            "charge_efficiency": 0.92,
            "discharge_efficiency": 0.92,
            "charging_cost": 0.0,
            "charge_energy_kwh": 200000,
            "discharge_energy_kwh": 169280,
            "simple_spot_theoretical_profit": 100.0,
            "simple_spot_arbitrage_ratio": 0.8,
            "comparison_status": "READY_COMPARABLE",
            "parameter_source": "TEST",
            "independent_charge_price_present": False,
            "price_source_note": "测试",
            "theoretical_opportunity_profit": 100.0,
            "optimizer_profit": 80.0,
            "capture_rate": 0.8,
            "capture_rate_status": "READY",
        }
        for date in dates
    ]
    return {
        "run_info": {"price_unit": "RMB/kWh"},
        "quality": {"complete_days": 2},
        "tables": {
            "daily_trend": [],
            "monthly_trend": [],
            "annual_trend": [],
            "hourly_profile": [],
            "hourly_change": [],
            "hourly_change_matrix": [],
            "hourly_distribution": hourly_rows,
            "hourly_distribution_stats": stats_rows,
            "arbitrage_space": arbitrage_rows,
        },
        "comparison": {"status": "AVAILABLE", "message": "测试", "metadata_status": "MATCHED", "rows": comparison_rows},
        "capture_rate": {"status": "AVAILABLE", "message": "测试", "rows": capture_rows},
    }


@unittest.skipUnless(_runtime_paths()[0], "需要 BESS_NODE_EXECUTABLE 和 BESS_NODE_MODULES")
class PriceAnalysisReportStructureTests(unittest.TestCase):
    """验证回退版报告不创建 CR-PA-005 交互控件或图表对象。"""

    def _build_report(self):
        """运行正式 Node 报表生成器并返回临时工作簿。"""

        node, node_modules = _runtime_paths()
        temp_dir = tempfile.TemporaryDirectory(prefix="price-analysis-report-test-")
        directory = Path(temp_dir.name)
        payload_path = directory / "payload.json"
        output_path = directory / "report.xlsx"
        payload_path.write_text(json.dumps(_payload(), ensure_ascii=False), encoding="utf-8")
        env = os.environ.copy()
        env["NODE_PATH"] = node_modules
        process = subprocess.run(
            [node, str(REPORT_BUILDER), "--input", str(payload_path), "--output", str(output_path)],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=120,
        )
        if process.returncode != 0:
            self.fail(f"报表生成器执行失败：stdout={process.stdout}\nstderr={process.stderr}")
        self.addCleanup(temp_dir.cleanup)
        return output_path

    def test_static_report_has_historical_sheet_structure(self):
        """回退版报告应保持历史15张表、静态选择器和无图表对象。"""

        output_path = self._build_report()
        expected_sheets = [
            "Run_Info", "Data_Quality", "Daily_Trend", "Monthly_Trend", "Annual_Trend",
            "Hourly_Profile", "Hourly_Change", "Arbitrage_Space", "Hourly_Distribution",
            "Hourly_Distribution_Stats", "Price_Heatmap", "Hourly_Change_Heatmap",
            "Top_Opportunities", "Optimization_Comparison", "Capture_Rate_Reconciliation",
        ]
        with pd.ExcelFile(output_path) as workbook:
            self.assertEqual(workbook.sheet_names, expected_sheets)
        stats = pd.read_excel(output_path, sheet_name="Hourly_Distribution_Stats", header=None)
        self.assertEqual(stats.iloc[0, 0], "0～23点电价五数分布")
        self.assertEqual(stats.iloc[1, 0], "period_selector")
        self.assertEqual(stats.iloc[1, 1], "ALL")
        self.assertEqual(stats.iloc[2, 0], "day_filter")
        self.assertEqual(stats.iloc[2, 1], "WORKDAY")
        with zipfile.ZipFile(output_path) as archive:
            names = archive.namelist()
            self.assertFalse(any(name.startswith("xl/drawings/charts/") for name in names))
            worksheet_xml = "\n".join(
                archive.read(name).decode("utf-8")
                for name in names
                if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
            )
        self.assertNotIn("Filter Status", worksheet_xml)
        self.assertNotIn("Chart Mode", worksheet_xml)
        self.assertNotIn("MONTHLY_AVERAGE", worksheet_xml)

    def test_static_report_preserves_auditable_helper_ranges(self):
        """套利和收益对账的历史辅助数据区应保留，但不创建动态交互图表。"""

        output_path = self._build_report()
        arbitrage = pd.read_excel(output_path, sheet_name="Arbitrage_Space", header=None)
        capture = pd.read_excel(output_path, sheet_name="Capture_Rate_Reconciliation", header=None)
        self.assertEqual(arbitrage.shape[1], 17)
        self.assertEqual(arbitrage.iloc[0, 14], "date")
        self.assertEqual(arbitrage.iloc[0, 15], "每日最高2小时-最低2小时")
        self.assertEqual(capture.shape[1], 31)
        self.assertEqual(capture.iloc[3, 25], "date")
        self.assertEqual(capture.iloc[3, 29], "date")


if __name__ == "__main__":
    unittest.main()
