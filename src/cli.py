"""命令行入口：python3 planner.py 2026-12-01"""
from __future__ import annotations

import argparse
import sys
from datetime import date

from .calendar import (
    CalendarData,
    build_calendar,
    bus_trip_days,
    calendar_strip,
    end_date,
    flatten,
    flatten_transfers,
    load_data,
)
from .model import VALIDITY_DAYS, Config, DayInfo, Result
from .planner import build_advice, month_opening_spend, optimize

WEEKDAY_CN = "一二三四五六日"
LINE = "=" * 72
DASH = "-" * 72


def _width(text: str) -> int:
    """中文按 2 个终端宽度算，保证表格对齐。"""
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def _pad(text: str, width: int, align: str = "left") -> str:
    gap = max(0, width - _width(text))
    return text + " " * gap if align == "left" else " " * gap + text


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="上海地铁计次票方案计算器：输入当天激活的日期，算买哪档最省钱。"
    )
    parser.add_argument("date", help="激活日期 YYYY-MM-DD（当天激活，不自动挪动）")
    parser.add_argument("--fare", type=float, default=6.0, help="单程标准票价，单位元（默认 6.0）")
    parser.add_argument("--trips-per-day", type=int, default=2, help="工作日每天乘车次数（默认 2）")
    parser.add_argument("--weekend-trips", type=int, default=0, help="周末每天乘车次数（默认 0）")
    parser.add_argument("--holiday-trips", type=int, default=0, help="法定假期每天乘车次数（默认 0）")
    parser.add_argument(
        "--first-day-trips", type=int, default=None,
        help="激活当天实际能坐几次；晚上才激活、只坐回程一趟就填 1",
    )
    parser.add_argument("--exclude", default="", help="不坐车的日期，逗号分隔，如 2026-12-10,2026-12-11")
    parser.add_argument(
        "--flex-days", type=int, default=0,
        help="激活当月预计有几天不坐车但日期未定；枚举所有排布给净省区间与稳健推荐（默认 0）",
    )
    parser.add_argument("--plan", type=int, choices=(35, 45, 60, 90), default=None, help="只看指定档位")
    parser.add_argument("--no-refund", action="store_true", help="按「不办理退票」计算")

    bus = parser.add_argument_group("公交与联乘优惠")
    bus.add_argument(
        "--bus-per-day", type=int, default=0,
        help="每个通勤日坐几次公交（默认 0，即不算公交）。早上公交换地铁、晚上没公交就填 1",
    )
    bus.add_argument("--bus-fare", type=float, default=2.0, help="公交单程票价，单位元（默认 2.0）")
    bus.add_argument(
        "--bus-discount", type=float, default=1.0,
        help="公交→轨道联乘优惠金额，单位元（官方为定值 1 元，默认 1.0）",
    )
    bus.add_argument(
        "--no-bus-transfer", action="store_true",
        help="公交与地铁不构成 120 分钟内换乘，不享受联乘优惠",
    )
    bus.add_argument(
        "--transfer-on-rest", action="store_true",
        help="规则未明确的边界：次卡方案里用普通票另付的行程仍享联乘优惠（默认关闭，保守）",
    )

    monthly = parser.add_argument_group("满额优惠（自然月累计）")
    monthly.add_argument(
        "--month-opening-spend", type=float, default=None,
        help="激活日所在月 1 号至激活日前一天已累计的轨道交通票款（元）；默认按通勤模型推算",
    )
    monthly.add_argument(
        "--no-month-context", action="store_true",
        help="不延续本月此前累计，累计从激活日重新开始（适用于本月之前没坐地铁/换了支付渠道）",
    )
    monthly.add_argument(
        "--threshold-on-gross", action="store_true",
        help="满额累计按标准票价计算；默认按实付票款（联乘优惠会延后满额）",
    )
    return parser.parse_args(argv)


