import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const intermediatePath = path.join(projectRoot, "OUTPUTS", "hainan_voltage_price_intermediate.json");
const outputPath = process.argv[2];

const colors = {
  navy: "#1F4E78",
  blue: "#D9EAF7",
  lightBlue: "#EEF5FB",
  border: "#B7C9D6",
};

function asExcelDate(dateText) {
  // 将日期写为 Excel 可排序的日期值，而不是文本。
  return new Date(`${dateText}T00:00:00`);
}

function createInputSheet(workbook, rows) {
  // 按现有 BessOptimizer.read_file 的固定列位创建输入数据表。
  const sheet = workbook.worksheets.add("Input-海南平和站220kV");
  sheet.showGridLines = false;
  sheet.getRange("A1:G1").values = [["日期", "月", "日", "时", "负荷", "峰谷标识", "执行电价"]];
  sheet.getRange("A1:G1").format = {
    fill: colors.navy,
    font: { bold: true, color: "#FFFFFF" },
    horizontalAlignment: "center",
    verticalAlignment: "center",
    borders: { preset: "outside", style: "thin", color: colors.border },
  };
  const values = rows.map((row) => {
    const date = asExcelDate(row.date);
    const month = Number(row.date.slice(5, 7));
    const day = Number(row.date.slice(8, 10));
    return [date, month, day, row.hour, 0, "", row.price];
  });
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
  const table = sheet.tables.add(`A1:G${endRow}`, true, "HainanPinghe220kVInputTable");
  table.style = "TableStyleMedium2";
  table.showFilterButton = true;
  return endRow;
}

function createNotesSheet(workbook, metadata, rowCount) {
  // 记录输入数据来源、单位换算和本次优化参数，便于结果审计。
  const sheet = workbook.worksheets.add("说明");
  sheet.showGridLines = false;
  sheet.getRange("A1:B1").merge();
  sheet.getRange("A1").values = [["海南平和站 220 千伏年度 MILP 输入说明"]];
  sheet.getRange("A1:B1").format = { fill: colors.navy, font: { bold: true, color: "#FFFFFF", size: 14 }, horizontalAlignment: "center" };
  sheet.getRange("A3:B12").values = [
    ["数据源", metadata.source_file],
    ["源数据单位", "元/MWh"],
    ["模型输入单位", "元/kWh"],
    ["单位换算", "源值 ÷ 1000"],
    ["筛选地区", "海南"],
    ["电压等级", "220 千伏"],
    ["输入记录数", rowCount],
    ["优化策略", "run_annual（逐日独立调用单日 MILP）"],
    ["容量参数", "50 MW / 200 MWh（p_max=50,000 kW，battery_hour=4）"],
    ["价差阈值", "0.1 元/kWh（charging_cost / Simulation Price Limit）"],
  ];
  sheet.getRange("A3:A12").format = { fill: colors.lightBlue, font: { bold: true }, borders: { preset: "outside", style: "thin", color: colors.border } };
  sheet.getRange("B3:B12").format = { wrapText: true, borders: { preset: "outside", style: "thin", color: colors.border } };
  sheet.getRange("A:A").format.columnWidth = 18;
  sheet.getRange("B:B").format.columnWidth = 70;
}

async function main() {
  // 读取上一阶段聚合结果并导出标准化的 MILP 输入工作簿。
  if (!outputPath) throw new Error("请提供输入工作簿输出路径");
  const metadata = JSON.parse(await fs.readFile(intermediatePath, "utf8"));
  const workbook = Workbook.create();
  const rowCount = createInputSheet(workbook, metadata.rows["220kV"]);
  createNotesSheet(workbook, metadata, rowCount);
  await fs.mkdir(path.dirname(outputPath), { recursive: true });
  const preview = await workbook.render({ sheetName: "Input-海南平和站220kV", range: "A1:G25", autoCrop: "all", scale: 1, format: "png" });
  await fs.writeFile(path.join(path.dirname(outputPath), "优化输入预览.png"), new Uint8Array(await preview.arrayBuffer()));
  const xlsx = await SpreadsheetFile.exportXlsx(workbook);
  await xlsx.save(outputPath);
  const check = await workbook.inspect({ kind: "table", range: "Input-海南平和站220kV!A1:G8", include: "values,formulas", tableMaxRows: 8, tableMaxCols: 7, maxChars: 3000 });
  console.log(check.ndjson);
  console.log(`saved: ${outputPath}`);
}

await main();
