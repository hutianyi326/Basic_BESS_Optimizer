"""电价分析 T2 数据接口测试。"""

import sys
import unittest
import importlib.util
import types
from pathlib import Path
from unittest.mock import patch

import pandas as pd


SRC_DIR = Path(__file__).resolve().parents[1] / "SRC"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from price_analysis import (  # noqa: E402
    CaptureRateConfig,
    OptimizerComparison,
    analyze_capture_rate,
    analyze_annual_trend,
    analyze_arbitrage_space,
    analyze_hourly_change,
    analyze_hourly_change_matrix,
    analyze_hourly_distribution,
    analyze_hourly_distribution_stats,
    analyze_hourly_profile,
    analyze_monthly_trend,
    analyze_price_dataset,
    analyze_daily_trend,
    build_price_report_payload,
    classify_calendar_day,
    load_optimizer_comparison,
    load_price_data,
)

# T7 的优化器收益口径测试不依赖求解器；仅在环境没有 PuLP 时提供导入占位模块。
try:
    HAS_PULP = importlib.util.find_spec("pulp") is not None
except ValueError:
    HAS_PULP = False
if not HAS_PULP:
    sys.modules.setdefault("pulp", types.ModuleType("pulp"))
from Single_day_OPT_COST import calculate_profit_metrics  # noqa: E402


def _day_rows(date: str, hours=range(24), price=1.0):
    """构造指定日期的最小化测试行。"""

    return [
        {
            "日期": date,
            "时": hour,
            "执行电价": price + hour / 100,
        }
        for hour in hours
    ]


def _arbitrage_frame(high_price=2.0, low_price=1.0):
    """构造一个日期的两类两小时机会价格。"""

    return pd.DataFrame(
        {
            "date": ["2025-07-01"],
            "daily_top2_avg_price": [high_price],
            "daily_bottom2_avg_price": [low_price],
            "daily_top2_spread": [high_price - low_price],
            "daily_consecutive_high_2h_avg_price": [high_price],
            "daily_consecutive_low_2h_avg_price": [low_price],
            "daily_consecutive_2h_spread": [high_price - low_price],
        }
    )


def _matched_metadata(price_mode="single_price", **overrides):
    """构造完整、自洽的 T5 MILP 元数据。"""

    metadata = {
        "power_kw": 1.0,
        "capacity_kwh": 2.0,
        "usable_capacity_kwh": 2.0,
        "dod": 1.0,
        "eff_charge": 1.0,
        "eff_discharge": 1.0,
        "charging_cost": 0.0,
        "price_mode": price_mode,
        "detail_profit_semantics": "raw_objective_profit",
        "detail_profit_includes_charging_cost": True,
        "detail_profit_includes_grid_usage_fee": False,
        "detail_profit_includes_discount": False,
    }
    metadata.update(overrides)
    return metadata


