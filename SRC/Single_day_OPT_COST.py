import pandas as pd
import numpy as np
import pulp as pl
import os
import json


def resolve_output_file_path(output_dir, file_name):
    """将配置中的输出目录与生成文件名组合，避免误写入目录的上一级。"""

    dir_path = os.path.abspath(os.fspath(output_dir))
    os.makedirs(dir_path, exist_ok=True)
    return os.path.join(dir_path, file_name)


def calculate_profit_metrics(
    price,
    power_charge,
    power_discharge,
    charging_cost,
    charge_price=None,
    price_spread_threshold=0.0,
):
    """分别计算实际结算成本、结算收益及不作费用扣减的优化惩罚。

    将电能购电成本与充电市场费用分别核算：
    ``EnergyCost = Σ[charge_price_t × power_charge_t]``；
    ``MarketFee = Σ[charging_cost_t × power_charge_t]``；
    ``TotalCost = EnergyCost + MarketFee``。其中 ``cost`` 保留为含市场费用的
    实际总成本；优化惩罚单独保存在 optimization_penalty；导出层使用拆分后的
    字段计算实际平均购电电价。
    """

    price_array = np.asarray(price, dtype=float)
    charge_array = np.asarray(power_charge, dtype=float)
    discharge_array = np.asarray(power_discharge, dtype=float)
    charge_price_array = price_array if charge_price is None else np.asarray(charge_price, dtype=float)
    if not (len(price_array) == len(charge_array) == len(discharge_array) == len(charge_price_array)):
        raise ValueError("价格、充电功率、放电功率和充电价格序列长度必须一致")
    charging_cost_array = np.ones(len(price_array), dtype=float) * float(charging_cost)
    energy_cost = float(np.nansum(charge_price_array * charge_array))
    charging_market_fee = float(np.nansum(charging_cost_array * charge_array))
    total_cost = energy_cost + charging_market_fee
    income = float(np.nansum(price_array * discharge_array))
    optimization_penalty = float(price_spread_threshold) * float(np.sum(charge_array))
    return {
        # cost 是实际购电与实际附加费用之和，不含优化阈值。
        "cost": total_cost,
        "energy_cost": energy_cost,
        "charging_market_fee": charging_market_fee,
        "total_cost": total_cost,
        "income": income,
        "profit": income - total_cost,
        "optimization_penalty": optimization_penalty,
        "objective_profit": income - total_cost - optimization_penalty,
    }


def resolve_effective_charge_price(execution_price, independent_charge_price=None):
    """统一解析优化目标、盈利约束和结果统计使用的充电价格。

    独立充电价格只有在长度与执行价格一致、全部为有限数值且并非全零时
    才生效；任一条件不满足时整段回退到执行/放电价格，避免把缺失值替换
    为零后制造虚假的免费充电机会。
    """

    execution = np.asarray(execution_price, dtype=float).reshape(-1)
    if independent_charge_price is None:
        return execution.copy(), False
    try:
        candidate = np.asarray(independent_charge_price, dtype=float).reshape(-1)
    except (TypeError, ValueError):
        return execution.copy(), False
    is_valid = (
        len(candidate) == len(execution)
        and np.isfinite(candidate).all()
        and not np.allclose(candidate, 0.0)
    )
    return (candidate.copy(), True) if is_valid else (execution.copy(), False)


def validate_solver_status(status: str, context: str = "优化模型") -> str:
    """确认求解状态为 Optimal，否则阻止继续读取不可靠的变量值。"""

    if status != "Optimal":
        raise RuntimeError(f"{context}求解未达到 Optimal 状态，实际状态: {status}")
    return status


def solve_and_validate(problem, context: str = "优化模型") -> str:
    """执行 CBC 求解并统一校验返回状态。"""

    problem.solve(pl.PULP_CBC_CMD(msg=0))
    status = pl.LpStatus.get(problem.status, str(problem.status))
    return validate_solver_status(status, context)


