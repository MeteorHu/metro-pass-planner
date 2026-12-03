(function () {
  "use strict";

  const PLANS = [
    { count: 35, price: 190.0 },
    { count: 45, price: 210.0 },
    { count: 60, price: 270.0 },
    { count: 90, price: 390.0 }
  ];
  const VALIDITY_DAYS = 30;
  const SALE_START = "2026-11-26";
  const USABLE_START = "2026-12-01";
  const REFUND_QUOTA_PER_YEAR = 3;
  const WEEKDAY_CN = "一二三四五六日";

  const DEFAULTS = {
    fare: 6.0,
    tripsPerDay: 2,
    weekendTrips: 0,
    holidayTrips: 0,
    firstDayTrips: null,
    excluded: [],
    flexDays: 0,
    busFare: 2.0,
    busPerDay: 0,
    busDiscount: 1.0,
    busTransfer: true,
    transferOnRest: false,
    refund: true,
    threshold: 90.0,
    discount: 0.9,
    monthContext: true,
    monthOpeningSpend: null,
    thresholdOnGross: false
  };

  const MARKS = { workday: "W", makeup: "M", holiday: "H", weekend: "E", excluded: "X" };
  const KIND_CN = {
    workday: "通勤日", makeup: "调休上班", holiday: "法定假期",
    weekend: "周末", excluded: "不坐车"
  };

  function pad2(n) { return String(n).padStart(2, "0"); }
  function isoToDay(iso) {
    const p = iso.split("-").map(Number);
    return Math.round(Date.UTC(p[0], p[1] - 1, p[2]) / 86400000);
  }
  function dayToIso(n) {
    const d = new Date(n * 86400000);
    return d.getUTCFullYear() + "-" + pad2(d.getUTCMonth() + 1) + "-" + pad2(d.getUTCDate());
  }
  function addDays(iso, n) { return dayToIso(isoToDay(iso) + n); }
  function weekday(iso) {
    return (new Date(isoToDay(iso) * 86400000).getUTCDay() + 6) % 7;
  }
  function weekdayCN(iso) { return WEEKDAY_CN[weekday(iso)]; }
  function monthKey(iso) { return iso.slice(0, 7); }
  function f2(n) { return Number(n).toFixed(2); }
  function label(plan) { return plan ? plan.count + "次/" + plan.price.toFixed(0) + "元" : "不买"; }

  let cachedData = null;
  function loadData() {
    if (cachedData) return cachedData;
    const raw = globalThis.METRO_HOLIDAYS;
    const holidays = new Map();
    for (const item of raw.holidays) {
      let d = item.start;
      while (d <= item.end) {
        holidays.set(d, item.name);
        d = addDays(d, 1);
      }
    }
    cachedData = {
      coverageStart: raw.coverage_start,
      coverageEnd: raw.coverage_end,
      holidays: holidays,
      makeup: new Set(raw.makeup_workdays),
      covers: function (day) {
        return day >= raw.coverage_start && day <= raw.coverage_end;
      }
    };
    return cachedData;
  }

  function normalizeConfig(input) {
    const c = Object.assign({}, DEFAULTS, input || {});
    c.excluded = new Set(
      Array.isArray(c.excluded) ? c.excluded :
      c.excluded instanceof Set ? Array.from(c.excluded) : []
    );
    if (c.firstDayTrips === "" || c.firstDayTrips === undefined) c.firstDayTrips = null;
    if (c.monthOpeningSpend === "" || c.monthOpeningSpend === undefined) c.monthOpeningSpend = null;
    c.flexDays = Math.max(0, Math.floor(Number(c.flexDays) || 0));
    return c;
  }

  function endDate(start) { return addDays(start, VALIDITY_DAYS); }

  function classify(day, cfg, data) {
    if (cfg.excluded.has(day)) return { trips: 0, kind: "excluded" };
    if (data.makeup.has(day)) return { trips: cfg.tripsPerDay, kind: "makeup" };
    if (data.holidays.has(day)) return { trips: cfg.holidayTrips, kind: "holiday" };
    if (weekday(day) >= 5) return { trips: cfg.weekendTrips, kind: "weekend" };
    return { trips: cfg.tripsPerDay, kind: "workday" };
  }

  function buildCalendar(start, cfg, data) {
    const days = [];
    for (let offset = 0; offset <= VALIDITY_DAYS; offset++) {
      const day = addDays(start, offset);
      const info = classify(day, cfg, data);
      const first = offset === 0;
      const trips = first && cfg.firstDayTrips !== null ? Number(cfg.firstDayTrips) : info.trips;
      days.push({ day: day, trips: trips, kind: info.kind, first: first });
    }
    return days;
  }

  function monthPrefixDays(start, cfg, data) {
    const days = [];
    let day = monthKey(start) + "-01";
    while (day < start) {
      const info = classify(day, cfg, data);
      days.push({ day: day, trips: info.trips, kind: info.kind, first: false });
      day = addDays(day, 1);
    }
    return days;
  }

  function flatten(days) {
    const out = [];
    for (const item of days) for (let i = 0; i < item.trips; i++) out.push(item.day);
    return out;
  }

  function flattenTransfers(days, cfg) {
    const flags = [];
    for (const item of days) {
      const paired = cfg.busTransfer ? Math.min(cfg.busPerDay, item.trips) : 0;
      for (let i = 0; i < item.trips; i++) flags.push(i < paired);
    }
    return flags;
  }

  function busTripDays(days) {
    return days.filter(function (item) { return item.trips > 0; }).length;
  }

  function calendarStrip(days) {
    return days.map(function (item) { return item.first ? "F" : MARKS[item.kind]; }).join("");
  }

  function charges(trips, cfg, transfers, opening) {
    const op = opening || {};
    const out = [];
    let currentMonth = null;
    let spent = 0.0;
    for (let i = 0; i < trips.length; i++) {
      const day = trips[i];
      const month = monthKey(day);
      if (month !== currentMonth) {
        currentMonth = month;
        spent = Object.prototype.hasOwnProperty.call(op, month) ? op[month] : 0.0;
      }
      const gross = spent >= cfg.threshold - 1e-9 ? cfg.fare * cfg.discount : cfg.fare;
      const off = transfers && transfers[i] ? cfg.busDiscount : 0.0;
      const pay = Math.max(0.0, gross - off);
      spent += cfg.thresholdOnGross ? gross : pay;
      out.push({ day: day, pay: pay, spent: spent });
    }
    return out;
  }

  function normalFare(trips, cfg, transfers, opening) {
    return charges(trips, cfg, transfers, opening).reduce(function (sum, row) {
      return sum + row.pay;
    }, 0.0);
  }

  function monthOpeningSpend(start, cfg, data) {
    const prefix = monthPrefixDays(start, cfg, data);
    const rows = charges(flatten(prefix), cfg, flattenTransfers(prefix, cfg), null);
    return rows.length ? rows[rows.length - 1].spent : 0.0;
  }

  function breakevenTrips(price, fare) {
    return Math.ceil(price / fare - 1e-9);
  }

  function evaluate(plan, trips, cfg, transfers, busDays, opening) {
    const capacity = trips.length;
    const busCost = busDays * cfg.busPerDay * cfg.busFare;
    const windowMonth = capacity ? monthKey(trips[0]) : null;
    const op = opening || {};
    const openingSpent = windowMonth && Object.prototype.hasOwnProperty.call(op, windowMonth)
      ? op[windowMonth] : 0.0;
    const baselineMetro = normalFare(trips, cfg, transfers, opening);
    const baseline = baselineMetro + busCost;
    const transferSaved = normalFare(trips, cfg, null, opening) - baselineMetro;

    if (plan === null) {
      return {
        plan: null, capacity: capacity, used: 0, cardPay: 0.0, refundAmount: 0.0,
        restPay: baselineMetro, total: baseline, baseline: baseline, saving: 0.0,
        exhaustDay: null, busCost: busCost, transferSaved: transferSaved,
        openingSpent: openingSpent
      };
    }

    const used = Math.min(plan.count, capacity);
    const rest = trips.slice(used);
    const grossUsed = used * cfg.fare;
    const cardPay = cfg.refund ? Math.min(plan.price, grossUsed) : plan.price;
    const refundAmount = cfg.refund ? Math.max(0.0, plan.price - grossUsed) : 0.0;
    const restTransfers = cfg.transferOnRest && transfers ? transfers.slice(used) : null;
    const restPay = normalFare(rest, cfg, restTransfers, opening);
    const total = cardPay + restPay + busCost;
    return {
      plan: plan, capacity: capacity, used: used, cardPay: cardPay,
      refundAmount: refundAmount, restPay: restPay, total: total, baseline: baseline,
      saving: baseline - total, exhaustDay: used ? trips[used - 1] : null,
      busCost: busCost, transferSaved: transferSaved, openingSpent: openingSpent
    };
  }

  function optimize(trips, cfg, only, transfers, busDays, opening) {
    let plans = [null].concat(PLANS);
    if (only !== null && only !== undefined) {
      plans = plans.filter(function (p) { return p !== null && p.count === Number(only); });
      if (!plans.length) throw new Error("未知档位：" + only);
    }
    const results = plans.map(function (p) {
      return evaluate(p, trips, cfg, transfers, busDays, opening);
    });
    let best = results[0];
    for (let i = 1; i < results.length; i++) {
      const r = results[i];
      const a = best.saving, b = r.saving;
      if (b > a) { best = r; continue; }
      if (b === a) {
        const pa = best.plan ? -best.plan.price : 0.0;
        const pb = r.plan ? -r.plan.price : 0.0;
        if (pb > pa) best = r;
      }
    }
    return { best: best, results: results };
  }

  // ---- 「本月调休 N 天、日期未定」：区间 + 稳健推荐（与 src/flex.py 对齐）----
  // 票价只依赖逐次行程的 (自然月, 联乘标志) 序列；连续相同模式的日子合并成段，
  // 枚举「每段扣几天」即可覆盖全部 C(W,N) 种排布，权重为各段组合数之积。
  function comb(n, k) {
    if (k < 0 || k > n) return 0;
    k = Math.min(k, n - k);
    let r = 1;
    for (let i = 1; i <= k; i++) r = r * (n - k + i) / i;
    return Math.round(r);
  }

  function patternOf(item, cfg) {
    if (item.trips <= 0) return "";
    const flags = flattenTransfers([item], cfg);
    return monthKey(item.day) + "|" + flags.map(function (f) { return f ? "1" : "0"; }).join("");
  }

  function segmentsOf(days, cfg, candidate) {
    const segments = [];
    let previous = null;
    for (let i = 0; i < days.length; i++) {
      const pattern = patternOf(days[i], cfg);
      if (!pattern) continue;
      if (pattern !== previous) {
        segments.push([]);
        previous = pattern;
      }
      if (candidate.has(i)) segments[segments.length - 1].push(i);
    }
    return segments.filter(function (seg) { return seg.length > 0; });
  }

  function* allocations(counts, total) {
    const suffix = new Array(counts.length + 1).fill(0);
    for (let i = counts.length - 1; i >= 0; i--) suffix[i] = suffix[i + 1] + counts[i];
    const acc = [];
    function* walk(i, remaining) {
      if (remaining > suffix[i]) return;
      if (i === counts.length) {
        if (remaining === 0) yield acc.slice();
        return;
      }
      for (let x = 0; x <= Math.min(counts[i], remaining); x++) {
        acc.push(x);
        yield* walk(i + 1, remaining - x);
        acc.pop();
      }
    }
    yield* walk(0, total);
  }

  function argmax(values) {
    let best = 0;
    for (let i = 1; i < values.length; i++) if (values[i] > values[best]) best = i;
    return best;
  }

  function score(v) { return Math.round(v * 1e9) / 1e9; }

  function flexAdviceNote(f) {
    return "日期未定：已在激活当月（" + f.month + "）的 " + f.candidateDays +
      " 个通勤工作日里枚举 " + f.arrangements + " 种排布（金额等价归为 " + f.classes +
      " 类），按「最坏情况下也最省」推荐 " + f.robustLabel + "；该档净省随调休落在哪几天在 " +
      f2(f.savingMin) + " ~ " + f2(f.savingMax) +
      " 元之间。确定具体日期后改用「不坐车日期」重算，可得到更贴近实际的结果。";
  }

  function analyzeFlex(start, cfg, days, opening, only) {
    const n = cfg.flexDays;
    const month = monthKey(start);
    const candidate = new Set();
    for (let i = 0; i < days.length; i++) {
      const item = days[i];
      if (monthKey(item.day) === month &&
          (item.kind === "workday" || item.kind === "makeup") && item.trips > 0) {
        candidate.add(i);
      }
    }
    const w = candidate.size;
    if (n > w) {
      throw new Error("激活当月只有 " + w + " 个可选通勤工作日，无法安排 " + n + " 天日期未定的调休");
    }
    const arrangements = comb(w, n);
    const segments = segmentsOf(days, cfg, candidate);
    const counts = segments.map(function (seg) { return seg.length; });
    const scenarios = [];
    let totalWeight = 0;

    for (const allocation of allocations(counts, n)) {
      const removed = new Set();
      let weight = 1;
      for (let s = 0; s < segments.length; s++) {
        const seg = segments[s], x = allocation[s];
        for (let t = 0; t < x; t++) removed.add(seg[t]);
        weight *= comb(seg.length, x);
      }
      const scenarioDays = days.map(function (item, i) {
        const gone = removed.has(i);
        return {
          day: item.day, trips: gone ? 0 : item.trips,
          kind: gone ? "excluded" : item.kind, first: item.first
        };
      });
      const trips = flatten(scenarioDays);
      const transfers = flattenTransfers(scenarioDays, cfg);
      const busDays = busTripDays(scenarioDays);
      const chosen = optimize(trips, cfg, null, transfers, busDays, opening);
      const savings = chosen.results.map(function (r) { return r.saving; });
      scenarios.push({
        days: scenarioDays, results: chosen.results, savings: savings,
        weight: weight, winner: argmax(savings)
      });
      totalWeight += weight;
    }

    const prices = [0].concat(PLANS.map(function (p) { return p.price; }));
    const labels = ["不买"].concat(PLANS.map(function (p) { return label(p); }));
    const planCounts = [0].concat(PLANS.map(function (p) { return p.count; }));
    const ranges = [];
    for (let j = 0; j < 5; j++) {
      let mn = Infinity, mx = -Infinity, win = 0;
      for (const sc of scenarios) {
        const v = sc.savings[j];
        if (v < mn) mn = v;
        if (v > mx) mx = v;
        if (sc.winner === j) win += sc.weight;
      }
      ranges.push({
        count: planCounts[j], label: labels[j], savingMin: mn,
        savingMax: mx, winRatio: win / totalWeight
      });
    }
    let robustIndex = 0;
    for (let j = 1; j < 5; j++) {
      const a = score(ranges[j].savingMin), b = score(ranges[robustIndex].savingMin);
      if (a > b || (a === b && prices[j] < prices[robustIndex])) robustIndex = j;
    }

    let worst = scenarios[0];
    for (const sc of scenarios) {
      if (sc.savings[robustIndex] < worst.savings[robustIndex]) worst = sc;
    }
    let best, resultsOut;
    if (only === null || only === undefined) {
      best = worst.results[robustIndex];
      resultsOut = worst.results;
    } else {
      resultsOut = worst.results.filter(function (r) {
        return r.plan && r.plan.count === Number(only);
      });
      if (!resultsOut.length) throw new Error("未知档位：" + only);
      best = resultsOut[0];
    }

    const summary = {
      days: n, month: month, candidateDays: w, arrangements: arrangements,
      classes: scenarios.length, robustIndex: robustIndex,
      robustLabel: ranges[robustIndex].label,
      savingMin: ranges[robustIndex].savingMin,
      savingMax: ranges[robustIndex].savingMax,
      ranges: ranges
    };
    return { best: best, results: resultsOut, days: worst.days, summary: summary };
  }

  function buildAdvice(best, days, cfg, data, start, end, only) {
    const notes = [];
    const unit45 = PLANS[1].price / PLANS[1].count;
    const discountLabel = String(Number((cfg.discount * 10).toFixed(2))) + " 折";

    if (best.plan === null) {
      notes.push("本窗口所有档位都不省钱，建议直接用普通票/交通卡，还能享满额 9 折与公交换乘优惠。");
    } else if (best.saving <= 0) {
      notes.push(
        label(best.plan) + " 净省 " + f2(best.saving) + " 元（不省钱）；" +
        (only ? "这是你指定的档位，若没有非价格考虑，建议改选不买。" : "建议改选不买或换一档。")
      );
    }

    if (best.plan !== null) {
      const remaining = best.plan.count - best.used;
      const breakeven = breakevenTrips(best.plan.price, cfg.fare);
      if (breakeven > best.plan.count) {
        notes.push(
          "回本提示：单程 " + f2(cfg.fare) + " 元时，" + label(best.plan) + " 要坐满 " +
          breakeven + " 次才回本，但卡只有 " + best.plan.count +
          " 次，永远用不出折扣（退票只能拿回本金，省不到钱）。"
        );
      } else {
        let tail;
        if (best.used < breakeven) tail = "，未过临界点，必须手动退票才不会亏本金。";
        else if (remaining > 0) tail = "，已过临界点，剩余次数是免费余量，退不退票支出相同。";
        else tail = "，已过临界点，次数用满，无需退票。";
        notes.push(
          "回本提示：退票按标准票价倒扣，坐满 " + breakeven + " 次后退款即为 0、实付封顶 " +
          best.plan.price.toFixed(0) + " 元；本方案预计坐 " + best.used + " 次" + tail
        );
      }

      if (remaining === 0 && best.capacity === best.used && best.saving > 0) {
        notes.push("次数刚好用完，零容错：请假、出差或某天少坐一趟，就会剩次数。");
      }

      if (remaining > 0) {
        if (best.refundAmount > 0) {
          notes.push(
            "预计剩余 " + remaining + " 次。需在有效期内手动退票，预计可退 " +
            f2(best.refundAmount) + " 元；最晚 " + end + " 运营结束前办理，过期不可退。"
          );
          notes.push(
            "退票后已坐的 " + best.used + " 次改按原价 " + f2(cfg.fare) +
            " 元/次结算（发票也按此开），不再享受满额 9 折；" +
            "这次退票占用 1 次年度退票权益（每自然年最多 " + REFUND_QUOTA_PER_YEAR + " 次）。"
          );
        } else {
          notes.push(
            "预计剩余 " + remaining + " 次，按标准票价倒扣已用行程后退款为 0；" +
            "若想立刻续购下一张，仍须先手动退票释放名额（同一身份证限持一份），" +
            "否则可等到 " + end + " 有效期结束。"
          );
        }
      }

      if (best.used === best.plan.count && best.exhaustDay) {
        notes.push(
          "预计 " + best.exhaustDay + " 用满 " + best.plan.count +
          " 次；用完后可立即续购下一张，没有强制等待间隔。"
        );
      }
      if (best.restPay > 0 && best.used === best.plan.count) {
        notes.push(
          "超出套餐的 " + (best.capacity - best.used) + " 次按普通票另付 " +
          f2(best.restPay) + " 元，已计入合计。"
        );
      }
    }

    if (cfg.firstDayTrips === null) {
      notes.push("首日按日历规则计次；若晚上才激活、当天只坐一趟，把「首日乘车次数」填 1 重算。");
    } else {
      notes.push("首日按 " + cfg.firstDayTrips + " 次计（晚上激活常见）。");
    }

    const holidayDays = days.filter(function (item) { return item.kind === "holiday"; }).length;
    if (holidayDays) {
      notes.push(
        "窗口内有 " + holidayDays + " 天法定假期，会拉低可乘车次数；长假前后尤其要比较 35 次档。"
      );
    }

    if (cfg.fare <= unit45) {
      notes.push(
        "单程票价 " + f2(cfg.fare) + " 元不高于 45 次卡单价 " + f2(unit45) +
        " 元，次卡通常不划算；官方建议单程 5 元以上再考虑。"
      );
    }

    const months = Array.from(new Set(days.map(function (item) { return monthKey(item.day); }))).sort();
    const monthLabels = months.join("、");
    notes.push(
      "满额优惠按自然月累计同一支付渠道的轨道交通票款：满 " + cfg.threshold.toFixed(0) +
      " 元后「后续」行程享 " + discountLabel + "，当月有效，次月 1 号清零重新累计；" +
      "公交票款、计次票购票款都不计入。"
    );
    if (months.length > 1) {
      notes.push(
        "本窗口跨 " + months.length + " 个自然月（" + monthLabels +
        "）：次月累计清零会让普通票基准升高，这点反而对次卡有利，别按窗口长度粗估 9 折覆盖了多少次。"
      );
    }
    if (cfg.monthContext) {
      if (best.openingSpent > 0) {
        const state = best.openingSpent >= cfg.threshold - 1e-9
          ? "已越过门槛，窗口内普通票行程从首趟起即享 9 折"
          : "尚未满额，窗口内仍需继续累计到门槛";
        notes.push(
          "月中激活：按同一通勤模型推算，本月 1 号至激活日前已累计 " + f2(best.openingSpent) +
          " 元，" + state + "。若此前并未持续通勤或换了支付渠道，关闭「延续本月累计」，" +
          "或直接填账单上的真实累计额。"
        );
      }
    } else {
      notes.push(
        "已关闭「延续本月累计」，累计从激活日重新开始；这适合「本月之前没坐地铁」的场景，" +
        "否则会高估普通票基准、高估次卡净省。"
      );
    }
    if (cfg.thresholdOnGross) {
      notes.push(
        "已按标准票价累计满额（联乘优惠不再延后满额）；默认口径是按实付票款累计。"
      );
    }
    notes.push(
      "计次票不与满额优惠、公交换乘优惠同享；购票金额与卡内行程都不计入当月累计，" +
      "只有另付的普通票行程才继续累计。"
    );

    if (cfg.busPerDay > 0) {
      notes.push(
        "公交票款 " + f2(best.busCost) + " 元在买卡与不买卡两种方案里都要付，已计入合计；" +
        "公交票款不计入满额优惠累计。"
      );
      if (cfg.busTransfer) {
        notes.push(
          "公交轨道联乘优惠（公交后 120 分钟内进地铁，出站减 " + f2(cfg.busDiscount) +
          " 元）：不买卡可省 " + f2(best.transferSaved) +
          " 元，买计次票则全额放弃，这是净省缩水的主要原因。"
        );
        if (best.plan !== null) {
          notes.push(
            "若公交与地铁间隔超过 120 分钟、或不是同一支付渠道，实际拿不到联乘优惠，" +
            "关闭「享联乘优惠」重算。"
          );
        }
      } else {
        notes.push("当前按「公交与地铁不构成联乘」计算，不享受每次优惠。");
      }
      if (cfg.transferOnRest) {
        notes.push("已开启「超套餐行程仍享联乘优惠」：超出套餐、用普通票另付的行程按仍享联乘优惠计算。");
      }
    }

    if (start < USABLE_START) {
      notes.push(
        "警告：计次票 " + USABLE_START + " 起才开放使用，" + start +
        " 无法激活；请把激活日改到 " + USABLE_START + " 或之后。"
      );
    } else {
      const earliest = addDays(start, -7) > SALE_START ? addDays(start, -7) : SALE_START;
      notes.push(
        "购买后 7 个自然日内须手动激活；如提前购买，最早 " + earliest +
        " 可买，且须在 " + start + " 当天完成激活。"
      );
    }
    if (!data.covers(start) || !data.covers(end)) {
      notes.push(
        "警告：节假日数据只覆盖 " + data.coverageStart + " ~ " + data.coverageEnd +
        "，本窗口部分日期按周一至周五估算，结果可能偏差。"
      );
    }
    if (!cfg.refund) {
      notes.push("当前按「不办理退票」计算，剩余次数不会退款。");
    }
    return notes;
  }

  function plan(input) {
    const opts = input || {};
    const start = opts.date;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(start || "")) throw new Error("日期格式应为 YYYY-MM-DD");
    const data = loadData();
    const cfg = normalizeConfig(opts);
    const days = buildCalendar(start, cfg, data);
    const trips = flatten(days);
    const transfers = flattenTransfers(days, cfg);
    const busDays = busTripDays(days);
    const end = endDate(start);

    let openingSpent = 0.0;
    if (!cfg.monthContext) openingSpent = 0.0;
    else if (cfg.monthOpeningSpend !== null && cfg.monthOpeningSpend !== undefined) {
      openingSpent = Number(cfg.monthOpeningSpend);
    } else openingSpent = monthOpeningSpend(start, cfg, data);
    const opening = {};
    opening[monthKey(start)] = openingSpent;

    let chosen, shownDays = days, shownBusDays = busDays, flexSummary = null;
    if (cfg.flexDays > 0) {
      const outcome = analyzeFlex(start, cfg, days, opening, opts.only || null);
      chosen = { best: outcome.best, results: outcome.results };
      shownDays = outcome.days;
      shownBusDays = busTripDays(shownDays);
      flexSummary = outcome.summary;
    } else {
      chosen = optimize(trips, cfg, opts.only || null, transfers, busDays, opening);
    }
    const advice = buildAdvice(chosen.best, shownDays, cfg, data, start, end, opts.only != null);
    if (flexSummary) advice.push(flexAdviceNote(flexSummary));
    return {
      start: start, end: end, weekdayCN: weekdayCN(start), cfg: cfg, days: shownDays,
      calendarStrip: calendarStrip(shownDays), months: Array.from(
        new Set(shownDays.map(function (item) { return monthKey(item.day); }))
      ).sort(),
      openingSpent: openingSpent, best: chosen.best, results: chosen.results,
      advice: advice, rideDays: shownBusDays, busDays: shownBusDays,
      holidayDays: shownDays.filter(function (item) { return item.kind === "holiday"; }).length,
      flex: flexSummary,
      dataCoverage: { start: data.coverageStart, end: data.coverageEnd },
      kindCN: KIND_CN
    };
  }

  globalThis.MetroCore = {
    PLANS: PLANS, DEFAULTS: DEFAULTS, VALIDITY_DAYS: VALIDITY_DAYS,
    SALE_START: SALE_START, USABLE_START: USABLE_START, MARKS: MARKS, KIND_CN: KIND_CN,
    rawHolidays: function () { return globalThis.METRO_HOLIDAYS; },
    normalizeConfig: normalizeConfig, loadData: loadData, endDate: endDate,
    buildCalendar: buildCalendar, monthPrefixDays: monthPrefixDays, flatten: flatten,
    flattenTransfers: flattenTransfers, busTripDays: busTripDays, calendarStrip: calendarStrip,
    charges: charges, normalFare: normalFare, monthOpeningSpend: monthOpeningSpend,
    breakevenTrips: breakevenTrips, evaluate: evaluate, optimize: optimize,
    buildAdvice: buildAdvice, plan: plan, weekdayCN: weekdayCN, f2: f2, label: label
  };
})();