def _build_config(args: argparse.Namespace) -> Config:
    if args.fare <= 0:
        raise ValueError("--fare 必须大于 0")
    for name in ("trips_per_day", "weekend_trips", "holiday_trips", "bus_per_day"):
        if getattr(args, name) < 0:
            raise ValueError(f"--{name.replace('_', '-')} 不能为负数")
    for name in ("bus_fare", "bus_discount"):
        if getattr(args, name) < 0:
            raise ValueError(f"--{name.replace('_', '-')} 不能为负数")
    if args.first_day_trips is not None and args.first_day_trips < 0:
        raise ValueError("--first-day-trips 不能为负数")
    if args.flex_days < 0:
        raise ValueError("--flex-days 不能为负数")
    if args.month_opening_spend is not None and args.month_opening_spend < 0:
        raise ValueError("--month-opening-spend 不能为负数")
    if args.month_opening_spend is not None and args.no_month_context:
        raise ValueError("--month-opening-spend 与 --no-month-context 不能同时指定")

    excluded: frozenset[date] = frozenset()
    if args.exclude.strip():
        parts = [item.strip() for item in args.exclude.split(",") if item.strip()]
        try:
            excluded = frozenset(date.fromisoformat(item) for item in parts)
        except ValueError as exc:
            raise ValueError("--exclude 日期格式应为 YYYY-MM-DD，多个用英文逗号分隔") from exc

    return Config(
        fare=args.fare,
        trips_per_day=args.trips_per_day,
        weekend_trips=args.weekend_trips,
        holiday_trips=args.holiday_trips,
        first_day_trips=args.first_day_trips,
        excluded=excluded,
        flex_days=args.flex_days,
        bus_fare=args.bus_fare,
        bus_per_day=args.bus_per_day,
        bus_discount=args.bus_discount,
        bus_transfer=not args.no_bus_transfer,
        transfer_on_rest=args.transfer_on_rest,
        refund=not args.no_refund,
        month_context=not args.no_month_context,
        month_opening_spend=args.month_opening_spend,
        threshold_on_gross=args.threshold_on_gross,
    )


def _table(results: list[Result], best: Result, only: bool, show_bus: bool) -> list[str]:
    cols = [
        ("方案", 12, "left"),
        ("用次", 6, "right"),
        ("次卡实付", 11, "right"),
        ("其余票款", 11, "right"),
    ]
    if show_bus:
        cols.append(("公交票款", 11, "right"))
    cols += [("合计", 11, "right"), ("净省", 10, "right")]
    rows = ["".join(_pad(title, width, align) for title, width, align in cols), DASH]
    for result in results:
        cells = [
            result.plan.label if result.plan else "不买",
            "-" if result.plan is None else str(result.used),
            "-" if result.plan is None else f"{result.card_pay:.2f}",
            f"{result.rest_pay:.2f}",
        ]
        if show_bus:
            cells.append(f"{result.bus_cost:.2f}")
        cells += [f"{result.total:.2f}", f"{result.saving:.2f}"]
        row = "".join(_pad(cell, width, align) for cell, (_, width, align) in zip(cells, cols))
        if result is best:
            row += "  <= " + ("指定" if only else "推荐")
        rows.append(row)
    return rows