class BessOptimizer:
    #def __init__(self, p_max=200000, battery_hour=2.0, dod=0.95, eff_charge=0.92, eff_discharge=0.92, charging_cost=0.15):
    def __init__(self, config=None, **kwargs):
        default_config={
            "p_max":200000,
            "battery_hour":2.0,
            "dod":0.95,
            "eff_charge":0.92,
            "eff_discharge":0.92,
            "price_spread_threshold": 0.15,
            "charging_cost": 0.0,
            # 跨天优化相关：限制跨天保留 SOC 的比例（占最大可用 SOC 电量）
            "max_cross_day_soc_ratio": 0.8,
        }

        if config is not None:
            if "system" in config:
                default_config.update(config["system"])
        default_config.update(kwargs)
        
        self.p_max = default_config["p_max"]
        self.battery_hour = default_config["battery_hour"]
        self.cycle = 1 / self.battery_hour
        self.dod = default_config["dod"]
        self.eff_charge = default_config["eff_charge"]
        self.eff_discharge = default_config["eff_discharge"]
        self.charging_cost = float(default_config["charging_cost"])
        self.price_spread_threshold = float(default_config["price_spread_threshold"])
        if not np.isfinite([self.charging_cost, self.price_spread_threshold]).all() or min(self.charging_cost, self.price_spread_threshold) < 0:
            raise ValueError("charging_cost 和 price_spread_threshold 必须为有限非负数")
        # 允许相同 MILP 模型使用非人民币价格序列，并在结果表中保持单位一致。
        self.currency_code = default_config.get("currency_code", "RMB")
        self.price_unit = default_config.get("price_unit", f"{self.currency_code}/kWh")
        # 跨天 SOC 限制参数
        self.max_cross_day_soc_ratio = default_config["max_cross_day_soc_ratio"]
        self.max_soc = self.p_max * self.battery_hour * self.dod
        self.max_cross_day_soc = self.max_soc * self.max_cross_day_soc_ratio

        self.config = config if config is not None else {}


    def _normalize_input_frame(self, raw):
        """将旧版 7 列输入和标准 3 列输入统一为优化器字段。"""

        if raw.shape[1] >= 7:
            date_values = raw.iloc[:, 0]
            date_cols = pd.to_datetime(date_values, dayfirst=False, errors="coerce")
            month_values = raw.iloc[:, 1].to_numpy()
            day_values = raw.iloc[:, 2].to_numpy()
            hour_values = raw.iloc[:, 3].to_numpy()
            price_values = raw.iloc[:, 6].to_numpy()
            price_column = "G"
            charge_values = raw.iloc[:, 10].to_numpy() if raw.shape[1] > 10 else np.array([])
        elif raw.shape[1] == 3:
            date_cols = pd.to_datetime(raw.iloc[:, 0], dayfirst=False, errors="coerce")
            month_values = date_cols.dt.month.to_numpy()
            day_values = date_cols.dt.day.to_numpy()
            hour_values = raw.iloc[:, 1].to_numpy()
            price_values = raw.iloc[:, 2].to_numpy()
            price_column = "C"
            charge_values = np.array([])
        else:
            raise ValueError("输入工作表必须是旧版至少 7 列格式，或标准 3 列（日期、小时、电价）格式")

        return {
            "date": date_cols,
            "month": month_values,
            "day": day_values,
            "hour": hour_values,
            "price": price_values,
            "charge_price": charge_values,
            "price_column": price_column,
        }

    def read_file(self, file_path, sheet_name='Input'):
        """读取 Excel 电价数据，清洗无效记录并统一为内部数组结构。"""

        # 供 export_result 命名：本次循环读取的 Excel sheet 名
        self.last_input_sheet_name = str(sheet_name) if sheet_name is not None else "Input"
        self.last_input_file_path = str(file_path)
        try:
            raw = pd.read_excel(file_path, sheet_name=sheet_name)
            # 当 sheet_name 为 list/None 等情况时，pandas 可能返回 dict[sheet_name, DataFrame]
            if isinstance(raw, dict):
                if not raw:
                    raise ValueError("读取到空的 sheet 字典（未包含任何 sheet 数据）")
                raw = pd.concat(list(raw.values()), ignore_index=True)
            normalized = self._normalize_input_frame(raw)
            print(f"成功读取数据，共 {len(raw)} 条记录。")
        except Exception as e:
            raise RuntimeError(f"读取文件失败: {e}") from e

        date_cols = normalized["date"]
        year_cols = date_cols.dt.year
        n_rows = len(date_cols)

        # 统一清洗：hour(Load_hour) 与电价列转为数值，空/文本为 NaN
        hour_numeric = np.asarray(pd.to_numeric(normalized["hour"], errors="coerce"))
        price_all_numeric = np.asarray(pd.to_numeric(normalized["price"], errors="coerce"))
        self.last_price_column = normalized["price_column"]

        # 有效行：该行 hour 与 price_all 均有数字值（非 NaN）
        data_day_check = (pd.notna(hour_numeric) & pd.notna(price_all_numeric)).astype(int)
        valid_len = int(np.sum(data_day_check))
        invalid_len = n_rows - valid_len

        charge_values = normalized["charge_price"]
        if len(charge_values) == n_rows:
            print("输入数据包含可选充电价格列，开始校验其有效性。")
            # 兼容 Pandas 对 NumPy 数组输入直接返回 ndarray 的行为。
            charging_price = np.asarray(pd.to_numeric(charge_values, errors="coerce"))
            # 整列必须为有限数值且非全零，否则统一回退执行电价。
            _, has_valid_charge_price = resolve_effective_charge_price(
                price_all_numeric,
                charging_price,
            )
            if not has_valid_charge_price:
                print("充电价格列存在，但没有有效数据（全为0或NaN）。将使用默认充电成本。")
                charging_price = np.array([]) #创建空数组
            else:
                print("充电价格数据预览:")
                print(charging_price[:5]) #预览前5条充电价格数据
        else:
            print("数据不包含充电价格列，将使用默认充电成本。")
            charging_price = np.array([])

        self.data = {
              "Date": date_cols.values,
              "Year": year_cols.values,
              "Load_month": normalized["month"],
              "Load_day": normalized["day"],
              "Load_hour": hour_numeric,
              "Price_all": price_all_numeric,
              "data_day_check": data_day_check,
              "charging_price": charging_price if len(charging_price) == n_rows else np.array([]),
        }
        # charging_price 与行数一致时才按行保留，否则清理后置空
        if len(self.data["charging_price"]) != n_rows:
            self.data["charging_price"] = np.array([])
            print("charging_price 与行数不一致，清理后置空")

        # ----- 原数据期间与长度（用于打印） -----
        date_series_raw = pd.to_datetime(self.data["Date"], errors="coerce")
        valid_dates_raw = pd.Series(date_series_raw).dropna()
        if valid_dates_raw.empty:
            orig_min_date, orig_max_date = "Unknown", "Unknown"
        else:
            orig_min_date, orig_max_date = valid_dates_raw.min(), valid_dates_raw.max()
        orig_len = n_rows

        # ----- 去除无效行，按 date、hour 排列 -----
        valid_mask = (self.data["data_day_check"] == 1)
        for key in list(self.data.keys()):
            if key == "LP_times" or key == "day_actual":
                continue
            arr = self.data[key]
            if isinstance(arr, np.ndarray) and len(arr) == n_rows:
                self.data[key] = arr[valid_mask]

        # 按 Date, Load_hour 排序（所有列一起排序以保持对应关系）
        # 只使用长度一致的数组构造 DataFrame，避免长度不一导致报错
        final_len = len(self.data["Date"])
        sort_dict = {}
        for k, v in self.data.items():
            if isinstance(v, np.ndarray) and len(v) == final_len:
                sort_dict[k] = v
        sort_df = pd.DataFrame(sort_dict)
        sort_df = sort_df.sort_values(by=["Date", "Load_hour"]).reset_index(drop=True)
        for col in sort_df.columns:
            self.data[col] = sort_df[col].values

        # ----- 检验清理后是否存在 charge_price（charging_price 有有效值） -----
        cp = self.data.get("charging_price", np.array([]))
        has_charge_price = isinstance(cp, np.ndarray) and len(cp) > 0 and np.any(pd.notna(cp)) and np.any(np.asarray(cp) != 0)

        # 清理后日期范围与长度
        date_series_clean = pd.to_datetime(self.data["Date"], errors="coerce")
        valid_dates_clean = pd.Series(date_series_clean).dropna()
        if valid_dates_clean.empty:
            clean_min_date, clean_max_date = "Unknown", "Unknown"
        else:
            clean_min_date, clean_max_date = valid_dates_clean.min(), valid_dates_clean.max()
        clean_len = len(self.data["Date"])

        # 通过“日期校验标识”计算最大优化周期（LP_times）
        valid_hours = int(np.sum(self.data["data_day_check"]))
        self.data["LP_times"] = valid_hours // 24
        unique_dates = np.unique(self.data["Date"])
        self.data["day_actual"] = len(unique_dates)

        # ----- 打印：（1）原数据长度和 date 期间；（2）是否最终有 charge_price；（3）清理后长度与期间、删除的无效数据长度 -----
        print("=" * 60)
        print("（1）原数据长度与 date 期间:")
        print(f"    原数据长度: {orig_len}，date 期间: {orig_min_date} 至 {orig_max_date}")
        print("（2）是否最终有 charge_price（充电价格）:")
        print(f"    {has_charge_price}")
        print("（3）数据清理后:")
        print(f"    清理后数据长度: {clean_len}，date 期间: {clean_min_date} 至 {clean_max_date}，删除无效数据长度: {invalid_len}")
        print("=" * 60)
        print(f"数据读取完成，日期覆盖 {self.data['day_actual']} 天；按电价有效性统计，共 {self.data['LP_times']} 个优化周期（LP_times）。")

        return self.data
    
    def optimize_day(self, price, charge_price_seq=None):
        # price: 24小时电价，array - 通过data切片
        # charge_price_seq: 可选，24小时充电价格，如不提供则使用price
        # 1. 优化问题模型
        prob = pl.LpProblem("BESS_Optimization", pl.LpMinimize)

        # 2. 定义决策变量
        power_charge = [pl.LpVariable(f"power_charge_{i}", lowBound=0, upBound=self.p_max) for i in range(24)]   
        power_discharge = [pl.LpVariable(f"power_discharge_{i}", lowBound=0, upBound=self.p_max) for i in range(24)]
        charge_flag = [pl.LpVariable(f"charge_flag_{i}", cat='Binary') for i in range(24)]
        discharge_flag = [pl.LpVariable(f"discharge_flag_{i}", cat='Binary') for i in range(24)]

        soc = [pl.LpVariable(f"soc_{i}", lowBound=0, upBound=self.p_max * self.battery_hour * self.dod) for i in range(24)]

        # 3. 目标函数：最小化总成本（充电成本 - 放电收益）
        charging_cost_arr = np.ones(24) * (self.charging_cost + self.price_spread_threshold)
        temp_charge_price, used_independent_charge_price = resolve_effective_charge_price(
            price,
            charge_price_seq,
        )

        obj = pl.lpSum([power_charge[i] * (temp_charge_price[i] + charging_cost_arr[i]) - power_discharge[i] * price[i] for i in range(24)])
        prob += obj

        # 4. 约束条件
        ## 4.1 SOC约束（累计充放电量 <= 可用最大容量）
        for t in range(24):
            if t == 0:
                prob += soc[t] == power_charge[t] * self.eff_charge - power_discharge[t] / self.eff_discharge
            else:
                prob += soc[t] == soc[t-1] + power_charge[t] * self.eff_charge - power_discharge[t] / self.eff_discharge

            prob += soc[t] >= 0
            prob += soc[t] <= self.p_max * self.battery_hour * self.dod

        ## 4.2 充放电互斥约束
        for i in range(24):
            prob += charge_flag[i] + discharge_flag[i] <= 1
            prob += power_charge[i] <= charge_flag[i] * self.p_max
            prob += power_discharge[i] <= discharge_flag[i] * self.p_max

        #5 充放电收益最低约束
        prob += pl.lpSum(
            [
                power_discharge[i] * price[i]
                - power_charge[i] * (temp_charge_price[i] + charging_cost_arr[i])
                for i in range(24)
            ]
        ) >= 0  # 与目标函数使用同一 effective_charge_price，确保模型口径日收益非负。

        #6 求解优化问题
        exit_status = solve_and_validate(prob, "单日优化")

        # 7. 输出结果
        power_charge_result = np.array([pl.value(power_charge[i])  or 0.0 for i in range(24)])
        power_discharge_result = np.array([pl.value(power_discharge[i]) or 0.0 for i in range(24)])
        power_out = power_discharge_result - power_charge_result #储能出力 = 放电 - 充电

        # 8. SOC计算
        soc_energy = np.array([pl.value(soc[i]) or 0.0 for i in range(24)])
        s_max = self.p_max / self.cycle 
        soc_rate = soc_energy / s_max + (1 - self.dod)
        

        # 9. 收益成本计算
        metrics = calculate_profit_metrics(
            price,
            power_charge_result,
            power_discharge_result,
            self.charging_cost,
            temp_charge_price,
            price_spread_threshold=self.price_spread_threshold,
        )
        cost = metrics["cost"]
        energy_cost = metrics["energy_cost"]
        charging_market_fee = metrics["charging_market_fee"]
        total_cost = metrics["total_cost"]
        income = metrics["income"]
        profit = metrics["profit"]

        # 10. 冲放电量统计
        q_charge = np.sum(power_out[power_out < 0]) * -1 #充电量为负，取反
        q_discharge = np.sum(power_out[power_out > 0]) #放电量为正，直接求和

        # 11. 单日循环次数统计
        daily_use_cycle = q_discharge / (self.p_max * self.battery_hour * self.dod * self.eff_charge)


        
        return {
            "optimization_penalty": metrics["optimization_penalty"],
            "objective_profit": metrics["objective_profit"],
            "profit": profit,
            "income": income,
            "cost": cost,
            "energy_cost": energy_cost,
            "charging_market_fee": charging_market_fee,
            "total_cost": total_cost,
            "q_charge": q_charge,
            "q_discharge": q_discharge,
            "power_out": power_out,
            "soc_rate": soc_rate,
            "soc_energy": soc_energy, 
            "daily_use_cycle": daily_use_cycle,
            "exit_status": exit_status,
            "effective_charge_price": temp_charge_price,
            "independent_charge_price_used": used_independent_charge_price,
        }

    def optimize_multi_day(
        self,
        price,
        next_day_price,
        prev_day_final_soc=0.0,
        charge_price_seq=None,
    ):
        """
        跨天优化：在当日目标中加入"保留 SOC 以获取次日潜在收益"的预期项。
        返回值包含 `optimize_day` 的全部字段，并额外提供 `final_soc` / `cross_day_expectation`（用于跨天传递）。
        """

        prob = pl.LpProblem("BESS_Optimization_MultiDay", pl.LpMinimize)

        power_charge = [pl.LpVariable(f"power_charge_{i}", lowBound=0, upBound=self.p_max) for i in range(24)]
        power_discharge = [pl.LpVariable(f"power_discharge_{i}", lowBound=0, upBound=self.p_max) for i in range(24)]
        charge_flag = [pl.LpVariable(f"charge_flag_{i}", cat="Binary") for i in range(24)]
        discharge_flag = [pl.LpVariable(f"discharge_flag_{i}", cat="Binary") for i in range(24)]
        soc = [pl.LpVariable(f"soc_{i}", lowBound=0, upBound=self.max_soc) for i in range(24)]

        charging_cost_arr = np.ones(24) * (self.charging_cost + self.price_spread_threshold)
        temp_charge_price, used_independent_charge_price = resolve_effective_charge_price(
            price,
            charge_price_seq,
        )

        # 当日成本（与 optimize_day 一致）
        obj_today = pl.lpSum(
            [
                power_charge[i] * (temp_charge_price[i] + charging_cost_arr[i]) - power_discharge[i] * price[i]
                for i in range(24)
            ]
        )

        # 次日早高价预期（默认取 0-12 点平均价；若次日数据缺失用 0）
        next_day_price = np.asarray(next_day_price) if next_day_price is not None else np.zeros(24)
        next_day_morning_price = next_day_price[:12] if len(next_day_price) >= 12 else np.pad(next_day_price, (0, 12 - len(next_day_price)))[:12]
        next_day_price_max = float(np.nanmean(next_day_morning_price)) if np.any(pd.notna(next_day_morning_price)) else 0.0

        efficiency_loss = 1 - self.eff_charge * self.eff_discharge
        cross_day_price_diff = next_day_price_max - float(np.nanmax(price))
        if next_day_price_max > 0 and cross_day_price_diff > efficiency_loss * next_day_price_max:
            cross_day_expectation = soc[-1] * next_day_price_max * self.eff_discharge
        else:
            cross_day_expectation = 0

        # 最小化：当日成本 - 次日收益预期
        prob += obj_today - cross_day_expectation

        # SOC 递推（t=0 继承前一日末 SOC）
        for t in range(24):
            if t == 0:
                prob += soc[t] == prev_day_final_soc + power_charge[t] * self.eff_charge - power_discharge[t] / self.eff_discharge
            else:
                prob += soc[t] == soc[t - 1] + power_charge[t] * self.eff_charge - power_discharge[t] / self.eff_discharge
            prob += soc[t] >= 0
            prob += soc[t] <= self.max_soc

        # 跨天 SOC 限制（避免“无限囤电”）
        prob += soc[-1] <= self.max_cross_day_soc

        # 充放电互斥
        for i in range(24):
            prob += charge_flag[i] + discharge_flag[i] <= 1
            prob += power_charge[i] <= charge_flag[i] * self.p_max
            prob += power_discharge[i] <= discharge_flag[i] * self.p_max

        # 日内盈利约束（与 optimize_day 一致口径）
        prob += (
            pl.lpSum(
                [power_discharge[i] * price[i] - power_charge[i] * (temp_charge_price[i] + charging_cost_arr[i]) for i in range(24)]
            )
            >= 0
        )

        exit_status = solve_and_validate(prob, "跨日优化")

        power_charge_result = np.array([pl.value(power_charge[i]) or 0.0 for i in range(24)])
        power_discharge_result = np.array([pl.value(power_discharge[i]) or 0.0 for i in range(24)])
        power_out = power_discharge_result - power_charge_result

        soc_energy = np.array([pl.value(soc[i]) or 0.0 for i in range(24)])
        final_soc = float(soc_energy[-1]) if len(soc_energy) else 0.0
        s_max = self.p_max / self.cycle
        soc_rate = soc_energy / s_max + (1 - self.dod)

        metrics = calculate_profit_metrics(
            price,
            power_charge_result,
            power_discharge_result,
            self.charging_cost,
            temp_charge_price,
            price_spread_threshold=self.price_spread_threshold,
        )
        cost = metrics["cost"]
        energy_cost = metrics["energy_cost"]
        charging_market_fee = metrics["charging_market_fee"]
        total_cost = metrics["total_cost"]
        income = metrics["income"]
        profit = metrics["profit"]

        q_charge = float(np.sum(power_out[power_out < 0]) * -1)
        q_discharge = float(np.sum(power_out[power_out > 0]))
        daily_use_cycle = q_discharge / (self.p_max * self.battery_hour * self.dod * self.eff_charge)

        return {
            # 与 optimize_day 保持一致的字段
            "optimization_penalty": metrics["optimization_penalty"],
            "objective_profit": metrics["objective_profit"],
            "profit": profit,
            "income": income,
            "cost": cost,
            "energy_cost": energy_cost,
            "charging_market_fee": charging_market_fee,
            "total_cost": total_cost,
            "q_charge": q_charge,
            "q_discharge": q_discharge,
            "power_out": power_out,
            "soc_rate": soc_rate,
            "soc_energy": soc_energy,
            "daily_use_cycle": daily_use_cycle,
            "exit_status": exit_status,
            # 跨天附加字段
            "final_soc": final_soc,
            "cross_day_expectation": float(cross_day_expectation) if isinstance(cross_day_expectation, (int, float)) else float(pl.value(cross_day_expectation)),
            "next_day_morning_price": next_day_morning_price,
            "effective_charge_price": temp_charge_price,
            "independent_charge_price_used": used_independent_charge_price,
        }

    def optimize_global(
        self,
        price,
        charge_price_seq=None,
        enforce_daily_profit=True,
        initial_soc=0.0,
        final_soc=None,
    ):
        """
        在全长 T 个时段上建立**单一**线性规划，SOC 连续、跨天不断裂（与逐日独立 optimize_day 不同）。

        参数
        - price: 长度 T 的一维序列（全时段电价）
        - charge_price_seq: 可选，长度 T；缺省与 optimize_day 相同逻辑（用 price 作充电价）
        - enforce_daily_profit: 为 True 时，每连续 24 个时段加一条与 `optimize_day` 同口径的「日内充放电收益 >= 0」
        - initial_soc: 起始 SOC（kWh 能量，与模型内 soc 变量一致），默认 0
        - final_soc: 若给定数值，则强制末时刻 SOC 等于该值；None 表示不约束

        返回
        - dict: power_charge_result, power_discharge_result, power_out, soc_energy, exit_status, profit, income, cost
          以及 "soc_rate", "T", "N_days" 等；`daily_profit_check` 为逐日充放电差收益（RMB）便于核对约束。
        """
        price = np.asarray(price, dtype=float).reshape(-1)
        T = len(price)
        if T == 0:
            raise ValueError("optimize_global: 空序列，T=0。")
        if T % 24 != 0:
            raise ValueError("optimize_global: 总时段 T 须为 24 的整数倍（整日历日数）。")
        N_days = T // 24

        temp_charge_price, used_independent_charge_price = resolve_effective_charge_price(
            price,
            charge_price_seq,
        )

        charging_cost_arr = np.ones(T) * (self.charging_cost + self.price_spread_threshold)

        prob = pl.LpProblem("BESS_Optimization_Global", pl.LpMinimize)
        max_soc = self.p_max * self.battery_hour * self.dod

        power_charge = [pl.LpVariable(f"gc_pc_{i}", lowBound=0, upBound=self.p_max) for i in range(T)]
        power_discharge = [pl.LpVariable(f"gc_pd_{i}", lowBound=0, upBound=self.p_max) for i in range(T)]
        charge_flag = [pl.LpVariable(f"gc_cf_{i}", cat="Binary") for i in range(T)]
        discharge_flag = [pl.LpVariable(f"gc_df_{i}", cat="Binary") for i in range(T)]
        soc = [pl.LpVariable(f"gc_soc_{i}", lowBound=0, upBound=max_soc) for i in range(T)]

        obj = pl.lpSum(
            [
                power_charge[i] * (temp_charge_price[i] + charging_cost_arr[i])
                - power_discharge[i] * price[i]
                for i in range(T)
            ]
        )
        prob += obj

        for t in range(T):
            if t == 0:
                prob += soc[t] == float(initial_soc) + power_charge[t] * self.eff_charge - power_discharge[t] / self.eff_discharge
            else:
                prob += (
                    soc[t]
                    == soc[t - 1] + power_charge[t] * self.eff_charge - power_discharge[t] / self.eff_discharge
                )
            prob += soc[t] >= 0
            prob += soc[t] <= max_soc

        for i in range(T):
            prob += charge_flag[i] + discharge_flag[i] <= 1
            prob += power_charge[i] <= charge_flag[i] * self.p_max
            prob += power_discharge[i] <= discharge_flag[i] * self.p_max

        if enforce_daily_profit:
            for d in range(N_days):
                t0, t1 = d * 24, (d + 1) * 24
                prob += (
                    pl.lpSum(
                        [
                            power_discharge[i] * price[i]
                            - power_charge[i] * (temp_charge_price[i] + charging_cost_arr[i])
                            for i in range(t0, t1)
                        ]
                    )
                    >= 0
                )

        if final_soc is not None:
            prob += soc[T - 1] == float(final_soc)

        exit_status = solve_and_validate(prob, "全局优化")

        power_charge_result = np.array([pl.value(power_charge[i]) or 0.0 for i in range(T)])
        power_discharge_result = np.array([pl.value(power_discharge[i]) or 0.0 for i in range(T)])
        power_out = power_discharge_result - power_charge_result
        soc_energy = np.array([pl.value(soc[i]) or 0.0 for i in range(T)])
        s_max = self.p_max / self.cycle
        soc_rate = soc_energy / s_max + (1 - self.dod)

        metrics = calculate_profit_metrics(
            price,
            power_charge_result,
            power_discharge_result,
            self.charging_cost,
            temp_charge_price,
            price_spread_threshold=self.price_spread_threshold,
        )
        cost = metrics["cost"]
        energy_cost = metrics["energy_cost"]
        charging_market_fee = metrics["charging_market_fee"]
        total_cost = metrics["total_cost"]
        income = metrics["income"]
        profit = metrics["profit"]

        q_charge = float(np.sum(power_out[power_out < 0]) * -1.0)
        q_discharge = float(np.sum(power_out[power_out > 0]))

        daily_profit_check = np.zeros(N_days)
        for d in range(N_days):
            t0, t1 = d * 24, (d + 1) * 24
            daily_profit_check[d] = float(
                np.nansum(
                    power_discharge_result[t0:t1] * price[t0:t1]
                    - power_charge_result[t0:t1] * (temp_charge_price[t0:t1] + charging_cost_arr[t0:t1])
                )
            )

        denom = self.p_max * self.battery_hour * self.dod * self.eff_charge
        horizon_avg_daily_use_cycle = (q_discharge / N_days / denom) if N_days and denom else 0.0

        return {
            "optimization_penalty": metrics["optimization_penalty"],
            "objective_profit": metrics["objective_profit"],
            "profit": profit,
            "income": income,
            "cost": cost,
            "energy_cost": energy_cost,
            "charging_market_fee": charging_market_fee,
            "total_cost": total_cost,
            "q_charge": q_charge,
            "q_discharge": q_discharge,
            "power_out": power_out,
            "power_charge": power_charge_result,
            "power_discharge": power_discharge_result,
            "soc_rate": soc_rate,
            "soc_energy": soc_energy,
            "daily_use_cycle": horizon_avg_daily_use_cycle,
            "exit_status": exit_status,
            "T": T,
            "N_days": N_days,
            "effective_charge_price": temp_charge_price,
            "independent_charge_price_used": used_independent_charge_price,
            "daily_profit_check": daily_profit_check,
        }
    
    def run_annual(self, start_date=None, end_date=None):
        # 年度结果容器（按日汇总）
        daily_result_dict={}
        # 月度结果容器
        capacity0 = self.p_max * self.battery_hour
        capacity = capacity0 * self.dod

        profit_month= np.zeros(12)
        cost_month= np.zeros(12)
        income_month= np.zeros(12)
        q_charge_month= np.zeros(12)
        q_discharge_month= np.zeros(12)
        cycle_month= np.zeros(12)

        #判断charge_price是否有值
        _, has_charge_price = resolve_effective_charge_price(
            self.data.get("Price_all", []),
            self.data.get("charging_price"),
        )

        # 判断开始和结束日期并确定日期范围
        # NOTE: Excel/数据源里 Date 可能混有空值/NaT；需要先做健壮的时间解析与过滤
        all_date_raw = self.data["Date"]
        all_date = pd.to_datetime(all_date_raw, errors="coerce")

        valid_dates = pd.Series(all_date).dropna()
        if valid_dates.empty:
            raise ValueError("输入数据的 Date 列为空或无法解析为日期（全部为 NaT）。请检查输入表格。")

        min_date = valid_dates.min()
        max_date = valid_dates.max()

        start_date = pd.to_datetime(start_date, errors="coerce") if start_date is not None else min_date
        end_date = pd.to_datetime(end_date, errors="coerce") if end_date is not None else max_date

        # 如果用户传入无法解析的日期，自动回退到数据范围
        if pd.isna(start_date):
            start_date = min_date
        if pd.isna(end_date):
            end_date = max_date

        # 检查开始和结束日期的有效性；必要时做裁剪
        if start_date < min_date or end_date > max_date or start_date > end_date:
            print(f"无效的日期范围。数据日期范围为 {min_date} 至 {max_date}。将自动调整开始和结束日期。")
            start_date = max(min_date, start_date)
            end_date = min(max_date, end_date)
        #获取日期唯一值
        mask = (all_date >= start_date) & (all_date <= end_date)
        filter_date = all_date[mask]
        unique_dates = np.unique(filter_date)
        unique_dates = np.sort(unique_dates)

        print(f"开始优化，日期范围: {start_date} 至 {end_date}，共 {len(unique_dates)} 天。")

        #开始优化
        for lp_num, current_date in enumerate(unique_dates, start=1):
            day_mask = (all_date == current_date)
            indice = np.where(day_mask)[0]  
            if len(indice) !=24:
                print(f"警告: 日期 {current_date} 的数据不完整，包含 {len(indice)} 条记录。跳过该日期。")
                continue

            day_data_mask = (self.data["Date"] == current_date)
            month = self.data["Load_month"][day_data_mask]
            day = self.data["Load_day"][day_data_mask]
            price = self.data["Price_all"][day_data_mask]

            # 兼容 pandas/numpy：确保 month/day 是标量 int
            month_val = int(np.asarray(month).reshape(-1)[0])
            day_val = int(np.asarray(day).reshape(-1)[0])
            month_idx = month_val - 1
            if month_idx < 0 or month_idx >= 12:
                print(f"警告: 日期 {current_date} 的月份值异常: {month_val}。跳过该日期。")
                continue

            #充电成本数据切片
            if has_charge_price:
                charge_price_seq = self.data["charging_price"][day_data_mask]
            else:
                charge_price_seq = None


            opt_res = self.optimize_day(price, charge_price_seq)
            # 格式化日期
            date_str = pd.Timestamp(current_date).strftime("%Y/%m/%d")
            year_str = pd.Timestamp(current_date).year
            #日结果汇总
            daily_result_dict[lp_num] = {
                "day_num": lp_num,
                "date": date_str,
                "year": year_str,
                "month": month_val,
                "day": day_val,
                "optimization_penalty": opt_res["optimization_penalty"],
                "objective_profit": opt_res["objective_profit"],
                "profit": opt_res["profit"],
                "income": opt_res["income"],
                "cost": opt_res["cost"],
                "energy_cost": opt_res["energy_cost"],
                "charging_market_fee": opt_res["charging_market_fee"],
                "total_cost": opt_res["total_cost"],
                "q_charge": opt_res["q_charge"],
                "q_discharge": opt_res["q_discharge"],
                "daily_use_cycle": opt_res["daily_use_cycle"],
                #储能soc 
                "soc_rate": opt_res["soc_rate"],
                "soc_energy": opt_res["soc_energy"]

            }
            

            #月度汇总结果
            profit_month[month_idx] += opt_res["profit"]
            cost_month[month_idx] += opt_res["cost"]
            income_month[month_idx] += opt_res["income"]
            q_charge_month[month_idx] += opt_res["q_charge"]
            q_discharge_month[month_idx] += opt_res["q_discharge"]
            cycle_month[month_idx] += opt_res["daily_use_cycle"]

            
        
        # 年度汇总结果
        q_charge_annual = np.sum(q_charge_month,axis=0)
        q_discharge_annual = np.sum(q_discharge_month,axis=0)

        #充放电小时
        use_hour1 = -1 * q_charge_annual / capacity * self.eff_charge
        use_hour2 = q_discharge_annual / capacity / self.eff_discharge
             

        # 冲放电量
        EPS = 1e-8
        base_charge = np.min(q_charge_month,axis=0) #最小充电量作为基准
        base_discharge = np.max(q_discharge_month,axis=0) #最大放电量作为基准
        base_charge=EPS if base_charge==0 else base_charge #避免除0错误
        base_discharge=EPS if base_discharge==0 else base_discharge #避免除0错误
        

        # 循环次数
        use_day2 = q_discharge_month / base_discharge

        # 年度收益
        profit_year = np.sum(profit_month)
        use_day_year = np.sum(use_day2,axis=0)
        use_hour_year = np.sum(use_hour2,axis=0)

        print("\n年度优化完成。")
        print(f"年度总利润: {profit_year:.2f} {self.currency_code}")
        print(f"年度总充电量: {q_charge_annual:.2f} kWh")
        print(f"年度总放电量: {q_discharge_annual:.2f} kWh")
        print(f"年度总充电小时: {use_hour1:.2f} 小时")
        print(f"年度总放电小时: {use_hour2:.2f} 小时")
      
        return daily_result_dict

    def run_global_annual(
        self,
        start_date=None,
        end_date=None,
        enforce_daily_profit=True,
        initial_soc=0.0,
        final_soc=None,
    ):
        """
        在 `read_file` 已加载的数据上，**一次性**拼接日期范围内所有完整日（每日 24 点）的序列，
        调用 `optimize_global` 做**单一**全时段优化（SOC 连续跨天）。

        入参与 `run_annual` 的日期范围约定一致；返回结构与 `run_annual` 相同，便于 `export_result` 复用。

        注意：全时段 MIP 规模约为「天数 × 24 ×（二元变量等）」；日数很多时求解可能较慢或内存压力较大。

        参数
        - enforce_daily_profit: 与 `optimize_global` 一致，为 True 时逐日充放电差收益须 >= 0
        - initial_soc / final_soc: 全序列起点/终点 SOC 能量（kWh），默认起点 0、终点不限制
        """
        if not hasattr(self, "data") or not isinstance(self.data, dict) or "Date" not in self.data:
            raise ValueError("请先调用 read_file() 读取数据后再运行 run_global_annual。")

        _, has_charge_price = resolve_effective_charge_price(
            self.data.get("Price_all", []),
            self.data.get("charging_price"),
        )
        all_date_raw = self.data["Date"]
        all_date = pd.to_datetime(all_date_raw, errors="coerce")
        valid_dates = pd.Series(all_date).dropna()
        if valid_dates.empty:
            raise ValueError("输入数据的 Date 列为空或无法解析为日期（全部为 NaT）。请检查输入表格。")

        min_date = valid_dates.min()
        max_date = valid_dates.max()
        start_date = pd.to_datetime(start_date, errors="coerce") if start_date is not None else min_date
        end_date = pd.to_datetime(end_date, errors="coerce") if end_date is not None else max_date
        if pd.isna(start_date):
            start_date = min_date
        if pd.isna(end_date):
            end_date = max_date
        if start_date < min_date or end_date > max_date or start_date > end_date:
            print(f"无效的日期范围。数据日期范围为 {min_date} 至 {max_date}。将自动调整开始和结束日期。")
            start_date = max(min_date, start_date)
            end_date = min(max_date, end_date)

        mask = (all_date >= start_date) & (all_date <= end_date)
        filter_date = all_date[mask]
        unique_dates = np.sort(np.unique(filter_date))
        print(
            f"开始全局优化（全序列单一 LP），日期范围: {start_date} 至 {end_date}，"
            f"共 {len(unique_dates)} 个日历日（将跳过非 24 点日）。"
        )

        price_list = []
        charge_list = [] if has_charge_price else None
        meta_days = []  # (current_date, month_val, day_val) 与拼接顺序一致

        for current_date in unique_dates:
            day_mask = all_date == current_date
            indice = np.where(day_mask)[0]
            if len(indice) != 24:
                print(f"警告: 日期 {current_date} 的数据不完整，包含 {len(indice)} 条记录。跳过该日期。")
                continue

            day_data_mask = self.data["Date"] == current_date
            month = self.data["Load_month"][day_data_mask]
            day = self.data["Load_day"][day_data_mask]
            price = self.data["Price_all"][day_data_mask]

            month_val = int(np.asarray(month).reshape(-1)[0])
            day_val = int(np.asarray(day).reshape(-1)[0])
            month_idx = month_val - 1
            if month_idx < 0 or month_idx >= 12:
                print(f"警告: 日期 {current_date} 的月份值异常: {month_val}。跳过该日期。")
                continue

            if has_charge_price:
                charge_price_seq = self.data["charging_price"][day_data_mask]
            else:
                charge_price_seq = None

            price_list.append(np.asarray(price, dtype=float).reshape(24))
            if has_charge_price and charge_list is not None:
                charge_list.append(np.asarray(charge_price_seq, dtype=float).reshape(24))

            meta_days.append((current_date, month_val, day_val))

        if not meta_days:
            raise ValueError("没有可用的完整 24 小时日数据，无法构建全序列。请检查输入与日期范围。")

        price = np.concatenate(price_list)
        charge_seq = np.concatenate(charge_list) if has_charge_price and charge_list else None

        gres = self.optimize_global(
            price=price,
            charge_price_seq=charge_seq,
            enforce_daily_profit=enforce_daily_profit,
            initial_soc=initial_soc,
            final_soc=final_soc,
        )

        print(f"全局优化求解完成: {gres['exit_status']}, 总时段 T={gres['T']}, 合算天数 N={gres['N_days']}")

        power_out = gres["power_out"]
        soc_energy = gres["soc_energy"]
        soc_rate = gres["soc_rate"]

        daily_result_dict = {}
        for lp_num, (current_date, month_val, day_val) in enumerate(meta_days, start=1):
            d = lp_num - 1
            t0, t1 = d * 24, (d + 1) * 24
            po = power_out[t0:t1]
            pcharge = gres["power_charge"][t0:t1]
            pdis = gres["power_discharge"][t0:t1]
            pr = price[t0:t1]
            charge_price_d = charge_seq[t0:t1] if charge_seq is not None else pr
            metrics = calculate_profit_metrics(
                pr,
                pcharge,
                pdis,
                self.charging_cost,
                charge_price_d,
                price_spread_threshold=self.price_spread_threshold,
            )
            cost_d = metrics["cost"]
            energy_cost_d = metrics["energy_cost"]
            charging_market_fee_d = metrics["charging_market_fee"]
            total_cost_d = metrics["total_cost"]
            income_d = metrics["income"]
            profit_d = metrics["profit"]
            q_charge_d = float(np.sum(po[po < 0]) * -1.0)
            q_discharge_d = float(np.sum(po[po > 0]))
            daily_use_d = q_discharge_d / (self.p_max * self.battery_hour * self.dod * self.eff_charge)
            date_str = pd.Timestamp(current_date).strftime("%Y/%m/%d")
            year_str = pd.Timestamp(current_date).year
            daily_result_dict[lp_num] = {
                "day_num": lp_num,
                "date": date_str,
                "year": year_str,
                "month": month_val,
                "day": day_val,
                "optimization_penalty": metrics["optimization_penalty"],
                "objective_profit": metrics["objective_profit"],
                "profit": profit_d,
                "income": income_d,
                "cost": cost_d,
                "energy_cost": energy_cost_d,
                "charging_market_fee": charging_market_fee_d,
                "total_cost": total_cost_d,
                "q_charge": q_charge_d,
                "q_discharge": q_discharge_d,
                "daily_use_cycle": daily_use_d,
                "soc_rate": soc_rate[t0:t1],
                "soc_energy": soc_energy[t0:t1],
            }

        profit_year = gres["profit"]
        print(f"全局调度结算收益（不扣优化阈值，全序列加总）: {profit_year:.2f} {self.currency_code}")
        if enforce_daily_profit and len(gres.get("daily_profit_check", [])):
            mn, mx = float(np.min(gres["daily_profit_check"])), float(np.max(gres["daily_profit_check"]))
            print(f"各日充放电差收益（日内约束校核）范围: [{mn:.2f}, {mx:.2f}] RMB")

        return daily_result_dict

    def export_result(
        self,
        result,
        file_path,
        grid_usage_fee=None,
        profit_discount=1.0,
        input_sheet_name=None,
        optimization_strategy="unknown",
        run_metadata=None,
        currency_code=None,
        price_unit=None,
    ):
        """导出优化结果，并写入支持自动可比性检查的运行元数据。"""

        # 电网使用费独立于优化阈值和实际充电附加成本，默认不扣除。
        if grid_usage_fee is None:
            grid_usage_fee = 0.0
        
        timestamp = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")

        # 文件名：时间 + 容量(MW) + 电量(MWh) + 本次读取的 sheet 名（Windows 不可用 / 作分隔，用 _）
        p_mw = self.p_max / 1000.0  # kW -> MW
        e_mwh = (self.p_max * self.battery_hour) / 1000.0  # kWh -> MWh
        mw_tag = f"{p_mw:g}MW"
        mwh_tag = f"{e_mwh:g}MWh"
        sheet_src = input_sheet_name if input_sheet_name is not None else getattr(
            self, "last_input_sheet_name", "unknown_sheet"
        )
        invalid = '<>:"/\\|?*\n\r\t'
        sheet_safe = "".join(c if c not in invalid else "_" for c in str(sheet_src)).strip(" .") or "sheet"
        if len(sheet_safe) > 150:
            sheet_safe = sheet_safe[:150]
        file_name = f"{timestamp}_{mw_tag}_{mwh_tag}_{sheet_safe}.xlsx"
        
        

        full_path = resolve_output_file_path(file_path, file_name)
        print(f"正在导出结果到: {full_path}")

        # 聚合月度数据。旧版结果可能只有含费用的 cost 字段，因此保留兼容兜底。
        def get_cost_components(day_data):
            """读取单日实际购电成本、市场费用和含费用总成本。"""

            q_charge = float(day_data.get("q_charge", 0.0))
            total_cost = float(day_data.get("total_cost", day_data.get("cost", 0.0)))
            market_fee = float(
                day_data.get("charging_market_fee", self.charging_cost * q_charge)
            )
            energy_cost = float(day_data.get("energy_cost", total_cost - market_fee))
            return energy_cost, market_fee, total_cost

        # 构建结果中年-月的字典
        yearly_monthly_data ={}
        for day_data in result.values():
            year = day_data.get("year", "Unknown")
            month = day_data.get("month", "Unknown")
            key =(year, month)
            if key not in yearly_monthly_data:
                yearly_monthly_data[key] = {
                    "year": year,
                    "month": month,
                    "lp_times": 0,
                    "cycle": 0,
                    "q_charge": 0,
                    "q_discharge": 0,
                    "energy_cost": 0,
                    "charging_market_fee": 0,
                    "total_cost": 0,
                    "income": 0,
                    "profit": 0,
                }
            # 月度 LP_times：以“优化到的天数”计（每个 day_data 代表一个优化周期）
            yearly_monthly_data[key]["lp_times"] += 1
            yearly_monthly_data[key]["cycle"] += day_data["daily_use_cycle"]
            yearly_monthly_data[key]["q_charge"] += day_data["q_charge"]
            yearly_monthly_data[key]["q_discharge"] += day_data["q_discharge"]
            energy_cost, market_fee, total_cost = get_cost_components(day_data)
            yearly_monthly_data[key]["energy_cost"] += energy_cost
            yearly_monthly_data[key]["charging_market_fee"] += market_fee
            yearly_monthly_data[key]["total_cost"] += total_cost
            yearly_monthly_data[key]["income"] += day_data["income"]
            yearly_monthly_data[key]["profit"] += day_data["profit"]    
            
        
        # 按照年和月进行升序排序
        sorted_keys = sorted(yearly_monthly_data.keys(), key=lambda x: (x[0], x[1]))

        #计算年度结果
        lp_times_year = sum(data["lp_times"] for data in yearly_monthly_data.values())
        cycle_year = sum(data["cycle"] for data in yearly_monthly_data.values())
        q_charge_year = sum(data["q_charge"] for data in yearly_monthly_data.values())
        q_discharge_year = sum(data["q_discharge"] for data in yearly_monthly_data.values())
        energy_cost_year = sum(data["energy_cost"] for data in yearly_monthly_data.values())
        market_fee_year = sum(data["charging_market_fee"] for data in yearly_monthly_data.values())
        total_cost_year = sum(data["total_cost"] for data in yearly_monthly_data.values())
        income_year = sum(data["income"] for data in yearly_monthly_data.values())
        profit_year = sum(data["profit"] for data in yearly_monthly_data.values())
        capacity0 = self.p_max * self.battery_hour
        capacity = capacity0 * self.dod
        _, has_charge_price = resolve_effective_charge_price(
            self.data.get("Price_all", []),
            self.data.get("charging_price"),
        )
        #获取开始结束日期
        all_dates = []
        for day_data in result.values():
            if "date" in day_data and day_data["date"] is not None:
                all_dates.append(day_data["date"])
        if len(all_dates) > 0:
            sorted_dates = sorted(all_dates)
            start_date = sorted_dates[0]
            end_date = sorted_dates[-1]
        else:
            start_date = "Unknown"
            end_date = "Unknown"

        config_file = self.config.get("file", {}) if isinstance(self.config, dict) else {}
        run_metadata = dict(run_metadata or {})
        currency_code = currency_code or self.currency_code
        price_unit = price_unit or self.price_unit
        metadata_values = {
            "schema_version": "1.2",
            "metadata_type": "BESS_OPTIMIZER_RUN",
            "input_file": getattr(self, "last_input_file_path", config_file.get("input_file", "")),
            "input_sheet": sheet_src,
            "price_column": getattr(self, "last_price_column", "G"),
            "price_unit": price_unit,
            "price_mode": "separate_charging_price" if has_charge_price else "single_price",
            "optimization_strategy": optimization_strategy,
            "result_start_date": str(start_date),
            "result_end_date": str(end_date),
            "result_days": len(result),
            "power_kw": self.p_max,
            "capacity_kwh": capacity0,
            "usable_capacity_kwh": capacity,
            "battery_hour": self.battery_hour,
            "dod": self.dod,
            "eff_charge": self.eff_charge,
            "eff_discharge": self.eff_discharge,
            "charging_cost": self.charging_cost,
            "charging_cost_semantics": "actual_charging_cost",
            "price_spread_threshold": self.price_spread_threshold,
            "price_spread_threshold_semantics": "optimization_only_per_kwh_of_charge",
            "optimization_penalty_total": sum(float(d.get("optimization_penalty", self.price_spread_threshold * d["q_charge"])) for d in result.values()),
            "objective_profit_total": profit_year - sum(float(d.get("optimization_penalty", self.price_spread_threshold * d["q_charge"])) for d in result.values()),
            "charge_energy_cost_semantics": "raw_purchase_price_only",
            "charging_market_fee_semantics": "charging_cost_per_kwh_of_charge",
            "grid_usage_fee_per_kwh": grid_usage_fee,
            "profit_discount": profit_discount,
            "detail_profit_semantics": "settlement_profit",
            "detail_profit_includes_charging_cost": True,
            "detail_profit_includes_price_spread_threshold": False,
            "detail_profit_includes_grid_usage_fee": False,
            "detail_profit_includes_discount": False,
        }
        metadata_values.update(run_metadata)
        metadata_rows = []
        for key, value in metadata_values.items():
            if isinstance(value, (dict, list, tuple)):
                value = json.dumps(value, ensure_ascii=False)
            metadata_rows.append([key, value])
        df_metadata = pd.DataFrame(metadata_rows, columns=["Parameter", "Value"])
        
        #显示第一行的结果
        column_total =["BESS POWER (kw)",
                        "BESS Capacity (kWh)",
                        "DOD",
                         "Charge Efficiency",
                         "Discharge Efficiency",
                         "Start Date",
                         "End Date",
                         "Charge Price Seq",
                         "Simulation Price Limit",
                         "Grid Usage Fee",
                         "LP_times",
                         "Total Profit",
                         "Total Discharge Income",
                         "Total Energy Charge Cost",
                         "Total Charging Market Fee",
                         "Total Charging Cost (incl. Market Fee)",
                         "Total Discharge Quantity",
                         "Total Charge Quantity",
                         "Total Use Cycle"]    
        Total_data = [[self.p_max,
                        capacity0,
                        self.dod,
                        self.eff_charge,
                        self.eff_discharge,
                        start_date,
                        end_date,
                        "True" if has_charge_price else "False",
                        self.price_spread_threshold,
                        grid_usage_fee,
                        lp_times_year,
                        profit_year,
                        income_year,
                        energy_cost_year,
                        market_fee_year,
                        total_cost_year,
                        q_discharge_year,
                        q_charge_year,
                        cycle_year]]
        df_total = pd.DataFrame(Total_data, columns=column_total)

        #构建月度明细结果汇总表
        monthly_rows = []

        for key in sorted_keys:
            data = yearly_monthly_data[key]
            year = data["year"]
            month = data["month"]
            monthly_lp_times = data["lp_times"]
            monthly_cycle = data["cycle"]
            monthly_q_charge = data["q_charge"]
            monthly_q_discharge = data["q_discharge"]
            monthly_energy_cost = data["energy_cost"]
            monthly_market_fee = data["charging_market_fee"]
            monthly_total_cost = data["total_cost"]
            monthly_income = data["income"]
            monthly_profit = data["profit"]
            # 平均充电电价只反映实际购电成本，不把市场费用重复计入电价。
            monthly_charging_price = monthly_energy_cost / monthly_q_charge if monthly_q_charge > 0 else 0
            monthly_discharge_price = monthly_income / monthly_q_discharge if monthly_q_discharge > 0 else 0
            price_threshold = monthly_discharge_price - monthly_charging_price
            monthly_profit_after_discount = monthly_profit * profit_discount
            monthly_grid_usage_fee = monthly_q_charge * grid_usage_fee if grid_usage_fee is not None else 0
            monthly_total_arbitrage_profit = monthly_profit_after_discount - monthly_grid_usage_fee
            avg_quantity = (monthly_q_charge + monthly_q_discharge) / 2 if (monthly_q_charge + monthly_q_discharge) > 0 else 0
            monthly_profit_per_kwh = monthly_total_arbitrage_profit / avg_quantity if avg_quantity > 0 else 0

            monthly_rows.append([
                year,
                month,
                monthly_lp_times,
                monthly_cycle,
                monthly_q_charge,
                monthly_q_discharge,
                monthly_energy_cost,
                monthly_market_fee,
                monthly_total_cost,
                monthly_income,
                monthly_profit,
                monthly_charging_price,
                monthly_discharge_price,
                price_threshold,
                monthly_profit_after_discount,
                monthly_grid_usage_fee,
                monthly_total_arbitrage_profit,
                monthly_profit_per_kwh
            ])
            
        column_monthly = ["Year",
                          "Month",
                          "LP_times",
                          "Monthly Use Cycle",
                          "Monthly Charge Quantity (kWh)",
                          "Monthly Discharge Quantity (kWh)",
                          f"Monthly Charge Cost ({currency_code})",
                          f"Monthly Charging Market Fee ({currency_code})",
                          f"Monthly Total Charging Cost ({currency_code})",
                          f"Monthly Discharge Income ({currency_code})",
                          f"Monthly Profit ({currency_code})",
                          f"Monthly Average Charging Price ({price_unit})",
                          f"Monthly Average Discharge Price ({price_unit})",
                          f"Monthly Price Threshold ({price_unit})",
                          f"Monthly Profit After Discount ({currency_code})",
                          f"Monthly Grid Usage Fee ({currency_code})",
                          f"Monthly Total Arbitrage Profit ({currency_code})",
                          f"Monthly Profit per kWh ({price_unit})"]
        df_monthly = pd.DataFrame(monthly_rows, columns=column_monthly)

        # 创建后续的 sheet 中的矩阵
        yearly_monthly_daily_data ={}
        for day_data in result.values():
            year = day_data.get("year", "Unknown")
            month = day_data.get("month", "Unknown")
            day = day_data.get("day", "Unknown")
            key =(year, month, day)

            if key not in yearly_monthly_daily_data:
                yearly_monthly_daily_data[key] = {
                    "year": year,
                    "month": month,
                    "day": day,
                    "cycle": 0,
                    "q_charge": 0,
                    "q_discharge": 0,
                    "energy_cost": 0,
                    "charging_market_fee": 0,
                    "total_cost": 0,
                    "income": 0,
                    "profit": 0,
                }
            yearly_monthly_daily_data[key]["cycle"] += day_data["daily_use_cycle"]
            yearly_monthly_daily_data[key]["q_charge"] += day_data["q_charge"]
            yearly_monthly_daily_data[key]["q_discharge"] += day_data["q_discharge"]
            energy_cost, market_fee, total_cost = get_cost_components(day_data)
            yearly_monthly_daily_data[key]["energy_cost"] += energy_cost
            yearly_monthly_daily_data[key]["charging_market_fee"] += market_fee
            yearly_monthly_daily_data[key]["total_cost"] += total_cost
            yearly_monthly_daily_data[key]["income"] += day_data["income"]
            yearly_monthly_daily_data[key]["profit"] += day_data["profit"]
            
        sorted_daily_keys = sorted(yearly_monthly_daily_data.keys(), key=lambda x: (x[0], x[1], x[2]))
        year_month_keys = set()
        for key in sorted_daily_keys:
            year_month_keys.add((key[0], key[1]))
        year_month_list = sorted(list(year_month_keys), key=lambda x: (x[0], x[1]))

        metrics = [
            ("cycle", "月度循环次数"),
            ("q_charge", "月度充电量"),
            ("q_discharge", "月度放电量"),
            ("energy_cost", "月度充电成本"),
            ("charging_market_fee", "月度充电市场费用"),
            ("total_cost", "月度含费用充电总成本"),
            ("income", "月度放电收入"),
            ("profit", "月度利润"),
        ]
        monthly_dfs=[]
        for metrics_key, sheet_name in metrics:
            index = pd.MultiIndex.from_tuples(year_month_list, names=["Year", "Month"])
            df=pd.DataFrame(np.nan, index=index,columns=range(1,32))
            
            for key in sorted_daily_keys:
                year, month, day = key
                if 1<=day <=31:
                    df.loc[(year, month), day] = yearly_monthly_daily_data[key][metrics_key]
            monthly_dfs.append((df, sheet_name))
        
        #创建Detail sheet
        detail_rows = []
        #创建soc辅助函数
        def format_soc_energy(arr):
            if isinstance(arr, (list, np.ndarray)):
                return "["+",".join([f"{x:,.2f}" for x in arr]) + "]"
            return f"{arr:,.2f}"
        def format_soc_rate(arr):
            if isinstance(arr, (list, np.ndarray)):
                return "["+",".join([f"{x:,.2%}" for x in arr]) + "]"
            return f"{arr:,.2%}"
        for day_data in result.values():
            detail_rows.append(
                [
                    day_data.get("year",""),
                    day_data.get("month",""),
                    day_data.get("day",""),
                    pd.to_datetime(day_data.get("date", None), errors="coerce"),
                    day_data.get("profit", 0),
                    day_data.get("income", 0),
                    get_cost_components(day_data)[0],
                    get_cost_components(day_data)[1],
                    get_cost_components(day_data)[2],
                    day_data.get("q_charge", 0),
                    day_data.get("q_discharge", 0),
                    day_data.get("daily_use_cycle", 0),
                    format_soc_rate(day_data.get("soc_rate", 0)),
                    format_soc_energy(day_data.get("soc_energy", 0)),
                    day_data.get("optimization_penalty", self.price_spread_threshold * day_data.get("q_charge", 0)),
                    day_data.get("profit", 0) - day_data.get("optimization_penalty", self.price_spread_threshold * day_data.get("q_charge", 0)),
                ]
            )
        detail_columns = [
            "Year",
            "Month",
            "Day",
            "Date",
            f"Profit ({currency_code})",
            f"Income ({currency_code})",
            f"Energy Charge Cost ({currency_code})",
            f"Charging Market Fee ({currency_code})",
            f"Total Charging Cost ({currency_code})",
            "Charge Quantity (kWh)",
            "Discharge Quantity (kWh)",
            "Daily Use Cycle",
            "SOC Rate",
            "SOC Energy (kWh)",
            f"Optimization Penalty ({currency_code})",
            f"Objective Profit ({currency_code})",
        ]
        df_detail = pd.DataFrame(detail_rows, columns=detail_columns)
        
        # 写入 excel 文件
        try:
            # 报错break
            with pd.ExcelWriter(full_path, engine="xlsxwriter") as writer:
                workbook=writer.book
                #格式定义
                # 统一对齐：上下、左右居中
                base_align = {"align": "center", "valign": "vcenter"}
                fmt_money = workbook.add_format({**base_align, "num_format": "#,##0.00"})
                # 充放电量等：千分位 + 2位小数
                fmt_qty = workbook.add_format({**base_align, "num_format": "#,##0.00"})
                fmt_cycle = workbook.add_format({**base_align, "num_format": "0.00"})
                # DOD/效率：百分比
                fmt_percent = workbook.add_format({**base_align, "num_format": "0.00%"})
                # Simulation Price Limit：小数点后4位
                fmt_price = workbook.add_format({**base_align, "num_format": "0.0000"})
                fmt_date = workbook.add_format({**base_align, "num_format": "yyyy/mm/dd"})
                fmt_int = workbook.add_format({**base_align, "num_format": "0"})
                fmt_text = workbook.add_format({**base_align, "num_format": "@"})
                fmt_header = workbook.add_format({**base_align, "bold": True, "bg_color": "#0D0D0C", "border": 1})
                fmt_center = workbook.add_format({**base_align})

                #n年度结果写入和格式化
             
                # Excel sheet 名最长 31 字符
                sheet_name = f"Summary_{mw_tag}_{mwh_tag}"
                if len(sheet_name) > 31:
                    sheet_name = sheet_name[:31]
                df_total.to_excel(writer, sheet_name=sheet_name, startrow=0, index=False, header=True)
                worksheet_total = writer.sheets[sheet_name]
                start_row_monthly =5                
                df_monthly.to_excel(writer, sheet_name=sheet_name, startrow=start_row_monthly, index=False, header=True)
                worksheet_monthly = writer.sheets[sheet_name]


                # 提升可读性：冻结窗格 & 表头样式
                worksheet_total.freeze_panes(1, 0)
                worksheet_total.set_row(0, None, fmt_header)
                worksheet_monthly.set_row(start_row_monthly, None, fmt_header)

                worksheet_total.set_column('A:A', 15, fmt_int)       # Power
                worksheet_total.set_column('B:B', 15, fmt_int)     # Capacity
                worksheet_total.set_column('C:C', 10, fmt_percent)   # DOD
                worksheet_total.set_column('D:D', 10, fmt_percent)   # Eff Charge
                worksheet_total.set_column('E:E', 10, fmt_percent)   # Eff Discharge
                worksheet_total.set_column('F:G', 15, fmt_date)      # Dates
                worksheet_total.set_column('H:H', 10, fmt_text)      # Charge Price Seq (Bool)
                worksheet_total.set_column('I:I', 15, fmt_price)     # Sim Price Limit
                worksheet_total.set_column('J:J', 15, fmt_price)     # Grid Usage Fee
                worksheet_total.set_column('K:K', 12, fmt_int)       # LP_times
                worksheet_total.set_column('L:P', 15, fmt_money)     # Profit, Income, energy/fee/total cost
                worksheet_total.set_column('Q:R', 18, fmt_qty)       # Quantities（千分位 + 2位小数）
                worksheet_total.set_column('S:S', 15, fmt_cycle)     # Cycle
                # 兜底：未显式设置的列也居中（不强制数值格式）
                worksheet_total.set_column('T:Z', 12, fmt_center)
                
                # 0:Year, 1:Month, 2:LP_times, 3:Cycle, 4:Q_chg, 5:Q_dis,
                # 6:EnergyCost, 7:MarketFee, 8:TotalCost, 9:Income, 10:Profit,
                # 11:AvgChgPrice, 12:AvgDisPrice, 13:Threshold, 14:ProfitDisc,
                # 15:GridFee, 16:Arbitrage, 17:ProfitKwh
                worksheet_monthly.set_column('A:B', 10, fmt_int)     # Year, Month
                worksheet_monthly.set_column('C:C', 10, fmt_int)     # LP_times
                worksheet_monthly.set_column('D:D', 15, fmt_cycle)   # Cycle
                worksheet_monthly.set_column('E:F', 18, fmt_qty)     # Quantities
                worksheet_monthly.set_column('G:K', 15, fmt_money)   # EnergyCost, Fee, TotalCost, Income, Profit
                worksheet_monthly.set_column('L:N', 15, fmt_price)  # Prices
                worksheet_monthly.set_column('O:Q', 15, fmt_money)  # Profit After, Grid Fee, Arbitrage
                worksheet_monthly.set_column('R:R', 15, fmt_price)  # Profit per kWh
                worksheet_monthly.set_column('S:Z', 12, fmt_center)

            
                for df, s_name in monthly_dfs:
                    df.to_excel(writer, sheet_name=s_name, startrow=0, index=True, header=True)
                    worksheet_mat = writer.sheets[s_name]
                    # 所有矩阵页统一：上下/左右居中
                    worksheet_mat.freeze_panes(1, 2)      # 冻结表头行 + (Year, Month) 两列索引
                    worksheet_mat.set_row(0, None, fmt_header)
                    worksheet_mat.set_column('A:B', 12, fmt_int)     # Year, Month
                    worksheet_mat.set_column('C:AG', 12, fmt_money)  # 1-31 天数值
             

                
                df_detail.to_excel(writer, sheet_name="Detail", startrow=0, index=False, header=True)
                worksheet_detail = writer.sheets["Detail"]
                worksheet_detail.set_column('A:C', 10, fmt_int)    # Year, Month, Day
                worksheet_detail.set_column('D:D', 15, fmt_date)   # Date
                worksheet_detail.set_column('E:I', 15, fmt_money)  # Profit, Income, energy/fee/total cost
                worksheet_detail.set_column('J:K', 18, fmt_qty)    # Q_chg, Q_dis
                worksheet_detail.set_column('L:L', 15, fmt_cycle)  # Cycle
                worksheet_detail.set_column('M:M', 24, fmt_text)   # SOC Rate (string)
                worksheet_detail.set_column('N:N', 30, fmt_text)   # SOC Energy (string)
                worksheet_detail.freeze_panes(1, 0)
                worksheet_detail.set_row(0, None, fmt_header)
                worksheet_detail.set_column('O:Z', 12, fmt_center)

                df_metadata.to_excel(writer, sheet_name="Run_Metadata", startrow=0, index=False, header=True)
                worksheet_metadata = writer.sheets["Run_Metadata"]
                worksheet_metadata.freeze_panes(1, 0)
                worksheet_metadata.set_row(0, None, fmt_header)
                worksheet_metadata.set_column('A:A', 38, fmt_text)
                worksheet_metadata.set_column('B:B', 48, fmt_center)
              
            
        
            print(f"\n结果已成功导出到: {full_path}")
            print(f"年度总利润: {profit_year:.2f} {currency_code}")
            print(f"年度总循环次数:{cycle_year:.2f} 次")

        except Exception as e:
            print(f"导出文件失败：{e}")
            print(f"请检查路径权限：{full_path}")
        

        return full_path


        
    def run_multi_annual(self, start_date=None, end_date=None):
        """
        跨天年度优化。
        - 参数读取：全部从 `read_file()` 写入的 `self.data` 中获取（与 `run_annual` 一致）
        - 入参形式：与 `run_annual(start_date, end_date)` 一致
        - 返回值：与 `run_annual` 一致，返回 daily_result_dict（按 day_num 索引的字典）
        """

        if not hasattr(self, "data") or not isinstance(self.data, dict) or "Date" not in self.data:
            raise ValueError("请先调用 read_file() 读取数据后再运行 run_multi_annual。")

        _, has_charge_price = resolve_effective_charge_price(
            self.data.get("Price_all", []),
            self.data.get("charging_price"),
        )

        all_date_raw = self.data["Date"]
        all_date = pd.to_datetime(all_date_raw, errors="coerce")
        valid_dates = pd.Series(all_date).dropna()
        if valid_dates.empty:
            raise ValueError("输入数据的 Date 列为空或无法解析为日期（全部为 NaT）。请检查输入表格。")

        min_date = valid_dates.min()
        max_date = valid_dates.max()
        start_date = pd.to_datetime(start_date, errors="coerce") if start_date is not None else min_date
        end_date = pd.to_datetime(end_date, errors="coerce") if end_date is not None else max_date
        if pd.isna(start_date):
            start_date = min_date
        if pd.isna(end_date):
            end_date = max_date
        if start_date < min_date or end_date > max_date or start_date > end_date:
            print(f"无效的日期范围。数据日期范围为 {min_date} 至 {max_date}。将自动调整开始和结束日期。")
            start_date = max(min_date, start_date)
            end_date = min(max_date, end_date)

        mask = (all_date >= start_date) & (all_date <= end_date)
        filter_date = all_date[mask]
        unique_dates = np.unique(filter_date)
        unique_dates = np.sort(unique_dates)
        print(f"开始跨天优化，日期范围: {start_date} 至 {end_date}，共 {len(unique_dates)} 天。")

        daily_result_dict = {}
        prev_day_final_soc = 0.0

        for lp_num, current_date in enumerate(unique_dates, start=1):
            day_mask = all_date == current_date
            indice = np.where(day_mask)[0]
            if len(indice) != 24:
                print(f"警告: 日期 {current_date} 的数据不完整，包含 {len(indice)} 条记录。跳过该日期。")
                continue

            day_data_mask = self.data["Date"] == current_date
            month = self.data["Load_month"][day_data_mask]
            day = self.data["Load_day"][day_data_mask]
            price = self.data["Price_all"][day_data_mask]

            month_val = int(np.asarray(month).reshape(-1)[0])
            day_val = int(np.asarray(day).reshape(-1)[0])
            month_idx = month_val - 1
            if month_idx < 0 or month_idx >= 12:
                print(f"警告: 日期 {current_date} 的月份值异常: {month_val}。跳过该日期。")
                continue

            # 次日电价（若没有次日则用 0）
            if lp_num < len(unique_dates):
                next_date = unique_dates[lp_num]
                next_mask = self.data["Date"] == next_date
                price_next_day = self.data["Price_all"][next_mask]
                if len(price_next_day) != 24:
                    price_next_day = np.zeros(24)
            else:
                price_next_day = np.zeros(24)

            # 充电价格序列（若存在）
            if has_charge_price:
                charge_price_seq = self.data["charging_price"][day_data_mask]
            else:
                charge_price_seq = None

            opt_res = self.optimize_multi_day(
                price=price,
                next_day_price=price_next_day,
                prev_day_final_soc=prev_day_final_soc,
                charge_price_seq=charge_price_seq,
            )
            prev_day_final_soc = opt_res.get("final_soc", 0.0)

            date_str = pd.Timestamp(current_date).strftime("%Y/%m/%d")
            year_str = pd.Timestamp(current_date).year

            daily_result_dict[lp_num] = {
                "day_num": lp_num,
                "date": date_str,
                "year": year_str,
                "month": month_val,
                "day": day_val,
                "optimization_penalty": opt_res["optimization_penalty"],
                "objective_profit": opt_res["objective_profit"],
                "profit": opt_res["profit"],
                "income": opt_res["income"],
                "cost": opt_res["cost"],
                "energy_cost": opt_res["energy_cost"],
                "charging_market_fee": opt_res["charging_market_fee"],
                "total_cost": opt_res["total_cost"],
                "q_charge": opt_res["q_charge"],
                "q_discharge": opt_res["q_discharge"],
                "daily_use_cycle": opt_res["daily_use_cycle"],
                "soc_rate": opt_res["soc_rate"],
                "soc_energy": opt_res["soc_energy"],
                # 跨天附加字段（不影响 export_result 的兼容性）
                "final_soc": opt_res.get("final_soc", 0.0),
                "cross_day_expectation": opt_res.get("cross_day_expectation", 0.0),
            }

        return daily_result_dict
    












        





       


