# 本目录开发约定

遵守根目录 AGENTS.md，先读取 `Docs/Roles/NodePriceAnalyst.md` 和 `Docs/Node_Price_Analysis/WORK_PLAN.md`。

本目录实现独立的节点电价研究工具；所有业务数值必须由确定性代码产生。保留原生粒度、显式时间步长与单位；未知口径阻断依赖计算。不得触发 MILP 或写入 DATA。

仅对已实现能力建立必要测试，放入 `TEST/node_price_analysis/`；使用合成小样本验证物理边界，禁止改动原始数据。函数附注释，复杂算法附公式与最优性边界。
