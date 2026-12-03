"""回归测试：数值来自已知场景，改实现前先说清这些数字为什么会变。"""
from __future__ import annotations

import contextlib
import io
import unittest
from datetime import date

from src.calendar import (
    build_calendar,
    bus_trip_days,
    calendar_strip,
    end_date,
    flatten,
    flatten_transfers,
    load_data,
)
from src import flex
from src.cli import main
from src.model import PLANS, Config, DayInfo
from src.planner import (
    breakeven_trips,
    build_advice,
    evaluate,
    month_opening_spend,
    normal_fare,
    optimize,
)

DATA = load_data()


def setup(start: date, **kwargs):
    cfg = Config(**kwargs)
    days = build_calendar(start, cfg, DATA)
    return cfg, days, flatten(days)


def with_bus(start: date, **kwargs):
    """带公交的完整测算上下文，避免每个测试重复三行。"""
    cfg = Config(**kwargs)
    days = build_calendar(start, cfg, DATA)
    return cfg, days, flatten(days), flatten_transfers(days, cfg), bus_trip_days(days)


class TestValidity(unittest.TestCase):
    def test_activation_day_plus_30(self):
        self.assertEqual(end_date(date(2026, 12, 1)), date(2026, 12, 31))
        self.assertEqual(end_date(date(2026, 12, 3)), date(2027, 1, 2))
        self.assertEqual(end_date(date(2027, 2, 1)), date(2027, 3, 3))

    def test_window_is_31_days(self):
        _, days, _ = setup(date(2026, 12, 1))
        self.assertEqual(len(days), 31)
        self.assertEqual(len(calendar_strip(days)), 31)
        self.assertEqual(days[0].day, date(2026, 12, 1))
        self.assertEqual(days[-1].day, date(2026, 12, 31))


class TestCalendar(unittest.TestCase):
    def test_dec_1_capacity(self):
        _, _, trips = setup(date(2026, 12, 1))
        self.assertEqual(len(trips), 46)
        _, _, trips = setup(date(2026, 12, 1), first_day_trips=1)
        self.assertEqual(len(trips), 45)

    def test_dec_3_capacity(self):
        _, _, trips = setup(date(2026, 12, 3))
        self.assertEqual(len(trips), 42)

    def test_spring_festival_capacity(self):
        _, days, trips = setup(date(2027, 2, 1))
        self.assertEqual(len(trips), 36)
        self.assertEqual(sum(1 for d in days if d.kind == "holiday"), 9)

    def test_makeup_workday(self):
        # 2027-01-31 是周日，但属于春节调休上班日
        days = build_calendar(date(2027, 1, 31), Config(), DATA)
        self.assertEqual(days[0].kind, "makeup")
        self.assertEqual(days[0].trips, 2)

    def test_holiday_beats_weekend(self):
        # 2027-01-02 是元旦假期中的周六
        days = build_calendar(date(2027, 1, 2), Config(), DATA)
        self.assertEqual(days[0].kind, "holiday")
        self.assertEqual(days[0].trips, 0)

    def test_excluded_day(self):
        _, _, trips = setup(date(2026, 12, 1), excluded=frozenset({date(2026, 12, 10)}))
        self.assertEqual(len(trips), 44)

    def test_first_day_mark(self):
        _, days, _ = setup(date(2026, 12, 1))
        self.assertTrue(calendar_strip(days).startswith("F"))


class TestFare(unittest.TestCase):
    def test_discount_after_90(self):
        cfg = Config(fare=6.0)
        trips = [date(2026, 12, 1)] * 20
        # 前 15 次 6 元 = 90 元，后 5 次 5.4 元
        self.assertAlmostEqual(normal_fare(trips, cfg), 117.0)

    def test_monthly_reset(self):
        cfg = Config(fare=6.0)
        trips = [date(2026, 12, 1)] * 20 + [date(2027, 1, 4)] * 20
        self.assertAlmostEqual(normal_fare(trips, cfg), 234.0)


