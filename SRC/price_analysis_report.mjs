import fs from "node:fs/promises";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { SpreadsheetFile, Workbook } = require("@oai/artifact-tool");

/** 解析报告生成器的命令行参数。 */
function parseArguments(argv) {
  const args = {};
  for (let index = 0; index < argv.length; index += 1) {
    if (argv[index].startsWith("--")) {
      args[argv[index].slice(2)] = argv[index + 1];
      index += 1;
    }
  }
  if (!args.input || !args.output) {
    throw new Error("需要提供 --input 和 --output 参数。");
  }
  return args;
}

/** 将 JSON 值转换为工作簿可接受的显示值。 */
function displayValue(value) {
  if (value === undefined || value === null) return null;
  if (Array.isArray(value) || typeof value === "object") return JSON.stringify(value);
  if (typeof value === "number" && !Number.isFinite(value)) return null;
  return value;
}

/** 按固定字段顺序将记录转换为二维工作表矩阵。 */
function matrixFromRecords(headers, records) {
  return [headers, ...records.map((record) => headers.map((header) => displayValue(record[header])))];
}

/** 将零基列号转换为 Excel A1 列名。 */
function columnName(columnIndex) {
  let value = columnIndex + 1;
  let name = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    name = String.fromCharCode(65 + remainder) + name;
    value = Math.floor((value - 1) / 26);
  }
  return name;
}

/** 对报告表格应用统一的表头、边框、列宽和冻结设置。 */
function styleTable(sheet, range, headerRange) {
  headerRange.format = {
    fill: "#1F4E78",
    font: { bold: true, color: "#FFFFFF" },
    wrapText: true,
  };
  range.format.borders = { preset: "all", style: "thin", color: "#D9E2F3" };
  range.format.autofitColumns();
  sheet.freezePanes.freezeRows(1);
}

/** 创建一个记录型报告工作表并写入整块数据。 */
function writeRecordsSheet(workbook, name, headers, records) {
  const sheet = workbook.worksheets.add(name);
  sheet.showGridLines = false;
  const matrix = matrixFromRecords(headers, records);
  const range = sheet.getRangeByIndexes(0, 0, matrix.length, headers.length);
  range.values = matrix;
  styleTable(sheet, range, sheet.getRangeByIndexes(0, 0, 1, headers.length));
  return sheet;
}

/** 为月度或年度统计表写入历史辅助数据区，不创建动态图表。 */
function addTrendChart(
  sheet,
  records,
  periodField,
  title,
  helperStartColumn,
  position,
  requireTwoPeriods = false,
) {
  if (records.length === 0 || (requireTwoPeriods && records.length < 2)) return null;
  const helperData = [
    ["period", "平均价", "最低价", "最高价"],
    ...records.map((row) => [
      String(row[periodField]), row.average_price, row.min_price, row.max_price,
    ]),
  ];
  const helperRange = sheet.getRangeByIndexes(
    0,
    helperStartColumn,
    helperData.length,
    helperData[0].length,
  );
  helperRange.values = helperData;
  styleTable(
    sheet,
    helperRange,
    sheet.getRangeByIndexes(0, helperStartColumn, 1, helperData[0].length),
  );
  return null;
}

/** 写入可筛选逐日小时价格表，保留热力图和统计计算的原始审计数据。 */
function writeHourlyDistributionSheet(workbook, records) {
  const metadataHeaders = [
    "date", "year", "year_month", "month", "day_type", "day_group", "holiday_name", "calendar_status",
  ];
  const hourHeaders = Array.from({ length: 24 }, (_, hour) => `hour_${String(hour).padStart(2, "0")}`);
  const headers = [...metadataHeaders, ...hourHeaders];
  const sheet = writeRecordsSheet(workbook, "Hourly_Distribution", headers, records);
  const lastRow = Math.max(1, records.length + 1);
  const lastColumn = columnName(headers.length - 1);
  const table = sheet.tables.add(`A1:${lastColumn}${lastRow}`, true, "HourlyDistributionTable");
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  sheet.freezePanes.freezeRows(1);
  sheet.freezePanes.freezeColumns(metadataHeaders.length);
  return sheet;
}