class PriceAnalysisDataInterfaceTests(unittest.TestCase):
    """验证 T2 的读取、清洗和质量摘要行为。"""

    @patch("price_analysis.pd.read_excel")
    def test_keeps_complete_days_and_reports_incomplete_and_duplicate_days(self, read_excel):
        """完整日应保留，缺失小时日和重复小时日应排除并记录。"""

        rows = _day_rows("2025-07-01")
        rows.extend(_day_rows("2025-07-02", hours=range(23)))
        rows.extend(_day_rows("2025-07-03"))
        rows.append({"日期": "2025-07-03", "时": 5, "执行电价": 9.99})
        read_excel.return_value = pd.DataFrame(rows)

        dataset = load_price_data("test.xlsx")

        self.assertEqual(len(dataset.data), 24)
        self.assertEqual(dataset.quality.raw_rows, 72)
        self.assertEqual(dataset.quality.valid_rows, 72)
        self.assertEqual(dataset.quality.analysis_rows, 24)
        self.assertEqual(dataset.quality.complete_days, 1)
        self.assertEqual(dataset.quality.excluded_days, 2)
        self.assertEqual(dataset.quality.missing_hours["2025-07-02"], [23])
        self.assertEqual(dataset.quality.duplicate_hours["2025-07-03"], [5])

    @patch("price_analysis.pd.read_excel")
    def test_reports_invalid_values_and_date_filter(self, read_excel):
        """无效日期、小时和价格应统计，日期边界应按闭区间筛选。"""

        rows = _day_rows("2025-07-01")
        rows.extend(_day_rows("2025-07-02"))
        rows.extend(
            [
                {"日期": "bad-date", "时": 1, "执行电价": 1.0},
                {"日期": "2025-07-03", "时": 24, "执行电价": 1.0},
                {"日期": "2025-07-03", "时": 1, "执行电价": "bad-price"},
            ]
        )
        read_excel.return_value = pd.DataFrame(rows)

        dataset = load_price_data("test.xlsx", start_date="2025-07-02", end_date="2025-07-02")

        self.assertEqual(dataset.quality.complete_days, 1)
        self.assertEqual(dataset.quality.analysis_rows, 24)
        self.assertEqual(dataset.quality.invalid_date_rows, 1)
        self.assertEqual(dataset.quality.invalid_hour_rows, 1)
        self.assertEqual(dataset.quality.invalid_price_rows, 1)
        self.assertEqual(dataset.quality.min_date, "2025-07-02")
        self.assertEqual(dataset.quality.max_date, "2025-07-02")

    @patch("price_analysis.pd.read_excel")
    def test_supports_zero_based_column_references(self, read_excel):
        """接口应支持按零基列号读取非标准列名的工作表。"""

        frame = pd.DataFrame(
            {
                "A": ["2025-07-01"] * 24,
                "B": list(range(24)),
                "C": [1.0] * 24,
            }
        )
        read_excel.return_value = frame

        dataset = load_price_data(
            "test.xlsx",
            date_column=0,
            hour_column=1,
            price_column=2,
        )

        self.assertEqual(len(dataset.data), 24)
        self.assertEqual(dataset.data["hour"].tolist(), list(range(24)))


