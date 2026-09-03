"""整理匈牙利日前电价，并将源数据转换为小时 EUR/kWh。"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd


INTERVAL_START_RE = re.compile(r"(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})")


def parse_interval_start(value: Any) -> pd.Timestamp | None:
    """从包含时区标记的区间文本中提取本地时间起点。"""
    if pd.isna(value):
        return None
    match = INTERVAL_START_RE.search(str(value))
    if not match:
        return None
    return pd.to_datetime(match.group(1), dayfirst=True, errors="coerce")


def aggregate_hourly_records(records: pd.DataFrame) -> pd.DataFrame:
    """按本地日期和小时对源电价做算术平均，并将 EUR/MWh 转为 EUR/kWh。

    公式：小时电价（EUR/kWh）= 同一日期小时内源电价（EUR/MWh）的算术平均值 ÷ 1000。
    """
    valid = records.dropna(subset=["timestamp", "price_mwh"]).copy()
    valid["date"] = valid["timestamp"].dt.strftime("%Y-%m-%d")
    valid["hour"] = valid["timestamp"].dt.hour.astype(int)
    grouped = (
        valid.groupby(["date", "hour"], sort=True, as_index=False)
        .agg(price_mwh=("price_mwh", "mean"), source_points=("price_mwh", "size"))
    )
    grouped["price_eur_kwh"] = grouped["price_mwh"] / 1000.0
    return grouped[["date", "hour", "price_eur_kwh", "source_points"]]


def _summarize_sheet(sheet_name: str, raw: pd.DataFrame, aggregated: pd.DataFrame) -> dict[str, Any]:
    """生成一个工作表的清洗、覆盖范围和夏令时质量摘要。"""
    valid = raw.dropna(subset=["timestamp", "price_mwh"]).copy()
    minutes = sorted(valid["timestamp"].dt.minute.unique().tolist()) if not valid.empty else []
    resolution = "15分钟" if set(minutes).issubset({0, 15, 30, 45}) and len(minutes) > 1 else "小时"
    normal_points = 4 if resolution == "15分钟" else 1
    if valid.empty:
        start_date = end_date = None
        missing = repeated = []
    else:
        valid["date"] = valid["timestamp"].dt.strftime("%Y-%m-%d")
        valid["hour"] = valid["timestamp"].dt.hour.astype(int)
        counts = valid.groupby(["date", "hour"]).size().reset_index(name="source_points")
        start_date = valid["date"].min()
        end_date = valid["date"].max()
        all_dates = pd.date_range(start_date, end_date, freq="D")
        expected = {(date.strftime("%Y-%m-%d"), hour) for date in all_dates for hour in range(24)}
        observed = set(zip(counts["date"], counts["hour"]))
        missing = [
            {"date": date, "hour": int(hour)}
            for date, hour in sorted(expected - observed)
        ]
        repeated = [
            {"date": row.date, "hour": int(row.hour), "source_points": int(row.source_points)}
            for row in counts.itertuples(index=False)
            if row.source_points > normal_points
        ]

    return {
        "sheet": sheet_name,
        "resolution": resolution,
        "raw_rows": int(len(raw)),
        "valid_rows": int(len(valid)),
        "invalid_time_rows": int(raw["timestamp"].isna().sum()),
        "invalid_price_rows": int(raw["price_mwh"].isna().sum()),
        "source_start_date": start_date,
        "source_end_date": end_date,
        "aggregated_rows": int(len(aggregated)),
        "minute_marks": [int(value) for value in minutes],
        "missing_local_hours": missing,
        "repeated_local_hours": repeated,
    }


def read_hungary_workbook(source_path: str | Path) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """读取三个年度工作表的区间起点和 EUR/MWh 电价。"""
    source_path = Path(source_path)
    frames: list[pd.DataFrame] = []
    sheet_stats: list[dict[str, Any]] = []
    excel = pd.ExcelFile(source_path)
    for sheet_name in excel.sheet_names:
        raw_sheet = pd.read_excel(source_path, sheet_name=sheet_name, header=None, skiprows=7, usecols=[0, 1])
        raw_sheet.columns = ["interval", "price_mwh"]
        parsed = pd.DataFrame(
            {
                "timestamp": raw_sheet["interval"].map(parse_interval_start),
                "price_mwh": pd.to_numeric(raw_sheet["price_mwh"], errors="coerce"),
            }
        )
        hourly = aggregate_hourly_records(parsed)
        sheet_stats.append(_summarize_sheet(str(sheet_name), parsed, hourly))
        frames.append(parsed)
    return pd.concat(frames, ignore_index=True), sheet_stats


def build_hungary_price_data(source_path: str | Path) -> dict[str, Any]:
    """构建可供 Excel 输出使用的匈牙利小时电价数据集。"""
    all_records, sheet_stats = read_hungary_workbook(source_path)
    hourly = aggregate_hourly_records(all_records)
    hourly = hourly.sort_values(["date", "hour"]).reset_index(drop=True)
    rows = [
        {
            "date": row.date,
            "hour": int(row.hour),
            "price_eur_kwh": float(row.price_eur_kwh),
            "source_points": int(row.source_points),
        }
        for row in hourly.itertuples(index=False)
    ]
    return {
        "source_file": str(Path(source_path)),
        "source_unit": "EUR/MWh",
        "output_unit": "EUR/kWh",
        "unit_conversion": "源值 ÷ 1000",
        "aggregation": "同一日期、小时内源电价算术平均；15分钟数据每小时通常包含4个点",
        "dst_policy": "按区间起点的本地日期和小时聚合；春季缺失小时不补值，秋季重复小时按所有观测值平均",
        "rows": rows,
        "sheet_stats": sheet_stats,
    }


def main() -> None:
    """将源 Excel 整理为中间 JSON，供表格生成步骤使用。"""
    parser = argparse.ArgumentParser(description="Process Hungarian DAM prices into hourly EUR/kWh data")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = build_hungary_price_data(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"rows": len(result["rows"]), "sheet_stats": result["sheet_stats"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