/** 创建可选择年月、跨年月份和日期类别的24小时五数分布工作表。 */
function writeHourlyDistributionStatsSheet(workbook, records) {
  const headers = [
    "year_month_filter", "month_filter", "day_filter", "hour", "count",
    "min_price", "q1_price", "median_price", "q3_price", "max_price",
  ];
  const sheet = workbook.worksheets.add("Hourly_Distribution_Stats");
  sheet.showGridLines = false;
  sheet.getRange("A1:G1").merge();
  sheet.getRange("A1").values = [["0～23点电价五数分布"]];
  sheet.getRange("A1:G1").format = {
    fill: "#1F4E78",
    font: { bold: true, color: "#FFFFFF", size: 14 },
  };

  const yearMonths = [...new Set(
    records
      .map((row) => row.year_month_filter)
      .filter((value) => value && value !== "ALL"),
  )].sort();
  const periodOptions = [
    "ALL",
    ...yearMonths.map((value) => `YEAR_MONTH:${value}`),
    ...Array.from({ length: 12 }, (_, index) => `MONTH:${index + 1}`),
  ];
  const dayOptions = ["ALL", "WORKDAY", "HOLIDAY", "WEEKEND", "HOLIDAY_OR_WEEKEND"];
  sheet.getRange("W1:X1").values = [["period_options", "day_filter_options"]];
  sheet.getRangeByIndexes(1, 22, periodOptions.length, 1).values = periodOptions.map((value) => [value]);
  sheet.getRangeByIndexes(1, 23, dayOptions.length, 1).values = dayOptions.map((value) => [value]);
  sheet.getRange("W1:X1").format = {
    fill: "#D9EAF7",
    font: { bold: true, color: "#1F1F1F" },
  };

  sheet.getRange("A2:F3").values = [
    ["period_selector", "ALL", "year_month_filter", null, "month_filter", null],
    ["day_filter", "WORKDAY", "说明", "选择年月或跨年月份，再叠加日期类别；下方统计表为权威结果。", null, null],
  ];
  sheet.getRange("D2").formulas = [["=IF(LEFT($B$2,11)=\"YEAR_MONTH:\",RIGHT($B$2,7),\"ALL\")"]];
  sheet.getRange("F2").formulas = [["=IF(LEFT($B$2,6)=\"MONTH:\",RIGHT($B$2,LEN($B$2)-6),\"ALL\")"]];
  sheet.getRange("D3:F3").merge();
  sheet.getRange("A2:F3").format = {
    fill: "#EAF2F8",
    font: { color: "#1F1F1F" },
    wrapText: true,
    borders: { preset: "all", style: "thin", color: "#B4C7E7" },
  };
  sheet.getRange("A2:A3").format.font = { bold: true, color: "#1F1F1F" };
  sheet.getRange("C2:E2").format.font = { bold: true, color: "#1F1F1F" };
  sheet.getRange("B2").dataValidation = {
    rule: {
      type: "list",
      formula1: `'Hourly_Distribution_Stats'!$W$2:$W$${periodOptions.length + 1}`,
    },
  };
  sheet.getRange("B3").dataValidation = {
    rule: { type: "list", formula1: `'Hourly_Distribution_Stats'!$X$2:$X$${dayOptions.length + 1}` },
  };

  const selectedHeaders = [
    "hour", "min_price", "q1_price", "median_price", "q3_price", "max_price", "count",
  ];
  sheet.getRange("A6:G6").values = [selectedHeaders];
  sheet.getRange("A6:G6").format = {
    fill: "#4472C4",
    font: { bold: true, color: "#FFFFFF" },
    wrapText: true,
  };
  sheet.getRange("A7:A30").values = Array.from({ length: 24 }, (_, hour) => [hour]);

  const statsHeaderRow = 34;
  const statsDataStartRow = statsHeaderRow + 1;
  const statsDataEndRow = statsHeaderRow + records.length;
  const countFormula = `=SUMIFS($E$${statsDataStartRow}:$E$${statsDataEndRow},$A$${statsDataStartRow}:$A$${statsDataEndRow},$D$2,$B$${statsDataStartRow}:$B$${statsDataEndRow},$F$2,$C$${statsDataStartRow}:$C$${statsDataEndRow},$B$3,$D$${statsDataStartRow}:$D$${statsDataEndRow},$A7)`;
  sheet.getRange("G7").formulas = [[countFormula]];
  sheet.getRange("G7:G30").fillDown();
  const metricSourceColumns = ["F", "G", "H", "I", "J"];
  for (let index = 0; index < metricSourceColumns.length; index += 1) {
    const sourceColumn = metricSourceColumns[index];
    const targetColumn = columnName(index + 1);
    const formula = `=IF($G7=0,\"\",SUMIFS($${sourceColumn}$${statsDataStartRow}:$${sourceColumn}$${statsDataEndRow},$A$${statsDataStartRow}:$A$${statsDataEndRow},$D$2,$B$${statsDataStartRow}:$B$${statsDataEndRow},$F$2,$C$${statsDataStartRow}:$C$${statsDataEndRow},$B$3,$D$${statsDataStartRow}:$D$${statsDataEndRow},$A7))`;
    sheet.getRange(`${targetColumn}7`).formulas = [[formula]];
    sheet.getRange(`${targetColumn}7:${targetColumn}30`).fillDown();
  }
  sheet.getRange("B7:F30").setNumberFormat("0.0000");
  sheet.getRange("G7:G30").setNumberFormat("0");
  sheet.getRange("A6:G30").format.borders = {
    preset: "all", style: "thin", color: "#D9E2F3",
  };

  const matrix = matrixFromRecords(headers, records);
  const statsRange = sheet.getRangeByIndexes(statsHeaderRow - 1, 0, matrix.length, headers.length);
  statsRange.values = matrix;
  styleTable(
    sheet,
    statsRange,
    sheet.getRangeByIndexes(statsHeaderRow - 1, 0, 1, headers.length),
  );
  sheet.getRange(`F${statsDataStartRow}:J${statsDataEndRow}`).setNumberFormat("0.0000");
  const table = sheet.tables.add(`A${statsHeaderRow}:J${statsDataEndRow}`, true, "HourlyDistributionStatsTable");
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  const columnWidths = {
    A: 20, B: 15, C: 23, D: 15, E: 15, F: 15, G: 10, H: 15, I: 15, J: 15,
    W: 24, X: 26,
  };
  for (const [column, width] of Object.entries(columnWidths)) {
    sheet.getRange(`${column}1:${column}${statsDataEndRow}`).format.columnWidth = width;
  }
  sheet.getRange("A2:F2").format.rowHeight = 24;
  sheet.getRange("A3:F3").format.rowHeight = 42;
  sheet.getRange("A6:G6").format.rowHeight = 28;
  sheet.freezePanes.freezeRows(6);
  return sheet;
}

