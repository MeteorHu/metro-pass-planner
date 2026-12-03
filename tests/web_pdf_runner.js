/* Node 侧驱动：加载 web/pdf.js（不得触碰 DOM），生成 PDF 并输出摘要供 Python 校验。
 * 用法: node web_pdf_runner.js <输出路径> <页数> <jpeg base64> [mode]
 */
"use strict";

const fs = require("fs");
const path = require("path");
const ROOT = path.resolve(__dirname, "..");

require(path.join(ROOT, "web", "pdf.js"));
require(path.join(ROOT, "web", "holidays.js"));
require(path.join(ROOT, "web", "core.js"));

const P = globalThis.MetroPdf;
const C = globalThis.MetroCore;

const out = process.argv[2];
const count = Number(process.argv[3] || 2);
const jpeg = process.argv[4];
const mode = process.argv[5] || "build";

const pages = Array.from({ length: count }, function () {
  return { base64: jpeg, width: P.PAGE_PX.width, height: P.PAGE_PX.height };
});
fs.writeFileSync(out, Buffer.from(P.buildPdf(pages)));

let emptyThrows = false;
try { P.buildPdf([]); } catch (err) { emptyThrows = true; }

const sample = C.plan({ date: "2026-12-01", firstDayTrips: 1, busPerDay: 1 });
process.stdout.write(JSON.stringify({
  pages: count,
  bytes: fs.statSync(out).size,
  emptyThrows: emptyThrows,
  filename: P.planFilename(sample),
  pagePt: [P.PAGE_W_PT, P.PAGE_H_PT],
  pagePx: P.PAGE_PX,
  monday: {
    mon: P.mondayIndex("2026-12-07"),
    fri: P.mondayIndex("2026-12-04"),
    sat: P.mondayIndex("2026-12-05"),
    sun: P.mondayIndex("2026-12-06")
  },
  metroGlobals: Object.keys(globalThis).filter(function (k) {
    return k.indexOf("Metro") === 0;
  }).sort()
}));
