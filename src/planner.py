"""核心测算：普通票基准、次卡实付、方案优选与提醒。"""
from __future__ import annotations

import math
from datetime import date, timedelta

from .calendar import (
    CalendarData,
    flatten,
    flatten_transfers,
    month_prefix_days,
)
from .model import (
    PLANS,
    REFUND_QUOTA_PER_YEAR,
    SALE_START,
    USABLE_START,
    Config,
    DayInfo,
    Plan,
    Result,
)

MonthKey = tuple[int, int]
MonthOpening = dict[MonthKey, float]


def breakeven_trips(price: float, fare: float) -> int:
    """退票退款归零所需的最少已坐次数 = ceil(套餐价 / 单程标准票价)。

    规则是「按标准票价扣除已使用行程票款后退剩余」：坐到这个次数后，
    实付封顶为套餐价，再多坐也不加钱，剩余次数是免费余量。
    若该次数大于套餐次数，说明这张卡永远回不了本。
    """
    return math.ceil(price / fare - 1e-9)


def _charges(
    trips: list[date],
    cfg: Config,
    transfers: list[bool] | None = None,
    opening: MonthOpening | None = None,
):
    """逐次乘车推进「当月累计金额」，产出 (日期, 实付, 累计后金额)。

    官方口径：一个自然月内累计满 90 元，给予「后续」票价 9 折，持续到
    该自然月结束；下一自然月重新计算当月累计消费金额。所以每次乘车先按
    当前累计判定本次票价，再把自己计入累计——恰好满 90 的那次仍按原价。

    opening 给指定自然月的累计初值，用于月中激活时延续本月已累计的票款。
    """
    opening = opening or {}
    current_month: MonthKey | None = None
    spent = 0.0
    for index, day in enumerate(trips):
        month = (day.year, day.month)
        if month != current_month:
            current_month = month
            spent = opening.get(month, 0.0)
        gross = cfg.fare * cfg.discount if spent >= cfg.threshold - 1e-9 else cfg.fare
        off = cfg.bus_discount if (transfers and transfers[index]) else 0.0
        pay = max(0.0, gross - off)
        # 官方只写「累计消费金额」，未明确是实付还是标准票价；默认按实付，
        # 所以联乘优惠会略微延后满额 9 折的生效时点。可切到按原价累计。
        spent += gross if cfg.threshold_on_gross else pay
        yield day, pay, spent


def normal_fare(
    trips: list[date],
    cfg: Config,
    transfers: list[bool] | None = None,
    opening: MonthOpening | None = None,
) -> float:
    """地铁普通票支出（按自然月累计满额 9 折，月度重置）。

    公交票款不在这里，也不计入满额累计（满额优惠只算轨道交通票款）。
    计次票购票金额、卡内行程都不计入累计，由调用方把行程切出来。
    """
    return sum(pay for _, pay, _ in _charges(trips, cfg, transfers, opening))


def month_opening_spend(start: date, cfg: Config, data: CalendarData) -> float:
    """推算激活日所在月「1 号 ~ 激活日前一天」已累计的轨道交通票款。

    假设窗口外按同一通勤模型持续乘车、同一支付渠道；月中激活时这段累计
    可能已经越过 90 元门槛，窗口内的普通票行程从第一趟起就应享 9 折。
    若实际之前并未持续通勤或换了渠道，用 --no-month-context 关闭推算，
    或用 --month-opening-spend 手动填真实账单金额。
    """
    prefix = month_prefix_days(start, cfg, data)
    trips = flatten(prefix)
    transfers = flatten_transfers(prefix, cfg)
    last = 0.0
    for _, _, last in _charges(trips, cfg, transfers):
        pass
    return last