/** 将逐日小时矩阵写成价格或变化热力图。 */
function writeHeatmapSheet(workbook, name, records, valueHeaders, title, diverging = false) {
  const headers = ["date", ...valueHeaders];
  const sheet = workbook.worksheets.add(name);
  sheet.showGridLines = false;
  sheet.getRange("A1:Y1").merge();
  sheet.getRange("A1").values = [[title]];
  sheet.getRange("A1:Y1").format = {
    fill: "#1F4E78",
    font: { bold: true, color: "#FFFFFF", size: 14 },
  };
  const matrix = matrixFromRecords(headers, records);
  const range = sheet.getRangeByIndexes(2, 0, matrix.length, headers.length);
  range.values = matrix;
  styleTable(sheet, range, sheet.getRangeByIndexes(2, 0, 1, headers.length));
  sheet.freezePanes.freezeRows(3);
  sheet.freezePanes.freezeColumns(1);
  if (records.length > 0) {
    const grid = sheet.getRangeByIndexes(3, 1, records.length, valueHeaders.length);
    grid.setNumberFormat("0.0000");
    grid.conditionalFormats.add("colorScale", {
      criteria: diverging
        ? [
            { type: "min", color: "#2166AC" },
            { type: "num", value: 0, color: "#FFFFFF" },
            { type: "max", color: "#B2182B" },
          ]
        : [
            { type: "min", color: "#2C7BB6" },
            { type: "percentile", value: 50, color: "#FFFFBF" },
            { type: "max", color: "#D7191C" },
          ],
    });
  }
  return sheet;
}

