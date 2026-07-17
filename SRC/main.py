import pandas as pd
import numpy as np
import pulp as pl
import matplotlib.pyplot as plt
from Single_day_OPT_COST import BessOptimizer
import os


BESS_CONFIG = {
                "system":{
                    "p_max": 100000,       # 此处修改储能功率 kw
                    "battery_hour": 4,   # 储能时长 hr
                    "dod": 0.95 ,          # DOD放电深度
                    "eff_charge":0.92,     # 充电效率
                    "eff_discharge": 0.92, # 放电效率
                    "charging_cost": 0.15  # 充放电最低阈值 元/kwh
                },
                "time_range":{
                    "starting_date": None ,
                    "end_date": None
                                           # 优化的开始/结束日期，或者填写None代表使用全部日期
                },
                "price":{
                    "grid_usage_fee_rate": 0.0244,
                    "profit_discount_rate": 1.0,
                },
                "file":{
                    "input_file": "C:\\Users\\hutia\\OneDrive\\融和元储工作\\模型等其他参考资料\\Python\\Basic_BESS_Optimizer\\DATA\\山西吕梁_Input.xlsx",
                    #输入优化数据的文件名字和地址
                    "input_sheet": "Input-山西吕梁",
                    #数据数据所在的sheet名字
                    "output_dir":"C:\\Users\\hutia\\OneDrive\\融和元储工作\\模型等其他参考资料\\Python\\Basic_BESS_Optimizer\\OUTPUT\\"
                }
}

optimizer = BessOptimizer(BESS_CONFIG)
optimizer.read_file(file_path=BESS_CONFIG["file"]["input_file"], sheet_name=BESS_CONFIG["file"]["input_sheet"])
run_result = optimizer.run_annual(
    start_date=BESS_CONFIG["time_range"]["starting_date"],
    end_date=BESS_CONFIG["time_range"]["end_date"],
)
optimizer.export_result(result=run_result,file_path=BESS_CONFIG["file"]["output_dir"],
                        grid_usage_fee=BESS_CONFIG["price"]["grid_usage_fee_rate"],profit_discount=BESS_CONFIG["price"]["profit_discount_rate"])

#批量测试test code

#for input_sheet in ["Input-日前","Input-实时"]:
 ##  optimizer = BessOptimizer(BESS_CONFIG)
   # optimizer.read_file(file_path=BESS_CONFIG["file"]["input_file"], sheet_name=BESS_CONFIG["file"]["input_sheet"])
    #run_result = optimizer.run_annual(start_date=BESS_CONFIG["time_range"]["starting_date"],end_date=BESS_CONFIG["time_range"]["end_date"])
    #optimizer.export_result(result=run_result,file_path=BESS_CONFIG["file"]["output_dir"],
     #                   grid_usage_fee=BESS_CONFIG["price"]["grid_usage_fee_rate"],profit_discount=BESS_CONFIG["price"]["profit_discount_rate"])


        

        