class PriceAnalysisMetricTests(unittest.TestCase):
    """验证 T3 趋势、小时变化和两小时价差指标。"""

    @patch("price_analysis.pd.read_excel")
    def test_daily_monthly_and_hourly_metrics(self, read_excel):
        """完整日应产生日度、月度和 0～23 点小时统计。"""

        rows = _day_rows("2025-07-01", price=1.0)
        read_excel.return_value = pd.DataFrame(rows)
        dataset = load_price_data("test.xlsx")

        daily = analyze_daily_trend(dataset)
        monthly = analyze_monthly_trend(dataset)
        annual = analyze_annual_trend(dataset)
        hourly = analyze_hourly_profile(dataset)

        self.assertEqual(len(daily), 1)
        self.assertEqual(daily.loc[0, "sample_count"], 24)
        self.assertAlmostEqual(daily.loc[0, "min_price"], 1.0)
        self.assertAlmostEqual(daily.loc[0, "max_price"], 1.23)
        self.assertEqual(len(monthly), 1)
        self.assertEqual(monthly.loc[0, "day_count"], 1)
        self.assertEqual(monthly.loc[0, "year_month"], "2025-07")
        self.assertEqual(len(annual), 1)
        self.assertEqual(annual.loc[0, "year"], 2025)
        self.assertEqual(len(hourly), 24)
        self.assertEqual(hourly.loc[0, "hour"], 0)

    @patch("price_analysis.pd.read_excel")
    def test_hourly_change_has_no_cross_day_window(self, read_excel):
        """小时变化应包含 0-1 至 22-23，不包含 23-0。"""

        read_excel.return_value = pd.DataFrame(_day_rows("2025-07-01", price=1.0))
        dataset = load_price_data("test.xlsx")

        changes = analyze_hourly_change(dataset)

        self.assertEqual(len(changes), 23)
        self.assertEqual(changes.iloc[0]["from_hour"], 0)
        self.assertEqual(changes.iloc[-1]["to_hour"], 23)
        self.assertFalse(((changes["from_hour"] == 23) | (changes["to_hour"] == 0)).any())

    @patch("price_analysis.pd.read_excel")
    def test_two_hour_spreads_use_average_prices(self, read_excel):
        """两类 2 小时价差都应使用窗口平均价格，且不跨日。"""

        prices = [10, 1] + list(range(2, 24))
        rows = [
            {"日期": "2025-07-01", "时": hour, "执行电价": price}
            for hour, price in enumerate(prices)
        ]
        read_excel.return_value = pd.DataFrame(rows)
        dataset = load_price_data("test.xlsx")

        arbitrage = analyze_arbitrage_space(dataset)
        row = arbitrage.iloc[0]

        self.assertAlmostEqual(row["daily_top2_avg_price"], 22.5)
        self.assertAlmostEqual(row["daily_bottom2_avg_price"], 1.5)
        self.assertAlmostEqual(row["daily_top2_spread"], 21.0)
        self.assertEqual(row["daily_top2_hours"], [22, 23])
        self.assertEqual(row["daily_bottom2_hours"], [1, 2])
        self.assertAlmostEqual(row["daily_consecutive_high_2h_avg_price"], 22.5)
        self.assertEqual(row["daily_consecutive_high_2h_start"], 22)
        self.assertEqual(row["daily_consecutive_high_2h_end"], 23)
        self.assertAlmostEqual(row["daily_consecutive_low_2h_avg_price"], 1.5)
        self.assertEqual(row["daily_consecutive_low_2h_start"], 1)
        self.assertEqual(row["daily_consecutive_low_2h_end"], 2)
        self.assertAlmostEqual(row["daily_consecutive_2h_spread"], 21.0)

    @patch("price_analysis.pd.read_excel")
    def test_aggregate_analysis_returns_all_t3_tables(self, read_excel):
        """聚合入口应返回所有 T3 分析表。"""

        read_excel.return_value = pd.DataFrame(_day_rows("2025-07-01"))
        dataset = load_price_data("test.xlsx")

        results = analyze_price_dataset(dataset)

        self.assertEqual(
            set(results),
            {
                "daily_trend",
                "monthly_trend",
                "annual_trend",
                "hourly_profile",
                "hourly_distribution",
                "hourly_distribution_stats",
                "hourly_change",
                "hourly_change_matrix",
                "arbitrage_space",
            },
        )

    @patch("price_analysis.pd.read_excel")
    def test_hourly_distribution_stats_use_linear_quartiles_and_empty_values(self, read_excel):
        """五数概括应覆盖0/1/2/3样本边界，空样本不得写成零。"""

        rows = _day_rows("2025-07-01", price=0.0)
        rows.extend(_day_rows("2025-07-02", price=10.0))
        rows.extend(_day_rows("2025-08-01", price=20.0))
        read_excel.return_value = pd.DataFrame(rows)
        dataset = load_price_data("test.xlsx")

        stats = analyze_hourly_distribution_stats(dataset)

        def select(year_month, month, hour=0):
            """从测试结果中选择一个全部日期类别的小时统计行。"""

            return stats.loc[
                (stats["year_month_filter"] == year_month)
                & (stats["month_filter"] == month)
                & (stats["day_filter"] == "ALL")
                & (stats["hour"] == hour)
            ].iloc[0]

        all_days = select("ALL", "ALL")
        self.assertEqual(all_days["count"], 3)
        self.assertAlmostEqual(all_days["min_price"], 0.0)
        self.assertAlmostEqual(all_days["q1_price"], 5.0)
        self.assertAlmostEqual(all_days["median_price"], 10.0)
        self.assertAlmostEqual(all_days["q3_price"], 15.0)
        self.assertAlmostEqual(all_days["max_price"], 20.0)

        two_samples = select("2025-07", "ALL")
        self.assertEqual(two_samples["count"], 2)
        self.assertAlmostEqual(two_samples["q1_price"], 2.5)
        self.assertAlmostEqual(two_samples["median_price"], 5.0)
        self.assertAlmostEqual(two_samples["q3_price"], 7.5)

        one_sample = select("2025-08", "ALL")
        self.assertEqual(one_sample["count"], 1)
        for field in ["min_price", "q1_price", "median_price", "q3_price", "max_price"]:
            self.assertAlmostEqual(one_sample[field], 20.0)

        empty_sample = select("ALL", "9")
        self.assertEqual(empty_sample["count"], 0)
        for field in ["min_price", "q1_price", "median_price", "q3_price", "max_price"]:
            self.assertTrue(pd.isna(empty_sample[field]))

    @patch("price_analysis.pd.read_excel")
    def test_hourly_distribution_stats_have_valid_filter_combinations_and_24_hours(self, read_excel):
        """统计源只能包含无歧义时间组合，且每个组合固定输出24小时。"""

        read_excel.return_value = pd.DataFrame(_day_rows("2025-07-01"))
        dataset = load_price_data("test.xlsx")

        stats = analyze_hourly_distribution_stats(dataset)
        ambiguous = stats.loc[
            (stats["year_month_filter"] != "ALL") & (stats["month_filter"] != "ALL")
        ]
        self.assertTrue(ambiguous.empty)
        default_rows = stats.loc[
            (stats["year_month_filter"] == "ALL")
            & (stats["month_filter"] == "ALL")
            & (stats["day_filter"] == "ALL")
        ]
        self.assertEqual(default_rows["hour"].tolist(), list(range(24)))
        self.assertEqual(
            set(stats.loc[stats["year_month_filter"] == "ALL", "month_filter"]),
            {"ALL", *{str(month) for month in range(1, 13)}},
        )


