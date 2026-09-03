"""海南平和站电价提取与单位换算测试。"""

import json
import sys
import tempfile
import unittest
from pathlib import Path


SRC_DIR = Path(__file__).resolve().parents[1] / "SRC"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from hainan_voltage_price_analysis import (  # noqa: E402
    extract_and_aggregate,
    hour_values_from_quarter_prices,
)


class HainanVoltagePriceAnalysisTests(unittest.TestCase):
    """覆盖单位换算、目标节点筛选和异常数组处理。"""

    def test_quarter_prices_are_converted_from_mwh_to_kwh(self):
        """96 个 100 元/MWh 点应转换为 24 个 0.1 元/kWh 小时值。"""
        values = hour_values_from_quarter_prices([100.0] * 96)
        self.assertEqual(len(values), 24)
        self.assertTrue(all(value == 0.1 for value in values))

    def test_target_nodes_are_averaged_by_voltage_and_hour(self):
        """同一小时的目标节点应按电压等级算术平均，其他地区/节点应排除。"""
        records = [
            {"日期": "2026-01-01", "地区": "海南", "节点名称": "220kV平和站.220kV#1M", "电价": [100.0] * 96},
            {"日期": "2026-01-01", "地区": "海南", "节点名称": "220kV平和站.220kV#2M", "电价": [200.0] * 96},
            {"日期": "2026-01-01", "地区": "海南", "节点名称": "220kV平和站.110kV#1M", "电价": [300.0] * 96},
            {"日期": "2026-01-01", "地区": "广东", "节点名称": "220kV平和站.220kV#1M", "电价": [999.0] * 96},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "sample.json"
            source_path.write_text(
                "{\"日期范围\":[\"2026-01-01\",\"2026-01-01\"],\"数据\":[\n"
                + "\n".join(json.dumps(record, ensure_ascii=False) + "," for record in records)
                + "\n]}\n",
                encoding="utf-8",
            )
            result = extract_and_aggregate(source_path)
        hourly_220 = result["rows"]["220kV"][0]
        hourly_110 = result["rows"]["110kV"][0]
        self.assertEqual(result["selected_records"], 3)
        self.assertAlmostEqual(hourly_220["price"], 0.15)
        self.assertAlmostEqual(hourly_110["price"], 0.30)

    def test_invalid_price_array_is_counted_without_crashing(self):
        """长度不是 96 的电价数组应计入异常统计且不生成错误小时值。"""
        record = {
            "日期": "2026-01-01",
            "地区": "海南",
            "节点名称": "220kV平和站.220kV#1M",
            "电价": [100.0] * 95,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "invalid.json"
            source_path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
            result = extract_and_aggregate(source_path)
        self.assertEqual(result["invalid_price_arrays"], 1)
        self.assertEqual(result["rows"]["220kV"], [])


if __name__ == "__main__":
    unittest.main()
