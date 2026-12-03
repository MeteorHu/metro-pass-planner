"""「本月调休 N 天，但不确定具体哪几天」的区间测算。

票价只依赖逐次行程的 (自然月, 是否享联乘优惠) 序列：同一自然月内、
乘车次数与联乘标志都相同的日子，扣掉哪一天对金额完全等价。因此把 31 天
日历按「模式片段」合并成段，只需枚举「每段被扣掉几天」，就能覆盖全部
C(W,N) 种排布；每种分配按各段组合数加权，用来算各档位的胜出比例。

推荐口径是 maximin：先取每个档位在所有排布里的最坏净省，再选最坏净省
最大的档位（并列取低价档）。明细、日历、提醒都取「推荐档净省最坏」的
那个排布，保证同屏数字口径一致。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

from .calendar import (
    CalendarData,
    bus_trip_days,
    flatten,
    flatten_transfers,
)
from .model import PLANS, Config, DayInfo, Result
from .planner import optimize

MonthOpening = dict[tuple[int, int], float]


@dataclass(frozen=True)
class FlexRange:
    """一个档位在所有可能排布下的净省区间与胜出率。"""

    count: int
    label: str
    saving_min: float
    saving_max: float
    win_ratio: float


@dataclass(frozen=True)
class FlexAnalysis:
    days: int
    month: str
    candidate_days: int
    arrangements: int
    classes: int
    ranges: tuple[FlexRange, ...]
    robust_index: int
    best: Result
    results: tuple[Result, ...]
    days_calendar: tuple[DayInfo, ...]

    def summary(self) -> dict:
        """给网页/PDF 用的纯 JSON 汇总，字段名与 JS 端一致。"""
        return {
            "days": self.days,
            "month": self.month,
            "candidateDays": self.candidate_days,
            "arrangements": self.arrangements,
            "classes": self.classes,
            "robustIndex": self.robust_index,
            "robustLabel": self.ranges[self.robust_index].label,
            "savingMin": self.ranges[self.robust_index].saving_min,
            "savingMax": self.ranges[self.robust_index].saving_max,
            "ranges": [
                {
                    "count": item.count,
                    "label": item.label,
                    "savingMin": item.saving_min,
                    "savingMax": item.saving_max,
                    "winRatio": item.win_ratio,
                }
                for item in self.ranges
            ],
        }


def _pattern(item: DayInfo, cfg: Config) -> str:
    """一天折算成的模式片段；空串表示这天没有地铁行程，不影响计价。"""
    if item.trips <= 0:
        return ""
    flags = flatten_transfers([item], cfg)
    month = f"{item.day.year}-{item.day.month:02d}"
    return month + "|" + "".join("1" if flag else "0" for flag in flags)


def _segments(days: list[DayInfo], cfg: Config, candidate: set[int]) -> list[list[int]]:
    """把连续相同模式的日子合并成段，返回每段里可扣的候选日索引。"""
    segments: list[list[int]] = []
    previous: str | None = None
    for index, item in enumerate(days):
        pattern = _pattern(item, cfg)
        if not pattern:
            continue  # 不坐车的日子不产生行程，也不打断相邻的同模式段
        if pattern != previous:
            segments.append([])
            previous = pattern
        if index in candidate:
            segments[-1].append(index)
    return [seg for seg in segments if seg]


def _allocations(counts: list[int], total: int):
    """枚举每段扣几天，使总和恰为 total；后续段容量不足时剪枝。"""
    suffix = [0] * (len(counts) + 1)
    for i in range(len(counts) - 1, -1, -1):
        suffix[i] = suffix[i + 1] + counts[i]
    acc: list[int] = []

    def walk(i: int, remaining: int):
        if remaining > suffix[i]:
            return
        if i == len(counts):
            if remaining == 0:
                yield tuple(acc)
            return
        for x in range(min(counts[i], remaining) + 1):
            acc.append(x)
            yield from walk(i + 1, remaining - x)
            acc.pop()

    yield from walk(0, total)


def _argmax(values: list[float]) -> int:
    """净省最大；并列取价格低的档位（results 顺序即价格升序）。"""
    best = 0
    for i in range(1, len(values)):
        if values[i] > values[best]:
            best = i
    return best


def analyze(
    start: date,
    cfg: Config,
    data: CalendarData,
    days: list[DayInfo],
    opening: MonthOpening,
    only: int | None = None,
) -> FlexAnalysis:
    """枚举日期未定的调休排布，返回区间汇总与代表性明细。"""
    n = cfg.flex_days
    month = f"{start.year}-{start.month:02d}"
    candidate = {
        index
        for index, item in enumerate(days)
        if (item.day.year, item.day.month) == (start.year, start.month)
        and item.kind in ("workday", "makeup")
        and item.trips > 0
    }
    w = len(candidate)
    if n > w:
        raise ValueError(
            f"激活当月只有 {w} 个可选通勤工作日，无法安排 {n} 天日期未定的调休"
        )
    arrangements = math.comb(w, n)

    segments = _segments(days, cfg, candidate)
    counts = [len(seg) for seg in segments]
    scenarios: list[dict] = []
    total_weight = 0

    for allocation in _allocations(counts, n):
        removed: set[int] = set()
        weight = 1
        for seg, x in zip(segments, allocation):
            removed.update(seg[:x])
            weight *= math.comb(len(seg), x)

        scenario_days = tuple(
            DayInfo(
                day=item.day,
                trips=0 if index in removed else item.trips,
                kind="excluded" if index in removed else item.kind,
                first=item.first,
            )
            for index, item in enumerate(days)
        )
        trips = flatten(list(scenario_days))
        transfers = flatten_transfers(list(scenario_days), cfg)
        bus_days = bus_trip_days(list(scenario_days))
        _, results = optimize(
            trips, cfg, only=None, transfers=transfers,
            bus_days=bus_days, opening=opening,
        )
        savings = [r.saving for r in results]
        scenarios.append({
            "days": scenario_days,
            "results": results,
            "savings": savings,
            "weight": weight,
            "winner": _argmax(savings),
        })
        total_weight += weight

    prices = [0.0] + [p.price for p in PLANS]
    labels = ["不买"] + [p.label for p in PLANS]
    counts_per_plan = [0] + [p.count for p in PLANS]
    ranges = tuple(
        FlexRange(
            count=counts_per_plan[j],
            label=labels[j],
            saving_min=min(sc["savings"][j] for sc in scenarios),
            saving_max=max(sc["savings"][j] for sc in scenarios),
            win_ratio=sum(sc["weight"] for sc in scenarios if sc["winner"] == j) / total_weight,
        )
        for j in range(5)
    )
    # 两端浮点求和顺序可能略有差异，比较时收敛到 1e-9，避免并列判定分叉
    robust_index = max(range(5), key=lambda j: (round(ranges[j].saving_min, 9), -prices[j]))

    worst = min(scenarios, key=lambda sc: sc["savings"][robust_index])
    if only is None:
        best = worst["results"][robust_index]
        results_out = worst["results"]
    else:
        results_out = tuple(r for r in worst["results"] if r.plan and r.plan.count == only)
        if not results_out:
            raise ValueError(f"未知档位：{only}")
        best = results_out[0]

    return FlexAnalysis(
        days=n,
        month=month,
        candidate_days=w,
        arrangements=arrangements,
        classes=len(scenarios),
        ranges=ranges,
        robust_index=robust_index,
        best=best,
        results=results_out,
        days_calendar=worst["days"],
    )


def advice_note(summary: dict) -> str:
    """把口径与区间写进提醒列表，让 CLI、网页与 PDF 都有这段文字。"""
    f = summary
    return (
        f"日期未定：已在激活当月（{f['month']}）的 {f['candidateDays']} 个通勤工作日里"
        f"枚举 {f['arrangements']} 种排布（金额等价归为 {f['classes']} 类），"
        f"按「最坏情况下也最省」推荐 {f['robustLabel']}；"
        f"该档净省随调休落在哪几天在 {f['savingMin']:.2f} ~ {f['savingMax']:.2f} 元之间。"
        "确定具体日期后改用「不坐车日期」重算，可得到更贴近实际的结果。"
    )
