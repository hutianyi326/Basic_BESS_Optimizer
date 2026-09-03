"""提取并聚合海南平和站 220 千伏及 110 千伏电价数据。"""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


SOURCE_UNIT = "元/MWh"
OUTPUT_UNIT = "元/kWh"
UNIT_FACTOR = 1000.0
TARGET_NODES = {
    "220kV": {
        "220kV平和站.220kV#1M",
        "220kV平和站.220kV#2M",
    },
    "110kV": {
        "220kV平和站.110kV#1M",
        "220kV平和站.110kV#2M",
        "220kV平和站.110kV#3M",
    },
}


def iter_json_records(json_path: Path) -> Iterable[dict[str, Any]]:
    """逐行读取 JSON 数据数组中的记录，避免一次性加载近 1 GB 文件。"""
    with json_path.open("r", encoding="utf-8") as source_file:
        for line_number, line in enumerate(source_file, start=1):
            if not line.lstrip().startswith("{"):
                continue
            try:
                record = json.loads(line.rstrip().rstrip(","))
            except json.JSONDecodeError:
                # 文件当前每条数据占一行；非记录行或未来格式变化不应中断其他数据读取。
                continue
            if isinstance(record, dict) and {"日期", "地区", "节点名称", "电价"}.issubset(record):
                record["_line_number"] = line_number
                yield record


def hour_values_from_quarter_prices(prices: list[Any]) -> list[float | None]:
    """将 96 个 15 分钟电价按四个点聚合为 24 个小时均价，并换算单位。"""
    if len(prices) != 96:
        return [None] * 24
    hourly_values: list[float | None] = []
    for hour in range(24):
        quarter_values = prices[hour * 4 : hour * 4 + 4]
        numeric_values = [float(value) for value in quarter_values if isinstance(value, (int, float)) and math.isfinite(float(value))]
        if len(numeric_values) != 4:
            hourly_values.append(None)
        else:
            hourly_values.append(sum(numeric_values) / len(numeric_values) / UNIT_FACTOR)
    return hourly_values


def extract_and_aggregate(json_path: Path) -> dict[str, Any]:
    """筛选目标节点并计算日期-小时-电压等级的算术平均电价。"""
    sums: dict[tuple[str, str, int], float] = defaultdict(float)
    counts: dict[tuple[str, str, int], int] = defaultdict(int)
    node_record_counts: dict[tuple[str, str], int] = defaultdict(int)
    node_dates: dict[tuple[str, str], set[str]] = defaultdict(set)
    total_records = 0
    selected_records = 0
    invalid_price_arrays = 0

    reverse_nodes = {node: voltage for voltage, nodes in TARGET_NODES.items() for node in nodes}
    for record in iter_json_records(json_path):
        total_records += 1
        if record.get("地区") != "海南":
            continue
        node_name = record.get("节点名称")
        voltage = reverse_nodes.get(node_name)
        if voltage is None:
            continue
        selected_records += 1
        date_text = str(record.get("日期"))
        node_key = (voltage, node_name)
        node_record_counts[node_key] += 1
        node_dates[node_key].add(date_text)
        hourly_values = hour_values_from_quarter_prices(record.get("电价", []))
        if all(value is None for value in hourly_values):
            invalid_price_arrays += 1
            continue
        for hour, value in enumerate(hourly_values):
            if value is None:
                continue
            key = (voltage, date_text, hour)
            sums[key] += value
            counts[key] += 1

    rows: dict[str, list[dict[str, Any]]] = {"220kV": [], "110kV": []}
    for voltage in rows:
        keys = sorted((key for key in sums if key[0] == voltage), key=lambda item: (item[1], item[2]))
        for _, date_text, hour in keys:
            key = (voltage, date_text, hour)
            rows[voltage].append(
                {
                    "date": date_text,
                    "hour": hour,
                    "price": sums[key] / counts[key],
                    "node_count": counts[key],
                }
            )

    node_summary = []
    for voltage in ("220kV", "110kV"):
        for node_name in sorted(TARGET_NODES[voltage]):
            key = (voltage, node_name)
            node_summary.append(
                {
                    "voltage": voltage,
                    "node": node_name,
                    "record_count": node_record_counts.get(key, 0),
                    "date_count": len(node_dates.get(key, set())),
                }
            )

    return {
        "source_file": str(json_path),
        "source_unit": SOURCE_UNIT,
        "output_unit": OUTPUT_UNIT,
        "unit_conversion": "源值 ÷ 1000；1 元/MWh = 0.001 元/kWh",
        "region": "海南",
        "station_label_in_source": "平和站（用户称和平变）",
        "total_json_records": total_records,
        "selected_records": selected_records,
        "invalid_price_arrays": invalid_price_arrays,
        "target_nodes": node_summary,
        "rows": rows,
    }


def main() -> None:
    """解析命令行参数并输出可供 Excel 报告使用的中间 JSON。"""
    parser = argparse.ArgumentParser(description="Extract Hainan Pinghe station hourly prices")
    parser.add_argument("--input", type=Path, required=True, help="source JSON path")
    parser.add_argument("--output", type=Path, required=True, help="intermediate JSON output path")
    args = parser.parse_args()
    result = extract_and_aggregate(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: result[key] for key in ("total_json_records", "selected_records", "invalid_price_arrays")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