class PriceAnalysisCalendarTests(unittest.TestCase):
    """验证中国法定节假日、调休补班和图表筛选字段。"""

    def test_chinese_calendar_distinguishes_holiday_makeup_and_weekend(self):
        """法定假日、周末补班和普通双休日必须分开标识。"""

        self.assertEqual(classify_calendar_day("2026-01-01")["day_type"], "HOLIDAY")
        self.assertEqual(classify_calendar_day("2026-01-04")["day_type"], "WORKDAY")
        self.assertEqual(classify_calendar_day("2026-01-10")["day_type"], "WEEKEND")
        self.assertEqual(
            classify_calendar_day("2026-01-10")["day_group"],
            "HOLIDAY_OR_WEEKEND",
        )

    def test_unsupported_calendar_year_is_not_guessed(self):
        """超出日历支持年份时必须显式标记，不能按星期冒充精确分类。"""

        result = classify_calendar_day("2027-01-01")
        self.assertEqual(result["day_type"], "UNSUPPORTED")
        self.assertEqual(result["calendar_status"], "UNSUPPORTED_YEAR")

    @patch("price_analysis.pd.read_excel")
    def test_hourly_distribution_and_change_matrix_support_filters(self, read_excel):
        """五数分布图和热力图数据应包含月份、日期类型及不跨日变化矩阵。"""

        rows = _day_rows("2026-01-01", price=1.0)
        rows.extend(_day_rows("2026-01-04", price=2.0))
        rows.extend(_day_rows("2026-01-10", price=3.0))
        read_excel.return_value = pd.DataFrame(rows)
        dataset = load_price_data("test.xlsx")

        distribution = analyze_hourly_distribution(dataset)
        stats = analyze_hourly_distribution_stats(dataset)
        changes = analyze_hourly_change_matrix(dataset)

        self.assertEqual(distribution["day_type"].tolist(), ["HOLIDAY", "WORKDAY", "WEEKEND"])
        self.assertEqual(distribution["year_month"].unique().tolist(), ["2026-01"])
        self.assertEqual(distribution.loc[0, "hour_23"], 1.23)
        self.assertEqual(len(changes), 3)
        self.assertAlmostEqual(changes.loc[0, "change_01"], 0.01)
        self.assertAlmostEqual(changes.loc[0, "change_23"], 0.01)
        holiday = stats.loc[
            (stats["year_month_filter"] == "2026-01")
            & (stats["month_filter"] == "ALL")
            & (stats["day_filter"] == "HOLIDAY")
            & (stats["hour"] == 0)
        ].iloc[0]
        non_workday = stats.loc[
            (stats["year_month_filter"] == "2026-01")
            & (stats["month_filter"] == "ALL")
            & (stats["day_filter"] == "HOLIDAY_OR_WEEKEND")
            & (stats["hour"] == 0)
        ].iloc[0]
        self.assertEqual(holiday["count"], 1)
        self.assertAlmostEqual(holiday["median_price"], 1.0)
        self.assertEqual(non_workday["count"], 2)
        self.assertAlmostEqual(non_workday["median_price"], 2.0)


