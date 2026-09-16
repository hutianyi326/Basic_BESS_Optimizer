# 节点电价分析模块预留

当前没有可执行实现。开发顺序见 `Docs/Node_Price_Analysis/WORK_PLAN.md`。

计划模块：ingestion（八类输入及校验）、statistics（统计与节点对比）、arbitrage（非 MILP 时序搜索）、drivers（驱动分析）、pricing_evidence（定价证据）、forecast（滚动预测与情景）。模块实现时再创建对应代码文件，不用空函数冒充能力。

独立入口后续创建；不导入 `SRC/main.py`、不调用 BessOptimizer、不依赖 PuLP。可复用经验证的纯函数，但不能沿用旧版固定24小时假设处理96点数据。
