"""网页 JS 与命令行 Python 的双端对拍。

同一组参数在两端必须得到完全一致的容量、日历条、月初累计、五方案数值与推荐档位。
只比金额会漏掉日历判定错误（例如把周五当周末），所以日历条也纳入比对。
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import flex  # noqa: E402
from src.calendar import (  # noqa: E402
    build_calendar,
    bus_trip_days,
    calendar_strip,
    end_date,
    flatten,
    flatten_transfers,
    load_data,
)
from src.model import Config  # noqa: E402
from src.planner import month_opening_spend, optimize  # noqa: E402

WEB = ROOT / "web"
RUNNER = ROOT / "tests" / "web_parity_runner.js"
NODE = shutil.which("node")

KEY_MAP = {
    "fare": "fare",
    "trips_per_day": "tripsPerDay",
    "weekend_trips": "weekendTrips",
    "holiday_trips": "holidayTrips",
    "first_day_trips": "firstDayTrips",
    "excluded": "excluded",
    "bus_fare": "busFare",
    "bus_per_day": "busPerDay",
    "bus_discount": "busDiscount",
    "bus_transfer": "busTransfer",
    "transfer_on_rest": "transferOnRest",
    "refund": "refund",
    "threshold": "threshold",
    "discount": "discount",
    "month_context": "monthContext",
    "month_opening_spend": "monthOpeningSpend",
    "threshold_on_gross": "thresholdOnGross",
    "flex_days": "flexDays",
}


def make_specs():
    cases = [
        ("12/1 晚激活 无公交", "2026-12-01", {"first_day_trips": 1}, None),
        ("12/1 晚激活 含公交", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1}, None),
        ("12/1 默认首日 含公交", "2026-12-01", {"bus_per_day": 1}, None),
        ("12/3 跨元旦", "2026-12-03", {"bus_per_day": 1}, None),
        ("12/15 月中激活", "2026-12-15", {"bus_per_day": 1}, None),
        ("2/1 春节", "2027-02-01", {"bus_per_day": 1}, None),
        ("2/15 节后", "2027-02-15", {"bus_per_day": 1}, None),
        ("月中关闭自然月延续", "2026-12-15", {"bus_per_day": 1, "month_context": False}, None),
        ("月中手动填累计额", "2026-12-15", {"bus_per_day": 1, "month_opening_spend": 90.0}, None),
        ("累计按标准票价", "2026-12-15", {"bus_per_day": 1, "threshold_on_gross": True}, None),
        ("单程 3 元 建议不买", "2026-12-01", {"fare": 3.0}, None),
        ("单程 7 元 春节", "2027-02-01", {"fare": 7.0, "bus_per_day": 1}, None),
        ("拿不到联乘优惠", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1, "bus_transfer": False}, None),
        ("早晚各一次公交", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 2}, None),
        ("指定 45 次档复盘", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1}, 45),
        ("不退票", "2026-12-03", {"bus_per_day": 1, "refund": False}, None),
        ("超套餐行程仍享联乘", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1, "transfer_on_rest": True}, None),
        ("排除两天", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1,
                                "excluded": ["2026-12-10", "2026-12-11"]}, None),
        ("周末与假期也坐", "2027-02-01", {"bus_per_day": 1, "weekend_trips": 1, "holiday_trips": 1}, None),
        ("超出节假日数据范围", "2028-01-10", {"bus_per_day": 1}, None),
        ("早于开放日", "2026-11-28", {}, None),
        ("调休 1 天 日期未定", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1,
                                     "flex_days": 1}, None),
        ("调休 3 天 日期未定", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1,
                                     "flex_days": 3}, None),
        ("月中调休 3 天", "2026-12-15", {"bus_per_day": 1, "flex_days": 3}, None),
        ("跨月窗口调休 2 天", "2026-12-03", {"bus_per_day": 1, "flex_days": 2}, None),
        ("春节调休 4 天", "2027-02-01", {"bus_per_day": 1, "flex_days": 4}, None),
        ("调休叠加确定日期", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1,
                                    "flex_days": 2, "excluded": ["2026-12-10"]}, None),
        ("调休且指定档位", "2026-12-01", {"first_day_trips": 1, "bus_per_day": 1,
                                   "flex_days": 2}, 45),
    ]
    day = date(2026, 12, 1)
    while day <= date(2027, 11, 30):
        cases.append((f"全年抽样 {day.isoformat()}", day.isoformat(), {"bus_per_day": 1}, None))
        day += timedelta(days=17)
    return cases


SPECS = make_specs()


def to_js(spec):
    out = {"date": spec[1]}
    if spec[3] is not None:
        out["only"] = spec[3]
    for key, value in spec[2].items():
        out[KEY_MAP[key]] = value
    return out


def py_snapshot(spec):
    _, start_iso, overrides, only = spec
    start = date.fromisoformat(start_iso)
    kwargs = dict(overrides)
    if "excluded" in kwargs:
        kwargs["excluded"] = frozenset(date.fromisoformat(item) for item in kwargs["excluded"])
    cfg = Config(**kwargs)
    data = load_data()
    days = build_calendar(start, cfg, data)
    trips = flatten(days)
    transfers = flatten_transfers(days, cfg)
    bus_days = bus_trip_days(days)

    if not cfg.month_context:
        opening_spent = 0.0
    elif cfg.month_opening_spend is not None:
        opening_spent = cfg.month_opening_spend
    else:
        opening_spent = month_opening_spend(start, cfg, data)
    opening = {(start.year, start.month): opening_spent}

    if cfg.flex_days > 0:
        analysis = flex.analyze(start, cfg, data, days, opening, only=only)
        best, results = analysis.best, analysis.results
        days = analysis.days_calendar
        flex_summary = analysis.summary()
    else:
        best, results = optimize(
            trips, cfg, only=only, transfers=transfers, bus_days=bus_days, opening=opening
        )
        flex_summary = None
    return {
        "start": start_iso,
        "flex": flex_summary,
        "end": end_date(start).isoformat(),
        "strip": calendar_strip(days),
        "months": sorted({f"{item.day.year}-{item.day.month:02d}" for item in days}),
        "openingSpent": opening_spent,
        "capacity": best.capacity,
        "bestCount": best.plan.count if best.plan else 0,
        "used": best.used,
        "cardPay": best.card_pay,
        "refundAmount": best.refund_amount,
        "restPay": best.rest_pay,
        "total": best.total,
        "baseline": best.baseline,
        "saving": best.saving,
        "busCost": best.bus_cost,
        "transferSaved": best.transfer_saved,
        "exhaustDay": best.exhaust_day.isoformat() if best.exhaust_day else None,
        "results": [
            {
                "count": r.plan.count if r.plan else 0,
                "used": r.used,
                "cardPay": r.card_pay,
                "refundAmount": r.refund_amount,
                "restPay": r.rest_pay,
                "total": r.total,
                "saving": r.saving,
            }
            for r in results
        ],
    }


def compare(testcase, expected, actual, label):
    for key, value in expected.items():
        got = actual[key]
        if isinstance(value, dict):
            compare(testcase, value, got, f"{label}.{key}")
        elif isinstance(value, list):
            testcase.assertEqual(len(value), len(got), f"{label}.{key} 长度")
            for index, (left, right) in enumerate(zip(value, got)):
                if isinstance(left, dict):
                    compare(testcase, left, right, f"{label}.{key}[{index}]")
                elif isinstance(left, (int, float)) and not isinstance(left, bool):
                    testcase.assertAlmostEqual(left, right, places=6, msg=f"{label}.{key}[{index}]")
                else:
                    testcase.assertEqual(left, right, f"{label}.{key}[{index}]")
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            testcase.assertAlmostEqual(value, got, places=6, msg=f"{label}.{key}")
        else:
            testcase.assertEqual(value, got, f"{label}.{key}")


@unittest.skipIf(NODE is None, "本机没有 node，跳过双端对拍")
class TestWebParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        payload = json.dumps([to_js(spec) for spec in SPECS])
        proc = subprocess.run(
            [NODE, str(RUNNER), str(WEB)],
            input=payload, text=True, capture_output=True, check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Node 对拍脚本执行失败：{proc.stderr.strip()}")
        cls.payload = json.loads(proc.stdout)

    def test_holidays_data_is_identical(self):
        raw = json.loads((ROOT / "src" / "holidays.json").read_text(encoding="utf-8"))
        self.assertEqual(raw, self.payload["holidays"])

    def test_defaults_match_cli(self):
        cfg = Config()
        py_defaults = {
            "fare": cfg.fare, "tripsPerDay": cfg.trips_per_day,
            "weekendTrips": cfg.weekend_trips, "holidayTrips": cfg.holiday_trips,
            "firstDayTrips": cfg.first_day_trips, "excluded": [],
            "busFare": cfg.bus_fare, "busPerDay": cfg.bus_per_day,
            "busDiscount": cfg.bus_discount, "busTransfer": cfg.bus_transfer,
            "transferOnRest": cfg.transfer_on_rest, "refund": cfg.refund,
            "threshold": cfg.threshold, "discount": cfg.discount,
            "monthContext": cfg.month_context,
            "monthOpeningSpend": cfg.month_opening_spend,
            "thresholdOnGross": cfg.threshold_on_gross,
            "flexDays": cfg.flex_days,
        }
        compare(self, py_defaults, self.payload["defaults"], "默认参数")

    def test_all_scenarios_match(self):
        self.assertEqual(len(SPECS), len(self.payload["results"]))
        for spec, js in zip(SPECS, self.payload["results"]):
            with self.subTest(scenario=spec[0]):
                compare(self, py_snapshot(spec), js, spec[0])


class TestPageWiring(unittest.TestCase):
    """不依赖浏览器的静态接线检查：抓控件名拼错、资源丢失。"""

    def test_every_field_is_known(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        fields = re.findall(r'data-field="([^"]+)"', html)
        self.assertTrue(fields)
        known = set(KEY_MAP.values()) | {"date", "only"}
        self.assertEqual(set(fields) - known, set(), "页面控件名与核心参数不一致")
        self.assertEqual(len(fields), len(set(fields)), "data-field 有重复")

    def test_local_assets_exist(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for rel in re.findall(r'(?:src|href)="([^"]+)"', html):
            if rel.startswith(("http://", "https://", "#")):
                continue
            self.assertTrue((WEB / rel).resolve().exists(), f"缺少资源：{rel}")

    def test_scripts_load_in_order(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index('src="holidays.js"'), html.index('src="core.js"'))
        self.assertLess(html.index('src="core.js"'), html.index('src="app.js"'))
        self.assertLess(html.index('src="core.js"'), html.index('src="pdf.js"'))
        self.assertLess(html.index('src="pdf.js"'), html.index('src="app.js"'))

    def test_export_controls_exist(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        for marker in ('id="export"', 'id="export-status"', 'id="print"'):
            self.assertIn(marker, html)
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn("MetroPdf.exportPlan", app)
        css = (WEB / "style.css").read_text(encoding="utf-8")
        print_block = css.split("@media print", 1)[1]
        self.assertIn(".export-bar", print_block, "打印时不应把导出工具条打进 PDF")


if __name__ == "__main__":
    unittest.main()
