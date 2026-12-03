"""数据结构、套餐定义与可调参数。

所有票价、通勤模型、优惠口径都集中在 Config 里，改这里就能改测算结果。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Plan:
    """一档计次票套餐。"""

    count: int
    price: float

    @property
    def label(self) -> str:
        return f"{self.count}次/{self.price:.0f}元"

    @property
    def unit_price(self) -> float:
        """折合每次多少钱，用于判断单程票价是否值得买次卡。"""
        return self.price / self.count


# 2026-12-01 起执行的四档套餐，来源：申通地铁集团配套优惠措施公告
PLANS = (
    Plan(35, 190.0),
    Plan(45, 210.0),
    Plan(60, 270.0),
    Plan(90, 390.0),
)

# 「激活当日及之后 30 个自然日」= 激活日 + 30 天，共 31 天
VALIDITY_DAYS = 30

# 计次票 2026-11-26 开售，2026-12-01 起才开放使用/激活
SALE_START = date(2026, 11, 26)
USABLE_START = date(2026, 12, 1)

# 同一用户每自然年最多办理三次「已使用」退票
REFUND_QUOTA_PER_YEAR = 3


@dataclass(frozen=True)
class Config:
    """一次测算的全部输入参数。"""

    # 单程标准票价（元）。新票价：0-4km 3元，4-8 4元，8-12 5元，12-16 6元
    fare: float = 6.0

    # 通勤模型
    trips_per_day: int = 2          # 工作日每天几次
    weekend_trips: int = 0          # 周末每天几次
    holiday_trips: int = 0          # 法定假期每天几次
    first_day_trips: int | None = None  # 指定激活当天能坐几次；None = 按日历规则
    excluded: frozenset[date] = field(default_factory=frozenset)  # 请假/出差等不坐车的日期
    flex_days: int = 0             # 激活当月预计不坐车、但日期未定的工作日天数

    # 公交与公交→轨道联乘优惠
    bus_fare: float = 2.0           # 公交单程票价（元）
    bus_per_day: int = 0            # 每个有地铁出行的日子坐几次公交（默认不算公交）
    bus_discount: float = 1.0       # 联乘优惠：定值 1 元，地铁出站计费时减免
    bus_transfer: bool = True       # 公交与地铁是否在 120 分钟内构成联乘
    transfer_on_rest: bool = False  # 规则未明确的边界：次卡方案中普通票另付的行程是否仍享联乘

    # 结算口径
    refund: bool = True             # 是否按「会在有效期内手动退票」计算
    threshold: float = 90.0         # 满额优惠门槛：自然月累计满 90 元
    discount: float = 0.9           # 满额后的折扣

    # 满额优惠的自然月累计口径
    month_context: bool = True      # 是否延续「激活日所在月，月初至激活日前」的累计
    month_opening_spend: float | None = None  # 手动指定该累计额；None = 按通勤模型推算
    threshold_on_gross: bool = False  # 累计按标准票价（默认按实付票款，含联乘优惠后的扣款）


@dataclass(frozen=True)
class DayInfo:
    """有效期内的某一天。"""

    day: date
    trips: int
    kind: str       # workday / makeup / holiday / weekend / excluded
    first: bool = False


@dataclass(frozen=True)
class Result:
    """一个方案（含「不买」）的测算结果。"""

    plan: Plan | None
    capacity: int           # 窗口内总共需要乘车的次数
    used: int               # 这张卡实际能抵扣的次数
    card_pay: float         # 退票结算后，这张卡实际花了多少钱
    refund_amount: float    # 预计可退金额
    rest_pay: float         # 卡用完/不够用之后，其余行程按普通票付的钱
    total: float            # 本方案总支出
    baseline: float         # 完全不买卡时的普通票支出
    saving: float           # baseline - total，越大越省钱
    exhaust_day: date | None
    bus_cost: float = 0.0           # 窗口内公交票款，两种方案都要付
    transfer_saved: float = 0.0     # 不买卡时联乘优惠省下的金额
    opening_spent: float = 0.0      # 激活日所在月，月初至此前已累计的轨道交通票款
