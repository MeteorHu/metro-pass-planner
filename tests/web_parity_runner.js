const fs = require("fs");
const path = require("path");
const vm = require("vm");

const webDir = process.argv[2];
const specs = JSON.parse(fs.readFileSync(0, "utf8"));
const sandbox = {};
vm.createContext(sandbox);
for (const name of ["holidays.js", "core.js"]) {
  vm.runInContext(fs.readFileSync(path.join(webDir, name), "utf8"), sandbox, { filename: name });
}
const C = sandbox.MetroCore;

function snapshot(r) {
  return {
    start: r.start,
    end: r.end,
    strip: r.calendarStrip,
    months: r.months,
    openingSpent: r.openingSpent,
    capacity: r.best.capacity,
    bestCount: r.best.plan ? r.best.plan.count : 0,
    used: r.best.used,
    cardPay: r.best.cardPay,
    refundAmount: r.best.refundAmount,
    restPay: r.best.restPay,
    total: r.best.total,
    baseline: r.best.baseline,
    saving: r.best.saving,
    busCost: r.best.busCost,
    transferSaved: r.best.transferSaved,
    exhaustDay: r.best.exhaustDay,
    flex: r.flex ? {
      days: r.flex.days,
      month: r.flex.month,
      candidateDays: r.flex.candidateDays,
      arrangements: r.flex.arrangements,
      classes: r.flex.classes,
      robustIndex: r.flex.robustIndex,
      robustLabel: r.flex.robustLabel,
      savingMin: r.flex.savingMin,
      savingMax: r.flex.savingMax,
      ranges: r.flex.ranges.map(function (x) {
        return {
          count: x.count, label: x.label, savingMin: x.savingMin,
          savingMax: x.savingMax, winRatio: x.winRatio
        };
      })
    } : null,
    results: r.results.map(function (x) {
      return {
        count: x.plan ? x.plan.count : 0,
        used: x.used,
        cardPay: x.cardPay,
        refundAmount: x.refundAmount,
        restPay: x.restPay,
        total: x.total,
        saving: x.saving
      };
    })
  };
}

process.stdout.write(JSON.stringify({
  holidays: C.rawHolidays(),
  defaults: C.DEFAULTS,
  results: specs.map(function (spec) { return snapshot(C.plan(spec)); })
}));
