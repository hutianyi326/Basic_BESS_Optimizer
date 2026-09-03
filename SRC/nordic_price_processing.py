"""整理芬兰和瑞典日前电价，并将源数据转换为小时 EUR/kWh。"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd


INTERVAL_START_RE = re.compile(r"(\d{2}/\d{2}/\d{4}\s+\d{2}:\d{2}:\d{2})")


def parse_interval_start(value: Any) -> pd.Timestamp | None:
    """从区间文本中提取本地时间起点，忽略末尾的时区说明。"""

    if pd.isna(value):
        return None
    match = INTERVAL_START_RE.search(str(value))
    if not match:
        return None
    return pd.to_datetime(match.group(1), dayfirst=True, errors="coerce")


def aggregate_hourly_records(records: pd.DataFrame) -> pd.DataFrame:
    """按本地日期和小时平均源价格，并将 EUR/MWh 换算为 EUR/kWh。

    公式：小时电价（EUR/kWh）=
    同一日期和小时内源电价（EUR/MWh）的算术平均值 ÷ 1000。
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


def _summarize_file(file_name: str, raw: pd.DataFrame, hourly: pd.DataFrame) -> dict[str, Any]:
    """生成单个源文件的记录数、粒度和夏令时质量摘要。"""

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
        expected = {
            (date.strftime("%Y-%m-%d"), hour)
            for date in pd.date_range(start_date, end_date, freq="D")
            for hour in range(24)
        }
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
        "file": file_name,
        "resolution": resolution,
        "raw_rows": int(len(raw)),
        "valid_rows": int(len(valid)),
        "invalid_time_rows": int(raw["timestamp"].isna().sum()),
        "invalid_price_rows": int(raw["price_mwh"].isna().sum()),
        "source_start_date": start_date,
        "source_end_date": end_date,
        "aggregated_rows": int(len(hourly)),
        "missing_local_hours": missing,
        "repeated_local_hours": repeated,
    }


def read_country_folder(source_dir: str | Path) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """读取国家目录内所有 Excel 文件的区间起点和源电价。"""

    source_dir = Path(source_dir)
    frames: list[pd.DataFrame] = []
    file_stats: list[dict[str, Any]] = []
    for source_path in sorted(source_dir.glob("*.xlsx")):
        workbook = pd.ExcelFile(source_path)
        for sheet_name in workbook.sheet_names:
            raw_sheet = pd.read_excel(
                source_path,
                sheet_name=sheet_name,
                header=None,
                skiprows=7,
                usecols=[0, 1],
            )
            raw_sheet.columns = ["interval", "price_mwh"]
            parsed = pd.DataFrame(
                {
                    "timestamp": raw_sheet["interval"].map(parse_interval_start),
                    "price_mwh": pd.to_numeric(raw_sheet["price_mwh"], errors="coerce"),
                }
            )
            hourly = aggregate_hourly_records(parsed)
            file_stats.append(_summarize_file(source_path.name, parsed, hourly))
            frames.append(parsed)
    if not frames:
        raise ValueError(f"目录内未找到 Excel 文件: {source_dir}")
    return pd.concat(frames, ignore_index=True), file_stats


def build_country_price_data(country: str, source_dir: str | Path) -> dict[str, Any]:
    """构建单个国家的小时 EUR/kWh 电价数据集和质量摘要。"""

    all_records, file_stats = read_country_folder(source_dir)
    hourly = aggregate_hourly_records(all_records).sort_values(["date", "hour"]).reset_index(drop=True)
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
        "country": country,
        "source_dir": str(Path(source_dir)),
        "source_files": [item["file"] for item in file_stats],
        "source_unit": "EUR/MWh",
        "output_unit": "EUR/kWh",
        "unit_conversion": "同一日期、小时内先算术平均，再除以 1000",
        "aggregation": "按区间起点的本地日期和小时聚合；小时源数据保留，15分钟源数据按小时平均",
        "dst_policy": "春季缺失本地小时不补值；秋季重复本地小时保留并按全部源点算术平均",
        "rows": rows,
        "file_stats": file_stats,
    }


def main() -> None:
    """将国家目录整理为中间 JSON，供 Excel 生成步骤使用。"""

    parser = argparse.ArgumentParser(description="Aggregate Nordic day-ahead prices into hourly EUR/kWh")
    parser.add_argument("--country", required=True)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = build_country_price_data(args.country, args.input_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"country": args.country, "rows": len(result["rows"]), "file_stats": result["file_stats"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
