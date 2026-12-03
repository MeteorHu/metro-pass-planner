"""节假日数据加载与 31 天通勤日历生成。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .model import VALIDITY_DAYS, Config, DayInfo

DATA_FILE = Path(__file__).with_name("holidays.json")

MARKS = {
    "workday": "W",
    "makeup": "M",
    "holiday": "H",
    "weekend": "E",
    "excluded": "X",
}


@dataclass(frozen=True)
class CalendarData:
    coverage_start: date
    coverage_end: date
    holidays: dict[date, str]
    makeup: frozenset[date]

    def covers(self, day: date) -> bool:
        return self.coverage_start <= day <= self.coverage_end


def load_data(path: Path = DATA_FILE) -> CalendarData:
    """读取节假日 JSON，把放假区间展开成逐日字典。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    holidays: dict[date, str] = {}
    for item in raw["holidays"]:
        start = date.fromisoformat(item["start"])
        end = date.fromisoformat(item["end"])
        day = start
        while day <= end:
            holidays[day] = item["name"]
            day += timedelta(days=1)
    return CalendarData(
        coverage_start=date.fromisoformat(raw["coverage_start"]),
        coverage_end=date.fromisoformat(raw["coverage_end"]),
        holidays=holidays,
        makeup=frozenset(date.fromisoformat(s) for s in raw["makeup_workdays"]),
    )


def end_date(start: date) -> date:
    """有效期截止日 = 激活日 + 30 个自然日。

    官方例：12月1日9点激活，可使用至12月31日当天运营结束。
    不按激活钟点顺延 30×24 小时。
    """
    return start + timedelta(days=VALIDITY_DAYS)


def _classify(day: date, cfg: Config, data: CalendarData) -> tuple[int, str]:
    if day in cfg.excluded:
        return 0, "excluded"
    if day in data.makeup:
        # 调休上班日：即使是周末也要通勤
        return cfg.trips_per_day, "makeup"
    if day in data.holidays:
        return cfg.holiday_trips, "holiday"
    if day.weekday() >= 5:
        return cfg.weekend_trips, "weekend"
    return cfg.trips_per_day, "workday"


def build_calendar(start: date, cfg: Config, data: CalendarData) -> list[DayInfo]:
    """生成从激活日起共 31 天的日历。"""
    days = []
    for offset in range(VALIDITY_DAYS + 1):
        day = start + timedelta(days=offset)
        trips, kind = _classify(day, cfg, data)
        first = offset == 0
        if first and cfg.first_day_trips is not None:
            # 晚上才激活、当天只来得及坐一趟的情况
            trips = cfg.first_day_trips
        days.append(DayInfo(day, trips, kind, first))
    return days


def month_prefix_days(start: date, cfg: Config, data: CalendarData) -> list[DayInfo]:
    """激活日所在自然月里，1 号 ~ 激活日前一天的日历。

    这些行程不在 31 天窗口内、不参与支出比较，但按官方「一个自然月内累计」
    的口径，它们已经推高了当月累计金额，会决定窗口内行程何时开始享 9 折。
    月中激活时必须带上这段，否则等于把激活日误当成月初。
    """
    days = []
    day = start.replace(day=1)
    while day < start:
        trips, kind = _classify(day, cfg, data)
        days.append(DayInfo(day, trips, kind, False))
        day += timedelta(days=1)
    return days


def flatten(days: list[DayInfo]) -> list[date]:
    """把日历按时间顺序展开成逐次乘车的日期列表。"""
    return [item.day for item in days for _ in range(item.trips)]


def bus_trip_days(days: list[DayInfo]) -> int:
    """窗口内有地铁出行的天数。公交按这些日子计，与当天坐几趟地铁无关。"""
    return sum(1 for item in days if item.trips > 0)


def flatten_transfers(days: list[DayInfo], cfg: Config) -> list[bool]:
    """逐次地铁行程是否可享「公交→轨道」联乘优惠。

    官方规则：地铁进站距前次公交刷卡在 120 分钟内，出站计费时减定值 1 元。
    模型假设每天前 bus_per_day 次地铁行程各配对一次前置公交
    （典型场景：早高峰公交换地铁，晚上没有公交）。
    --no-bus-transfer 表示公交与地铁不构成换乘，全部为 False。
    """
    flags: list[bool] = []
    for item in days:
        paired = min(cfg.bus_per_day, item.trips) if cfg.bus_transfer else 0
        flags.extend(index < paired for index in range(item.trips))
    return flags


def calendar_strip(days: list[DayInfo]) -> str:
    """31 个字符的日历条，F 表示激活首日。"""
    return "".join("F" if item.first else MARKS[item.kind] for item in days)
