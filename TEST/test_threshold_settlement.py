"""优化阈值、实际费用及导出收益的端到端回归。"""
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'SRC'))
from Single_day_OPT_COST import BessOptimizer
from project_config import build_bess_config
from price_analysis import _validate_t5_optimizer_metadata
from run_hainan_annual import build_parser


class ThresholdSettlementTests(unittest.TestCase):
    """通过实际求解和工作簿读取验证分离后的口径。"""

    def optimizer(self, threshold=.15, actual=0):
        """构建效率为1的可手算样例。"""
        return BessOptimizer(p_max=10, battery_hour=2, dod=1,
                             eff_charge=1, eff_discharge=1,
                             price_spread_threshold=threshold, charging_cost=actual)

    def test_threshold_changes_dispatch_without_deducting_settlement(self):
        """价差不足阈值时不交易，足够时结算收益不扣阈值。"""
        prices = np.array([.1]*12 + [.2]*12)
        low = self.optimizer(0).optimize_day(prices)
        high = self.optimizer(.15).optimize_day(prices)
        self.assertGreater(low['q_discharge'], 0)
        self.assertAlmostEqual(high['q_discharge'], 0)
        prices = np.array([.1]*12 + [.5]*12)
        r = self.optimizer().optimize_day(prices)
        self.assertAlmostEqual(r['profit'], 8)
        self.assertAlmostEqual(r['optimization_penalty'], 3)
        self.assertAlmostEqual(r['objective_profit'], 5)
        self.assertAlmostEqual(r['charging_market_fee'], 0)

    def test_all_strategies_separate_actual_cost_and_threshold(self):
        """单日、跨日和全局均只在结算中扣实际费用。"""
        prices = np.array([.1]*12 + [.5]*12)
        opt = self.optimizer(actual=.02)
        for name, call in [
            ('day', lambda: opt.optimize_day(prices)),
            ('multi', lambda: opt.optimize_multi_day(prices, prices)),
            ('global', lambda: opt.optimize_global(prices, final_soc=0)),
        ]:
            with self.subTest(strategy=name):
                r = call()
                self.assertAlmostEqual(r['profit'], 7.6)
                self.assertAlmostEqual(r['charging_market_fee'], .4)
                self.assertAlmostEqual(r['objective_profit'], 4.6)
                self.assertAlmostEqual(r['profit']-r['objective_profit'], 3)

    def test_export_and_analysis_metadata_default_to_no_grid_fee(self):
        """实际导出日/月/总收益一致，元数据区分优化阈值。"""
        opt = self.optimizer()
        prices = np.array([.1]*12 + [.5]*12)
        opt.data = {'Price_all': prices}
        r = opt.optimize_day(prices)
        r.update(year=2026, month=1, day=1, date='2026/01/01')
        with tempfile.TemporaryDirectory() as folder:
            path = opt.export_result({1:r}, folder, input_sheet_name='Threshold')
            meta = pd.read_excel(path, sheet_name='Run_Metadata')
            values = dict(zip(meta['Parameter'], meta['Value']))
            self.assertEqual(values['grid_usage_fee_per_kwh'], 0)
            self.assertEqual(values['profit_discount'], 1)
            self.assertEqual(values['price_spread_threshold'], .15)
            self.assertEqual(values['charging_cost'], 0)
            self.assertEqual(values['detail_profit_semantics'], 'settlement_profit')
            self.assertTrue(_validate_t5_optimizer_metadata(values)[0])
            with pd.ExcelFile(path) as book:
                summary = book.sheet_names[0]
            month = pd.read_excel(path, sheet_name=summary, skiprows=5)
            self.assertAlmostEqual(month.loc[0, 'Monthly Profit (RMB)'], 8)
            self.assertAlmostEqual(month.loc[0, 'Monthly Charging Market Fee (RMB)'], 0)
            detail = pd.read_excel(path, sheet_name='Detail')
            self.assertAlmostEqual(detail.loc[0, 'Profit (RMB)'], 8)
            self.assertAlmostEqual(detail.loc[0, 'Optimization Penalty (RMB)'], 3)
            self.assertAlmostEqual(detail.loc[0, 'Objective Profit (RMB)'], 5)
        config = build_bess_config()
        self.assertEqual(config['system']['price_spread_threshold'], .15)
        self.assertEqual(config['system']['charging_cost'], 0)
        self.assertEqual(config['price']['grid_usage_fee_rate'], 0)
        args = build_parser().parse_args(['--input', 'unused.xlsx', '--output-dir', 'unused'])
        self.assertEqual(args.price_lim, .15)
        self.assertEqual(args.charging_cost, 0)
        self.assertEqual(args.grid_usage_fee, 0)

    def test_invalid_cost_parameters_are_rejected(self):
        """阈值与实际成本不接受负数或非有限数值。"""
        for bad in [-1, float('nan'), float('inf')]:
            with self.assertRaises(ValueError):
                self.optimizer(threshold=bad)
            with self.assertRaises(ValueError):
                self.optimizer(actual=bad)


if __name__ == '__main__':
    unittest.main()