def evaluate(
    plan: Plan | None,
    trips: list[date],
    cfg: Config,
    transfers: list[bool] | None = None,
    bus_days: int = 0,
    opening: MonthOpening | None = None,
) -> Result:
    """算一个方案的总支出与净省（含公交票款）。

    公交票款在「买卡」和「不买卡」两种方案里都要付，本身不影响净省；
    真正影响净省的是买计次票后放弃公交轨道联乘优惠，以及放弃满额 9 折。
    opening 延续激活日所在月月初已累计的票款，让两种方案站在同一起点。
    """
    capacity = len(trips)
    bus_cost = bus_days * cfg.bus_per_day * cfg.bus_fare
    window_month = (trips[0].year, trips[0].month) if trips else None
    opening_spent = opening.get(window_month, 0.0) if (opening and window_month) else 0.0
    baseline_metro = normal_fare(trips, cfg, transfers, opening)
    baseline = baseline_metro + bus_cost
    transfer_saved = normal_fare(trips, cfg, None, opening) - baseline_metro

    if plan is None:
        return Result(
            plan=None,
            capacity=capacity,
            used=0,
            card_pay=0.0,
            refund_amount=0.0,
            rest_pay=baseline_metro,
            total=baseline,
            baseline=baseline,
            saving=0.0,
            exhaust_day=None,
            bus_cost=bus_cost,
            transfer_saved=transfer_saved,
            opening_spent=opening_spent,
        )

    used = min(plan.count, capacity)
    rest = trips[used:]  # 卡用完之后，剩下的行程按普通票另付
    gross_used = used * cfg.fare

    if cfg.refund:
        card_pay = min(plan.price, gross_used)
        refund_amount = max(0.0, plan.price - gross_used)
    else:
        card_pay = plan.price
        refund_amount = 0.0

    # 计次票行程不享受公交换乘优惠；超出套餐用普通票另付的行程按开关决定
    rest_transfers = transfers[used:] if (cfg.transfer_on_rest and transfers) else None
    # 卡内行程不产生轨道交通消费、不计入当月累计，所以另付的普通票行程
    # 仍从「月初已累计额」起算；若 rest 已跨到次月，累计自动归零。
    rest_pay = normal_fare(rest, cfg, rest_transfers, opening)
    total = card_pay + rest_pay + bus_cost
    exhaust_day = trips[used - 1] if used else None

    return Result(
        plan=plan,
        capacity=capacity,
        used=used,
        card_pay=card_pay,
        refund_amount=refund_amount,
        rest_pay=rest_pay,
        total=total,
        baseline=baseline,
        saving=baseline - total,
        exhaust_day=exhaust_day,
        bus_cost=bus_cost,
        transfer_saved=transfer_saved,
        opening_spent=opening_spent,
    )


def optimize(
    trips: list[date],
    cfg: Config,
    only: int | None = None,
    transfers: list[bool] | None = None,
    bus_days: int = 0,
    opening: MonthOpening | None = None,
) -> tuple[Result, list[Result]]:
    """枚举「不买 + 四档」，取净省最大；并列时优先价格低的方案。"""
    plans: list[Plan | None] = [None] + list(PLANS)
    if only is not None:
        plans = [p for p in plans if p is not None and p.count == only]
        if not plans:
            raise ValueError(f"未知档位：{only}")

    results = [evaluate(p, trips, cfg, transfers, bus_days, opening) for p in plans]
    best = max(results, key=lambda r: (r.saving, -(r.plan.price if r.plan else 0.0)))
    return best, results


