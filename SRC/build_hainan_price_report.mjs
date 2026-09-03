import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const inputPath = path.join(projectRoot, "OUTPUTS", "hainan_voltage_price_intermediate.json");
const outputPath = path.join(projectRoot, "OUTPUTS", "海南定安县平和站_小时电价_2026-01-01_2026-07-22.xlsx");
const previewDir = path.join(projectRoot, "OUTPUTS", "hainan_report_previews");

const palette = {
  navy: "#1F4E78",
  blue: "#D9EAF7",
  lightBlue: "#EEF5FB",
  orange: "#FCE4D6",
  green: "#E2F0D9",
  gray: "#F2F2F2",
  border: "#B7C9D6",
  text: "#1F2937",
};

function asExcelDate(dateText) {
  // 使用本地日期对象，避免将纯日期转换为前一天。
  return new Date(`${dateText}T00:00:00`);
}

function applyTitle(sheet, rangeAddress, title) {
  // 设置统一的报告标题样式。
  const range = sheet.getRange(rangeAddress);
  range.merge();
  range.values = [[title]];
  range.format = {
    fill: palette.navy,
    font: { bold: true, color: "#FFFFFF", size: 14 },
    horizontalAlignment: "center",
    verticalAlignment: "center",
  };
  range.format.rowHeight = 28;
}

function applyHeader(sheet, rangeAddress, fill = palette.blue) {
  // 设置表头、边框和对齐方式。
  const range = sheet.getRange(rangeAddress);
  range.format = {
    fill,
    font: { bold: true, color: palette.text },
    horizontalAlignment: "center",
    verticalAlignment: "center",
    wrapText: true,
    borders: { preset: "outside", style: "thin", color: palette.border },
  };
  range.format.rowHeight = 30;
}

function styleDataRange(sheet, rangeAddress) {
  // 设置数据区的轻量边框与字体，避免使用过重的网格。
  const range = sheet.getRange(rangeAddress);
  range.format = {
    font: { color: palette.text, size: 10 },
    borders: { insideHorizontal: { style: "thin", color: "#E5E7EB" } },
  };
}

function addTable(sheet, rangeAddress, name) {
  // 添加可筛选的 Excel 表格，便于用户后续复核和筛选。
  const table = sheet.tables.add(rangeAddress, true, name);
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  return table;
}

function writePriceSheet(workbook, name, title, rows) {
  // 创建一张只含用户要求三列的小时电价明细表。
  const sheet = workbook.worksheets.add(name);
  sheet.showGridLines = false;
  applyTitle(sheet, "A1:C1", title);
  sheet.getRange("A2:C2").merge();
  sheet.getRange("A2").values = [["单位：元/千瓦时；源数据按元/MWh处理并除以 1000。"]];
  sheet.getRange("A2:C2").format = { fill: palette.lightBlue, font: { italic: true, color: "#52606D" } };
  sheet.getRange("A3:C3").values = [["日期", "小时", "电价（元/千瓦时）"]];
  applyHeader(sheet, "A3:C3");
  const values = rows.map((row) => [asExcelDate(row.date), row.hour, row.price]);
  const endRow = values.length + 3;
  sheet.getRange(`A4:C${endRow}`).values = values;
  styleDataRange(sheet, `A4:C${endRow}`);
  sheet.getRange(`A4:A${endRow}`).format.numberFormat = "yyyy/mm/dd";
  sheet.getRange(`B4:B${endRow}`).format.numberFormat = "0";
  sheet.getRange(`C4:C${endRow}`).format.numberFormat = "0.000000";
  sheet.getRange("A:A").format.columnWidth = 14;
  sheet.getRange("B:B").format.columnWidth = 10;
  sheet.getRange("C:C").format.columnWidth = 20;
  sheet.freezePanes.freezeRows(3);
  addTable(sheet, `A3:C${endRow}`, `${name.replace(/[^A-Za-z0-9]/g, "")}Table`);
  return { sheet, endRow };
}