class PriceAnalysisReportTests(unittest.TestCase):
    """验证 T4 报告数据载荷和可选优化结果对比状态。"""

    def test_optimizer_comparison_is_optional(self):
        """未提供优化结果时应返回明确状态，不阻断电价分析。"""

        comparison = load_optimizer_comparison(None, ["2025-07-01"])

        self.assertEqual(comparison.status, "NOT_CONFIGURED")
        self.assertEqual(comparison.data["date"].tolist(), ["2025-07-01"])

    @patch("price_analysis.pd.read_excel")
    def test_optimizer_comparison_reports_partial_match(self, read_excel):
        """优化结果只覆盖部分日期时应保留分析日期并标记 PARTIAL。"""

        read_excel.return_value = pd.DataFrame(
            {
                "Date": ["2025-07-01"],
                "Profit (RMB)": [100.0],
                "Income (RMB)": [120.0],
                "Cost (RMB)": [20.0],
                "Charge Quantity (kWh)": [10.0],
                "Discharge Quantity (kWh)": [9.0],
                "Daily Use Cycle": [0.5],
            }
        )
        comparison = load_optimizer_comparison(
            Path(__file__),
            ["2025-07-01", "2025-07-02"],
        )

        self.assertEqual(comparison.status, "PARTIAL")
        self.assertEqual(len(comparison.data), 2)
        self.assertAlmostEqual(comparison.data.iloc[0]["optimizer_profit"], 100.0)
        self.assertTrue(pd.isna(comparison.data.iloc[1]["optimizer_profit"]))

    @patch("price_analysis.pd.read_excel")
    def test_report_payload_contains_analysis_tables_and_comparison(self, read_excel):
        """报告载荷应包含运行信息、质量摘要、T3 表和对比状态。"""

        read_excel.return_value = pd.DataFrame(_day_rows("2025-07-01"))
        dataset = load_price_data("test.xlsx")
        payload = build_price_report_payload(dataset)

        self.assertEqual(payload["run_info"]["analysis_rows"], 24)
        self.assertIn("arbitrage_space", payload["tables"])
        self.assertEqual(payload["comparison"]["status"], "NOT_CONFIGURED")


