import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const inputPath = path.join(projectRoot, "OUTPUTS", "hungary_price_intermediate.json");
const outputDir = path.join(projectRoot, "OUTPUTS", "20260731_匈牙利DAM电价输入_2024-202607");
const outputPath = path.join(outputDir, "匈牙利电价输入_2024-202607_EUR_kWh.xlsx");
const previewDir = path.join(outputDir, "预览");

const palette = {
  navy: "#1F4E78",
  blue: "#D9EAF7",
  lightBlue: "#EEF5FB",
  gray: "#F2F2F2",
  border: "#B7C9D6",
  text: "#1F2937",
};

function asExcelDate(dateText) {
  // 使用本地日期对象，避免纯日期在时区转换后跨日。
  return new Date(`${dateText}T00:00:00`);
}

function styleHeader(sheet, address, fill = palette.blue) {
  // 设置表头样式、对齐方式和边框。
  const range = sheet.getRange(address);
  range.format = {
    fill,
    font: { bold: true, color: palette.text },
    horizontalAlignment: "center",
    verticalAlignment: "center",
    wrapText: true,
    borders: { preset: "outside", style: "thin", color: palette.border },
  };
  range.format.rowHeight = 28;
}

function styleData(sheet, address) {
  // 设置数据区的轻量边框和统一字体。
  sheet.getRange(address).format = {
    font: { color: palette.text, size: 10 },
    borders: { insideHorizontal: { style: "thin", color: "#E5E7EB" } },
  };
}

function addTable(sheet, address, name) {
  // 添加可筛选的 Excel 表格。
  const table = sheet.tables.add(address, true, name);
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
}

function writeInputSheet(workbook, rows) {
  // 创建用户要求的三列匈牙利小时电价输入表。
  const sheet = workbook.worksheets.add("匈牙利电价输入");
  sheet.showGridLines = false;
  sheet.getRange("A1:C1").values = [["日期", "小时", "电价（EUR/kWh）"]];
  styleHeader(sheet, "A1:C1", palette.navy);
  sheet.getRange("A1:C1").format.font = { bold: true, color: "#FFFFFF" };
  const values = rows.map((row) => [asExcelDate(row.date), row.hour, row.price_eur_kwh]);
  const endRow = values.length + 1;
  sheet.getRange(`A2:C${endRow}`).values = values;
  styleData(sheet, `A2:C${endRow}`);
  sheet.getRange(`A2:A${endRow}`).format.numberFormat = "yyyy/mm/dd";
  sheet.getRange(`B2:B${endRow}`).format.numberFormat = "0";
  sheet.getRange(`C2:C${endRow}`).format.numberFormat = "0.000000";
  sheet.getRange("A:A").format.columnWidth = 14;
  sheet.getRange("B:B").format.columnWidth = 10;
  sheet.getRange("C:C").format.columnWidth = 18;
  sheet.freezePanes.freezeRows(1);
  addTable(sheet, `A1:C${endRow}`, "HungaryHourlyPriceTable");
  return { sheet, endRow };
}

function writeQualitySheet(workbook, metadata) {
  // 汇总源数据质量、时间粒度和 DST 处理结果。
  const sheet = workbook.worksheets.add("质量检查");
  sheet.showGridLines = false;
  sheet.getRange("A1:H1").merge();
  sheet.getRange("A1").values = [["匈牙利电价源数据质量检查"]];
  sheet.getRange("A1:H1").format = { fill: palette.navy, font: { bold: true, color: "#FFFFFF", size: 14 }, horizontalAlignment: "center" };
  sheet.getRange("A3:H3").values = [["工作表", "源数据粒度", "源记录数", "有效记录数", "聚合小时数", "缺失本地小时", "重复本地小时", "源日期范围"]];
  styleHeader(sheet, "A3:H3");
  const summaryRows = metadata.sheet_stats.map((item) => [
    item.sheet,
    item.resolution,
    item.raw_rows,
    item.valid_rows,
    item.aggregated_rows,
    item.missing_local_hours.length,
    item.repeated_local_hours.length,
    `${item.source_start_date} 至 ${item.source_end_date}`,
  ]);
  const summaryEnd = summaryRows.length + 3;
  sheet.getRange(`A4:H${summaryEnd}`).values = summaryRows;
  styleData(sheet, `A4:H${summaryEnd}`);
  sheet.getRange("A:A").format.columnWidth = 12;
  sheet.getRange("B:B").format.columnWidth = 14;
  sheet.getRange("C:G").format.columnWidth = 14;
  sheet.getRange("H:H").format.columnWidth = 28;
  addTable(sheet, `A3:H${summaryEnd}`, "HungaryQualitySummaryTable");

  const details = [["工作表", "类型", "日期", "小时", "源点数", "说明"]];
  for (const item of metadata.sheet_stats) {
    for (const entry of item.missing_local_hours) details.push([item.sheet, "缺失", entry.date, entry.hour, "", "夏令时切换产生的不存在本地小时，不补值"]);
    for (const entry of item.repeated_local_hours) details.push([item.sheet, "重复", entry.date, entry.hour, entry.source_points, "冬令时重复本地小时，按全部源点算术平均"]);
  }
  const detailStart = summaryEnd + 3;
  const detailEnd = detailStart + details.length - 1;
  sheet.getRange(`A${detailStart}:F${detailEnd}`).values = details;
  styleHeader(sheet, `A${detailStart}:F${detailStart}`, palette.gray);
  if (details.length > 1) styleData(sheet, `A${detailStart + 1}:F${detailEnd}`);
  sheet.getRange(`A${detailStart}:A${detailEnd}`).format.columnWidth = 12;
  sheet.getRange(`B${detailStart}:B${detailEnd}`).format.columnWidth = 12;
  sheet.getRange(`C${detailStart}:D${detailEnd}`).format.columnWidth = 14;
  sheet.getRange(`E${detailStart}:E${detailEnd}`).format.columnWidth = 12;
  sheet.getRange(`F${detailStart}:F${detailEnd}`).format.columnWidth = 48;
  if (details.length > 1) addTable(sheet, `A${detailStart}:F${detailEnd}`, "HungaryDSTDetailsTable");
  sheet.freezePanes.freezeRows(3);
  return sheet;
}