function writeComparisonSheet(workbook, rowCount) {
  // 创建逐小时对比表，差额和差异率由 Excel 公式计算。
  const sheet = workbook.worksheets.add("小时对比");
  sheet.showGridLines = false;
  applyTitle(sheet, "A1:G1", "海南定安县平和站 220 千伏与 110 千伏逐小时电价对比");
  sheet.getRange("A3:A10").values = [
    ["220 千伏平均电价"],
    ["110 千伏平均电价"],
    ["平均差额（220-110）"],
    ["平均绝对差额"],
    ["最小差额"],
    ["最大差额"],
    ["220 千伏高于 110 千伏的小时占比"],
    ["差异率均值（排除110千伏为0）"],
  ];
  sheet.getRange("B3:B10").formulas = [
    [`=AVERAGE(C13:C${rowCount + 12})`],
    [`=AVERAGE(D13:D${rowCount + 12})`],
    [`=AVERAGE(E13:E${rowCount + 12})`],
    [`=AVERAGE(G13:G${rowCount + 12})`],
    [`=MIN(E13:E${rowCount + 12})`],
    [`=MAX(E13:E${rowCount + 12})`],
    [`=COUNTIF(E13:E${rowCount + 12},">0")/COUNT(E13:E${rowCount + 12})`],
    [`=AVERAGE(F13:F${rowCount + 12})`],
  ];
  sheet.getRange("A3:A10").format = { fill: palette.lightBlue, font: { bold: true, color: palette.text } };
  sheet.getRange("B3:B10").format = { fill: palette.green, font: { bold: true, color: palette.text } };
  sheet.getRange("A3:B10").format.borders = { preset: "outside", style: "thin", color: palette.border };
  sheet.getRange("B3:B8").format.numberFormat = "0.000000";
  sheet.getRange("B9:B10").format.numberFormat = "0.00%";
  sheet.getRange("A12:G12").values = [["日期", "小时", "220 千伏电价", "110 千伏电价", "差额（220-110）", "差异率", "绝对差额"]];
  applyHeader(sheet, "A12:G12", palette.orange);
  sheet.getRange("A13:G13").formulas = [[
    "='220kV小时电价'!A4",
    "='220kV小时电价'!B4",
    "='220kV小时电价'!C4",
    "='110kV小时电价'!C4",
    "=ROUND(C13-D13,6)",
    '=IFERROR(E13/D13,"")',
    "=ABS(E13)",
  ]];
  sheet.getRange(`A13:G${rowCount + 12}`).fillDown();
  styleDataRange(sheet, `A13:G${rowCount + 12}`);
  sheet.getRange(`A13:A${rowCount + 12}`).format.numberFormat = "yyyy/mm/dd";
  sheet.getRange(`B13:B${rowCount + 12}`).format.numberFormat = "0";
  sheet.getRange(`C13:E${rowCount + 12}`).format.numberFormat = "0.000000";
  sheet.getRange(`F13:F${rowCount + 12}`).format.numberFormat = "0.00%";
  sheet.getRange(`G13:G${rowCount + 12}`).format.numberFormat = "0.000000";
  sheet.getRange("A:A").format.columnWidth = 28;
  sheet.getRange("B:B").format.columnWidth = 10;
  sheet.getRange("C:E").format.columnWidth = 18;
  sheet.getRange("F:F").format.columnWidth = 12;
  sheet.getRange("G:G").format.columnWidth = 14;
  sheet.freezePanes.freezeRows(12);
  addTable(sheet, `A12:G${rowCount + 12}`, "HourlyComparisonTable");
  return sheet;
}

