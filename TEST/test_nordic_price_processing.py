"""芬兰和瑞典电价小时聚合逻辑的必要单元测试。"""

import pandas as pd

from SRC.nordic_price_processing import aggregate_hourly_records, parse_interval_start


def test_parse_interval_start_uses_local_start() -> None:
    """区间文本应解析为本地时间起点。"""

    parsed = parse_interval_start("27/10/2024 02:00:00 - 27/10/2024 03:00:00 (CET)")
    assert parsed == pd.Timestamp("2024-10-27 02:00:00")


def test_hourly_average_converts_eur_mwh_to_eur_kwh() -> None:
    """四个 15 分钟 EUR/MWh 价格应先平均，再除以 1000。"""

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


def test_dst_missing_hour_is_not_filled_and_repeated_hour_is_averaged() -> None:
    """春季缺失小时不补值，秋季重复小时合并为一个算术平均值。"""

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