/** 在套利明细表旁写入历史两小时价差辅助数据区，不创建动态图表。 */
function addArbitrageChart(sheet, records) {
  if (records.length === 0) return null;
  const helperData = [
    ["date", "每日最高2小时-最低2小时", "连续最高2小时-连续最低2小时"],
    ...records.map((row) => [
      row.date, row.daily_top2_spread, row.daily_consecutive_2h_spread,
    ]),
  ];
  const helperRange = sheet.getRangeByIndexes(0, 14, helperData.length, helperData[0].length);
  helperRange.values = helperData;
  styleTable(sheet, helperRange, sheet.getRangeByIndexes(0, 14, 1, helperData[0].length));
  return null;
}

/** 创建回退版本的静态套利空间明细和历史辅助数据区。 */
function writeArbitrageSheet(workbook, records) {
  const headers = [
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
  ];
  const sheet = writeRecordsSheet(workbook, "Arbitrage_Space", headers, records);
  addArbitrageChart(sheet, records);
  return sheet;
}

/** 创建运行信息或数据质量的键值报告工作表。 */
function writeKeyValueSheet(workbook, name, values) {
  const records = Object.entries(values).map(([key, value]) => ({ key, value: displayValue(value) }));
  return writeRecordsSheet(workbook, name, ["key", "value"], records);
}

/** 创建优化结果状态和按日期匹配明细工作表。 */
function writeOptimizationSheet(workbook, comparison) {
  const sheet = workbook.worksheets.add("Optimization_Comparison");
  sheet.showGridLines = false;
  sheet.getRange("A1:B2").values = [
    ["status", "message"],
    [displayValue(comparison.status), displayValue(comparison.message)],
  ];
  sheet.getRange("A3:B3").values = [[
    displayValue(comparison.metadata_status || "NOT_CHECKED"),
    displayValue(comparison.metadata_message || "未执行优化结果元数据检查。"),
  ]];
  styleTable(sheet, sheet.getRange("A1:B3"), sheet.getRange("A1:B1"));

  const headers = [
    "date",
    "optimizer_profit",
    "optimizer_income",
    "optimizer_cost",
    "optimizer_q_charge",
    "optimizer_q_discharge",
    "optimizer_daily_use_cycle",
  ];
  const records = comparison.rows || [];
  const matrix = matrixFromRecords(headers, records);
  const range = sheet.getRangeByIndexes(3, 0, matrix.length, headers.length);
  range.values = matrix;
  styleTable(sheet, range, sheet.getRangeByIndexes(3, 0, 1, headers.length));
  if (matrix.length > 1) {
    sheet.getRangeByIndexes(4, 9, matrix.length - 1, 1).setNumberFormat("0.00%");
  }
  return sheet;
}