function writeDailySheet(workbook, dates, comparisonRowCount) {
  // 按日期汇总小时对比结果，并用折线图展示两类电压等级的日均价格。
  const sheet = workbook.worksheets.add("日均对比");
  sheet.showGridLines = false;
  applyTitle(sheet, "A1:D1", "海南定安县平和站 220 千伏与 110 千伏日均电价对比");
  sheet.getRange("A2:D2").merge();
  sheet.getRange("A2").values = [["日均值为当日 24 个小时算术平均；差额 = 220 千伏 - 110 千伏。"]];
  sheet.getRange("A2:D2").format = { fill: palette.lightBlue, font: { italic: true, color: "#52606D" } };
  sheet.getRange("A4:D4").values = [["日期", "220 千伏日均电价", "110 千伏日均电价", "日均差额"]];
  applyHeader(sheet, "A4:D4", palette.orange);
  const startRow = 5;
  const endRow = startRow + dates.length - 1;
  sheet.getRange(`A${startRow}:A${endRow}`).values = dates.map(asExcelDate).map((date) => [date]);
  sheet.getRange(`B${startRow}:D${startRow}`).formulas = [[
    `=AVERAGEIFS('小时对比'!$C$13:$C$${comparisonRowCount + 12},'小时对比'!$A$13:$A$${comparisonRowCount + 12},A${startRow})`,
    `=AVERAGEIFS('小时对比'!$D$13:$D$${comparisonRowCount + 12},'小时对比'!$A$13:$A$${comparisonRowCount + 12},A${startRow})`,
    `=B${startRow}-C${startRow}`,
  ]];
  sheet.getRange(`B${startRow}:D${endRow}`).fillDown();
  const helperStart = endRow + 3;
  const helperEnd = helperStart + dates.length - 1;
  sheet.getRange(`F${helperStart}:H${helperStart}`).values = [["日期标签", "220 千伏日均电价", "110 千伏日均电价"]];
  sheet.getRange(`F${helperStart}:H${helperStart}`).format = { fill: palette.gray, font: { bold: true, color: palette.text } };
  sheet.getRange(`F${helperStart + 1}:H${helperStart + 1}`).formulas = [[
    `=TEXT(A${startRow},"yyyy/mm/dd")`,
    `=B${startRow}`,
    `=C${startRow}`,
  ]];
  sheet.getRange(`F${helperStart + 1}:H${helperEnd}`).fillDown();
  styleDataRange(sheet, `A${startRow}:D${endRow}`);
  sheet.getRange(`A${startRow}:A${endRow}`).format.numberFormat = "yyyy/mm/dd";
  sheet.getRange(`B${startRow}:D${endRow}`).format.numberFormat = "0.000000";
  sheet.getRange("A:A").format.columnWidth = 14;
  sheet.getRange("B:D").format.columnWidth = 20;
  sheet.freezePanes.freezeRows(4);
  addTable(sheet, `A4:D${endRow}`, "DailyComparisonTable");
  const chart = sheet.charts.add("line", sheet.getRange(`F${helperStart}:H${helperEnd}`));
  chart.title = "220/110千伏日均电价对比（元/千瓦时）";
  chart.hasLegend = true;
  chart.xAxis = { axisType: "textAxis", textStyle: { fontSize: 9 } };
  chart.yAxis = { numberFormatCode: "0.000", title: { text: "元/千瓦时" } };
  chart.setPosition("F4", "N20");
  return sheet;
}

function writeNodeSheet(workbook, metadata) {
  // 输出目标节点清单和覆盖情况，便于核对“所有电价”的范围。
  const sheet = workbook.worksheets.add("节点清单");
  sheet.showGridLines = false;
  applyTitle(sheet, "A1:E1", "目标节点与数据覆盖情况");
  sheet.getRange("A3:E3").values = [["电压等级", "源节点名称", "记录数", "日期数", "覆盖状态"]];
  applyHeader(sheet, "A3:E3");
  const rows = metadata.target_nodes.map((item) => [item.voltage, item.node, item.record_count, item.date_count, item.date_count === 203 ? "完整覆盖" : "需复核"]);
  const endRow = rows.length + 3;
  sheet.getRange(`A4:E${endRow}`).values = rows;
  styleDataRange(sheet, `A4:E${endRow}`);
  sheet.getRange("A:A").format.columnWidth = 14;
  sheet.getRange("B:B").format.columnWidth = 34;
  sheet.getRange("C:D").format.columnWidth = 12;
  sheet.getRange("E:E").format.columnWidth = 14;
  sheet.getRange(`C4:D${endRow}`).format.numberFormat = "0";
  sheet.freezePanes.freezeRows(3);
  addTable(sheet, `A3:E${endRow}`, "NodeCoverageTable");
  return sheet;
}

