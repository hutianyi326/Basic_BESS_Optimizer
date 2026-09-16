# 节点电价分析工作区

状态：目录、Agent 规范与实施基线已建立，六个分析模块尚未开发。

依据：ChatGPT 对话“构建电价分析Agent”（ID：6aa9ff08-e820-83ea-b65e-932cf14033ae），2026-09-16 读取完整正文。对话末尾两个生成附件未返回文件路径，本文档为正文整理，不声称已读取这些附件。正文中的样例数字与八个输入文件的数据概况尚未在本分支复核。

## 入口与目录

| 路径 | 用途 |
| --- | --- |
| `Docs/Roles/NodePriceAnalyst.md` | 主分析 Agent 工作规范 |
| `Docs/Node_Price_Analysis/WORK_PLAN.md` | 三阶段工作计划与验收标准 |
| `Docs/Node_Price_Analysis/DATA_CONTRACT.md` | 数据长表、字段确认与质量门槛 |
| `Docs/Node_Price_Analysis/REPORT_TEMPLATE.md` | 分析报告模板 |
| `SRC/node_price_analysis/` | 独立分析模块，当前仅为目录骨架 |
| `TEST/node_price_analysis/` | 后续必要测试及验收清单 |
| `DATA/` | 现有原始输入，只读，不创建、移动或改写文件 |
| `OUTPUTS/node_price_analysis/<run_id>/` | 每次运行的标准化数据、质量检查、报告与元数据 |

沿用仓库实际目录名 `Docs`；不建立仅大小写不同的 `DOCS` 或 `docs`。现有脚本、历史报告及输入数据保留原位置。

## 使用方式

向项目 Agent 发出：请按 `Docs/Roles/NodePriceAnalyst.md` 工作，读取指定电价和披露文件，先输出数据质量与可执行分析清单，再执行已实现的分析模块。

该文件是项目内工作指令，不是已部署的独立服务或已注册的 Codex 自定义 Agent。当前没有新增可运行的分析命令；首次开发从 WORK_PLAN 的 NPA-01 开始。

既有 `SRC/price_analysis_main.py` 继续提供小时级统计；其旧两小时机会指标没有逐时 SOC 与时序可行性保证，不作为新时序套利实现。

## 输入批次与字段变化

推荐由用户准备 `DATA/节点电价分析/<区域>/<批次>/电价/` 和 `披露信息/`。文件名不固定，保留原始导出；Agent 不在 DATA 写入配置或中间文件。使用示例见根 README。

字段改名/换序更新映射；单位、粒度、版本变化更新数据契约与转换；业务含义和包含范围变化需复核公式及测试。Agent 核心规范通常无需修改，除非工作流程或证据边界变化。自动识别及适配功能仍待 NPA-01 实现。