class TestRefundRules(unittest.TestCase):
    def test_breakeven_trips(self):
        # 回本次数 = ceil(套餐价 / 单程标准票价)
        self.assertEqual(breakeven_trips(210.0, 6.0), 35)
        self.assertEqual(breakeven_trips(210.0, 7.0), 30)
        self.assertEqual(breakeven_trips(210.0, 3.0), 70)
        self.assertEqual(breakeven_trips(190.0, 6.0), 32)

    def test_low_fare_never_breaks_even(self):
        # 单程 3 元时 45 次卡需坐 70 次才回本，卡却只有 45 次
        self.assertGreater(breakeven_trips(210.0, 3.0), 45)

    def test_breakeven_matches_evaluate(self):
        # 坐满 35 次时退款恰好归零、实付封顶 210；少坐一次则退 6 元、实付按原价 204
        cfg = Config(fare=6.0)
        trips = [date(2026, 12, 1)] * 35
        plan45 = next(p for p in PLANS if p.count == 45)
        at = evaluate(plan45, trips, cfg)
        self.assertAlmostEqual(at.refund_amount, 0.0)
        self.assertAlmostEqual(at.card_pay, 210.0)
        one_less = evaluate(plan45, trips[:-1], cfg)
        self.assertAlmostEqual(one_less.refund_amount, 6.0)
        self.assertAlmostEqual(one_less.card_pay, 204.0)

    def test_advice_explains_breakeven(self):
        start = date(2026, 12, 3)
        cfg, days, trips = setup(start)
        best, _ = optimize(trips, cfg)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        self.assertTrue(any("坐满 35 次" in note for note in notes))

    def test_advice_warns_when_breakeven_exceeds_card(self):
        # 单程 3 元时即便推荐「不买」，指定档位复盘也要说清永远回不了本
        start = date(2026, 12, 1)
        cfg, days, trips = setup(start, fare=3.0)
        best, _ = optimize(trips, cfg, only=45)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start), only=True)
        self.assertTrue(any("永远用不出折扣" in note for note in notes))


class TestBusTransfer(unittest.TestCase):
    def test_flags_pair_first_trip_each_day(self):
        # 每通勤日 2 次地铁、1 次公交：只有当天第 1 次地铁配对公交
        cfg = Config(bus_per_day=1)
        days = build_calendar(date(2026, 12, 1), cfg, DATA)
        flags = flatten_transfers(days, cfg)
        self.assertEqual(len(flags), len(flatten(days)))
        self.assertEqual(flags[:4], [True, False, True, False])

    def test_no_bus_transfer_gives_all_false(self):
        cfg = Config(bus_per_day=1, bus_transfer=False)
        days = build_calendar(date(2026, 12, 1), cfg, DATA)
        self.assertFalse(any(flatten_transfers(days, cfg)))

    def test_bus_days_counts_ride_days(self):
        cfg = Config(bus_per_day=1)
        self.assertEqual(bus_trip_days(build_calendar(date(2026, 12, 1), cfg, DATA)), 23)
        self.assertEqual(bus_trip_days(build_calendar(date(2027, 2, 1), cfg, DATA)), 18)

    def test_bus_cost_is_same_for_all_plans(self):
        cfg, _, trips, transfers, bus_days = with_bus(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1
        )
        _, results = optimize(trips, cfg, transfers=transfers, bus_days=bus_days)
        self.assertTrue(all(r.bus_cost == 46.0 for r in results))

    def test_net_saving_with_bus_dec_1(self):
        cfg, _, trips, transfers, bus_days = with_bus(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1
        )
        best, _ = optimize(trips, cfg, transfers=transfers, bus_days=bus_days)
        self.assertEqual(best.plan.count, 45)
        self.assertAlmostEqual(best.baseline, 276.20)
        self.assertAlmostEqual(best.total, 256.00)
        self.assertAlmostEqual(best.saving, 20.20)
        self.assertAlmostEqual(best.transfer_saved, 21.80)

    def test_spring_festival_flips_to_no_card_with_bus(self):
        cfg, _, trips, transfers, bus_days = with_bus(date(2027, 2, 1), bus_per_day=1)
        best, _ = optimize(trips, cfg, transfers=transfers, bus_days=bus_days)
        self.assertIsNone(best.plan)
        self.assertAlmostEqual(best.baseline, 226.20)

    def test_no_bus_transfer_restores_original_saving(self):
        # 拿不到联乘优惠时，公交费两边抵消，净省回到无公交版本的 42.00
        cfg, _, trips, transfers, bus_days = with_bus(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1, bus_transfer=False
        )
        best, _ = optimize(trips, cfg, transfers=transfers, bus_days=bus_days)
        self.assertAlmostEqual(best.saving, 42.00)
        self.assertAlmostEqual(best.transfer_saved, 0.0)
        self.assertAlmostEqual(best.baseline, 298.00)

    def test_transfer_slows_monthly_threshold(self):
        # 20 次都在 12 月：无联乘 117.00；每次减 1 元后 9 折晚到，实际 98.80
        cfg = Config()
        trips = [date(2026, 12, 1)] * 20
        self.assertAlmostEqual(normal_fare(trips, cfg), 117.0)
        self.assertAlmostEqual(normal_fare(trips, cfg, [True] * 20), 98.80)

    def test_transfer_on_rest_only_affects_overflow_trips(self):
        # 35 次卡在 45 次窗口里有 10 次另付普通票，开关只影响这 10 次
        start = date(2026, 12, 1)
        cfg_off, days, trips, transfers, bus_days = with_bus(
            start, first_day_trips=1, bus_per_day=1
        )
        cfg_on = Config(first_day_trips=1, bus_per_day=1, transfer_on_rest=True)
        kw = dict(only=35, transfers=transfers, bus_days=bus_days)
        off, _ = optimize(trips, cfg_off, **kw)
        on, _ = optimize(trips, cfg_on, **kw)
        self.assertGreater(on.saving, off.saving)