function writeNotesSheet(workbook, metadata) {
  // 写入单位换算、聚合和日期覆盖说明。
  const sheet = workbook.worksheets.add("说明");
  sheet.showGridLines = false;
  sheet.getRange("A1:B1").merge();
  sheet.getRange("A1").values = [["匈牙利电价输入表说明"]];
  sheet.getRange("A1:B1").format = { fill: palette.navy, font: { bold: true, color: "#FFFFFF", size: 14 }, horizontalAlignment: "center" };
  const rows = [
    ["源文件", metadata.source_file],
    ["源单位", metadata.source_unit],
    ["输出单位", metadata.output_unit],
    ["单位换算", metadata.unit_conversion],
    ["聚合规则", metadata.aggregation],
    ["夏令时处理", metadata.dst_policy],
    ["主表字段", "A列日期（YYYY/MM/DD）；B列小时（0-23）；C列电价（EUR/kWh）"],
    ["数据覆盖", "2024年全年、2025年全年、2026年源文件实际提供至7月27日的区间起点（末个区间结束于7月28日00:00）"],
    ["缺失小时", "春季夏令时切换的本地02点没有源记录，主表不人为填充"],
    ["重复小时", "秋季冬令时切换的本地02点包含重复记录，主表将重复记录合并为一个算术平均小时值"],
  ];
  sheet.getRange(`A3:B${rows.length + 2}`).values = rows;
  sheet.getRange(`A3:A${rows.length + 2}`).format = { fill: palette.lightBlue, font: { bold: true, color: palette.text } };
  sheet.getRange(`B3:B${rows.length + 2}`).format = { font: { color: palette.text }, wrapText: true };
  sheet.getRange(`A3:B${rows.length + 2}`).format.borders = { preset: "outside", style: "thin", color: palette.border };
  sheet.getRange("A:A").format.columnWidth = 18;
  sheet.getRange("B:B").format.columnWidth = 94;
  sheet.getRange(`A3:B${rows.length + 2}`).format.rowHeight = 28;
  sheet.getRange("A7:B8").format.rowHeight = 42;
  return sheet;
}

async function main() {
  // 读取中间结果，创建工作簿，渲染预览并导出最终 Excel。
  const metadata = JSON.parse(await fs.readFile(inputPath, "utf8"));
  const workbook = Workbook.create();
  writeInputSheet(workbook, metadata.rows);
  writeQualitySheet(workbook, metadata);
  writeNotesSheet(workbook, metadata);
  await fs.mkdir(outputDir, { recursive: true });
  await fs.mkdir(previewDir, { recursive: true });
  const previewRanges = {
    "匈牙利电价输入": "A1:C25",
    "质量检查": "A1:H18",
    "说明": "A1:B12",
  };
  for (const [sheetName, range] of Object.entries(previewRanges)) {
    const preview = await workbook.render({ sheetName, range, autoCrop: "all", scale: 1, format: "png" });
    await fs.writeFile(path.join(previewDir, `${sheetName}.png`), new Uint8Array(await preview.arrayBuffer()));
  }
  const xlsx = await SpreadsheetFile.exportXlsx(workbook);
  await xlsx.save(outputPath);
  const inspection = await workbook.inspect({ kind: "table", range: "匈牙利电价输入!A1:C12", include: "values,formulas", tableMaxRows: 12, tableMaxCols: 3, maxChars: 5000 });
  console.log(inspection.ndjson);
  const errors = await workbook.inspect({ kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A", options: { useRegex: true, maxResults: 100 }, summary: "formula error scan" });
  console.log(errors.ndjson);
  console.log(`saved: ${outputPath}`);
}

await main();
