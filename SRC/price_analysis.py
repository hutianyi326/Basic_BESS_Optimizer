"""电价分析的数据读取、清洗和质量检查接口。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import warnings
from typing import Dict, Iterable, List, Optional, Union

import numpy as np
import pandas as pd

try:
    import chinese_calendar
except ImportError:  # pragma: no cover - 由运行时依赖检查给出明确错误。
    chinese_calendar = None


ColumnReference = Union[str, int]


@dataclass(frozen=True)
class PriceQualitySummary:
    """记录价格数据读取、筛选和完整日检查结果。"""

    raw_rows: int
    valid_rows: int
    analysis_rows: int
    complete_days: int
    excluded_days: int
    invalid_date_rows: int
    invalid_hour_rows: int
    invalid_price_rows: int
    filtered_out_rows: int
    duplicate_hour_rows: int
    missing_hours: Dict[str, List[int]]
    duplicate_hours: Dict[str, List[int]]
    excluded_dates: List[str]
    min_date: Optional[str]
    max_date: Optional[str]

    def to_dict(self) -> dict:
        """将质量摘要转换为便于报告导出的字典。"""

        return asdict(self)


@dataclass(frozen=True)
class PriceDataset:
    """封装标准化价格数据、来源信息和质量摘要。"""

    data: pd.DataFrame
    quality: PriceQualitySummary
    source_file: str
    source_sheet: str
    price_unit: str

    def to_dict(self) -> dict:
        """将数据集元信息和质量摘要转换为可序列化结构。"""

        return {
            "source_file": self.source_file,
            "source_sheet": self.source_sheet,
            "price_unit": self.price_unit,
            "quality": self.quality.to_dict(),
        }


@dataclass(frozen=True)
class OptimizerComparison:
    """封装可选储能优化结果的匹配状态和日度数据。"""

    status: str
    message: str
    data: pd.DataFrame
    metadata_status: str = "NOT_CHECKED"
    metadata_message: str = "未执行优化结果元数据检查。"
    metadata: Dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class CaptureRateConfig:
    """定义 T5 简单现货套利收益使用的用户参数。

    未显式提供的参数由 T5 默认值补齐。``capacity_kwh`` 和
    ``charge_cost_per_kwh`` 是旧接口兼容别名。
    """

    power_kw: Optional[float] = None
    capacity_kwh: Optional[float] = None
    opportunity_metric: str = "daily_consecutive_2h_spread"
    charge_efficiency: Optional[float] = None
    discharge_efficiency: Optional[float] = None
    charge_cost_per_kwh: Optional[float] = None
    discharge_cost_per_kwh: float = 0.0
    grid_usage_fee_per_kwh: float = 0.0
    window_hours: int = 2
    nominal_capacity_kwh: Optional[float] = None
    usable_capacity_kwh: Optional[float] = None
    dod: Optional[float] = None
    charging_cost: Optional[float] = None
    profit_discount: float = 1.0
    # 旧调用兼容字段；解析器不信任调用值，实际来源始终由内部流程决定。
    parameter_source: str = "USER_CONFIG"


@dataclass(frozen=True)
class ResolvedCaptureRateParameters:
    """封装完成默认值、用户值或 MILP 元数据解析后的 T5 参数。"""

    power_kw: float
    nominal_capacity_kwh: float
    usable_capacity_kwh: float
    dod: float
    charge_efficiency: float
    discharge_efficiency: float
    charging_cost: float
    opportunity_metric: str
    window_hours: int
    parameter_source: str


@dataclass(frozen=True)
class CaptureRateResult:
    """封装捕获率计算状态、说明和逐日对账数据。"""

    status: str
    message: str
    data: pd.DataFrame


def _empty_comparison_frame() -> pd.DataFrame:
    """创建没有可用优化结果时的标准空表。"""

    return pd.DataFrame(
        columns=[
            "date",
            "optimizer_profit",
            "optimizer_income",
            "optimizer_cost",
            "optimizer_q_charge",
            "optimizer_q_discharge",
            "optimizer_daily_use_cycle",
        ]
    )


def _empty_capture_rate_frame() -> pd.DataFrame:
    """创建没有可用捕获率对账结果时的标准空表。"""

    return pd.DataFrame(
        columns=[
            "date",
            "opportunity_metric",
            "high_avg_price",
            "low_avg_price",
            "price_spread",
            "power_kw",
            "nominal_capacity_kwh",
            "usable_capacity_kwh",
            "dod",
            "charge_efficiency",
            "discharge_efficiency",
            "charging_cost",
            "charge_energy_kwh",
            "discharge_energy_kwh",
            "simple_spot_theoretical_profit",
            "simple_spot_arbitrage_ratio",
            "comparison_status",
            "parameter_source",
            "independent_charge_price_present",
            "price_source_note",
            "theoretical_opportunity_profit",
            "optimizer_profit",
            "capture_rate",
            "capture_rate_status",
        ]
    )


def _load_optimizer_metadata(result_path: Path) -> tuple[str, str, Dict[str, object]]:
    """读取优化结果 Run_Metadata 工作表并返回状态、说明和键值元数据。"""

    try:
        raw = pd.read_excel(result_path, sheet_name="Run_Metadata")
    except ValueError:
        return "MISSING", "优化结果没有 Run_Metadata 工作表。", {}
    except Exception as exc:
        return "INVALID", f"读取 Run_Metadata 失败: {exc}", {}

    if not {"Parameter", "Value"}.issubset(raw.columns):
        return "INVALID", "Run_Metadata 缺少 Parameter 或 Value 列。", {}
    metadata = {
        str(parameter): value
        for parameter, value in zip(raw["Parameter"], raw["Value"])
        if pd.notna(parameter)
    }
    if not metadata:
        return "INVALID", "Run_Metadata 为空。", {}
    return "PRESENT", "已读取优化结果运行元数据。", metadata


def _metadata_value_matches(key: str, actual: object, expected: object) -> bool:
    """按字段类型比较优化结果元数据和当前分析期望值。"""

    if key == "input_file":
        try:
            return Path(str(actual)).resolve() == Path(str(expected)).resolve()
        except OSError:
            return str(actual) == str(expected)
    if isinstance(expected, bool):
        return _metadata_bool(actual) is expected
    if isinstance(expected, (int, float)) and not isinstance(expected, bool):
        actual_number = pd.to_numeric(pd.Series([actual]), errors="coerce").iloc[0]
        return pd.notna(actual_number) and bool(np.isclose(float(actual_number), float(expected)))
    return str(actual).strip() == str(expected).strip()


def _metadata_bool(value: object) -> Optional[bool]:
    """将 Excel 元数据中的布尔值安全转换为 ``bool``。"""

    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    return None


def _finite_metadata_number(metadata: Dict[str, object], key: str) -> Optional[float]:
    """读取一个有限数值型元数据字段；缺失或无效时返回 ``None``。"""

    value = pd.to_numeric(pd.Series([metadata.get(key)]), errors="coerce").iloc[0]
    if pd.isna(value) or not np.isfinite(float(value)):
        return None
    return float(value)


def _validate_t5_optimizer_metadata(metadata: Dict[str, object]) -> tuple[bool, str]:
    """校验 T5 自动对账所需的 MILP 参数、容量恒等式和收益语义。"""

    numeric_keys = (
        "power_kw",
        "capacity_kwh",
        "usable_capacity_kwh",
        "dod",
        "eff_charge",
        "eff_discharge",
        "charging_cost",
    )
    numbers = {key: _finite_metadata_number(metadata, key) for key in numeric_keys}
    missing = [key for key, value in numbers.items() if value is None]
    required_text = ("price_mode", "detail_profit_semantics")
    missing.extend(key for key in required_text if metadata.get(key) is None)
    if missing:
        return False, f"T5 关键元数据缺失或无效: {sorted(set(missing))}"

    if numbers["power_kw"] <= 0 or numbers["capacity_kwh"] <= 0:
        return False, "power_kw 和 capacity_kwh 必须大于 0。"
    if not 0 < numbers["dod"] <= 1:
        return False, "dod 必须位于 (0, 1]。"
    if not 0 < numbers["eff_charge"] <= 1 or not 0 < numbers["eff_discharge"] <= 1:
        return False, "充放电效率必须位于 (0, 1]。"
    if numbers["charging_cost"] < 0:
        return False, "charging_cost 不能小于 0。"

    expected_usable = numbers["capacity_kwh"] * numbers["dod"]
    if not np.isclose(numbers["usable_capacity_kwh"], expected_usable, rtol=1e-9, atol=1e-6):
        return False, "usable_capacity_kwh 与 capacity_kwh × dod 不自洽。"

    if str(metadata["price_mode"]).strip() not in {"single_price", "separate_charging_price"}:
        return False, "price_mode 必须为 single_price 或 separate_charging_price。"
    if str(metadata["detail_profit_semantics"]).strip() not in {"raw_objective_profit", "settlement_profit"}:
        return False, "Detail 收益语义无法识别。"
    required_flags = {
        "detail_profit_includes_charging_cost": True,
        "detail_profit_includes_grid_usage_fee": False,
        "detail_profit_includes_discount": False,
    }
    for key, expected in required_flags.items():
        if _metadata_bool(metadata.get(key)) is not expected:
            return False, f"{key} 与简单现货套利收益口径不一致。"
    if str(metadata["detail_profit_semantics"]).strip() == "settlement_profit":
        if _metadata_bool(metadata.get("detail_profit_includes_price_spread_threshold")) is not False:
            return False, "结算收益必须明确不含优化阈值。"
        threshold = _finite_metadata_number(metadata, "price_spread_threshold")
        if threshold is None or threshold < 0:
            return False, "price_spread_threshold 必须为有限非负数。"
    return True, "T5 关键元数据完整且内部自洽。"


def _check_optimizer_metadata(
    metadata: Dict[str, object],
    expected_metadata: Optional[Dict[str, object]],
    initial_status: str,
    initial_message: str,
) -> tuple[str, str]:
    """检查优化结果元数据是否与当前电价分析和 T5 参数一致。"""

    if initial_status != "PRESENT":
        return initial_status, initial_message
    if expected_metadata is None:
        return initial_status, initial_message

    mismatches = []
    for key, expected in expected_metadata.items():
        actual = metadata.get(key)
        if actual is None or not _metadata_value_matches(key, actual, expected):
            mismatches.append(f"{key}: 期望 {expected}，实际 {actual}")
    if mismatches:
        return "MISMATCH", "优化结果元数据不匹配；" + "；".join(mismatches[:5])
    is_valid, validation_message = _validate_t5_optimizer_metadata(metadata)
    if not is_valid:
        return "INVALID", validation_message
    return "MATCHED", "优化结果元数据与当前分析来源及 T5 收益口径一致。"


def _resolve_column(frame: pd.DataFrame, reference: ColumnReference, field_name: str) -> str:
    """根据列名或零基列号解析输入字段，并在字段不存在时抛出明确错误。"""

    if isinstance(reference, int):
        if reference < 0 or reference >= len(frame.columns):
            raise ValueError(f"{field_name} 列索引超出范围: {reference}")
        return str(frame.columns[reference])

    if reference not in frame.columns:
        raise ValueError(f"未找到 {field_name} 列: {reference}")
    return str(reference)


def _parse_date_bound(value: Optional[Union[str, pd.Timestamp]], field_name: str) -> Optional[pd.Timestamp]:
    """解析可选日期边界，并拒绝无法识别的日期字符串。"""

    if value is None:
        return None

    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        raise ValueError(f"{field_name} 无法解析为日期: {value}")
    return pd.Timestamp(parsed).normalize()


def _date_key(value: pd.Timestamp) -> str:
    """将日期转换为稳定的 ISO 日期字符串。"""

    return pd.Timestamp(value).strftime("%Y-%m-%d")


def load_price_data(
    file_path: Union[str, Path],
    sheet_name: str = "Input-山西吕梁",
    date_column: ColumnReference = "日期",
    hour_column: ColumnReference = "时",
    price_column: ColumnReference = "执行电价",
    price_unit: str = "RMB/kWh",
    start_date: Optional[Union[str, pd.Timestamp]] = None,
    end_date: Optional[Union[str, pd.Timestamp]] = None,
) -> PriceDataset:
    """读取并标准化 Excel 小时电价数据，只保留完整 24 小时日期。

    输入表必须包含日期、小时和价格字段。日期边界为闭区间；无效记录、
    不完整日期和重复小时会被排除，但所有问题都会保存在质量摘要中。
    该函数只调用 ``pandas.read_excel`` 读取数据，不会写回或修改输入文件。
    """

    try:
        raw = pd.read_excel(file_path, sheet_name=sheet_name)
    except Exception as exc:
        raise RuntimeError(f"读取电价 Excel 失败: {exc}") from exc

    if not isinstance(raw, pd.DataFrame):
        raise TypeError("电价工作表读取结果不是 DataFrame")

    raw_rows = len(raw)
    date_name = _resolve_column(raw, date_column, "日期")
    hour_name = _resolve_column(raw, hour_column, "小时")
    price_name = _resolve_column(raw, price_column, "价格")

    parsed_date = pd.to_datetime(raw[date_name], errors="coerce").dt.normalize()
    parsed_hour = pd.to_numeric(raw[hour_name], errors="coerce")
    parsed_price = pd.to_numeric(raw[price_name], errors="coerce")

    invalid_date_mask = parsed_date.isna()
    invalid_hour_mask = (
        parsed_hour.isna()
        | (parsed_hour % 1 != 0)
        | (parsed_hour < 0)
        | (parsed_hour > 23)
    )
    invalid_price_mask = parsed_price.isna() | ~np.isfinite(parsed_price)
    valid_mask = ~(invalid_date_mask | invalid_hour_mask | invalid_price_mask)

    cleaned = pd.DataFrame(
        {
            "date": parsed_date,
            "hour": parsed_hour,
            "price": parsed_price,
        }
    ).loc[valid_mask].copy()
    cleaned["hour"] = cleaned["hour"].astype(int)
    cleaned["price"] = cleaned["price"].astype(float)

    start = _parse_date_bound(start_date, "start_date")
    end = _parse_date_bound(end_date, "end_date")
    if start is not None and end is not None and start > end:
        raise ValueError("start_date 不能晚于 end_date")

    range_mask = pd.Series(True, index=cleaned.index)
    if start is not None:
        range_mask &= cleaned["date"] >= start
    if end is not None:
        range_mask &= cleaned["date"] <= end
    filtered_out_rows = int((~range_mask).sum())
    cleaned = cleaned.loc[range_mask].copy()
    cleaned = cleaned.sort_values(["date", "hour"]).reset_index(drop=True)

    missing_hours: Dict[str, List[int]] = {}
    duplicate_hours: Dict[str, List[int]] = {}
    excluded_dates: List[str] = []
    complete_groups: List[pd.DataFrame] = []
    duplicate_hour_rows = 0

    for date_value, group in cleaned.groupby("date", sort=True):
        date_key = _date_key(date_value)
        hour_values = group["hour"].tolist()
        distinct_hours = set(hour_values)
        missing = sorted(set(range(24)) - distinct_hours)
        duplicates = sorted({hour for hour in distinct_hours if hour_values.count(hour) > 1})
        duplicate_rows = int(group["hour"].duplicated(keep=False).sum())
        duplicate_hour_rows += duplicate_rows

        if missing:
            missing_hours[date_key] = missing
        if duplicates:
            duplicate_hours[date_key] = duplicates

        is_complete = len(group) == 24 and not missing and not duplicates
        if is_complete:
            complete_groups.append(group)
        else:
            excluded_dates.append(date_key)

    if complete_groups:
        analysis_data = pd.concat(complete_groups, ignore_index=True)
        analysis_data = analysis_data.sort_values(["date", "hour"]).reset_index(drop=True)
    else:
        analysis_data = pd.DataFrame(
            {
                "date": pd.Series(dtype="datetime64[ns]"),
                "hour": pd.Series(dtype="int64"),
                "price": pd.Series(dtype="float64"),
            }
        )

    min_date = _date_key(cleaned["date"].min()) if not cleaned.empty else None
    max_date = _date_key(cleaned["date"].max()) if not cleaned.empty else None
    quality = PriceQualitySummary(
        raw_rows=raw_rows,
        valid_rows=len(cleaned),
        analysis_rows=len(analysis_data),
        complete_days=len(complete_groups),
        excluded_days=len(excluded_dates),
        invalid_date_rows=int(invalid_date_mask.sum()),
        invalid_hour_rows=int(invalid_hour_mask.sum()),
        invalid_price_rows=int(invalid_price_mask.sum()),
        filtered_out_rows=filtered_out_rows,
        duplicate_hour_rows=duplicate_hour_rows,
        missing_hours=missing_hours,
        duplicate_hours=duplicate_hours,
        excluded_dates=excluded_dates,
        min_date=min_date,
        max_date=max_date,
    )

    return PriceDataset(
        data=analysis_data,
        quality=quality,
        source_file=str(Path(file_path)),
        source_sheet=sheet_name,
        price_unit=price_unit,
    )


def _validate_analysis_data(dataset: PriceDataset) -> pd.DataFrame:
    """校验分析输入并返回排序后的数据副本。"""

    required_columns = {"date", "hour", "price"}
    if not required_columns.issubset(dataset.data.columns):
        missing = sorted(required_columns - set(dataset.data.columns))
        raise ValueError(f"PriceDataset 缺少分析字段: {missing}")

    data = dataset.data.loc[:, ["date", "hour", "price"]].copy()
    if data.empty:
        return data

    data["date"] = pd.to_datetime(data["date"], errors="coerce").dt.normalize()
    data["hour"] = pd.to_numeric(data["hour"], errors="coerce")
    data["price"] = pd.to_numeric(data["price"], errors="coerce")
    if data[["date", "hour", "price"]].isna().any().any():
        raise ValueError("PriceDataset 包含无法用于分析的空日期、小时或价格")

    return data.sort_values(["date", "hour"]).reset_index(drop=True)


def classify_calendar_day(date_value: Union[str, pd.Timestamp]) -> Dict[str, object]:
    """按中国法定日历自动区分工作日、节假日和普通双休日。

    ``chinesecalendar`` 会识别调休补班。超出依赖支持年份时不根据星期
    猜测调休日，而是返回 ``UNSUPPORTED``，避免筛选图表产生静默误分组。
    """

    if chinese_calendar is None:
        raise RuntimeError("自动节假日分类需要安装 requirements.txt 中的 chinesecalendar")

    date = pd.Timestamp(date_value).date()
    try:
        workday = bool(chinese_calendar.is_workday(date))
        _, holiday_name = chinese_calendar.get_holiday_detail(date)
    except NotImplementedError:
        return {
            "day_type": "UNSUPPORTED",
            "day_group": "UNSUPPORTED",
            "holiday_name": None,
            "calendar_status": "UNSUPPORTED_YEAR",
        }

    if workday:
        day_type = "WORKDAY"
    elif holiday_name:
        day_type = "HOLIDAY"
    else:
        day_type = "WEEKEND"
    return {
        "day_type": day_type,
        "day_group": "WORKDAY" if day_type == "WORKDAY" else "HOLIDAY_OR_WEEKEND",
        "holiday_name": holiday_name,
        "calendar_status": "SUPPORTED",
    }


def analyze_daily_trend(dataset: PriceDataset) -> pd.DataFrame:
    """计算完整日期的平均价、极值、价差和总体波动。"""

    data = _validate_analysis_data(dataset)
    if data.empty:
        return pd.DataFrame(
            columns=[
                "date",
                "year",
                "month",
                "day",
                "sample_count",
                "average_price",
                "min_price",
                "max_price",
                "price_range",
                "std_price",
            ]
        )

    rows = []
    for date_value, group in data.groupby("date", sort=True):
        prices = group["price"].to_numpy(dtype=float)
        timestamp = pd.Timestamp(date_value)
        rows.append(
            {
                "date": timestamp.strftime("%Y-%m-%d"),
                "year": timestamp.year,
                "month": timestamp.month,
                "day": timestamp.day,
                "sample_count": int(len(prices)),
                "average_price": float(np.mean(prices)),
                "min_price": float(np.min(prices)),
                "max_price": float(np.max(prices)),
                "price_range": float(np.max(prices) - np.min(prices)),
                "std_price": float(np.std(prices, ddof=0)),
            }
        )

    return pd.DataFrame(rows)


def analyze_monthly_trend(dataset: PriceDataset) -> pd.DataFrame:
    """按月份汇总完整日的价格趋势指标。"""

    data = _validate_analysis_data(dataset)
    if data.empty:
        return pd.DataFrame(
            columns=[
                "year",
                "month",
                "year_month",
                "day_count",
                "sample_count",
                "average_price",
                "min_price",
                "max_price",
                "price_range",
                "std_price",
            ]
        )

    data["year"] = data["date"].dt.year
    data["month"] = data["date"].dt.month
    rows = []
    for (year, month), group in data.groupby(["year", "month"], sort=True):
        prices = group["price"].to_numpy(dtype=float)
        rows.append(
            {
                "year": int(year),
                "month": int(month),
                "year_month": f"{int(year):04d}-{int(month):02d}",
                "day_count": int(group["date"].nunique()),
                "sample_count": int(len(prices)),
                "average_price": float(np.mean(prices)),
                "min_price": float(np.min(prices)),
                "max_price": float(np.max(prices)),
                "price_range": float(np.max(prices) - np.min(prices)),
                "std_price": float(np.std(prices, ddof=0)),
            }
        )

    return pd.DataFrame(rows)


def analyze_annual_trend(dataset: PriceDataset) -> pd.DataFrame:
    """按年份汇总完整日价格，为长时间区间提供年度趋势。"""

    data = _validate_analysis_data(dataset)
    columns = [
        "year",
        "day_count",
        "sample_count",
        "average_price",
        "min_price",
        "max_price",
        "price_range",
        "std_price",
    ]
    if data.empty:
        return pd.DataFrame(columns=columns)

    data["year"] = data["date"].dt.year
    rows = []
    for year, group in data.groupby("year", sort=True):
        prices = group["price"].to_numpy(dtype=float)
        rows.append(
            {
                "year": int(year),
                "day_count": int(group["date"].nunique()),
                "sample_count": int(len(prices)),
                "average_price": float(np.mean(prices)),
                "min_price": float(np.min(prices)),
                "max_price": float(np.max(prices)),
                "price_range": float(np.max(prices) - np.min(prices)),
                "std_price": float(np.std(prices, ddof=0)),
            }
        )
    return pd.DataFrame(rows, columns=columns)


def analyze_hourly_distribution(dataset: PriceDataset) -> pd.DataFrame:
    """生成可按月份和日期类型筛选的逐日 0～23 点统计/热力图数据。"""

    data = _validate_analysis_data(dataset)
    hour_columns = [f"hour_{hour:02d}" for hour in range(24)]
    columns = [
        "date",
        "year",
        "year_month",
        "month",
        "day_type",
        "day_group",
        "holiday_name",
        "calendar_status",
        *hour_columns,
    ]
    if data.empty:
        return pd.DataFrame(columns=columns)

    pivot = data.pivot(index="date", columns="hour", values="price").reindex(columns=range(24))
    rows = []
    for date_value, prices in pivot.iterrows():
        timestamp = pd.Timestamp(date_value)
        calendar_fields = classify_calendar_day(timestamp)
        row = {
            "date": timestamp.strftime("%Y-%m-%d"),
            "year": int(timestamp.year),
            "year_month": timestamp.strftime("%Y-%m"),
            "month": int(timestamp.month),
            **calendar_fields,
        }
        row.update({f"hour_{hour:02d}": float(prices.loc[hour]) for hour in range(24)})
        rows.append(row)
    return pd.DataFrame(rows, columns=columns)


def _hourly_five_number_summary(prices: pd.Series) -> Dict[str, object]:
    """按 Excel ``QUARTILE.INC`` 等价口径计算小时价格五数概括。

    四分位位置为 ``(n - 1) × p``，相邻样本之间采用线性插值。空样本的
    五个价格字段保持 ``NaN``，避免在报告和图表中虚构零价格。
    """

    values = pd.to_numeric(prices, errors="coerce").dropna().to_numpy(dtype=float)
    count = int(values.size)
    if count == 0:
        return {
            "count": 0,
            "min_price": np.nan,
            "q1_price": np.nan,
            "median_price": np.nan,
            "q3_price": np.nan,
            "max_price": np.nan,
        }

    try:
        q1_price, median_price, q3_price = np.quantile(
            values,
            [0.25, 0.5, 0.75],
            method="linear",
        )
    except TypeError:  # pragma: no cover - 兼容 NumPy 1.21 及更早版本。
        q1_price, median_price, q3_price = np.quantile(
            values,
            [0.25, 0.5, 0.75],
            interpolation="linear",
        )
    return {
        "count": count,
        "min_price": float(np.min(values)),
        "q1_price": float(q1_price),
        "median_price": float(median_price),
        "q3_price": float(q3_price),
        "max_price": float(np.max(values)),
    }


def analyze_hourly_distribution_stats(dataset: PriceDataset) -> pd.DataFrame:
    """预计算年月、跨年月份和日期类别组合下的小时五数概括。

    只生成 ``具体年月/ALL``、``ALL/具体月份`` 和 ``ALL/ALL`` 三类时间
    组合，防止年月与月份同时具体造成歧义。每个有效组合固定输出 0～23
    点，日期类别依次覆盖全部、工作日、法定节假日、普通双休日和合并
    非工作日。
    """

    columns = [
        "year_month_filter",
        "month_filter",
        "day_filter",
        "hour",
        "count",
        "min_price",
        "q1_price",
        "median_price",
        "q3_price",
        "max_price",
    ]
    distribution = analyze_hourly_distribution(dataset)
    year_month_values = sorted(distribution.get("year_month", pd.Series(dtype=str)).dropna().unique())
    period_filters = [
        ("ALL", "ALL"),
        *((str(year_month), "ALL") for year_month in year_month_values),
        *(("ALL", str(month)) for month in range(1, 13)),
    ]
    day_filters = ["ALL", "WORKDAY", "HOLIDAY", "WEEKEND", "HOLIDAY_OR_WEEKEND"]

    rows = []
    for year_month_filter, month_filter in period_filters:
        period_rows = distribution
        if year_month_filter != "ALL":
            period_rows = period_rows.loc[period_rows["year_month"] == year_month_filter]
        elif month_filter != "ALL":
            period_rows = period_rows.loc[period_rows["month"] == int(month_filter)]

        for day_filter in day_filters:
            if day_filter == "ALL":
                selected_rows = period_rows
            elif day_filter == "HOLIDAY_OR_WEEKEND":
                selected_rows = period_rows.loc[
                    period_rows["day_group"] == "HOLIDAY_OR_WEEKEND"
                ]
            else:
                selected_rows = period_rows.loc[period_rows["day_type"] == day_filter]

            for hour in range(24):
                summary = _hourly_five_number_summary(
                    selected_rows.get(f"hour_{hour:02d}", pd.Series(dtype=float))
                )
                rows.append(
                    {
                        "year_month_filter": year_month_filter,
                        "month_filter": month_filter,
                        "day_filter": day_filter,
                        "hour": hour,
                        **summary,
                    }
                )

    return pd.DataFrame(rows, columns=columns)


def analyze_hourly_change_matrix(dataset: PriceDataset) -> pd.DataFrame:
    """生成每天 1～23 点相对前一小时的变化矩阵，且不构造跨日变化。"""

    distribution = analyze_hourly_distribution(dataset)
    change_columns = [f"change_{hour:02d}" for hour in range(1, 24)]
    metadata_columns = [
        "date",
        "year",
        "year_month",
        "month",
        "day_type",
        "day_group",
        "holiday_name",
        "calendar_status",
    ]
    if distribution.empty:
        return pd.DataFrame(columns=[*metadata_columns, *change_columns])

    result = distribution.loc[:, metadata_columns].copy()
    for hour in range(1, 24):
        result[f"change_{hour:02d}"] = (
            distribution[f"hour_{hour:02d}"] - distribution[f"hour_{hour - 1:02d}"]
        )
    return result


def analyze_hourly_profile(dataset: PriceDataset) -> pd.DataFrame:
    """计算 0～23 点跨日的平均价、极值、样本数和波动。"""

    data = _validate_analysis_data(dataset)
    columns = [
        "hour",
        "day_count",
        "sample_count",
        "average_price",
        "min_price",
        "max_price",
        "std_price",
    ]
    if data.empty:
        return pd.DataFrame(columns=columns)

    rows = []
    for hour, group in data.groupby("hour", sort=True):
        prices = group["price"].to_numpy(dtype=float)
        rows.append(
            {
                "hour": int(hour),
                "day_count": int(group["date"].nunique()),
                "sample_count": int(len(prices)),
                "average_price": float(np.mean(prices)),
                "min_price": float(np.min(prices)),
                "max_price": float(np.max(prices)),
                "std_price": float(np.std(prices, ddof=0)),
            }
        )

    return pd.DataFrame(rows, columns=columns)


def analyze_hourly_change(dataset: PriceDataset) -> pd.DataFrame:
    """计算每天相邻小时 0-1 至 22-23 的价格绝对变化。"""

    data = _validate_analysis_data(dataset)
    columns = [
        "date",
        "from_hour",
        "to_hour",
        "from_price",
        "to_price",
        "price_change",
        "direction",
    ]
    if data.empty:
        return pd.DataFrame(columns=columns)

    rows = []
    for date_value, group in data.groupby("date", sort=True):
        hourly = group.set_index("hour")["price"].reindex(range(24))
        timestamp = pd.Timestamp(date_value)
        date_key = timestamp.strftime("%Y-%m-%d")
        for hour in range(23):
            from_price = float(hourly.loc[hour])
            to_price = float(hourly.loc[hour + 1])
            change = to_price - from_price
            direction = "up" if change > 0 else "down" if change < 0 else "flat"
            rows.append(
                {
                    "date": date_key,
                    "from_hour": hour,
                    "to_hour": hour + 1,
                    "from_price": from_price,
                    "to_price": to_price,
                    "price_change": float(change),
                    "direction": direction,
                }
            )

    return pd.DataFrame(rows, columns=columns)


def analyze_arbitrage_space(dataset: PriceDataset) -> pd.DataFrame:
    """计算每日非连续和连续 2 小时平均价差及对应窗口。"""

    data = _validate_analysis_data(dataset)
    columns = [
        "date",
        "daily_top2_avg_price",
        "daily_bottom2_avg_price",
        "daily_top2_hours",
        "daily_bottom2_hours",
        "daily_top2_spread",
        "daily_consecutive_high_2h_avg_price",
        "daily_consecutive_high_2h_start",
        "daily_consecutive_high_2h_end",
        "daily_consecutive_low_2h_avg_price",
        "daily_consecutive_low_2h_start",
        "daily_consecutive_low_2h_end",
        "daily_consecutive_2h_spread",
    ]
    if data.empty:
        return pd.DataFrame(columns=columns)

    rows = []
    for date_value, group in data.groupby("date", sort=True):
        hourly = group.set_index("hour")["price"].reindex(range(24))
        prices = hourly.to_numpy(dtype=float)
        timestamp = pd.Timestamp(date_value)

        ranked_high = group.sort_values(["price", "hour"], ascending=[False, True]).head(2)
        ranked_low = group.sort_values(["price", "hour"], ascending=[True, True]).head(2)
        top2_hours = sorted(ranked_high["hour"].astype(int).tolist())
        bottom2_hours = sorted(ranked_low["hour"].astype(int).tolist())
        top2_avg = float(ranked_high["price"].mean())
        bottom2_avg = float(ranked_low["price"].mean())

        window_avg = (prices[:-1] + prices[1:]) / 2.0
        high_start = int(np.argmax(window_avg))
        low_start = int(np.argmin(window_avg))
        high_avg = float(window_avg[high_start])
        low_avg = float(window_avg[low_start])

        rows.append(
            {
                "date": timestamp.strftime("%Y-%m-%d"),
                "daily_top2_avg_price": top2_avg,
                "daily_bottom2_avg_price": bottom2_avg,
                "daily_top2_hours": top2_hours,
                "daily_bottom2_hours": bottom2_hours,
                "daily_top2_spread": top2_avg - bottom2_avg,
                "daily_consecutive_high_2h_avg_price": high_avg,
                "daily_consecutive_high_2h_start": high_start,
                "daily_consecutive_high_2h_end": high_start + 1,
                "daily_consecutive_low_2h_avg_price": low_avg,
                "daily_consecutive_low_2h_start": low_start,
                "daily_consecutive_low_2h_end": low_start + 1,
                "daily_consecutive_2h_spread": high_avg - low_avg,
            }
        )

    return pd.DataFrame(rows, columns=columns)


def analyze_price_dataset(dataset: PriceDataset) -> Dict[str, pd.DataFrame]:
    """一次性返回趋势、可筛选小时分布、变化矩阵和套利分析结果。"""

    return {
        "daily_trend": analyze_daily_trend(dataset),
        "monthly_trend": analyze_monthly_trend(dataset),
        "annual_trend": analyze_annual_trend(dataset),
        "hourly_profile": analyze_hourly_profile(dataset),
        "hourly_distribution": analyze_hourly_distribution(dataset),
        "hourly_distribution_stats": analyze_hourly_distribution_stats(dataset),
        "hourly_change": analyze_hourly_change(dataset),
        "hourly_change_matrix": analyze_hourly_change_matrix(dataset),
        "arbitrage_space": analyze_arbitrage_space(dataset),
    }


def _comparison_dates(analysis_dates: Iterable[Union[str, pd.Timestamp]]) -> pd.DataFrame:
    """将分析日期整理为去重、排序的标准日期表。"""

    parsed = pd.to_datetime(pd.Series(list(analysis_dates)), errors="coerce").dropna()
    dates = sorted({_date_key(value) for value in parsed.dt.normalize()})
    return pd.DataFrame({"date": dates})


def load_optimizer_comparison(
    optimizer_result_path: Optional[Union[str, Path]],
    analysis_dates: Iterable[Union[str, pd.Timestamp]],
    detail_sheet_name: str = "Detail",
    expected_metadata: Optional[Dict[str, object]] = None,
) -> OptimizerComparison:
    """按日期读取可选优化结果，并与电价分析日期匹配。

    优化结果不是电价分析的前置条件。未配置、文件不存在、字段不完整或日期
    无法匹配时，函数返回状态和空值/部分匹配表，而不是阻断电价分析流程。
    """

    base = _comparison_dates(analysis_dates)
    if optimizer_result_path is None:
        return OptimizerComparison("NOT_CONFIGURED", "未提供优化结果文件，已跳过对比。", base)

    result_path = Path(optimizer_result_path)
    if not result_path.exists():
        return OptimizerComparison("NOT_FOUND", f"未找到优化结果文件: {result_path}", base)

    try:
        raw = pd.read_excel(result_path, sheet_name=detail_sheet_name)
    except Exception as exc:
        return OptimizerComparison("INVALID", f"读取优化结果失败: {exc}", base)

    required = {"Date", "Profit (RMB)"}
    missing = sorted(required - set(raw.columns))
    if missing:
        return OptimizerComparison("INVALID", f"优化结果缺少必要字段: {missing}", base)

    normalized = pd.DataFrame({
        "date": pd.to_datetime(raw["Date"], errors="coerce").dt.normalize(),
        "optimizer_profit": pd.to_numeric(raw["Profit (RMB)"], errors="coerce"),
    })
    optional_columns = {
        "Income (RMB)": "optimizer_income",
        "Cost (RMB)": "optimizer_cost",
        "Charge Quantity (kWh)": "optimizer_q_charge",
        "Discharge Quantity (kWh)": "optimizer_q_discharge",
        "Daily Use Cycle": "optimizer_daily_use_cycle",
    }
    for source, target in optional_columns.items():
        normalized[target] = (
            pd.to_numeric(raw[source], errors="coerce") if source in raw.columns else np.nan
        )

    normalized = normalized.dropna(subset=["date", "optimizer_profit"]).copy()
    normalized["date"] = normalized["date"].map(_date_key)
    normalized = normalized.drop_duplicates("date", keep="last")
    comparison_columns = [
        "date",
        "optimizer_profit",
        "optimizer_income",
        "optimizer_cost",
        "optimizer_q_charge",
        "optimizer_q_discharge",
        "optimizer_daily_use_cycle",
    ]
    merged = base.merge(normalized[comparison_columns], on="date", how="left")
    metadata_status, metadata_message, metadata = _load_optimizer_metadata(result_path)
    metadata_status, metadata_message = _check_optimizer_metadata(
        metadata,
        expected_metadata,
        metadata_status,
        metadata_message,
    )
    matched = int(merged["optimizer_profit"].notna().sum())
    expected = len(base)
    if matched == 0:
        status = "NO_MATCH"
        message = "优化结果文件有效，但没有日期与电价分析数据匹配。"
    elif matched < expected:
        status = "PARTIAL"
        message = f"优化结果已匹配 {matched}/{expected} 个分析日期。元数据状态：{metadata_status}。"
    else:
        status = "AVAILABLE"
        message = f"优化结果已匹配全部 {expected} 个分析日期。元数据状态：{metadata_status}。"

    return OptimizerComparison(
        status,
        message,
        merged,
        metadata_status=metadata_status,
        metadata_message=metadata_message,
        metadata=metadata,
    )


def _warn_ignored_t5_parameters(config: CaptureRateConfig) -> None:
    """对保留兼容但已退出 T5 公式的费用参数发出弃用警告。"""

    ignored = []
    if config.discharge_cost_per_kwh != 0:
        ignored.append("discharge_cost_per_kwh")
    if config.grid_usage_fee_per_kwh != 0:
        ignored.append("grid_usage_fee_per_kwh")
    if config.profit_discount != 1:
        ignored.append("profit_discount")
    if ignored:
        warnings.warn(
            f"{', '.join(ignored)} 已从 T5 简单现货套利公式中弃用并被忽略。",
            DeprecationWarning,
            stacklevel=3,
        )


def _compatible_alias_value(
    primary: Optional[float],
    alias: Optional[float],
    primary_name: str,
    alias_name: str,
) -> Optional[float]:
    """合并新旧参数名，并拒绝两个别名给出冲突数值。"""

    if primary is not None and alias is not None and not np.isclose(float(primary), float(alias)):
        raise ValueError(f"{primary_name} 与兼容别名 {alias_name} 的值不一致")
    return primary if primary is not None else alias


def _validate_resolved_capture_rate_parameters(parameters: ResolvedCaptureRateParameters) -> None:
    """校验解析后的 T5 参数范围和额定容量/DOD 恒等式。"""

    if parameters.power_kw <= 0 or parameters.nominal_capacity_kwh <= 0:
        raise ValueError("power_kw 和 nominal_capacity_kwh 必须大于 0")
    if not 0 < parameters.dod <= 1:
        raise ValueError("dod 必须位于 (0, 1]")
    if not 0 < parameters.charge_efficiency <= 1:
        raise ValueError("charge_efficiency 必须位于 (0, 1]")
    if not 0 < parameters.discharge_efficiency <= 1:
        raise ValueError("discharge_efficiency 必须位于 (0, 1]")
    if parameters.charging_cost < 0:
        raise ValueError("charging_cost 不能小于 0")
    expected_usable = parameters.nominal_capacity_kwh * parameters.dod
    if not np.isclose(parameters.usable_capacity_kwh, expected_usable, rtol=1e-9, atol=1e-6):
        raise ValueError("usable_capacity_kwh 必须等于 nominal_capacity_kwh × dod")
    if parameters.opportunity_metric not in {
        "daily_top2_spread",
        "daily_consecutive_2h_spread",
    }:
        raise ValueError("opportunity_metric 必须为 daily_top2_spread 或 daily_consecutive_2h_spread")
    if parameters.window_hours != 2:
        raise ValueError("当前 T5 仅支持 2 小时理论套利窗口")


def _standalone_capture_rate_parameters(
    config: Optional[CaptureRateConfig],
) -> ResolvedCaptureRateParameters:
    """使用 T5 默认值和可选用户覆盖生成独立分析参数。"""

    if config is None:
        parameters = ResolvedCaptureRateParameters(
            power_kw=100000.0,
            nominal_capacity_kwh=200000.0,
            usable_capacity_kwh=190000.0,
            dod=0.95,
            charge_efficiency=0.92,
            discharge_efficiency=0.92,
            charging_cost=0.0,
            opportunity_metric="daily_consecutive_2h_spread",
            window_hours=2,
            parameter_source="STANDALONE_DEFAULT",
        )
        _validate_resolved_capture_rate_parameters(parameters)
        return parameters

    _warn_ignored_t5_parameters(config)
    nominal_capacity = _compatible_alias_value(
        config.nominal_capacity_kwh,
        config.capacity_kwh,
        "nominal_capacity_kwh",
        "capacity_kwh",
    )
    charging_cost = _compatible_alias_value(
        config.charging_cost,
        config.charge_cost_per_kwh,
        "charging_cost",
        "charge_cost_per_kwh",
    )
    nominal_capacity = 200000.0 if nominal_capacity is None else float(nominal_capacity)
    dod = 0.95 if config.dod is None else float(config.dod)
    usable_capacity = (
        nominal_capacity * dod
        if config.usable_capacity_kwh is None
        else float(config.usable_capacity_kwh)
    )
    parameters = ResolvedCaptureRateParameters(
        power_kw=100000.0 if config.power_kw is None else float(config.power_kw),
        nominal_capacity_kwh=nominal_capacity,
        usable_capacity_kwh=usable_capacity,
        dod=dod,
        charge_efficiency=0.92 if config.charge_efficiency is None else float(config.charge_efficiency),
        discharge_efficiency=(
            0.92 if config.discharge_efficiency is None else float(config.discharge_efficiency)
        ),
        charging_cost=0.0 if charging_cost is None else float(charging_cost),
        opportunity_metric=config.opportunity_metric,
        window_hours=config.window_hours,
        parameter_source="USER_CONFIG",
    )
    _validate_resolved_capture_rate_parameters(parameters)
    return parameters


def _metadata_capture_rate_parameters(
    metadata: Dict[str, object],
    opportunity_metric: str,
    window_hours: int,
) -> ResolvedCaptureRateParameters:
    """将完整、自洽的 MILP ``Run_Metadata`` 转换为 T5 参数。"""

    is_valid, message = _validate_t5_optimizer_metadata(metadata)
    if not is_valid:
        raise ValueError(message)
    parameters = ResolvedCaptureRateParameters(
        power_kw=float(metadata["power_kw"]),
        nominal_capacity_kwh=float(metadata["capacity_kwh"]),
        usable_capacity_kwh=float(metadata["usable_capacity_kwh"]),
        dod=float(metadata["dod"]),
        charge_efficiency=float(metadata["eff_charge"]),
        discharge_efficiency=float(metadata["eff_discharge"]),
        charging_cost=float(metadata["charging_cost"]),
        opportunity_metric=opportunity_metric,
        window_hours=window_hours,
        parameter_source="MILP_METADATA",
    )
    _validate_resolved_capture_rate_parameters(parameters)
    return parameters


def resolve_capture_rate_parameters(
    config: Optional[CaptureRateConfig] = None,
    comparison: Optional[OptimizerComparison] = None,
) -> ResolvedCaptureRateParameters:
    """按 MILP 元数据、用户配置、独立默认值的优先级解析 T5 参数。"""

    if comparison is not None and comparison.metadata_status == "MATCHED":
        # 可信 MILP 元数据优先，不能先校验随后会被覆盖的低优先级用户参数。
        opportunity_metric = (
            config.opportunity_metric if config is not None else "daily_consecutive_2h_spread"
        )
        window_hours = config.window_hours if config is not None else 2
        return _metadata_capture_rate_parameters(
            comparison.metadata,
            opportunity_metric,
            window_hours,
        )
    return _standalone_capture_rate_parameters(config)


def _expected_optimizer_metadata(
    dataset: PriceDataset,
    config: Optional[CaptureRateConfig],
) -> Dict[str, object]:
    """生成数据来源和简单现货收益语义的 MILP 元数据期望值。"""

    expected = {
        "input_file": str(Path(dataset.source_file).resolve()),
        "input_sheet": dataset.source_sheet,
        "price_column": "G",
        "price_unit": dataset.price_unit,
        "detail_profit_includes_charging_cost": True,
        "detail_profit_includes_grid_usage_fee": False,
        "detail_profit_includes_discount": False,
    }
    return expected


def analyze_capture_rate(
    arbitrage_space: pd.DataFrame,
    comparison: OptimizerComparison,
    config: Optional[CaptureRateConfig],
) -> CaptureRateResult:
    """计算 T5 简单现货理论收益及可选的 MILP 参考性对账比值。

    唯一收益公式为
    ``P_simple = p_high × E_discharge - (p_low + charging_cost) × E_charge``。
    放电成本、电网费和收益折扣不参与该计算。
    """

    parameters = resolve_capture_rate_parameters(config, comparison)

    if arbitrage_space.empty:
        return CaptureRateResult("NOT_AVAILABLE", "没有可用套利空间数据。", _empty_capture_rate_frame())

    required_columns = {
        "date",
        "daily_top2_avg_price",
        "daily_bottom2_avg_price",
        "daily_top2_spread",
        "daily_consecutive_high_2h_avg_price",
        "daily_consecutive_low_2h_avg_price",
        "daily_consecutive_2h_spread",
    }
    missing = sorted(required_columns - set(arbitrage_space.columns))
    if missing:
        raise ValueError(f"套利空间数据缺少捕获率计算字段: {missing}")

    if parameters.opportunity_metric == "daily_top2_spread":
        high_column = "daily_top2_avg_price"
        low_column = "daily_bottom2_avg_price"
        spread_column = "daily_top2_spread"
    else:
        high_column = "daily_consecutive_high_2h_avg_price"
        low_column = "daily_consecutive_low_2h_avg_price"
        spread_column = "daily_consecutive_2h_spread"

    optimizer_data = comparison.data.copy()
    if "date" not in optimizer_data.columns:
        optimizer_data = _empty_comparison_frame()
    price_data = arbitrage_space.loc[
        :, ["date", high_column, low_column, spread_column]
    ].rename(
        columns={
            high_column: "high_avg_price",
            low_column: "low_avg_price",
            spread_column: "price_spread",
        }
    )
    merged = price_data.merge(
        optimizer_data.loc[:, ["date", "optimizer_profit"]]
        if "optimizer_profit" in optimizer_data.columns
        else _empty_comparison_frame().loc[:, ["date", "optimizer_profit"]],
        on="date",
        how="left",
    )

    metadata_is_usable = comparison.metadata_status == "MATCHED"
    independent_charge_price = (
        str(comparison.metadata.get("price_mode", "")).strip() == "separate_charging_price"
    )
    charge_energy = min(
        parameters.power_kw * parameters.window_hours,
        parameters.usable_capacity_kwh / parameters.charge_efficiency,
    )
    discharge_energy = (
        charge_energy * parameters.charge_efficiency * parameters.discharge_efficiency
    )
    rows = []
    for record in merged.to_dict(orient="records"):
        # T5 只计算放电售电收入减去充电购电成本，不含其他结算调整项。
        theoretical_profit = (
            float(record["high_avg_price"]) * discharge_energy
            - (float(record["low_avg_price"]) + parameters.charging_cost) * charge_energy
        )
        optimizer_profit = record.get("optimizer_profit")
        if comparison.status == "NOT_CONFIGURED":
            ratio = np.nan
            status = "THEORETICAL_ONLY_DEFAULTS"
        elif comparison.metadata_status == "MISSING":
            ratio = np.nan
            status = "METADATA_MISSING"
        elif comparison.metadata_status in {"INVALID", "PRESENT", "NOT_CHECKED"}:
            ratio = np.nan
            status = "METADATA_INVALID"
        elif comparison.metadata_status == "MISMATCH":
            ratio = np.nan
            status = "PARAMETER_MISMATCH"
        elif pd.isna(optimizer_profit):
            ratio = np.nan
            status = "OPTIMIZER_PROFIT_MISSING"
        elif theoretical_profit <= 0:
            ratio = np.nan
            status = "NON_POSITIVE_THEORETICAL"
        elif metadata_is_usable:
            ratio = float(optimizer_profit) / theoretical_profit
            status = (
                "READY_REFERENCE_DIFFERENT_CHARGE_PRICE"
                if independent_charge_price
                else "READY_COMPARABLE"
            )
        else:
            ratio = np.nan
            status = "METADATA_INVALID"
        price_source_note = (
            "MILP 使用独立充电价格，T5 使用 price analysis 低价窗口。"
            if independent_charge_price
            else "MILP 与 T5 均使用执行电价来源。"
        )
        rows.append(
            {
                "date": record["date"],
                "opportunity_metric": parameters.opportunity_metric,
                "high_avg_price": float(record["high_avg_price"]),
                "low_avg_price": float(record["low_avg_price"]),
                "price_spread": float(record["price_spread"]),
                "power_kw": parameters.power_kw,
                "nominal_capacity_kwh": parameters.nominal_capacity_kwh,
                "usable_capacity_kwh": parameters.usable_capacity_kwh,
                "dod": parameters.dod,
                "charge_efficiency": parameters.charge_efficiency,
                "discharge_efficiency": parameters.discharge_efficiency,
                "charging_cost": parameters.charging_cost,
                "charge_energy_kwh": float(charge_energy),
                "discharge_energy_kwh": float(discharge_energy),
                "simple_spot_theoretical_profit": float(theoretical_profit),
                "simple_spot_arbitrage_ratio": ratio,
                "comparison_status": status,
                "parameter_source": parameters.parameter_source,
                "independent_charge_price_present": independent_charge_price,
                "price_source_note": price_source_note,
                "theoretical_opportunity_profit": float(theoretical_profit),
                "optimizer_profit": optimizer_profit,
                "capture_rate": ratio,
                "capture_rate_status": status,
            }
        )

    result = pd.DataFrame(rows, columns=_empty_capture_rate_frame().columns)
    ready_statuses = {"READY_COMPARABLE", "READY_REFERENCE_DIFFERENT_CHARGE_PRICE"}
    available = int(result["comparison_status"].isin(ready_statuses).sum())
    if available == len(result) and available > 0:
        status = "AVAILABLE"
        message = f"已完成 {available} 个日期的简单现货套利收益参考对账。"
    elif available > 0:
        status = "PARTIAL"
        message = f"已完成 {available}/{len(result)} 个日期的参考性比值计算。"
    elif comparison.status == "NOT_CONFIGURED":
        status = "THEORETICAL_ONLY"
        message = "未配置 MILP 结果，已按独立参数生成 T5 理论收益。"
    else:
        status = "NOT_AVAILABLE"
        message = "已生成 T5 理论收益，但没有日期满足严格元数据对账条件。"
    return CaptureRateResult(status, message, result)


def _dataframe_records(frame: pd.DataFrame) -> List[dict]:
    """将 DataFrame 转换为 JSON 可序列化的记录列表。"""

    if frame.empty:
        return []
    return json.loads(frame.to_json(orient="records", date_format="iso"))


def build_price_report_payload(
    dataset: PriceDataset,
    analysis: Optional[Dict[str, pd.DataFrame]] = None,
    comparison: Optional[OptimizerComparison] = None,
    capture_rate: Optional[CaptureRateResult] = None,
    capture_rate_config: Optional[CaptureRateConfig] = None,
) -> dict:
    """组装 Excel 报告生成器所需的 JSON 数据，不写入输入数据文件。"""

    results = analysis if analysis is not None else analyze_price_dataset(dataset)
    if comparison is None:
        comparison = load_optimizer_comparison(
            None,
            results.get("daily_trend", pd.DataFrame()).get("date", []),
        )
    if capture_rate is None:
        capture_rate = analyze_capture_rate(
            results.get("arbitrage_space", pd.DataFrame()),
            comparison,
            capture_rate_config,
        )

    return {
        "run_info": {
            "source_file": dataset.source_file,
            "source_sheet": dataset.source_sheet,
            "price_unit": dataset.price_unit,
            "min_date": dataset.quality.min_date,
            "max_date": dataset.quality.max_date,
            "analysis_rows": dataset.quality.analysis_rows,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "capture_rate_status": capture_rate.status,
            "calendar_library": "chinesecalendar",
            "calendar_source": "https://github.com/liriansu-opus/chinese-calendar",
            "calendar_unsupported_policy": "UNSUPPORTED_YEAR，不按星期猜测调休",
        },
        "quality": dataset.quality.to_dict(),
        "tables": {name: _dataframe_records(frame) for name, frame in results.items()},
        "comparison": {
            "status": comparison.status,
            "message": comparison.message,
            "metadata_status": comparison.metadata_status,
            "metadata_message": comparison.metadata_message,
            "metadata": comparison.metadata,
            "rows": _dataframe_records(comparison.data),
        },
        "capture_rate": {
            "status": capture_rate.status,
            "message": capture_rate.message,
            "rows": _dataframe_records(capture_rate.data),
            "config": asdict(capture_rate_config) if capture_rate_config is not None else None,
        },
    }


def export_price_analysis_report(
    dataset: PriceDataset,
    output_path: Union[str, Path],
    analysis: Optional[Dict[str, pd.DataFrame]] = None,
    optimizer_result_path: Optional[Union[str, Path]] = None,
    capture_rate_config: Optional[CaptureRateConfig] = None,
    node_executable: str = "node",
    node_modules_path: Optional[Union[str, Path]] = None,
    report_builder_path: Optional[Union[str, Path]] = None,
) -> Path:
    """生成电价分析 Excel 报告，并可选地附加优化结果对比。"""

    results = analysis if analysis is not None else analyze_price_dataset(dataset)
    comparison = load_optimizer_comparison(
        optimizer_result_path,
        results.get("daily_trend", pd.DataFrame()).get("date", []),
        expected_metadata=_expected_optimizer_metadata(dataset, capture_rate_config),
    )
    capture_rate = analyze_capture_rate(
        results.get("arbitrage_space", pd.DataFrame()),
        comparison,
        capture_rate_config,
    )
    payload = build_price_report_payload(dataset, results, comparison, capture_rate, capture_rate_config)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    builder = Path(report_builder_path) if report_builder_path else Path(__file__).with_name("price_analysis_report.mjs")

    with tempfile.TemporaryDirectory(prefix="price-analysis-") as temp_dir:
        input_json = Path(temp_dir) / "payload.json"
        input_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        env = os.environ.copy()
        if node_modules_path:
            env["NODE_PATH"] = str(node_modules_path)
        command = [
            node_executable,
            str(builder),
            "--input",
            str(input_json),
            "--output",
            str(output),
        ]
        subprocess.run(command, check=True, env=env)

    return output