class TestMonthlyContext(unittest.TestCase):
    """满额优惠按自然月累计：月中激活必须延续本月此前累计，不能当成月初。"""

    def test_month_start_has_no_opening(self):
        cfg = Config(bus_per_day=1)
        self.assertEqual(month_opening_spend(date(2026, 12, 1), cfg, DATA), 0.0)
        self.assertEqual(month_opening_spend(date(2027, 2, 1), cfg, DATA), 0.0)

    def test_mid_month_opening_already_over_threshold(self):
        # 12/1~12/14 共 10 个工作日；含每天 1 元联乘优惠后实付累计 108.20
        cfg = Config(bus_per_day=1)
        self.assertAlmostEqual(month_opening_spend(date(2026, 12, 15), cfg, DATA), 108.20)
        # 12/3 只过了两天，累计 22 元，尚未满额
        self.assertAlmostEqual(month_opening_spend(date(2026, 12, 3), cfg, DATA), 22.00)

    def test_opening_makes_first_trip_discounted(self):
        cfg = Config(fare=6.0)
        trips = [date(2026, 12, 15)] * 4
        self.assertAlmostEqual(normal_fare(trips, cfg), 24.0)
        self.assertAlmostEqual(normal_fare(trips, cfg, None, {(2026, 12): 90.0}), 21.60)

    def test_opening_does_not_leak_into_next_month(self):
        # 12 月已满额，但 1 月 1 号清零，次月仍从原价开始累计
        cfg = Config(fare=6.0)
        trips = [date(2027, 1, 4)] * 4
        self.assertAlmostEqual(normal_fare(trips, cfg, None, {(2026, 12): 90.0}), 24.0)

    def test_threshold_on_gross_changes_accumulation(self):
        # 官方只写「累计消费金额」，默认按实付；切到按标准票价累计后满额更早
        trips = [date(2026, 12, 1)] * 20
        self.assertAlmostEqual(normal_fare(trips, Config(), [True] * 20), 98.80)
        self.assertAlmostEqual(
            normal_fare(trips, Config(threshold_on_gross=True), [True] * 20), 97.00
        )

    def test_context_lowers_baseline_and_saving(self):
        # 现状把激活日当月初，普通票基准算高 10.20 元，次卡净省同样虚高 10.20 元
        start = date(2026, 12, 15)
        cfg, _, trips, transfers, bus_days = with_bus(start, bus_per_day=1)
        opening = {(2026, 12): month_opening_spend(start, cfg, DATA)}
        without, _ = optimize(trips, cfg, transfers=transfers, bus_days=bus_days)
        with_ctx, _ = optimize(
            trips, cfg, transfers=transfers, bus_days=bus_days, opening=opening
        )
        self.assertAlmostEqual(without.baseline, 280.00)
        self.assertAlmostEqual(with_ctx.baseline, 269.80)
        self.assertAlmostEqual(without.saving - with_ctx.saving, 10.20)
        self.assertAlmostEqual(with_ctx.saving, 15.80)
        self.assertAlmostEqual(with_ctx.opening_spent, 108.20)

    def test_card_trips_do_not_advance_monthly_accumulation(self):
        # 卡内行程不产生轨道交通消费；另付的普通票行程仍从月初累计额起算
        cfg = Config(fare=6.0)
        plan35 = next(p for p in PLANS if p.count == 35)
        trips = [date(2026, 12, 1)] * 40
        opening = {(2026, 12): 90.0}
        result = evaluate(plan35, trips, cfg, opening=opening)
        self.assertAlmostEqual(result.rest_pay, 5 * 5.40)

    def test_cli_mid_month_uses_context(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-15", "--bus-per-day", "1"])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("本月激活前累计 108.20 元", output)
        self.assertIn("净省 15.80 元", output)
        self.assertIn("窗口跨 2 个自然月", output)
        self.assertIn("月中激活", output)

    def test_cli_no_month_context_restores_old_numbers(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-15", "--bus-per-day", "1", "--no-month-context"])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("净省 26.00 元", output)
        self.assertIn("已关闭月初累计延续", output)

    def test_cli_manual_opening(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-15", "--bus-per-day", "1", "--month-opening-spend", "90"])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("本月激活前累计 90.00 元（手动指定，已过门槛）", output)

    def test_conflicting_flags_rejected(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main([
                "2026-12-15", "--month-opening-spend", "90", "--no-month-context",
            ])
        self.assertEqual(code, 2)

    def test_advice_explains_month_reset(self):
        start = date(2026, 12, 15)
        cfg, days, trips, transfers, bus_days = with_bus(start, bus_per_day=1)
        opening = {(2026, 12): month_opening_spend(start, cfg, DATA)}
        best, _ = optimize(trips, cfg, transfers=transfers, bus_days=bus_days, opening=opening)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        self.assertTrue(any("次月 1 号清零" in note for note in notes))
        self.assertTrue(any("跨 2 个自然月" in note for note in notes))
        self.assertTrue(any("已越过门槛" in note for note in notes))


class TestOptimize(unittest.TestCase):
    def test_dec_1_best_is_45(self):
        cfg, _, trips = setup(date(2026, 12, 1), first_day_trips=1)
        best, _ = optimize(trips, cfg)
        self.assertEqual(best.plan.count, 45)
        self.assertEqual(best.used, 45)
        self.assertAlmostEqual(best.baseline, 252.00)
        self.assertAlmostEqual(best.total, 210.00)
        self.assertAlmostEqual(best.saving, 42.00)

    def test_dec_3_uses_only_42_but_still_saves(self):
        cfg, _, trips = setup(date(2026, 12, 3))
        best, _ = optimize(trips, cfg)
        self.assertEqual(len(trips), 42)
        self.assertEqual(best.plan.count, 45)
        self.assertEqual(best.used, 42)
        self.assertAlmostEqual(best.card_pay, 210.00)
        self.assertAlmostEqual(best.refund_amount, 0.0)
        self.assertAlmostEqual(best.saving, 25.80)

    def test_spring_festival_best_is_35(self):
        cfg, _, trips = setup(date(2027, 2, 1))
        best, results = optimize(trips, cfg)
        self.assertEqual(best.plan.count, 35)
        self.assertAlmostEqual(best.baseline, 207.00)
        self.assertAlmostEqual(best.total, 196.00)
        self.assertAlmostEqual(best.saving, 11.00)
        r45 = next(r for r in results if r.plan and r.plan.count == 45)
        self.assertAlmostEqual(r45.saving, -3.00)

    def test_refund_is_capped_by_standard_fare(self):
        # 90 次卡只用 45 次：按标准票价倒扣 45×6=270，退 120，实付 270
        cfg, _, trips = setup(date(2026, 12, 1), first_day_trips=1)
        plan90 = next(p for p in PLANS if p.count == 90)
        result = evaluate(plan90, trips, cfg)
        self.assertAlmostEqual(result.card_pay, 270.00)
        self.assertAlmostEqual(result.refund_amount, 120.00)

    def test_no_refund_keeps_full_price(self):
        # 单程 4 元、用 42 次：已用票款 168 < 210，退款 42；不退票则实付 210
        cfg_on, _, trips = setup(date(2026, 12, 3), fare=4.0)
        cfg_off = Config(fare=4.0, refund=False)
        plan45 = next(p for p in PLANS if p.count == 45)
        self.assertAlmostEqual(evaluate(plan45, trips, cfg_on).card_pay, 168.00)
        self.assertAlmostEqual(evaluate(plan45, trips, cfg_on).refund_amount, 42.00)
        self.assertAlmostEqual(evaluate(plan45, trips, cfg_off).card_pay, 210.00)

    def test_low_fare_recommends_no_card(self):
        cfg, _, trips = setup(date(2026, 12, 1), fare=3.0)
        best, _ = optimize(trips, cfg)
        self.assertIsNone(best.plan)

    def test_only_plan(self):
        cfg, _, trips = setup(date(2027, 2, 1))
        best, results = optimize(trips, cfg, only=45)
        self.assertEqual(len(results), 1)
        self.assertEqual(best.plan.count, 45)


class TestAdvice(unittest.TestCase):
    def test_breakeven_note_does_not_claim_leftover_when_exhausted(self):
        # 12/1 把 45 次用满，不能说「剩余次数是免费余量」
        start = date(2026, 12, 1)
        cfg, days, trips = setup(start, first_day_trips=1)
        best, _ = optimize(trips, cfg)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        hint = next(n for n in notes if n.startswith("回本提示"))
        self.assertIn("次数用满，无需退票", hint)
        self.assertNotIn("免费余量", hint)

    def test_zero_tolerance_only_when_exact(self):
        start = date(2026, 12, 1)
        cfg, days, trips = setup(start, first_day_trips=1)
        best, _ = optimize(trips, cfg)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        self.assertTrue(any("零容错" in note for note in notes))

        # 2/1 推荐 35 次卡，卡用满但还有 1 次要另买普通票，不该报零容错
        start2 = date(2027, 2, 1)
        cfg2, days2, trips2 = setup(start2)
        best2, _ = optimize(trips2, cfg2)
        notes2 = build_advice(best2, days2, cfg2, DATA, start2, end_date(start2))
        self.assertFalse(any("零容错" in note for note in notes2))

    def test_unused_card_does_not_claim_zero_tolerance(self):
        # 12/3 推荐 45 次卡但只用 42 次，不能同时说「零容错」和「剩余 3 次」
        start = date(2026, 12, 3)
        cfg, days, trips = setup(start)
        best, _ = optimize(trips, cfg)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        self.assertFalse(any("零容错" in note for note in notes))
        self.assertTrue(any("剩余 3 次" in note for note in notes))

    def test_earliest_buy_is_not_before_sale(self):
        start = date(2026, 12, 1)
        cfg, days, trips = setup(start, first_day_trips=1)
        best, _ = optimize(trips, cfg)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        self.assertTrue(any("最早 2026-11-26 可买" in note for note in notes))

    def test_bus_advice_quantifies_lost_transfer(self):
        start = date(2026, 12, 1)
        cfg, days, trips, transfers, bus_days = with_bus(
            start, first_day_trips=1, bus_per_day=1
        )
        best, _ = optimize(trips, cfg, transfers=transfers, bus_days=bus_days)
        notes = build_advice(best, days, cfg, DATA, start, end_date(start))
        self.assertTrue(any("21.80 元" in note and "放弃" in note for note in notes))
        self.assertTrue(any("46.00 元" in note for note in notes))


class TestCli(unittest.TestCase):
    def test_cli_smoke(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-01", "--first-day-trips", "1"])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("45次/210元", output)
        self.assertIn("净省 42.00 元", output)
        self.assertIn("2026-12-31", output)
        # 无公交时表格不该有「公交票款」列（提醒文字里仍会提到公交票款口径）
        self.assertNotIn("公交票款", output.split("提醒")[0])
        self.assertIn("满额优惠", output)

    def test_cli_with_bus(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-01", "--first-day-trips", "1", "--bus-per-day", "1"])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("公交票款", output)
        self.assertIn("联乘优惠", output)
        self.assertIn("净省 20.20 元", output)

    def test_cli_no_bus_transfer(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main([
                "2026-12-01", "--first-day-trips", "1",
                "--bus-per-day", "1", "--no-bus-transfer",
            ])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("净省 42.00 元", output)


class TestFlexDays(unittest.TestCase):
    """「本月调休 N 天、日期未定」：枚举区间 + 最坏情况下也最省的稳健档位。"""

    def ctx(self, start, **kwargs):
        cfg = Config(**kwargs)
        days = build_calendar(start, cfg, DATA)
        opening = {(start.year, start.month): month_opening_spend(start, cfg, DATA)}
        return cfg, days, opening

    def test_default_is_off(self):
        self.assertEqual(Config().flex_days, 0)

    def test_candidates_only_in_activation_month(self):
        cfg, days, opening = self.ctx(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1, flex_days=1
        )
        a = flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)
        self.assertEqual(a.month, "2026-12")
        self.assertEqual(a.candidate_days, 23)
        self.assertEqual(a.arrangements, 23)

    def test_cross_month_window_still_only_counts_first_month(self):
        # 12/3 激活，窗口到 2027-01-02；次月的工作日不能算进候选
        cfg, days, opening = self.ctx(date(2026, 12, 3), bus_per_day=1, flex_days=2)
        a = flex.analyze(date(2026, 12, 3), cfg, DATA, days, opening)
        self.assertEqual(a.month, "2026-12")
        self.assertEqual(a.candidate_days, 21)

    def test_range_invariants_and_maximin(self):
        cfg, days, opening = self.ctx(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1, flex_days=3
        )
        a = flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)
        self.assertEqual(len(a.ranges), 5)
        self.assertEqual(a.days, 3)
        self.assertEqual(a.arrangements, 1771)  # C(23,3)
        for item in a.ranges:
            self.assertLessEqual(item.saving_min, item.saving_max + 1e-9)
        self.assertAlmostEqual(sum(item.win_ratio for item in a.ranges), 1.0, places=6)
        self.assertEqual(
            a.robust_index,
            max(range(5), key=lambda i: a.ranges[i].saving_min),
        )
        # 明细与 hero 必须取自「推荐档净省最坏」的那个排布
        self.assertAlmostEqual(a.best.saving, a.ranges[a.robust_index].saving_min, places=6)
        self.assertEqual(len(a.days_calendar), 31)

    def test_representative_calendar_removed_exactly_n_days(self):
        cfg, days, opening = self.ctx(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1, flex_days=3
        )
        a = flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)
        removed = [d for d in a.days_calendar if d.kind == "excluded" and d.trips == 0]
        self.assertEqual(len(removed), 3)
        self.assertTrue(all(d.day.year == 2026 and d.day.month == 12 for d in removed))

    def test_equivalence_classes_far_fewer_than_arrangements(self):
        cfg, days, opening = self.ctx(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1, flex_days=3
        )
        a = flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)
        self.assertLess(a.classes, a.arrangements)

    def test_excluded_and_flex_stack(self):
        cfg, days, opening = self.ctx(
            date(2026, 12, 1), first_day_trips=1, bus_per_day=1, flex_days=2,
            excluded=frozenset({date(2026, 12, 10)}),
        )
        a = flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)
        self.assertEqual(a.candidate_days, 22)
        self.assertEqual(a.arrangements, 231)  # C(22,2)

    def test_known_ranges(self):
        # 12/1 晚激活 + 公交：调休 1 天时 45 次卡在 10.40~15.80 之间，
        # 调休 2 天降到 0.60~6.00，调休 3 天任何档位最坏都亏 → 稳健档变「不买」。
        for n, label, low, high in [
            (1, "45次/210元", 10.40, 15.80),
            (2, "45次/210元", 0.60, 6.00),
            (3, "不买", 0.00, 0.00),
        ]:
            with self.subTest(flex_days=n):
                cfg, days, opening = self.ctx(
                    date(2026, 12, 1), first_day_trips=1, bus_per_day=1, flex_days=n
                )
                a = flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)
                self.assertEqual(a.classes, 2)  # 差别只来自「首日是否被扣」
                self.assertEqual(a.ranges[a.robust_index].label, label)
                self.assertAlmostEqual(a.ranges[a.robust_index].saving_min, low, places=2)
                self.assertAlmostEqual(a.ranges[a.robust_index].saving_max, high, places=2)

    def test_equivalence_classes_match_brute_force(self):
        """把 253 种排布逐组合穷举一遍，区间必须与等价类压缩完全一致。"""
        from itertools import combinations

        start = date(2026, 12, 1)
        cfg, days, opening = self.ctx(
            start, first_day_trips=1, bus_per_day=1, flex_days=2
        )
        candidate = [
            i for i, item in enumerate(days)
            if (item.day.year, item.day.month) == (start.year, start.month)
            and item.kind in ("workday", "makeup") and item.trips > 0
        ]
        buckets = [[] for _ in range(5)]
        for combo in combinations(candidate, 2):
            removed = set(combo)
            scenario = [
                DayInfo(
                    day=item.day,
                    trips=0 if i in removed else item.trips,
                    kind="excluded" if i in removed else item.kind,
                    first=item.first,
                )
                for i, item in enumerate(days)
            ]
            _, results = optimize(
                flatten(scenario), cfg,
                transfers=flatten_transfers(scenario, cfg),
                bus_days=bus_trip_days(scenario), opening=opening,
            )
            for j, result in enumerate(results):
                buckets[j].append(result.saving)
        self.assertEqual(len(buckets[0]), 253)
        a = flex.analyze(start, cfg, DATA, days, opening)
        for j in range(5):
            self.assertAlmostEqual(min(buckets[j]), a.ranges[j].saving_min, places=6)
            self.assertAlmostEqual(max(buckets[j]), a.ranges[j].saving_max, places=6)

    def test_too_many_flex_days_is_rejected(self):
        cfg, days, opening = self.ctx(
            date(2026, 12, 1), bus_per_day=1, flex_days=99
        )
        with self.assertRaises(ValueError):
            flex.analyze(date(2026, 12, 1), cfg, DATA, days, opening)

    def test_cli_prints_range_and_robust_choice(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main([
                "2026-12-01", "--first-day-trips", "1", "--bus-per-day", "1",
                "--flex-days", "3",
            ])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("日期未定", output)
        self.assertIn("稳健推荐", output)
        self.assertIn("1771 种排布", output)
        self.assertIn("净省", output)

    def test_cli_rejects_too_many_flex_days(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-01", "--flex-days", "99"])
        self.assertEqual(code, 2)

    def test_cli_without_flex_is_unchanged(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = main(["2026-12-01", "--first-day-trips", "1", "--bus-per-day", "1"])
        output = buf.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("净省 20.20 元", output)
        self.assertNotIn("日期未定", output)


if __name__ == "__main__":
    unittest.main()
