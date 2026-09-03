"""匈牙利电价处理逻辑的必要单元测试。"""

import pandas as pd

from SRC.hungary_price_processing import aggregate_hourly_records, parse_interval_start


def test_parse_interval_with_timezone_marker() -> None:
    """区间文本中的 CET/CEST 标记不应影响本地时间起点解析。"""
    parsed = parse_interval_start("27/10/2024 02:00:00 - 27/10/2024 03:00:00 (CET)")
    assert parsed == pd.Timestamp("2024-10-27 02:00:00")


def test_15_minute_prices_average_and_convert_units() -> None:
    """四个15分钟 EUR/MWh 价格应先平均，再除以1000。"""
    records = pd.DataFrame(
        {
            "timestamp": pd.to_datetime(
                ["2025-01-01 00:00", "2025-01-01 00:15", "2025-01-01 00:30", "2025-01-01 00:45"]
            ),
            "price_mwh": [100.0, 200.0, 300.0, 400.0],
        }
    )
    result = aggregate_hourly_records(records)
    assert result.loc[0, "price_eur_kwh"] == 0.25
    assert result.loc[0, "source_points"] == 4


def test_dst_repeated_hour_is_averaged_and_missing_hour_is_not_invented() -> None:
    """重复小时保留为一个平均值，春季不存在的小时不被填充。"""
    timestamps = pd.to_datetime(
        [
            "2025-03-30 01:00",
            "2025-03-30 03:00",
            *[f"2025-10-26 02:{minute:02d}" for minute in (0, 15, 30, 45)] * 2,
        ]
    )
    records = pd.DataFrame({"timestamp": timestamps, "price_mwh": range(1, len(timestamps) + 1)})
    result = aggregate_hourly_records(records)
    assert not ((result["date"] == "2025-03-30") & (result["hour"] == 2)).any()
    repeated = result[(result["date"] == "2025-10-26") & (result["hour"] == 2)].iloc[0]
    assert repeated["source_points"] == 8
    assert repeated["price_eur_kwh"] == sum(range(3, 11)) / 8 / 1000
