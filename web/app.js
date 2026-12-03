(function () {
  "use strict";

  const C = globalThis.MetroCore;
  const resultsEl = document.getElementById("results");
  const exportBtn = document.getElementById("export");
  const exportStatus = document.getElementById("export-status");
  const dateEl = document.getElementById("date");
  let currentPlan = null;
  const openingEl = document.getElementById("openingSpend");
  const monthContextEl = document.querySelector('[data-field="monthContext"]');
  const firstDayEl = document.querySelector('[data-field="firstDayTrips"]');
  const fields = Array.from(document.querySelectorAll("[data-field]"));

  function esc(value) {
    return String(value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function todayIso() {
    const d = new Date();
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0") + "-" +
      String(d.getDate()).padStart(2, "0");
  }

  function readForm() {
    const input = {};
    for (const el of fields) {
      const key = el.dataset.field;
      const type = el.dataset.type;
      if (type === "bool") input[key] = el.checked;
      else if (type === "number") input[key] = Number(el.value);
      else if (type === "optional-number") input[key] = el.value === "" ? null : Number(el.value);
      else if (type === "list") {
        input[key] = el.value.split(",").map(function (s) { return s.trim(); }).filter(Boolean);
      } else input[key] = el.value;
    }
    if (!input.monthContext) input.monthOpeningSpend = null;

    if (!/^\d{4}-\d{2}-\d{2}$/.test(input.date || "")) throw new Error("请填写有效的激活日期（YYYY-MM-DD）");
    if (!(input.fare > 0)) throw new Error("单程票价必须大于 0");
    const nonNegative = [
      "tripsPerDay", "weekendTrips", "holidayTrips", "busPerDay", "busFare",
      "busDiscount", "threshold", "firstDayTrips", "monthOpeningSpend"
    ];
    for (const key of nonNegative) {
      if (input[key] !== null && (!Number.isFinite(input[key]) || input[key] < 0)) {
        throw new Error("参数不能为负数或空值：" + key);
      }
    }
    if (!(input.discount > 0 && input.discount <= 1)) throw new Error("满额后折扣应在 0 到 1 之间");
    for (const item of input.excluded) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(item)) {
        throw new Error("不坐车日期格式应为 YYYY-MM-DD，多个用逗号分隔：" + item);
      }
    }
    return input;
  }

  function syncControls() {
    openingEl.disabled = !monthContextEl.checked;
    const active = dateEl.value;
    for (const chip of document.querySelectorAll("#scenarios .chip[data-date]")) {
      const first = chip.dataset.first === "" ? "" : chip.dataset.first;
      chip.classList.toggle(
        "active",
        chip.dataset.date === active && firstDayEl.value === first
      );
    }
  }

  function money(n) { return C.f2(n); }

  function heroHtml(r) {
    const best = r.best;
    const isSpecified = r.results.length === 1;
    const noCard = best.plan === null;
    const kicker = isSpecified ? "指定档位复盘" : "推荐方案";
    const title = noCard ? "不建议买计次票" : C.label(best.plan);
    let saving;
    let cls = "";
    if (noCard) {
      saving = "基准支出 " + money(best.baseline) + " 元，买卡反而不省";
      cls = "zero";
    } else if (best.saving > 0) {
      saving = "净省 " + money(best.saving) + " 元";
    } else {
      saving = "净省 " + money(best.saving) + " 元（不省钱）";
      cls = "negative";
    }
    return '<div class="card hero' + (noCard ? " no-card" : "") + '">' +
      '<p class="hero-kicker">' + kicker + ' · 激活日 = 输入当天，不做日期浮动</p>' +
      '<h2 class="hero-title">' + esc(title) + '</h2>' +
      '<p class="hero-saving ' + cls + '">' + esc(saving) + '</p>' +
      '<p class="hero-meta">有效期 <strong>' + r.start + ' ~ ' + r.end +
      '</strong>（31 天，至截止日运营结束） · 周' + r.weekdayCN + '激活 · 优化目标：净省最多</p>' +
      '</div>';
  }

  function metric(k, v, s) {
    return '<div class="metric"><span class="k">' + esc(k) + '</span>' +
      '<span class="v">' + esc(v) + '</span><span class="s">' + esc(s) + '</span></div>';
  }

  function metricsHtml(r) {
    const best = r.best;
    const showBus = r.cfg.busPerDay > 0;
    let openingValue, openingSub;
    if (!r.cfg.monthContext) {
      openingValue = "未延续";
      openingSub = "累计从激活日重启";
    } else {
      openingValue = money(r.openingSpent) + " 元";
      openingSub = r.cfg.monthOpeningSpend !== null ? "手动填入" :
        (r.openingSpent >= r.cfg.threshold ? "已过 90 元门槛" : "按通勤模型推算");
    }
    const fourth = showBus
      ? metric("放弃的联乘优惠", money(best.transferSaved) + " 元", "买计次票后全额放弃")
      : metric("公交票款", "0.00 元", "当前不计公交");
    return '<div class="metrics">' +
      metric("窗口内可乘车", best.capacity + " 次", r.busDays + " 天有出行") +
      metric("普通票基准", money(best.baseline) + " 元", "含满额 9 折与联乘优惠") +
      metric("本月此前累计", openingValue, openingSub) +
      fourth + '</div>';
  }

  function kvHtml(r) {
    const cfg = r.cfg;
    const rows = [
      ["激活日", r.start + " 周" + r.weekdayCN],
      ["有效期", r.start + " ~ " + r.end + "（31 天，至截止日运营结束）"],
      ["单程票价", money(cfg.fare) + " 元"],
      ["通勤模型", "工作日 " + cfg.tripsPerDay + " 次/天" +
        (cfg.weekendTrips || cfg.holidayTrips
          ? "，周末 " + cfg.weekendTrips + "，假期 " + cfg.holidayTrips
          : "，周末与假期不坐")],
      ["满额优惠", "自然月累计满 " + cfg.threshold.toFixed(0) + " 元后 " +
        String(Number((cfg.discount * 10).toFixed(2))) + " 折、次月清零；本月此前 " +
        money(r.openingSpent) + " 元"]
    ];
    if (r.months.length > 1) rows.push(["跨月", "窗口跨 " + r.months.length + " 个自然月：" + r.months.join("、")]);
    if (cfg.busPerDay > 0) {
      rows.push(["公交", cfg.busPerDay + " 次/通勤日 × " + money(cfg.busFare) +
        " 元，共 " + r.busDays + " 天 = " + money(r.best.busCost) + " 元（两种方案都要付）"]);
      rows.push(["联乘优惠", cfg.busTransfer
        ? "公交→地铁 120 分钟内每次减 " + money(cfg.busDiscount) + " 元，不买卡可省 " + money(r.best.transferSaved) + " 元"
        : "按「公交与地铁不构成换乘」计算"]);
    }
    rows.push(["退票口径", cfg.refund ? "按会在有效期内手动退票计算" : "按不办理退票计算"]);
    let html = '<div class="card"><h2>计算口径</h2><dl class="kv">';
    for (const row of rows) {
      html += '<dt>' + esc(row[0]) + '</dt><dd>' + esc(row[1]) + '</dd>';
    }
    return html + '</dl></div>';
  }

  function calendarHtml(r) {
    const wd = new Date(r.start + "T00:00:00Z").getUTCDay();
    const offset = (wd + 6) % 7;
    let cells = "";
    for (let i = 0; i < offset; i++) cells += '<div class="cal-blank"></div>';
    for (const item of r.days) {
      const dnum = Number(item.day.slice(8));
      const wcn = "一二三四五六日"[(new Date(item.day + "T00:00:00Z").getUTCDay() + 6) % 7];
      const title = item.day + " 周" + wcn + " · " + r.kindCN[item.kind] +
        " · " + item.trips + " 次" + (item.first ? " · 激活首日" : "");
      cells += '<div class="day k-' + item.kind + (item.first ? " is-first" : "") +
        '" title="' + esc(title) + '"><span class="dnum">' + dnum +
        '</span><span class="dtrips">' + (item.trips > 0 ? item.trips + "次" : "—") + '</span></div>';
    }
    let head = "";
    for (const ch of "一二三四五六日") head += '<div class="cal-head">' + ch + '</div>';
    const legend = [
      ["k-workday", "通勤日"], ["k-makeup", "调休上班"], ["k-weekend", "周末"],
      ["k-holiday", "法定假期"], ["k-excluded", "不坐车"]
    ].map(function (pair) {
      return '<span><i class="' + pair[0] + '"></i>' + pair[1] + '</span>';
    }).join("");
    return '<div class="card"><h2>31 天有效期日历</h2>' +
      '<p class="card-sub">蓝框为激活首日；格内数字为当天乘车次数。鼠标悬停可看日期与类型。</p>' +
      '<div class="calendar">' + head + cells + '</div>' +
      '<div class="legend">' + legend + '<span>窗口内共 ' + r.busDays + ' 天有出行、' +
      r.holidayDays + " 天法定假期</span></div></div>";
  }

  function tableHtml(r) {
    const showBus = r.cfg.busPerDay > 0;
    let head = "<tr><th>方案</th><th>用次</th><th>次卡实付</th><th>其余票款</th>";
    if (showBus) head += "<th>公交票款</th>";
    head += "<th>合计</th><th>净省</th></tr>";
    let body = "";
    for (const item of r.results) {
      const isBest = item === r.best;
      const saveCls = item.saving > 0 ? "pos" : (item.saving < 0 ? "neg" : "");
      let row = "<tr" + (isBest ? ' class="best"' : "") + "><td>" +
        esc(item.plan ? C.label(item.plan) : "不买") +
        (isBest ? '<span class="badge">' + (r.results.length === 1 ? "指定" : "推荐") + "</span>" : "") +
        "</td>";
      row += '<td class="num">' + (item.plan ? item.used : "—") + "</td>";
      row += '<td class="num">' + (item.plan ? money(item.cardPay) : "—") + "</td>";
      row += '<td class="num">' + money(item.restPay) + "</td>";
      if (showBus) row += '<td class="num">' + money(item.busCost) + "</td>";
      row += '<td class="num">' + money(item.total) + "</td>";
      row += '<td class="num ' + saveCls + '">' + money(item.saving) + "</td></tr>";
      body += row;
    }
    return '<div class="card"><h2>五个方案对比</h2>' +
      '<p class="card-sub">净省 = 完全不买卡的普通票支出 − 该方案总支出，越大越省钱。</p>' +
      '<div class="table-wrap"><table><thead>' + head + '</thead><tbody>' + body +
      "</tbody></table></div></div>";
  }

  function adviceHtml(r) {
    const warnWords = ["警告", "零容错", "必须手动退票", "永远用不出折扣", "不省钱", "高估"];
    let items = "";
    for (let i = 0; i < r.advice.length; i++) {
      const note = r.advice[i];
      const warn = warnWords.some(function (w) { return note.indexOf(w) >= 0; });
      items += '<li' + (warn ? ' class="warn"' : "") + '><span class="idx">' + (i + 1) +
        "</span><span>" + esc(note) + "</span></li>";
    }
    return '<div class="card"><h2>提醒</h2><ol class="advice">' + items + "</ol></div>";
  }

  function render(r) {
    resultsEl.innerHTML = heroHtml(r) + metricsHtml(r) + kvHtml(r) +
      calendarHtml(r) + tableHtml(r) + adviceHtml(r);
  }

  function setStatus(text, isError) {
    exportStatus.textContent = text || "";
    exportStatus.classList.toggle("err", Boolean(isError));
  }

  function recalc() {
    syncControls();
    try {
      const input = readForm();
      const result = C.plan(input);
      currentPlan = result;
      render(result);
      setStatus("");
    } catch (err) {
      currentPlan = null;
      resultsEl.innerHTML = '<div class="error">' + esc(err.message) + "</div>";
      setStatus("参数有误，暂不能导出", true);
    }
  }

  for (const el of fields) {
    el.addEventListener("input", recalc);
    el.addEventListener("change", recalc);
  }

  for (const chip of document.querySelectorAll("#scenarios .chip[data-date]")) {
    chip.addEventListener("click", function () {
      dateEl.value = chip.dataset.date;
      firstDayEl.value = chip.dataset.first;
      recalc();
    });
  }
  document.getElementById("today").addEventListener("click", function () {
    dateEl.value = todayIso();
    recalc();
  });
  document.getElementById("reset").addEventListener("click", function () {
    for (const el of fields) {
      if (el.type === "checkbox") el.checked = el.defaultChecked;
      else el.value = el.defaultValue;
    }
    recalc();
  });
  document.getElementById("recalc").addEventListener("click", recalc);
  document.getElementById("print").addEventListener("click", function () { window.print(); });
  exportBtn.addEventListener("click", function () {
    if (!currentPlan) {
      setStatus("请先修正参数再导出", true);
      return;
    }
    if (!globalThis.MetroPdf) {
      setStatus("导出模块未加载（pdf.js）", true);
      return;
    }
    exportBtn.disabled = true;
    setStatus("正在生成 PDF…");
    // 让浏览器先把「生成中」画出来，再做同步的 Canvas 排版与编码
    setTimeout(function () {
      try {
        const info = globalThis.MetroPdf.exportPlan(currentPlan);
        setStatus("已导出 " + info.pages + " 页 · " +
          Math.round(info.bytes / 1024) + " KB");
      } catch (err) {
        setStatus("导出失败：" + err.message, true);
      } finally {
        exportBtn.disabled = false;
      }
    }, 20);
  });

  recalc();
})();