def build_advice(
    best: Result,
    days: list[DayInfo],
    cfg: Config,
    data: CalendarData,
    start: date,
    end: date,
    only: bool = False,
) -> list[str]:
    """生成人能直接照着做的提醒。"""
    notes: list[str] = []
    unit_45 = PLANS[1].unit_price  # 45 次卡折合 4.67 元/次

    if best.plan is None:
        notes.append("本窗口所有档位都不省钱，建议直接用普通票/交通卡，还能享满额 9 折与公交换乘优惠。")
    elif best.saving <= 0:
        notes.append(
            f"{best.plan.label} 净省 {best.saving:.2f} 元（不省钱）；"
            + ("这是你指定的档位，若没有非价格考虑，建议改选不买。" if only else "建议改选不买或换一档。")
        )

    if best.plan is not None:
        remaining = best.plan.count - best.used
        breakeven = breakeven_trips(best.plan.price, cfg.fare)
        if breakeven > best.plan.count:
            notes.append(
                f"回本提示：单程 {cfg.fare:.2f} 元时，{best.plan.label} 要坐满 {breakeven} 次才回本，"
                f"但卡只有 {best.plan.count} 次，永远用不出折扣（退票只能拿回本金，省不到钱）。"
            )
        else:
            if best.used < breakeven:
                tail = "，未过临界点，必须手动退票才不会亏本金。"
            elif remaining > 0:
                tail = "，已过临界点，剩余次数是免费余量，退不退票支出相同。"
            else:
                tail = "，已过临界点，次数用满，无需退票。"
            notes.append(
                f"回本提示：退票按标准票价倒扣，坐满 {breakeven} 次后退款即为 0、"
                f"实付封顶 {best.plan.price:.0f} 元；本方案预计坐 {best.used} 次{tail}"
            )

        if remaining == 0 and best.capacity == best.used and best.saving > 0:
            # 卡次数用尽，且窗口内没有多出来的行程：少坐一趟就必然剩次数
            notes.append("次数刚好用完，零容错：请假、出差或某天少坐一趟，就会剩次数。")

        if remaining > 0:
            if best.refund_amount > 0:
                notes.append(
                    f"预计剩余 {remaining} 次。需在有效期内手动退票，预计可退 {best.refund_amount:.2f} 元；"
                    f"最晚 {end.isoformat()} 运营结束前办理，过期不可退。"
                )
                notes.append(
                    f"退票后已坐的 {best.used} 次改按原价 {cfg.fare:.2f} 元/次结算（发票也按此开），"
                    "不再享受满额 9 折；"
                    f"这次退票占用 1 次年度退票权益（每自然年最多 {REFUND_QUOTA_PER_YEAR} 次）。"
                )
            else:
                notes.append(
                    f"预计剩余 {remaining} 次，按标准票价倒扣已用行程后退款为 0；"
                    f"若想立刻续购下一张，仍须先手动退票释放名额（同一身份证限持一份），"
                    f"否则可等到 {end.isoformat()} 有效期结束。"
                )

        if best.used == best.plan.count and best.exhaust_day:
            notes.append(
                f"预计 {best.exhaust_day.isoformat()} 用满 {best.plan.count} 次；"
                "用完后可立即续购下一张，没有强制等待间隔。"
            )

        if best.rest_pay > 0 and best.used == best.plan.count:
            notes.append(
                f"超出套餐的 {best.capacity - best.used} 次按普通票另付 {best.rest_pay:.2f} 元，已计入合计。"
            )

    if cfg.first_day_trips is None:
        notes.append("首日按日历规则计次；若晚上才激活、当天只坐一趟，加 --first-day-trips 1 重算。")
    else:
        notes.append(f"首日按 {cfg.first_day_trips} 次计（晚上激活常见）。")

    holiday_days = sum(1 for item in days if item.kind == "holiday")
    if holiday_days:
        notes.append(
            f"窗口内有 {holiday_days} 天法定假期，会拉低可乘车次数；"
            "长假前后尤其要比较 35 次档。"
        )

    if cfg.fare <= unit_45:
        notes.append(
            f"单程票价 {cfg.fare:.2f} 元不高于 45 次卡单价 {unit_45:.2f} 元，次卡通常不划算；"
            "官方建议单程 5 元以上再考虑。"
        )

    months = sorted({(item.day.year, item.day.month) for item in days})
    month_labels = "、".join(f"{year}-{month:02d}" for year, month in months)
    notes.append(
        f"满额优惠按自然月累计同一支付渠道的轨道交通票款：满 {cfg.threshold:.0f} 元后"
        f"「后续」行程享 {cfg.discount * 10:g} 折，当月有效，次月 1 号清零重新累计；"
        "公交票款、计次票购票款都不计入。"
    )
    if len(months) > 1:
        notes.append(
            f"本窗口跨 {len(months)} 个自然月（{month_labels}）：次月累计清零会让普通票基准升高，"
            "这点反而对次卡有利，别按窗口长度粗估 9 折覆盖了多少次。"
        )
    if cfg.month_context:
        if best.opening_spent > 0:
            state = (
                "已越过门槛，窗口内普通票行程从首趟起即享 9 折"
                if best.opening_spent >= cfg.threshold - 1e-9
                else "尚未满额，窗口内仍需继续累计到门槛"
            )
            notes.append(
                f"月中激活：按同一通勤模型推算，本月 1 号至激活日前已累计 {best.opening_spent:.2f} 元，{state}。"
                "若此前并未持续通勤或换了支付渠道，加 --no-month-context，"
                "或用 --month-opening-spend 填账单上的真实累计额。"
            )
    else:
        notes.append(
            "已按 --no-month-context 关闭自然月延续，累计从激活日重新开始；"
            "这适合「本月之前没坐地铁」的场景，否则会高估普通票基准、高估次卡净省。"
        )
    if cfg.threshold_on_gross:
        notes.append(
            "已按 --threshold-on-gross 用标准票价累计满额（联乘优惠不再延后满额）；"
            "默认口径是按实付票款累计。"
        )

    notes.append(
        "计次票不与满额优惠、公交换乘优惠同享；购票金额与卡内行程都不计入当月累计，"
        "只有另付的普通票行程才继续累计。"
    )
    if cfg.bus_per_day > 0:
        notes.append(
            f"公交票款 {best.bus_cost:.2f} 元在买卡与不买卡两种方案里都要付，已计入合计；"
            "公交票款不计入满额优惠累计。"
        )
        if cfg.bus_transfer:
            notes.append(
                f"公交轨道联乘优惠（公交后 120 分钟内进地铁，出站减 {cfg.bus_discount:.2f} 元）："
                f"不买卡可省 {best.transfer_saved:.2f} 元，买计次票则全额放弃，"
                "这是净省缩水的主要原因。"
            )
            if best.plan is not None:
                notes.append(
                    "若公交与地铁间隔超过 120 分钟、或不是同一支付渠道，实际拿不到联乘优惠，"
                    "加 --no-bus-transfer 重算。"
                )
        else:
            notes.append("当前按「公交与地铁不构成联乘」计算，不享受每次 1 元优惠。")
        if cfg.transfer_on_rest:
            notes.append("已开启 --transfer-on-rest：超出套餐、用普通票另付的行程按仍享联乘优惠计算。")

    if start < USABLE_START:
        notes.append(
            f"警告：计次票 {USABLE_START.isoformat()} 起才开放使用，{start.isoformat()} 无法激活；"
            f"请把激活日改到 {USABLE_START.isoformat()} 或之后。"
        )
    else:
        earliest_buy = max(start - timedelta(days=7), SALE_START)
        notes.append(
            f"购买后 7 个自然日内须手动激活；如提前购买，最早 {earliest_buy.isoformat()} 可买，"
            f"且须在 {start.isoformat()} 当天完成激活。"
        )

    if not data.covers(start) or not data.covers(end):
        notes.append(
            f"警告：节假日数据只覆盖 {data.coverage_start.isoformat()} ~ {data.coverage_end.isoformat()}，"
            "本窗口部分日期按周一至周五估算，结果可能偏差。"
        )

    if not cfg.refund:
        notes.append("当前按「不办理退票」计算，剩余次数不会退款。")

    return notes
