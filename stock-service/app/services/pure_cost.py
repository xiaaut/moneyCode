"""纯买价（三账分家）核算。

口径来源（全部只读，不写 positions）：
    positions.cost_price      摊薄成本价（历史买卖摊薄后的账面价）
    positions.realized_profit 做T / 卖出已实现盈亏
    positions.dividend_amount 累计现金分红

四分类：
    场景1 无卖出无分红 → 隐藏副行
    场景2 只分红       → 纯本 = 摊薄成本额 + 分红额
    场景3 只卖出       → 纯本 = 摊薄成本额 + 卖出盈亏
    场景4 两者都有     → 有买卖流水走「移动平均」；无流水 pending 兜底（除息口径）

三账（非兜底态恒成立）：
    dividendAmount + sellPnl + holdingPnl === totalPnl
    holdingPnl = marketValue - pureCostAmount
    sellPnl    = totalPnl - dividendAmount - holdingPnl   （反推，杜绝小数尾差）
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Position, PositionCostTrade

# 金额比较容差：0.005 元的差异视为 0
EPS = 0.005


def _f(value: Any) -> float:
    return float(value or 0)


def _r2(value: float) -> float:
    return round(float(value or 0), 2)


def moving_average(trades: Iterable[PositionCostTrade]) -> tuple[float, int]:
    """按 (trade_date, id) 升序的移动平均。

    BUY：把「原持仓成本 + 本次成交额 + 手续费」并入均价后重算；
    SELL：只扣减股数，不改均价；股数归零时均价重置为 0。
    """
    qty = 0
    avg = Decimal("0")
    for t in trades:
        price = Decimal(str(t.price or 0))
        q = int(t.quantity or 0)
        fee = Decimal(str(t.fee or 0))
        if t.direction == "BUY":
            total_cost = avg * qty + price * q + fee
            qty += q
            avg = (total_cost / qty) if qty > 0 else Decimal("0")
        else:
            qty -= q
            if qty <= 0:
                qty = 0
                avg = Decimal("0")
    return float(avg), qty


def build_pure_cost(
    position: Position, trades: Iterable[PositionCostTrade] = ()
) -> dict[str, Any]:
    """单只持仓的 pureCost 只读对象。"""
    qty = int(position.shares or 0)
    market_value = _r2(_f(position.market_value))
    diluted_amount = _r2(_f(position.cost_price) * qty)
    dividend = _r2(_f(position.dividend_amount))
    realized = _r2(_f(position.realized_profit))
    total_pnl = _r2(_f(position.profit_amount))

    has_sell = abs(realized) > EPS
    has_dividend = abs(dividend) > EPS
    if not has_sell and not has_dividend:
        scenario = 1
    elif not has_sell:
        scenario = 2
    elif not has_dividend:
        scenario = 3
    else:
        scenario = 4

    trade_list = list(trades)
    source = "formula"
    is_fallback = False
    trade_balance: int | None = None
    pure_amount = diluted_amount
    # 场景 1 默认隐藏副行；只要有流水就强制展示
    show_sub_row = scenario != 1

    if trade_list:
        # 【流水优先】只要 position_cost_trades 有记录，无论 realized/dividend 是否为 0，
        # 一律走移动平均核算（source='trades'），流水清空后自然回退到下面的四分类。
        avg, trade_balance = moving_average(trade_list)
        source = "trades"
        pure_amount = _r2(avg * qty)
        show_sub_row = True
    elif scenario == 1:
        pure_amount = diluted_amount
    elif scenario == 2:
        pure_amount = _r2(diluted_amount + dividend)
    elif scenario == 3:
        pure_amount = _r2(diluted_amount + realized)
    else:  # 场景 4 且尚无流水：防呆兜底，绝不用「摊薄 + 卖出 + 分红」盲算
        source = "pending"
        is_fallback = True
        pure_amount = _r2(diluted_amount + realized)

    if qty <= 0:
        # 空仓（持仓 0）：不产生纯买价副行，也避免除零
        pure_amount = 0.0
        show_sub_row = False
    pure_price = round(pure_amount / qty, 4) if qty > 0 else 0.0

    holding_pnl = _r2(market_value - pure_amount) if qty > 0 else 0.0
    holding_pct = round(holding_pnl / pure_amount * 100, 2) if pure_amount else 0.0

    if is_fallback:
        # 兜底态不重复扣分红：卖出盈亏直接用库里的已实现盈亏，前端提示「待补流水」
        sell_pnl = realized
    else:
        sell_pnl = _r2(total_pnl - dividend - holding_pnl)

    qty_mismatch = (
        trade_balance is not None and trade_balance != qty
    )

    return {
        "scenario": scenario,
        "source": source,
        "showSubRow": show_sub_row,
        "isFallback": is_fallback,
        "pureCostPrice": pure_price,
        "pureCostAmount": pure_amount,
        "currentQuantity": qty,
        "tradeBalanceQty": trade_balance,
        "qtyMismatch": qty_mismatch,
        "holdingPnl": holding_pnl,
        "holdingPnlPct": holding_pct,
        "sellPnl": sell_pnl,
        "dividendAmount": dividend,
        "realizedPnl": realized,
        "totalPnl": total_pnl,
    }


async def build_pure_cost_map(
    session: AsyncSession, positions: list[Position]
) -> dict[str, dict[str, Any]]:
    """批量核算（一次查流水，避免 N+1）。"""
    codes = [p.code for p in positions if p.code]
    if not codes:
        return {}
    rows = (
        await session.scalars(
            select(PositionCostTrade)
            .where(PositionCostTrade.code.in_(codes))
            .order_by(
                PositionCostTrade.code,
                PositionCostTrade.trade_date,
                PositionCostTrade.id,
            )
        )
    ).all()
    by_code: dict[str, list[PositionCostTrade]] = defaultdict(list)
    for row in rows:
        by_code[row.code].append(row)
    return {p.code: build_pure_cost(p, by_code.get(p.code, [])) for p in positions if p.code}
