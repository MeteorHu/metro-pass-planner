/* 一键导出 PDF：Canvas 排版 + 手写 PDF 字节组装，零依赖、file:// 可用。
 * 纯函数 buildPdf() 不碰 DOM，可在 Node 里做字节级校验。
 * PDF 里每页是一张 JPEG 图像，因此文字不可选中；需要可选文字请用浏览器打印另存 PDF。
 */
(function () {
  "use strict";

  var PAGE_W_PT = 595.28, PAGE_H_PT = 841.89;   // A4，单位 pt
  var W = 1190, H = 1684;                        // 2 倍分辨率的页面像素
  var PAD_X = 56, PAD_TOP = 44, PAD_BOTTOM = 64;
  var CONTENT_W = W - PAD_X * 2;
  var PAGE_CONTENT_H = H - PAD_TOP - PAD_BOTTOM;
  var CARD_PAD = 22, BLOCK_GAP = 18;

  var COLOR = {
    text: "#1f2328", muted: "#69727d", faint: "#9aa1ab", line: "#e4e7ec",
    blue: "#185fa5", blueSoft: "#e6f1fb", teal: "#0f6e56",
    amber: "#a9660b", amberSoft: "#faeeda", red: "#a32d2d",
    card: "#ffffff", soft: "#f8fafc",
    workday: "#e6f1fb", workdayText: "#0c447c",
    makeup: "#cfe4fa", weekend: "#f1efe8", weekendText: "#5f5e5a",
    holiday: "#faeeda", holidayText: "#a9660b",
    excluded: "#f3f4f6", excludedText: "#9aa1ab"
  };

  function font(size, bold) {
    return (bold ? "600 " : "400 ") + size + "px -apple-system, BlinkMacSystemFont, " +
      '"PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif';
  }

  function pad2(n) { return String(n).padStart(2, "0"); }
  function f2(n) { return Number(n).toFixed(2); }
  function label(plan) { return plan ? plan.count + "次/" + plan.price.toFixed(0) + "元" : "不买"; }

  // 周一 = 0（JS 的 getUTCDay() 是周日 = 0，不能直接套用「>= 5 算周末」）
  function mondayIndex(iso) {
    return (new Date(iso + "T00:00:00Z").getUTCDay() + 6) % 7;
  }
  function nowStamp() {
    var d = new Date();
    return d.getFullYear() + "-" + pad2(d.getMonth() + 1) + "-" + pad2(d.getDate()) +
      " " + pad2(d.getHours()) + ":" + pad2(d.getMinutes());
  }

  function generateStamp() { return nowStamp(); }

  // ---------------------------------------------------------------- PDF 字节
  function decodeBase64(b64) {
    if (typeof atob === "function") {
      var raw = atob(b64);
      var out = new Uint8Array(raw.length);
      for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
      return out;
    }
    if (typeof Buffer !== "undefined") return new Uint8Array(Buffer.from(b64, "base64"));
    throw new Error("当前环境不支持 base64 解码");
  }

  /* pages: [{ base64, width, height }]，base64 为不含 data URL 前缀的 JPEG。
   * 返回 Uint8Array，可直接 new Blob([bytes], {type:"application/pdf"})。 */
  function buildPdf(pages) {
    if (!pages || !pages.length) throw new Error("没有可导出的页面");
    var chunks = [], size = 0, offsets = [];

    function str(s) {
      var u = new Uint8Array(s.length);
      for (var i = 0; i < s.length; i++) u[i] = s.charCodeAt(i) & 0xff;
      chunks.push(u); size += u.length;
    }
    function bytes(u) { chunks.push(u); size += u.length; }
    function obj(id, body) {
      offsets[id] = size;
      str(id + " 0 obj\n" + body + "\nendobj\n");
    }

    str("%PDF-1.4\n");
    bytes(new Uint8Array([0x25, 0xe2, 0xe3, 0xcf, 0xd3, 0x0a])); // 二进制注释行

    var pageIds = [];
    for (var p = 0; p < pages.length; p++) pageIds.push(3 + p * 3);

    obj(1, "<< /Type /Catalog /Pages 2 0 R >>");
    obj(2, "<< /Type /Pages /Kids [" +
      pageIds.map(function (id) { return id + " 0 R"; }).join(" ") +
      "] /Count " + pages.length + " >>");

    for (var i = 0; i < pages.length; i++) {
      var page = pages[i];
      var pid = 3 + i * 3, cid = pid + 1, iid = pid + 2;
      var jpeg = decodeBase64(page.base64);
      obj(pid, "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 " +
        PAGE_W_PT + " " + PAGE_H_PT + "] " +
        "/Resources << /XObject << /Im0 " + iid + " 0 R >> >> " +
        "/Contents " + cid + " 0 R >>");

      var content = "q\n" + PAGE_W_PT + " 0 0 " + PAGE_H_PT + " 0 0 cm\n/Im0 Do\nQ\n";
      obj(cid, "<< /Length " + content.length + " >>\nstream\n" + content + "endstream");

      offsets[iid] = size;
      str(iid + " 0 obj\n<< /Type /XObject /Subtype /Image /Width " + page.width +
        " /Height " + page.height + " /ColorSpace /DeviceRGB " +
        "/BitsPerComponent 8 /Filter /DCTDecode /Length " + jpeg.length + " >>\nstream\n");
      bytes(jpeg);
      str("\nendstream\nendobj\n");
    }

    var maxId = 2 + pages.length * 3;
    var xrefStart = size;
    var xref = "xref\n0 " + (maxId + 1) + "\n0000000000 65535 f \n";
    for (var id = 1; id <= maxId; id++) {
      if (!Number.isFinite(offsets[id])) throw new Error("PDF 对象偏移缺失：" + id);
      xref += String(offsets[id]).padStart(10, "0") + " 00000 n \n";
    }
    str(xref);
    str("trailer\n<< /Size " + (maxId + 1) + " /Root 1 0 R >>\n" +
      "startxref\n" + xrefStart + "\n%%EOF\n");

    var result = new Uint8Array(size), pos = 0;
    for (var c = 0; c < chunks.length; c++) {
      result.set(chunks[c], pos);
      pos += chunks[c].length;
    }
    return result;
  }

  // ---------------------------------------------------------------- Canvas 排版
  function roundRect(ctx, x, y, w, h, r) {
    var rr = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + rr, y);
    ctx.lineTo(x + w - rr, y); ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
    ctx.lineTo(x + w, y + h - rr); ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
    ctx.lineTo(x + rr, y + h); ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
    ctx.lineTo(x, y + rr); ctx.quadraticCurveTo(x, y, x + rr, y);
    ctx.closePath();
  }

  /* 同一份绘制逻辑跑两遍：measure 只算高度与切点，paint 才真正落笔。
   * 这样背景矩形能在文字之前画，且两遍的换行位置完全一致。 */
  function drawAll(ctx, paint, r, bounds, stamp) {
    var cuts = [], blockBounds = bounds || [], bi = 0;
    var y = PAD_TOP;

    function box(x, yy, w, h, fill, radius, stroke) {
      if (!paint) return;
      ctx.save();
      if (radius) roundRect(ctx, x, yy, w, h, radius);
      else { ctx.beginPath(); ctx.rect(x, yy, w, h); }
      ctx.fillStyle = fill; ctx.fill();
      if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = 2; ctx.stroke(); }
      ctx.restore();
    }
    function txt(s, x, yy, size, color, bold, align) {
      if (!paint) return;
      ctx.save();
      ctx.font = font(size, bold);
      ctx.fillStyle = color;
      ctx.textAlign = align || "left";
      ctx.textBaseline = "alphabetic";
      ctx.fillText(s, x, yy);
      ctx.restore();
    }
    function wrap(s, size, bold, maxW) {
      ctx.font = font(size, bold);
      var lines = [], cur = "";
      for (var i = 0; i < String(s).length; i++) {
        var ch = String(s)[i], next = cur + ch;
        if (cur && ctx.measureText(next).width > maxW) { lines.push(cur); cur = ch; }
        else cur = next;
      }
      if (cur) lines.push(cur);
      return lines.length ? lines : [""];
    }
    function para(s, x, yy, size, color, bold, maxW, lineH) {
      var lines = wrap(s, size, bold, maxW);
      for (var i = 0; i < lines.length; i++) txt(lines[i], x, yy + i * lineH, size, color, bold);
      return lines.length * lineH;
    }
    function block(title, bodyFn, accent) {
      var start = y;
      if (paint && blockBounds[bi]) {
        box(PAD_X, start, CONTENT_W, blockBounds[bi].h, COLOR.card, 14, COLOR.line);
        if (accent) box(PAD_X, start, 7, blockBounds[bi].h, accent, 0);
      }
      y += CARD_PAD;
      if (title) {
        txt(title, PAD_X + CARD_PAD, y + 23, 23, COLOR.text, true);
        y += 23 + 12;
      }
      bodyFn(PAD_X + CARD_PAD, CONTENT_W - CARD_PAD * 2);
      y += CARD_PAD;
      var end = y;
      if (!paint) blockBounds.push({ start: start, end: end, h: end - start });
      cuts.push(end + 4);
      y += BLOCK_GAP;
      bi++;
    }

    // 页眉
    txt("上海地铁计次票方案卡", PAD_X, y + 36, 36, COLOR.text, true);
    y += 36 + 8;
    txt("激活日 " + r.start + " 周" + r.weekdayCN + " · 有效期 " + r.start + " ~ " + r.end +
      "（31 天）· 优化目标：净省最多", PAD_X, y + 20, 20, COLOR.muted);
    y += 20 + 6;
    txt("生成于 " + stamp + " · 所有计算在本机完成，以 Metro 大都会 App 实际账单为准",
      PAD_X, y + 17, 17, COLOR.faint);
    y += 17 + 14;

    var best = r.best, cfg = r.cfg, showBus = cfg.busPerDay > 0;
    var noCard = best.plan === null;

    // 推荐卡
    block(null, function (x, w) {
      var kicker = r.results.length === 1 ? "指定档位复盘" : "推荐方案";
      txt(kicker + " · 激活日 = 输入当天，不做日期浮动", x, y + 18, 18, COLOR.muted);
      y += 18 + 10;
      txt(noCard ? "不建议买计次票" : label(best.plan), x, y + 38, 38, COLOR.text, true);
      y += 38 + 10;
      var saving, saveColor;
      if (noCard) {
        saving = "基准支出 " + f2(best.baseline) + " 元，买卡反而不省";
        saveColor = COLOR.muted;
      } else {
        saving = "净省 " + f2(best.saving) + " 元" + (best.saving > 0 ? "" : "（不省钱）");
        saveColor = best.saving > 0 ? COLOR.teal : COLOR.red;
      }
      txt(saving, x, y + 26, 27, saveColor, true);
      y += 26 + 10;
      if (r.flex) {
        txt("日期未定：" + r.flex.arrangements + " 种排布下净省 " +
          f2(r.flex.savingMin) + " ~ " + f2(r.flex.savingMax) + " 元（主数字取最坏排布）",
          x, y + 20, 18, COLOR.muted);
        y += 20 + 6;
      }
      txt("有效期 " + r.start + " ~ " + r.end + "（至截止日运营结束） · 周" +
        r.weekdayCN + "激活", x, y + 20, 19, COLOR.muted);
      y += 20 + 2;
    }, noCard ? COLOR.amber : COLOR.blue);

    // 四个指标
    var openingValue, openingSub;
    if (!cfg.monthContext) { openingValue = "未延续"; openingSub = "累计从激活日重启"; }
    else {
      openingValue = f2(r.openingSpent) + " 元";
      openingSub = cfg.monthOpeningSpend !== null ? "手动填入" :
        (r.openingSpent >= cfg.threshold ? "已过 90 元门槛" : "按通勤模型推算");
    }
    var metrics = [
      ["窗口内可乘车", best.capacity + " 次", r.busDays + " 天有出行"],
      ["普通票基准", f2(best.baseline) + " 元", "含满额 9 折与联乘优惠"],
      ["本月此前累计", openingValue, openingSub],
      showBus ? ["放弃的联乘优惠", f2(best.transferSaved) + " 元", "买计次票后全额放弃"]
        : ["公交票款", "0.00 元", "当前不计公交"]
    ];
    block("关键指标", function (x, w) {
      var colW = (w - 16) / 2, rowH = 96;
      for (var i = 0; i < metrics.length; i++) {
        var cx = x + (i % 2) * (colW + 16), cy = y + Math.floor(i / 2) * (rowH + 10);
        box(cx, cy, colW, rowH, COLOR.soft, 10, COLOR.line);
        txt(metrics[i][0], cx + 16, cy + 27, 18, COLOR.muted);
        txt(metrics[i][1], cx + 16, cy + 60, 28, COLOR.text, true);
        txt(metrics[i][2], cx + 16, cy + 86, 16, COLOR.faint);
      }
      y += 2 * rowH + 10;
    });

    // 计算口径
    var kv = [
      ["激活日", r.start + " 周" + r.weekdayCN],
      ["有效期", r.start + " ~ " + r.end + "（31 天，至截止日运营结束）"],
      ["单程票价", f2(cfg.fare) + " 元"],
      ["通勤模型", "工作日 " + cfg.tripsPerDay + " 次/天" +
        (cfg.weekendTrips || cfg.holidayTrips
          ? "，周末 " + cfg.weekendTrips + "，假期 " + cfg.holidayTrips
          : "，周末与假期不坐")],
      ["满额优惠", "自然月累计满 " + cfg.threshold.toFixed(0) + " 元后 " +
        String(Number((cfg.discount * 10).toFixed(2))) + " 折、次月清零；本月此前 " +
        f2(r.openingSpent) + " 元"]
    ];
    if (r.flex) kv.push(["日期未定调休", "激活当月 " + r.flex.days + " 天，" +
      r.flex.candidateDays + " 个可选工作日 / " + r.flex.arrangements + " 种排布"]);
    if (r.months.length > 1) kv.push(["跨月", "窗口跨 " + r.months.length + " 个自然月：" + r.months.join("、")]);
    if (showBus) {
      kv.push(["公交", cfg.busPerDay + " 次/通勤日 × " + f2(cfg.busFare) +
        " 元，共 " + r.busDays + " 天 = " + f2(best.busCost) + " 元（两种方案都要付）"]);
      kv.push(["联乘优惠", cfg.busTransfer
        ? "公交→地铁 120 分钟内每次减 " + f2(cfg.busDiscount) + " 元，不买卡可省 " + f2(best.transferSaved) + " 元"
        : "按「公交与地铁不构成换乘」计算"]);
    }
    kv.push(["退票口径", cfg.refund ? "按会在有效期内手动退票计算" : "按不办理退票计算"]);
    block("计算口径", function (x, w) {
      for (var i = 0; i < kv.length; i++) {
        var lines = wrap(kv[i][1], 20, false, w - 156);
        txt(kv[i][0], x, y + 20, 20, COLOR.muted);
        for (var j = 0; j < lines.length; j++) {
          txt(lines[j], x + 156, y + 20 + j * 27, 20, COLOR.text);
        }
        y += Math.max(32, lines.length * 27 + 6);
      }
    });

    // 31 天日历
    block("31 天有效期日历", function (x, w) {
      var heads = "一二三四五六日";
      var gap = 5, cellW = (w - gap * 6) / 7, cellH = 60;
      for (var i = 0; i < 7; i++) {
        txt(heads[i], x + i * (cellW + gap) + cellW / 2, y + 18, 17, COLOR.faint, false, "center");
      }
      y += 26;
      var offset = mondayIndex(r.start);
      var rows = Math.ceil((offset + r.days.length) / 7);
      for (var k = 0; k < rows; k++) {
        for (var c = 0; c < 7; c++) {
          var idx = k * 7 + c - offset;
          if (idx < 0 || idx >= r.days.length) continue;
          var item = r.days[idx];
          var cx = x + c * (cellW + gap), cy = y + k * (cellH + gap);
          var bg = COLOR[item.kind] || COLOR.workday;
          var fg = item.kind === "holiday" ? COLOR.holidayText :
            (item.kind === "weekend" ? COLOR.weekendText :
              (item.kind === "excluded" ? COLOR.excludedText : COLOR.workdayText));
          box(cx, cy, cellW, cellH, bg, 8, item.first ? COLOR.blue : null);
          txt(String(Number(item.day.slice(8))), cx + 10, cy + 26, 21, fg, true);
          txt(item.trips > 0 ? item.trips + "次" : "—", cx + 10, cy + 50, 17, fg);
          if (item.first) txt("首日", cx + cellW - 10, cy + 26, 16, COLOR.blue, true, "right");
        }
      }
      y += rows * (cellH + gap) + 2;
      txt("蓝框为激活首日；格内数字为当天乘车次数。窗口内共 " + r.busDays +
        " 天有出行、" + r.holidayDays + " 天法定假期。", x, y + 18, 17, COLOR.faint);
      y += 22;
    });

    // 五方案对比表
    var cols = showBus
      ? [["方案", 0.24], ["用次", 0.09], ["次卡实付", 0.14], ["其余票款", 0.14],
         ["公交票款", 0.14], ["合计", 0.13], ["净省", 0.12]]
      : [["方案", 0.28], ["用次", 0.11], ["次卡实付", 0.17], ["其余票款", 0.17],
         ["合计", 0.15], ["净省", 0.12]];
    block("五个方案对比", function (x, w) {
      var widths = cols.map(function (c) { return c[1] * w; });
      var rights = [];
      for (var ci = 0; ci < widths.length; ci++) {
        rights.push(widths.slice(0, ci + 1).reduce(function (a, b) { return a + b; }, 0));
      }
      var rowH = 39;
      box(x, y, w, rowH, COLOR.soft, 6);
      for (var i = 0; i < cols.length; i++) {
        txt(cols[i][0], x + (i === 0 ? 12 : rights[i] - 12), y + 27, 18, COLOR.muted,
          false, i === 0 ? "left" : "right");
      }
      y += rowH;
      for (var j = 0; j < r.results.length; j++) {
        var it = r.results[j], isBest = it === r.best;
        if (isBest) box(x, y, w, rowH, COLOR.blueSoft, 0);
        var name = (it.plan ? label(it.plan) : "不买") +
          (isBest ? (r.results.length === 1 ? "（指定）" : "（推荐）") : "");
        var cells = [name, it.plan ? String(it.used) : "—",
          it.plan ? f2(it.cardPay) : "—", f2(it.restPay)];
        if (showBus) cells.push(f2(it.busCost));
        cells.push(f2(it.total), f2(it.saving));
        var nameColor = isBest ? COLOR.blue : COLOR.text;
        var saveColor = it.saving > 0 ? COLOR.teal : (it.saving < 0 ? COLOR.red : COLOR.text);
        for (var k = 0; k < cells.length; k++) {
          txt(cells[k], x + (k === 0 ? 12 : rights[k] - 12), y + 27, 19,
            k === cells.length - 1 ? saveColor : (k === 0 ? nameColor : COLOR.text),
            isBest || k === cells.length - 1, k === 0 ? "left" : "right");
        }
        y += rowH;
      }
      y += 4;
      txt("净省 = 完全不买卡的普通票支出 − 该方案总支出，越大越省钱。", x, y + 18, 17, COLOR.faint);
      y += 22;
    });

    // 提醒：不画整块背景，按条目记录安全切点，长列表跨页时不会切中文字
    txt("提醒", PAD_X + CARD_PAD, y + 23, 23, COLOR.text, true);
    y += 23 + 14;
    var warnWords = ["警告", "零容错", "必须手动退票", "永远用不出折扣", "不省钱", "高估", "不可退"];
    for (var n = 0; n < r.advice.length; n++) {
      var note = r.advice[n];
      var warn = warnWords.some(function (word) { return note.indexOf(word) >= 0; });
      box(PAD_X + CARD_PAD, y + 6, 26, 26, warn ? COLOR.amberSoft : COLOR.blueSoft, 13);
      txt(String(n + 1), PAD_X + CARD_PAD + 13, y + 24, 16,
        warn ? COLOR.amber : COLOR.blue, true, "center");
      var lineH = 27;
      var h = para(note, PAD_X + CARD_PAD + 42, y + 24, 19,
        warn ? COLOR.amber : COLOR.text, false, CONTENT_W - CARD_PAD * 2 - 42, lineH);
      y += Math.max(h, 30) + 8;
      cuts.push(y);
    }
    y += 6;
    txt("口径提示：计次票不与满额优惠、公交换乘优惠同享；退票按标准票价倒扣已用行程票款。",
      PAD_X + CARD_PAD, y + 16, 16, COLOR.faint);
    y += 16 + PAD_TOP;

    return { height: y, cuts: cuts, blocks: blockBounds };
  }

  function renderPages(r) {
    if (typeof document === "undefined") throw new Error("排版需要浏览器 Canvas");
    var measureCanvas = document.createElement("canvas");
    measureCanvas.width = 8; measureCanvas.height = 8;
    var measureCtx = measureCanvas.getContext("2d");
    var stamp = generateStamp();
    var layout = drawAll(measureCtx, false, r, [], stamp);

    var long = document.createElement("canvas");
    long.width = W;
    long.height = Math.ceil(layout.height + BLOCK_GAP);
    var lctx = long.getContext("2d");
    lctx.fillStyle = COLOR.card;
    lctx.fillRect(0, 0, W, long.height);
    drawAll(lctx, true, r, layout.blocks, stamp);

    // 页起点：优先落在块与块之间、提醒条目之后的空白处，避免切断文字
    var starts = [0], y0 = 0;
    while (y0 + PAGE_CONTENT_H < layout.height) {
      var target = y0 + PAGE_CONTENT_H;
      var cut = y0 + 200, found = false;
      for (var i = 0; i < layout.cuts.length; i++) {
        var c = layout.cuts[i];
        if (c <= y0 + 200) continue;
        if (c > target) break;
        cut = c; found = true;
      }
      if (!found) cut = target;
      starts.push(cut);
      y0 = cut;
    }

    var pages = [];
    for (var p = 0; p < starts.length; p++) {
      var top = starts[p];
      var bottom = p + 1 < starts.length ? starts[p + 1] : layout.height;
      var h = Math.min(bottom - top, PAGE_CONTENT_H);
      var page = document.createElement("canvas");
      page.width = W; page.height = H;
      var pctx = page.getContext("2d");
      pctx.fillStyle = COLOR.card;
      pctx.fillRect(0, 0, W, H);
      pctx.drawImage(long, 0, top, W, h, 0, PAD_TOP, W, h);
      pctx.font = font(16, false);
      pctx.fillStyle = COLOR.faint;
      pctx.textAlign = "center";
      pctx.fillText("第 " + (p + 1) + " / " + starts.length + " 页 · 上海地铁计次票方案 " +
        r.start + " · 本机生成", W / 2, H - 28);
      pages.push({
        base64: page.toDataURL("image/jpeg", 0.92).split(",")[1],
        width: W, height: H
      });
    }
    return pages;
  }

  function planFilename(r) {
    return "上海地铁计次票方案_" + r.start + "_" +
      (r.best.plan ? r.best.plan.count + "次" : "不买") + ".pdf";
  }

  function exportPlan(r, filename) {
    var pages = renderPages(r);
    var bytes = buildPdf(pages);
    var blob = new Blob([bytes], { type: "application/pdf" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = filename || planFilename(r);
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 30000);
    return { pages: pages.length, bytes: bytes.length, filename: a.download };
  }

  globalThis.MetroPdf = {
    buildPdf: buildPdf, renderPages: renderPages, exportPlan: exportPlan,
    planFilename: planFilename, mondayIndex: mondayIndex,
    PAGE_W_PT: PAGE_W_PT, PAGE_H_PT: PAGE_H_PT, PAGE_PX: { width: W, height: H }
  };
})();