class PriceAnalysisCaptureRateTests(unittest.TestCase):
    """验证 T5 简单现货理论收益和参考性对账口径。"""

    @patch("price_analysis.pd.read_excel")
    def test_capture_rate_converts_price_spread_to_rmb(self, read_excel):
        """捕获率应先将 RMB/kWh 价差按储能参数换算为 RMB。"""

        prices = [1.0] * 24
        prices[1] = 2.0
        prices[2] = 2.0
        rows = [
            {"日期": "2025-07-01", "时": hour, "执行电价": prices[hour]}
            for hour in range(24)
        ]
        read_excel.return_value = pd.DataFrame(rows)
        dataset = load_price_data("test.xlsx")
        arbitrage = analyze_arbitrage_space(dataset)
        comparison = OptimizerComparison(
            "AVAILABLE",
            "已匹配",
            pd.DataFrame({"date": ["2025-07-01"], "optimizer_profit": [1.0]}),
            metadata_status="MATCHED",
            metadata=_matched_metadata(),
        )
        result = analyze_capture_rate(
            arbitrage,
            comparison,
            CaptureRateConfig(
                power_kw=1.0,
                capacity_kwh=2.0,
                dod=1.0,
                opportunity_metric="daily_top2_spread",
                charge_efficiency=1.0,
                discharge_efficiency=1.0,
            ),
        )

        self.assertEqual(result.status, "AVAILABLE")
        self.assertAlmostEqual(result.data.iloc[0]["charge_energy_kwh"], 2.0)
        self.assertAlmostEqual(result.data.iloc[0]["discharge_energy_kwh"], 2.0)
        self.assertAlmostEqual(result.data.iloc[0]["theoretical_opportunity_profit"], 2.0)
        self.assertAlmostEqual(result.data.iloc[0]["capture_rate"], 0.5)
        self.assertAlmostEqual(result.data.iloc[0]["simple_spot_theoretical_profit"], 2.0)
        self.assertAlmostEqual(result.data.iloc[0]["simple_spot_arbitrage_ratio"], 0.5)
        self.assertEqual(result.data.iloc[0]["comparison_status"], "READY_COMPARABLE")
        self.assertEqual(result.data.iloc[0]["parameter_source"], "MILP_METADATA")

    def test_default_parameters_calculate_theoretical_profit_without_milp(self):
        """无 MILP 时应使用 100 MW/200 MWh、95% DOD 和 92% 双向效率。"""

        result = analyze_capture_rate(
            _arbitrage_frame(),
            OptimizerComparison("NOT_CONFIGURED", "未配置", pd.DataFrame()),
            None,
        )

        row = result.data.iloc[0]
        self.assertEqual(result.status, "THEORETICAL_ONLY")
        self.assertEqual(row["parameter_source"], "STANDALONE_DEFAULT")
        self.assertAlmostEqual(row["usable_capacity_kwh"], 190000.0)
        self.assertAlmostEqual(row["charge_energy_kwh"], 200000.0)
        self.assertAlmostEqual(row["discharge_energy_kwh"], 169280.0)
        self.assertEqual(row["comparison_status"], "THEORETICAL_ONLY_DEFAULTS")
        self.assertTrue(pd.isna(row["simple_spot_arbitrage_ratio"]))

    def test_simple_profit_ignores_deprecated_fees_and_discount(self):
        """T5 只扣 charging_cost，旧放电费、电网费和折扣不得影响结果。"""

        config = CaptureRateConfig(
            power_kw=1.0,
            nominal_capacity_kwh=2.0,
            dod=1.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
            charging_cost=0.1,
            discharge_cost_per_kwh=99.0,
            grid_usage_fee_per_kwh=99.0,
            profit_discount=0.1,
        )
        with self.assertWarns(DeprecationWarning):
            result = analyze_capture_rate(
                _arbitrage_frame(),
                OptimizerComparison("NOT_CONFIGURED", "未配置", pd.DataFrame()),
                config,
            )

        self.assertAlmostEqual(result.data.iloc[0]["simple_spot_theoretical_profit"], 1.8)
        self.assertAlmostEqual(
            result.data.iloc[0]["simple_spot_theoretical_profit"],
            result.data.iloc[0]["theoretical_opportunity_profit"],
        )

    def test_milp_metadata_overrides_user_values_and_marks_separate_price(self):
        """完整 MILP 元数据应优先，并允许独立充电价格的参考性比值。"""

        metadata = _matched_metadata(
            price_mode="separate_charging_price",
            power_kw=2.0,
            capacity_kwh=4.0,
            usable_capacity_kwh=2.0,
            dod=0.5,
            charging_cost=0.1,
        )
        comparison = OptimizerComparison(
            "AVAILABLE",
            "已匹配",
            pd.DataFrame({"date": ["2025-07-01"], "optimizer_profit": [0.9]}),
            metadata_status="MATCHED",
            metadata=metadata,
        )
        result = analyze_capture_rate(
            _arbitrage_frame(),
            comparison,
            CaptureRateConfig(power_kw=99.0, capacity_kwh=99.0),
        )

        row = result.data.iloc[0]
        self.assertEqual(row["parameter_source"], "MILP_METADATA")
        self.assertAlmostEqual(row["charge_energy_kwh"], 2.0)
        self.assertAlmostEqual(row["simple_spot_theoretical_profit"], 1.8)
        self.assertAlmostEqual(row["simple_spot_arbitrage_ratio"], 0.5)
        self.assertTrue(row["independent_charge_price_present"])
        self.assertEqual(row["comparison_status"], "READY_REFERENCE_DIFFERENT_CHARGE_PRICE")

    def test_matched_metadata_precedes_invalid_lower_priority_config(self):
        """MATCHED 元数据必须覆盖不自洽用户容量参数，且不能先触发用户参数异常。"""

        comparison = OptimizerComparison(
            "AVAILABLE",
            "已匹配",
            pd.DataFrame({"date": ["2025-07-01"], "optimizer_profit": [1.0]}),
            metadata_status="MATCHED",
            metadata=_matched_metadata(),
        )
        invalid_lower_priority_config = CaptureRateConfig(
            power_kw=99.0,
            nominal_capacity_kwh=10.0,
            usable_capacity_kwh=9.0,
            dod=0.5,
            charge_efficiency=0.8,
            discharge_efficiency=0.8,
        )

        result = analyze_capture_rate(
            _arbitrage_frame(),
            comparison,
            invalid_lower_priority_config,
        )

        row = result.data.iloc[0]
        self.assertEqual(row["parameter_source"], "MILP_METADATA")
        self.assertAlmostEqual(row["nominal_capacity_kwh"], 2.0)
        self.assertAlmostEqual(row["usable_capacity_kwh"], 2.0)
        self.assertAlmostEqual(row["dod"], 1.0)
        self.assertEqual(row["comparison_status"], "READY_COMPARABLE")

    def test_parameter_source_cannot_be_forged_without_metadata(self):
        """无 MILP 元数据时，调用者伪造 MILP_METADATA 必须被内部 USER_CONFIG 覆盖。"""

        forged_config = CaptureRateConfig(
            power_kw=1.0,
            nominal_capacity_kwh=2.0,
            dod=1.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
            parameter_source="MILP_METADATA",
        )
        result = analyze_capture_rate(
            _arbitrage_frame(),
            OptimizerComparison("NOT_CONFIGURED", "未配置", pd.DataFrame()),
            forged_config,
        )

        self.assertEqual(result.data.iloc[0]["parameter_source"], "USER_CONFIG")
        self.assertNotEqual(result.data.iloc[0]["parameter_source"], forged_config.parameter_source)

    def test_capture_rate_blocks_incompatible_optimizer_metadata(self):
        """元数据不匹配时应保留逐日结果但阻止捕获率计算。"""

        comparison = OptimizerComparison(
            "AVAILABLE",
            "日期已匹配",
            pd.DataFrame({"date": ["2025-07-01"], "optimizer_profit": [1.0]}),
            metadata_status="MISMATCH",
            metadata_message="功率不一致",
        )
        result = analyze_capture_rate(
            _arbitrage_frame(),
            comparison,
            CaptureRateConfig(power_kw=1.0, capacity_kwh=2.0),
        )

        self.assertEqual(result.status, "NOT_AVAILABLE")
        self.assertEqual(result.data.iloc[0]["capture_rate_status"], "PARAMETER_MISMATCH")
        self.assertTrue(pd.isna(result.data.iloc[0]["capture_rate"]))