/** 创建按非连续两小时价差排序的机会摘要工作表。 */
function writeTopOpportunities(workbook, arbitrageRows) {
  const rows = [...arbitrageRows]
    .sort((left, right) => (right.daily_top2_spread ?? -Infinity) - (left.daily_top2_spread ?? -Infinity))
    .slice(0, 20)
    .map((row) => ({
      date: row.date,
      opportunity_type: "top2_vs_bottom2",
      average_price_spread: row.daily_top2_spread,
      high_hours: row.daily_top2_hours,
      low_hours: row.daily_bottom2_hours,
    }));
  return writeRecordsSheet(
    workbook,
    "Top_Opportunities",
    ["date", "opportunity_type", "average_price_spread", "high_hours", "low_hours"],
    rows,
  );
}

/** 创建简单现货理论收益与 MILP 原始收益的逐日参考对账工作表。 */
function writeCaptureRateSheet(workbook, captureRate) {
  const sheet = workbook.worksheets.add("Capture_Rate_Reconciliation");
  sheet.showGridLines = false;
  sheet.getRange("A1:B2").values = [
    ["status", "message"],
    [displayValue(captureRate.status), displayValue(captureRate.message)],
  ];
  styleTable(sheet, sheet.getRange("A1:B2"), sheet.getRange("A1:B1"));
  const headers = [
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
  ];
  const matrix = matrixFromRecords(headers, captureRate.rows || []);
  const range = sheet.getRangeByIndexes(3, 0, matrix.length, headers.length);
  range.values = matrix;
  styleTable(sheet, range, sheet.getRangeByIndexes(3, 0, 1, headers.length));
  const readyStatuses = new Set([
    "READY_COMPARABLE",
    "READY_REFERENCE_DIFFERENT_CHARGE_PRICE",
  ]);
  const comparableRows = (captureRate.rows || []).filter(
    (row) => readyStatuses.has(row.comparison_status)
      && Number.isFinite(row.simple_spot_theoretical_profit)
      && Number.isFinite(row.optimizer_profit)
      && Number.isFinite(row.simple_spot_arbitrage_ratio),
  );
  if (comparableRows.length > 0) {
    const profitChartData = [
      ["date", "simple_spot_theoretical_profit", "optimizer_profit"],
      ...comparableRows.map((row) => [
        row.date,
        row.simple_spot_theoretical_profit,
        row.optimizer_profit,
      ]),
    ];
    const ratioChartData = [
      ["date", "simple_spot_arbitrage_ratio"],
      ...comparableRows.map((row) => [row.date, row.simple_spot_arbitrage_ratio]),
    ];
    const profitRange = sheet.getRangeByIndexes(
      3, 25, profitChartData.length, profitChartData[0].length,
    );
    const ratioRange = sheet.getRangeByIndexes(
      3, 29, ratioChartData.length, ratioChartData[0].length,
    );
    profitRange.values = profitChartData;
    ratioRange.values = ratioChartData;
    styleTable(sheet, profitRange, sheet.getRangeByIndexes(3, 25, 1, profitChartData[0].length));
    styleTable(sheet, ratioRange, sheet.getRangeByIndexes(3, 29, 1, ratioChartData[0].length));
    sheet.getRangeByIndexes(4, 30, comparableRows.length, 1).setNumberFormat("0.00%");
    return sheet;
  }
  return sheet;
}