function writeNotesSheet(workbook, metadata) {
  // 记录源文件、单位换算、筛选口径和对比分析结论。
  const sheet = workbook.worksheets.add("说明");
  sheet.showGridLines = false;
  applyTitle(sheet, "A1:D1", "数据来源、口径与分析说明");
  const rows = [
    ["数据源", metadata.source_file],
    ["地区筛选", metadata.region],
    ["站点命名", metadata.station_label_in_source],
    ["源数据单位", metadata.source_unit],
    ["输出单位", metadata.output_unit],
    ["单位换算", metadata.unit_conversion],
    ["原始 JSON 记录数", metadata.total_json_records],
    ["筛选目标记录数", metadata.selected_records],
    ["无效电价数组数", metadata.invalid_price_arrays],
    ["小时聚合方法", "每个日期-小时-电压等级，对目标节点的 15 分钟电价统一算术平均"],
    ["目标节点范围", "220kV平和站.220kV#1M/#2M；220kV平和站.110kV#1M/#2M/#3M"],
    ["重要说明", "文件内未发现“和平变”字样，实际匹配节点为“平和站”；请结合业务台账确认名称是否为同一站点。"],
  ];
  sheet.getRange("A3:B14").values = rows;
  sheet.getRange("A3:A14").format = { fill: palette.lightBlue, font: { bold: true, color: palette.text } };
  sheet.getRange("B3:B14").format = { font: { color: palette.text }, wrapText: true };
  sheet.getRange("A3:B14").format.borders = { preset: "outside", style: "thin", color: palette.border };
  sheet.getRange("A:A").format.columnWidth = 18;
  sheet.getRange("B:B").format.columnWidth = 86;
  sheet.getRange("A3:B14").format.rowHeight = 24;
  sheet.getRange("A14:B14").format.rowHeight = 42;
  sheet.getRange("A16:D16").merge();
  sheet.getRange("A16").values = [["差异分析（公式结果见“小时对比”及“日均对比”）"]];
  sheet.getRange("A16:D16").format = { fill: palette.navy, font: { bold: true, color: "#FFFFFF" } };
  sheet.getRange("A17:B21").values = [
    ["220 千伏平均电价", null],
    ["110 千伏平均电价", null],
    ["平均差额（220-110）", null],
    ["平均绝对差额", null],
    ["220 千伏高于 110 千伏的小时占比", null],
  ];
  sheet.getRange("B17:B21").formulas = [
    ["='小时对比'!B3"],
    ["='小时对比'!B4"],
    ["='小时对比'!B5"],
    ["='小时对比'!B6"],
    ["='小时对比'!B9"],
  ];
  sheet.getRange("A17:A21").format = { fill: palette.lightBlue, font: { bold: true } };
  sheet.getRange("B17:B21").format = { fill: palette.green, font: { bold: true } };
  sheet.getRange("B17:B20").format.numberFormat = "0.000000";
  sheet.getRange("B21").format.numberFormat = "0.00%";
  sheet.getRange("A17:B21").format.borders = { preset: "outside", style: "thin", color: palette.border };
  return sheet;
}

async function main() {
  // 读取中间结果、创建工作簿、渲染校验并导出 Excel。
  const metadata = JSON.parse(await fs.readFile(inputPath, "utf8"));
  const workbook = Workbook.create();
  const dates = [...new Set(metadata.rows["220kV"].map((row) => row.date))];
  writePriceSheet(workbook, "220kV小时电价", "海南定安县平和站 220 千伏小时电价", metadata.rows["220kV"]);
  writePriceSheet(workbook, "110kV小时电价", "海南定安县平和站 110 千伏小时电价", metadata.rows["110kV"]);
  writeComparisonSheet(workbook, metadata.rows["220kV"].length);
  writeDailySheet(workbook, dates, metadata.rows["220kV"].length);
  writeNodeSheet(workbook, metadata);
  writeNotesSheet(workbook, metadata);

  const outputDir = path.join(projectRoot, "OUTPUTS");
  await fs.mkdir(outputDir, { recursive: true });
  await fs.mkdir(previewDir, { recursive: true });
  const previewRanges = {
    "220kV小时电价": "A1:C30",
    "110kV小时电价": "A1:C30",
    "小时对比": "A1:G30",
    "日均对比": "A1:N25",
    "节点清单": "A1:E10",
    "说明": "A1:D22",
  };
  for (const sheetName of Object.keys(previewRanges)) {
    const preview = await workbook.render({ sheetName, range: previewRanges[sheetName], autoCrop: "all", scale: 1, format: "png" });
    await fs.writeFile(path.join(previewDir, `${sheetName}.png`), new Uint8Array(await preview.arrayBuffer()));
  }
  const xlsx = await SpreadsheetFile.exportXlsx(workbook);
  await xlsx.save(outputPath);
  const inspection = await workbook.inspect({
    kind: "table",
    range: "小时对比!A1:G20",
    include: "values,formulas",
    tableMaxRows: 20,
    tableMaxCols: 7,
    maxChars: 5000,
  });
  console.log(inspection.ndjson);
  const errors = await workbook.inspect({
    kind: "match",
    searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
    options: { useRegex: true, maxResults: 100 },
    summary: "formula error scan",
  });
  console.log(errors.ndjson);
  console.log(`saved: ${outputPath}`);
}

await main();
process.exit(0);