class PriceAnalysisMetadataTests(unittest.TestCase):
    """验证 T6 优化结果运行元数据的读取和自动匹配。"""

    @patch("price_analysis.pd.read_excel")
    def test_optimizer_metadata_matches_expected_analysis_context(self, read_excel):
        """元数据完整且参数一致时应标记 MATCHED。"""

        detail = pd.DataFrame(
            {
                "Date": ["2025-07-01"],
                "Profit (RMB)": [100.0],
            }
        )
        metadata = pd.DataFrame(
            {
                "Parameter": [
                    "input_file",
                    "input_sheet",
                    "price_unit",
                    "power_kw",
                    "capacity_kwh",
                    "usable_capacity_kwh",
                    "dod",
                    "eff_charge",
                    "eff_discharge",
                    "charging_cost",
                    "price_mode",
                    "grid_usage_fee_per_kwh",
                    "profit_discount",
                    "detail_profit_semantics",
                    "detail_profit_includes_charging_cost",
                    "detail_profit_includes_grid_usage_fee",
                    "detail_profit_includes_discount",
                ],
                "Value": [
                    str(Path(__file__).resolve()),
                    "Input-山西吕梁",
                    "RMB/kWh",
                    1.0,
                    2.0,
                    1.8,
                    0.9,
                    0.9,
                    0.9,
                    0.0,
                    "single_price",
                    0.0,
                    1.0,
                    "raw_objective_profit",
                    True,
                    False,
                    False,
                ],
            }
        )

        def read_sheet(_path, sheet_name):
            return detail if sheet_name == "Detail" else metadata

        read_excel.side_effect = read_sheet
        comparison = load_optimizer_comparison(
            Path(__file__),
            ["2025-07-01"],
            expected_metadata={
                "input_file": str(Path(__file__).resolve()),
                "input_sheet": "Input-山西吕梁",
                "price_unit": "RMB/kWh",
                "power_kw": 1.0,
                "capacity_kwh": 2.0,
                "eff_charge": 0.9,
                "eff_discharge": 0.9,
                "charging_cost": 0.0,
                "grid_usage_fee_per_kwh": 0.0,
                "profit_discount": 1.0,
                "detail_profit_semantics": "raw_objective_profit",
                "detail_profit_includes_charging_cost": True,
                "detail_profit_includes_grid_usage_fee": False,
                "detail_profit_includes_discount": False,
            },
        )

        self.assertEqual(comparison.status, "AVAILABLE")
        self.assertEqual(comparison.metadata_status, "MATCHED")

    @patch("price_analysis.pd.read_excel")
    def test_optimizer_metadata_mismatch_is_reported(self, read_excel):
        """元数据参数不一致时应标记 MISMATCH 而不是静默计算。"""

        read_excel.side_effect = lambda _path, sheet_name: (
            pd.DataFrame({"Date": ["2025-07-01"], "Profit (RMB)": [100.0]})
            if sheet_name == "Detail"
            else pd.DataFrame(
                {
                    "Parameter": ["power_kw", "price_unit"],
                    "Value": [10.0, "RMB/kWh"],
                }
            )
        )
        comparison = load_optimizer_comparison(
            Path(__file__),
            ["2025-07-01"],
            expected_metadata={"power_kw": 1.0, "price_unit": "RMB/kWh"},
        )

        self.assertEqual(comparison.metadata_status, "MISMATCH")
        self.assertIn("power_kw", comparison.metadata_message)


class OptimizerProfitMetricTests(unittest.TestCase):
    """验证 T7 优化器结果字段与目标函数的收益口径。"""

    def test_profit_metrics_include_charging_cost_and_separate_charge_price(self):
        """充电价格和 charging_cost 应同时计入 Cost 与 Profit。"""

        metrics = calculate_profit_metrics(
            price=[10.0, 20.0],
            power_charge=[1.0, 0.0],
            power_discharge=[0.0, 1.0],
            charging_cost=0.5,
            charge_price=[8.0, 18.0],
        )

        self.assertAlmostEqual(metrics["cost"], 8.5)
        self.assertAlmostEqual(metrics["income"], 20.0)
        self.assertAlmostEqual(metrics["profit"], 11.5)


if __name__ == "__main__":
    unittest.main()