def render(
    start: date,
    end: date,
    days: list[DayInfo],
    best: Result,
    results: list[Result],
    cfg: Config,
    only: bool,
    data: CalendarData,
    flex_summary: dict | None = None,
) -> str:
    title = (
        "上海地铁计次票方案（指定档位复盘；激活日 = 输入当天）"
        if only
        else "上海地铁计次票方案（目标：净省最多；激活日 = 输入当天）"
    )
    out = [title, LINE]
    out.append(f"激活日      {start.isoformat()} 周{WEEKDAY_CN[start.weekday()]}")
    out.append(
        f"有效期      {start.isoformat()} ~ {end.isoformat()}"
        f"（{VALIDITY_DAYS + 1} 天，至截止日运营结束）"
    )

    model = f"工作日 {cfg.trips_per_day} 次/天"
    if cfg.weekend_trips or cfg.holiday_trips:
        model += f"，周末 {cfg.weekend_trips} 次/天，假期 {cfg.holiday_trips} 次/天"
    else:
        model += "，周末与假期不坐"
    out.append(f"单程票价    {cfg.fare:.2f} 元    通勤模型  {model}")

    months = sorted({(item.day.year, item.day.month) for item in days})
    discount_label = f"{cfg.discount * 10:g} 折"
    if cfg.month_context:
        source = "手动指定" if cfg.month_opening_spend is not None else "按通勤模型推算"
        state = "已过门槛" if best.opening_spent >= cfg.threshold - 1e-9 else "未满额"
        monthly = (
            f"满额优惠    自然月累计满 {cfg.threshold:.0f} 元后 {discount_label}、次月清零；"
            f"本月激活前累计 {best.opening_spent:.2f} 元（{source}，{state}）"
        )
    else:
        monthly = (
            f"满额优惠    自然月累计满 {cfg.threshold:.0f} 元后 {discount_label}、次月清零；"
            "已关闭月初累计延续（--no-month-context）"
        )
    if len(months) > 1:
        monthly += f"；窗口跨 {len(months)} 个自然月"
    out.append(monthly)

    show_bus = cfg.bus_per_day > 0
    if show_bus:
        bus_days = sum(1 for item in days if item.trips > 0)
        out.append(
            f"公交        {cfg.bus_per_day} 次/通勤日 × {cfg.bus_fare:.2f} 元，"
            f"共 {bus_days} 天 = {best.bus_cost:.2f} 元（两种方案都要付）"
        )
        if cfg.bus_transfer:
            out.append(
                f"联乘优惠    公交→地铁 120 分钟内每次减 {cfg.bus_discount:.2f} 元；"
                f"不买卡可省 {best.transfer_saved:.2f} 元，买次卡全额放弃"
            )
        else:
            out.append("联乘优惠    按「公交与地铁不构成换乘」计算，不享受优惠")

    ride_days = sum(1 for item in days if item.trips > 0)
    first_note = f"（首日按 {cfg.first_day_trips} 次计）" if cfg.first_day_trips is not None else ""
    out.append(f"窗口内      可乘车 {ride_days} 天，共 {best.capacity} 次{first_note}")
    out.append(f"日历        {calendar_strip(days)}")
    out.append("            W 通勤  M 调休上班  E 周末  H 法定假期  X 排除  F 首日")
    if flex_summary:
        f = flex_summary
        out.append(
            f"日期未定    激活当月 {f['days']} 天（{f['month']}）；可选通勤工作日 "
            f"{f['candidateDays']} 天，共 {f['arrangements']} 种排布，金额等价 {f['classes']} 类"
        )
        out.append(
            f"稳健推荐    {f['robustLabel']}      净省 {f['savingMin']:.2f} ~ "
            f"{f['savingMax']:.2f} 元（最坏 ~ 最好，取最坏情况也最省的档位）"
        )
        out.append("各档最坏    " + " ｜ ".join(
            f"{item['label']} {item['savingMin']:.2f}" for item in f["ranges"]
        ))
        out.append("            上表明细取「推荐档净省最坏」的那个排布；日历是其中一种示例。")
    out.append("")

    label = "指定档位" if only else "推荐"
    if best.plan is None:
        out.append(
            f"{label}        不买计次票（普通票/交通卡）      "
            f"基准支出 {best.baseline:.2f} 元，买卡反而不省"
        )
    else:
        out.append(f"{label}        {best.plan.label}      净省 {best.saving:.2f} 元")
    out.append(DASH)
    out.extend(_table(results, best, only, show_bus))
    out.append(DASH)
    out.append("提醒")
    notes = build_advice(best, days, cfg, data, start, end, only=only)
    if flex_summary:
        from .flex import advice_note
        notes.append(advice_note(flex_summary))
    for index, note in enumerate(notes, 1):
        out.append(f"  {index}. {note}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        start = date.fromisoformat(args.date)
        cfg = _build_config(args)
    except ValueError as exc:
        print(f"输入有误：{exc}", file=sys.stderr)
        return 2

    data = load_data()
    days = build_calendar(start, cfg, data)
    trips = flatten(days)
    transfers = flatten_transfers(days, cfg)
    bus_days = bus_trip_days(days)
    end = end_date(start)

    # 月中激活时，本月 1 号至激活日前一天的轨道交通票款已经计入当月累计，
    # 会决定窗口内普通票行程何时开始 9 折。把这段累计作为该月起点注入测算。
    if not cfg.month_context:
        opening_spent = 0.0
    elif cfg.month_opening_spend is not None:
        opening_spent = cfg.month_opening_spend
    else:
        opening_spent = month_opening_spend(start, cfg, data)
    opening = {(start.year, start.month): opening_spent}

    try:
        if cfg.flex_days > 0:
            from . import flex
            analysis = flex.analyze(start, cfg, data, days, opening, only=args.plan)
            best, results = analysis.best, list(analysis.results)
            days = list(analysis.days_calendar)
            flex_summary = analysis.summary()
        else:
            best, results = optimize(
                trips, cfg, only=args.plan, transfers=transfers, bus_days=bus_days,
                opening=opening,
            )
            flex_summary = None
    except ValueError as exc:
        print(f"输入有误：{exc}", file=sys.stderr)
        return 2

    print(render(start, end, days, best, results, cfg, args.plan is not None, data, flex_summary))
    return 0