/** 读取 JSON 载荷、创建工作簿并导出 Excel 报告。 */
async function main() {
  const args = parseArguments(process.argv.slice(2));
  const payload = JSON.parse(await fs.readFile(args.input, "utf8"));
  const workbook = Workbook.create();

  writeKeyValueSheet(workbook, "Run_Info", payload.run_info || {});
  writeKeyValueSheet(workbook, "Data_Quality", payload.quality || {});

  const monthlyRows = payload.tables?.monthly_trend || [];
  const annualRows = payload.tables?.annual_trend || [];
  const hourlyDistributionRows = payload.tables?.hourly_distribution || [];
  const hourlyChangeMatrixRows = payload.tables?.hourly_change_matrix || [];
  const arbitrageRows = payload.tables?.arbitrage_space || [];
  const tableDefinitions = [
    ["Daily_Trend", ["date", "year", "month", "day", "sample_count", "average_price", "min_price", "max_price", "price_range", "std_price"]],
    ["Monthly_Trend", ["year", "month", "year_month", "day_count", "sample_count", "average_price", "min_price", "max_price", "price_range", "std_price"]],
    ["Annual_Trend", ["year", "day_count", "sample_count", "average_price", "min_price", "max_price", "price_range", "std_price"]],
    ["Hourly_Profile", ["hour", "day_count", "sample_count", "average_price", "min_price", "max_price", "std_price"]],
    ["Hourly_Change", ["date", "from_hour", "to_hour", "from_price", "to_price", "price_change", "direction"]],
  ];
  for (const [name, headers] of tableDefinitions) {
    const records = payload.tables?.[name.toLowerCase()] || [];
    const sheet = writeRecordsSheet(workbook, name, headers, records);
    if (name === "Monthly_Trend") {
      addTrendChart(
        sheet,
        monthlyRows,
        "year_month",
        "月度电价趋势（RMB/kWh）",
        11,
        ["Q2", "Y20"],
        true,
      );
    } else if (name === "Annual_Trend") {
      addTrendChart(sheet, annualRows, "year", "年度电价趋势（RMB/kWh）", 9, ["O2", "W20"], true);
    }
  }

  writeArbitrageSheet(workbook, arbitrageRows);
  writeHourlyDistributionSheet(workbook, hourlyDistributionRows);
  writeHourlyDistributionStatsSheet(workbook, payload.tables?.hourly_distribution_stats || []);
  const hourHeaders = Array.from({ length: 24 }, (_, hour) => `hour_${String(hour).padStart(2, "0")}`);
  writeHeatmapSheet(
    workbook,
    "Price_Heatmap",
    hourlyDistributionRows,
    hourHeaders,
    "日内电价热力图（RMB/kWh）",
  );
  const changeHeaders = Array.from({ length: 23 }, (_, index) => `change_${String(index + 1).padStart(2, "0")}`);
  writeHeatmapSheet(workbook, "Hourly_Change_Heatmap", hourlyChangeMatrixRows, changeHeaders, "相邻小时价格变化热力图（RMB/kWh）", true);

  writeTopOpportunities(workbook, arbitrageRows);
  writeOptimizationSheet(
    workbook,
    payload.comparison || { status: "NOT_CONFIGURED", message: "未配置", rows: [] },
  );
  writeCaptureRateSheet(
    workbook,
    payload.capture_rate || { status: "NOT_CONFIGURED", message: "未配置", rows: [] },
  );

  if (process.env.PRICE_REPORT_PREVIEW === "true") {
    const inspection = await workbook.inspect({ kind: "workbook,sheet", maxChars: 6000 });
    console.log(inspection.ndjson || inspection);
    const previewRanges = {
      Run_Info: "A1:B8",
      Daily_Trend: "A1:J25",
      Monthly_Trend: "A1:T22",
      Annual_Trend: "A1:R22",
      Hourly_Distribution: "A1:AF25",
      Hourly_Distribution_Stats: "A1:W60",
      Price_Heatmap: "A1:Z60",
      Hourly_Change_Heatmap: "A1:X25",
      Hourly_Change: "A1:G25",
      Arbitrage_Space: "A1:W60",
      Top_Opportunities: "A1:W60",
      Optimization_Comparison: "A1:W60",
      Capture_Rate_Reconciliation: "A1:T60",
    };
    for (const [sheetName, range] of Object.entries(previewRanges)) {
      await workbook.render({ sheetName, range, autoCrop: "all", scale: 1, format: "png" });
    }
  }

  const output = await SpreadsheetFile.exportXlsx(workbook);
  await output.save(args.output);
  console.log(`已生成报告: ${args.output}`);
  // artifact-tool 可能保留渲染工作线程；命令行任务在保存完成后安全退出。
  process.exit(0);
}

main().catch((error) => {
  console.error(error.stack || error.message || error);
  process.exitCode = 1;
});
