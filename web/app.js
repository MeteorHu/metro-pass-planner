(function () {
  "use strict";

  const C = globalThis.MetroCore;
  const resultsTopEl = document.getElementById("results-top");
  const resultsDetailEl = document.getElementById("results-detail");
  const stickyEl = document.getElementById("sticky-summary");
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
      "busDiscount", "threshold", "firstDayTrips", "monthOpeningSpend", "flexDays"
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
    const kicker = isSpecified ? "指定档位复盘" : (r.flex ? "稳健推荐 · 调休日期未定" : "推荐方案");
    const title = noCard ? "不建议买计次票" : C.label(best.plan);
    let saving;
    let cls = "";
    if (noCard) {
      saving = "基准支出 " + money(best.baseline) + " 元，买卡反而不省";
      cls = "zero";
    } else if (best.saving > 0) {
      saving = "净省 " + money(best.saving) + " 元" + (r.flex ? "（最坏排布）" : "");
    } else {
      saving = "净省 " + money(best.saving) + " 元（不省钱）";
      cls = "negative";
    }
    let range = "";
    if (r.flex) {
      const f = r.flex;
      const same = Math.abs(f.savingMin - f.savingMax) < 1e-9;
      range = '<p class="hero-range">' + (same
        ? "日期未定不影响金额：全部 " + f.arrangements + " 种排布下净省都是 <strong>" +
          money(f.savingMax) + " 元</strong>"
        : "净省区间 <strong>" + money(f.savingMin) + " ~ " + money(f.savingMax) +
          " 元</strong>（取决于调休落在哪几天，主数字取最坏排布）") + "</p>";
    }
    return '<div class="card hero' + (noCard ? " no-card" : "") + '">' +
      '<p class="hero-kicker">' + kicker + ' · 激活日 = 输入当天，不做日期浮动</p>' +
      '<h2 class="hero-title">' + esc(title) + '</h2>' +
      '<p class="hero-saving ' + cls + '">' + esc(saving) + '</p>' + range +
      '<p class="hero-meta">有效期 <strong>' + r.start + ' ~ ' + r.end +
      '</strong>（31 天，至截止日运营结束） · 周' + r.weekdayCN + '激活 · 优化目标：净省最多</p>' +
      '</div>';
  }

  function stickyHtml(r) {
    const best = r.best;
    const noCard = best.plan === null;
    const title = noCard ? "不买计次票" : C.label(best.plan);
    let cls = "", text;
    if (noCard) {
      cls = "zero";
      text = "基准 " + money(best.baseline) + " 元";
    } else {
      cls = best.saving > 0 ? "" : "negative";
      text = "净省 " + money(best.saving) + " 元";
    }
    let range = "";
    if (r.flex && Math.abs(r.flex.savingMin - r.flex.savingMax) > 1e-9) {
      range = '<span class="ss-range">区间 ' + money(r.flex.savingMin) + " ~ " +
        money(r.flex.savingMax) + "</span>";
    }
    return '<span class="ss-title">' + esc(title) + '</span>' +
      '<span class="ss-saving ' + cls + '">' + esc(text) + "</span>" + range +
      '<span class="ss-range">· ' + esc(r.start) + " 激活</span>";
  }

  function flexHtml(r) {
    if (!r.flex) return "";
    const f = r.flex;
    function pct(x) {
      const v = x * 100;
      return (v > 0 && v < 1 ? v.toFixed(1) : String(Math.round(v))) + "%";
    }
    let rows = "";
    for (let j = 0; j < f.ranges.length; j++) {
      const item = f.ranges[j];
      const robust = j === f.robustIndex;
      const same = Math.abs(item.savingMin - item.savingMax) < 1e-9;
      const worstCls = item.savingMin > 0 ? "pos" : (item.savingMin < 0 ? "neg" : "");
      rows += "<tr" + (robust ? ' class="best"' : "") + "><td>" + esc(item.label) +
        (robust ? '<span class="badge">稳健推荐</span>' : "") + "</td>" +
        '<td class="num ' + worstCls + '">' + money(item.savingMin) + "</td>" +
        '<td class="num">' + (same ? "—" : money(item.savingMax)) + "</td>" +
        '<td class="num">' + pct(item.winRatio) + "</td></tr>";
    }
    return '<div class="card"><h2>调休日期未定 · 区间结论</h2>' +
      '<p class="flex-lead">激活当月 <strong>' + f.days + ' 天</strong>（' + esc(f.month) +
      '）不坐车但日期未定：可选通勤工作日 <strong>' + f.candidateDays +
      ' 天</strong>，共 <strong>' + f.arrangements + ' 种排布</strong>，按金额等价归为 ' +
      f.classes + ' 类；推荐「最坏情况下也最省」的 <strong>' + esc(f.robustLabel) + '</strong>。</p>' +
      '<div class="table-wrap"><table><thead><tr><th>方案</th><th>最坏净省</th>' +
      '<th>最好净省</th><th>最优排布占比</th></tr></thead><tbody>' + rows +
      '</tbody></table></div>' +
      '<p class="flex-note">「最优排布占比」= 该档在多少比例的排布里净省最高（按组合数加权）。' +
      '结论、五方案对比与日历都取「推荐档净省最坏」的那一种排布；' +
      '确定具体日期后改填「不坐车日期」并把调休天数归零，即可重算实际结果。</p></div>';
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
    if (r.flex) {
      rows.push(["日期未定调休", "激活当月 " + r.flex.days + " 天（" + r.flex.month + "），" +
        r.flex.candidateDays + " 个可选工作日 / " + r.flex.arrangements +
        " 种排布；结论取最坏情况，日历为示例排布"]);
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
    const sub = r.flex
      ? "蓝框为激活首日；灰色为被扣掉的调休日。这是「推荐档净省最坏」的一种示例排布，实际日期未定。"
      : "蓝框为激活首日；格内数字为当天乘车次数。鼠标悬停可看日期与类型。";
    return '<div class="card"><h2>31 天有效期日历</h2>' +
      '<p class="card-sub">' + sub + '</p>' +
      '<div class="calendar">' + head + cells + '</div>' +
      '<div class="legend">' + legend + '<span>窗口内共 ' + r.busDays + ' 天有出行、' +
      r.holidayDays + " 天法定假期</span></div></div>";
  }

  function tableHtml(r) {
    const showBus = r.cfg.busPerDay > 0;
    let head = "<tr><th>方案</th><th>用次</th><th>次卡实付</th><th>其余票款</th>";
    if (showBus) head += "<th>公交票款</th>";
    head += "<th>合计</th><th>" + (r.flex ? "净省 / 区间" : "净省") + "</th></tr>";
    let body = "";
    for (let j = 0; j < r.results.length; j++) {
      const item = r.results[j];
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
      let saveText = money(item.saving);
      if (r.flex) {
        const count = item.plan ? item.plan.count : 0;
        const range = r.flex.ranges.find(function (x) { return x.count === count; });
        if (range && Math.abs(range.savingMin - range.savingMax) > 1e-9) {
          saveText += " ~ " + money(range.savingMax);
        }
      }
      row += '<td class="num ' + saveCls + '">' + saveText + "</td></tr>";
      body += row;
    }
    return '<div class="card"><h2>五个方案对比</h2>' +
      '<p class="card-sub">净省 = 完全不买卡的普通票支出 − 该方案总支出，越大越省钱。' +
      (r.flex ? "日期未定时金额取最坏排布，区间列给出该档最坏～最好。" : "") + '</p>' +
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
    // 结论、区间卡、五方案对比与关键指标放最上面：手机端无需滑过整张参数表
    resultsTopEl.innerHTML = heroHtml(r) + flexHtml(r) + tableHtml(r) + metricsHtml(r);
    resultsDetailEl.innerHTML = kvHtml(r) + calendarHtml(r) + adviceHtml(r);
    stickyEl.innerHTML = stickyHtml(r);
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
      resultsTopEl.innerHTML = '<div class="error">' + esc(err.message) + "</div>";
      resultsDetailEl.innerHTML = "";
      stickyEl.innerHTML = '<span class="ss-err">参数有误：' + esc(err.message) + "</span>";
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
