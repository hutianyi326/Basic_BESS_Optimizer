import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const intermediatePath = path.join(projectRoot, "OUTPUTS", "hungary_price_intermediate.json");
const outputPath = process.argv[2];

const colors = {
  navy: "#1F4E78",
  lightBlue: "#EEF5FB",
  border: "#B7C9D6",
};

function asExcelDate(dateText) {
  // 将日期写为 Excel 日期值，避免纯日期在读取时被当作文本。
  return new Date(`${dateText}T00:00:00`);
}

function createInputSheet(workbook, rows) {
  // 按 BessOptimizer.read_file 的固定列位创建七列 MILP 输入表。
  const sheet = workbook.worksheets.add("Input-Hungary-DAM");
  sheet.showGridLines = false;
  sheet.getRange("A1:G1").values = [["日期", "月", "日", "时", "负荷", "峰谷标识", "执行电价"]];
  sheet.getRange("A1:G1").format = {
    fill: colors.navy,
    font: { bold: true, color: "#FFFFFF" },
    horizontalAlignment: "center",
    verticalAlignment: "center",
    borders: { preset: "outside", style: "thin", color: colors.border },
  };
  const values = rows.map((row) => [
    asExcelDate(row.date),
    Number(row.date.slice(5, 7)),
    Number(row.date.slice(8, 10)),
    row.hour,
    0,
    "",
    row.price_eur_kwh,
  ]);
  const endRow = values.length + 1;
  sheet.getRange(`A2:G${endRow}`).values = values;
  sheet.getRange(`A2:G${endRow}`).format = {
    font: { color: "#1F2937", size: 10 },
    borders: { insideHorizontal: { style: "thin", color: "#E5E7EB" } },
  };
  sheet.getRange(`A2:A${endRow}`).format.numberFormat = "yyyy/mm/dd";
  sheet.getRange(`B2:D${endRow}`).format.numberFormat = "0";
  sheet.getRange(`G2:G${endRow}`).format.numberFormat = "0.000000";
  sheet.getRange("A:A").format.columnWidth = 14;
  sheet.getRange("B:D").format.columnWidth = 9;
  sheet.getRange("E:E").format.columnWidth = 12;
  sheet.getRange("F:F").format.columnWidth = 12;
  sheet.getRange("G:G").format.columnWidth = 16;
  sheet.freezePanes.freezeRows(1);
  const table = sheet.tables.add(`A1:G${endRow}`, true, "HungaryMilpInputTable");
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  return endRow;
}

function createNotesSheet(workbook, metadata, rowCount) {
  // 记录 MILP 输入来源、单位、缺失日期规则和可用记录数。
  const sheet = workbook.worksheets.add("说明");
  sheet.showGridLines = false;
  sheet.getRange("A1:B1").merge();
  sheet.getRange("A1").values = [["匈牙利 DAM 年度 MILP 输入说明"]];
  sheet.getRange("A1:B1").format = { fill: colors.navy, font: { bold: true, color: "#FFFFFF", size: 14 }, horizontalAlignment: "center" };
  sheet.getRange("A3:B12").values = [
    ["数据源", metadata.source_file],
    ["价格单位", metadata.output_unit],
    ["单位换算", metadata.unit_conversion],
    ["输入记录数", rowCount],
    ["数据覆盖", "2024 年全年、2025 年全年、2026 年至源文件实际提供的最后日期"],
    ["时间粒度", "2024 年小时；2025–2026 年 15 分钟源值已按小时算术平均"],
    ["夏令时规则", "缺失的本地 02 点不补值，因此年度 run_annual 会跳过不完整日期"],
    ["优化策略", "run_annual（逐日独立调用单日 MILP）"],
    ["价格阈值", "由两个运行版本分别设置为 0.01 EUR/kWh"],
    ["模型输入列", "A日期、B月、C日、D小时、E负荷占位、F峰谷标识占位、G执行电价"],
  ];
  sheet.getRange("A3:A12").format = { fill: colors.lightBlue, font: { bold: true }, borders: { preset: "outside", style: "thin", color: colors.border } };
  sheet.getRange("B3:B12").format = { wrapText: true, borders: { preset: "outside", style: "thin", color: colors.border } };
  sheet.getRange("A:A").format.columnWidth = 18;
  sheet.getRange("B:B").format.columnWidth = 78;
  sheet.getRange("A3:B12").format.rowHeight = 28;
  sheet.getRange("A9:B9").format.rowHeight = 42;
}

async function main() {
  // 读取已整理的小时数据，生成供两个容量版本共用的 MILP 输入工作簿。
  if (!outputPath) throw new Error("请提供输入工作簿输出路径");
  const metadata = JSON.parse(await fs.readFile(intermediatePath, "utf8"));
  const workbook = Workbook.create();
  const rowCount = createInputSheet(workbook, metadata.rows);
  createNotesSheet(workbook, metadata, rowCount);
  await fs.mkdir(path.dirname(outputPath), { recursive: true });
  const preview = await workbook.render({ sheetName: "Input-Hungary-DAM", range: "A1:G25", autoCrop: "all", scale: 1, format: "png" });
  await fs.writeFile(path.join(path.dirname(outputPath), "优化输入预览.png"), new Uint8Array(await preview.arrayBuffer()));
  const xlsx = await SpreadsheetFile.exportXlsx(workbook);
  await xlsx.save(outputPath);
  const check = await workbook.inspect({ kind: "table", range: "Input-Hungary-DAM!A1:G8", include: "values,formulas", tableMaxRows: 8, tableMaxCols: 7, maxChars: 3000 });
  console.log(check.ndjson);
  console.log(`saved: ${outputPath}`);
}

await main();
