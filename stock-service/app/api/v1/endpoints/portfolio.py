"""持仓 / 自选股 / 清仓记录接口。

兼容口径（与前端原 vite 中间件完全一致）：
    GET  /api/portfolio           -> 纯数组
    POST /api/portfolio           -> 数组整体覆盖，返回 {"ok":true}
    GET  /api/watchlist           -> 纯数组
    POST /api/watchlist           -> 数组整体覆盖
    GET  /api/closed-positions    -> 纯数组
    POST /api/closed-positions    -> 数组整体覆盖

在此之上补充单条 REST 接口（新增/修改/清仓归档/删除），供后续前端逐步替换整数组写入。
"""

from __future__ import annotations

import asyncio
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.free_client import free_client
from app.adapters.ths_client import ThsUnavailableError, ths_client
from app.db.session import get_db
from app.models import Position, PositionCostTrade, TradeHistory, WatchlistItem
from app.schemas.common import OkResponse, fmt_num, fmt_pct, num_or_dash, parse_number
from app.services import onboarding
from app.services.cost_trade_import import parse_broker_text
from app.services.position_metrics import recalc_position_ratios
from app.services.pure_cost import build_pure_cost, build_pure_cost_map
from app.utils.industry import clean_industry_or_none
from app.schemas.portfolio import (
    ClosedPositionCreate,
    CostTradeImportIn,
    CostTradeIn,
    CostTradeOut,
    CostTradePatch,
    PositionIn,
    PositionOut,
    PositionPatch,
    TradeHistoryIn,
    TradeHistoryOut,
    WatchlistItemIn,
    WatchlistItemOut,
)

router = APIRouter(tags=["portfolio"])

DASH = "-"


# --------------------------------------------------------------------------- #
# 转换工具
# --------------------------------------------------------------------------- #
def _decimal(value: Any) -> Decimal | None:
    return parse_number(value)


def _float(value: Any, default: float = 0.0) -> float:
    number = parse_number(value)
    return float(number) if number is not None else default


def _position_to_out(position: Position, total_market_value: float) -> PositionOut:
    extra = position.extra or {}
    quantity = int(position.shares or 0)
    cost_price = float(position.cost_price or 0)
    current_price = float(position.current_price or 0)
    total_cost = round(cost_price * quantity, 2)
    market_value = round(current_price * quantity, 2)
    profit_amount = round(market_value - total_cost, 2)
    profit_ratio = (profit_amount / total_cost * 100) if total_cost > 0 else 0.0
    position_ratio = (market_value / total_market_value * 100) if total_market_value > 0 else 0.0

    return PositionOut(
        id=int(position.id),
        code=position.code,
        name=position.name,
        sector=position.sector,
        cost_price=round(cost_price, 3),
        quantity=quantity,
        # 现价保留 4 位（与库内 NUMERIC(14,4) 同精度）：ETF 常见 3 位小数（4.058），
        # 截成 2 位会让前端 marketValue = 4.06 × 4000 多算 8 元，与后端对不上。
        current_price=round(current_price, 4),
        total_cost=total_cost,
        market_value=market_value,
        profit_amount=profit_amount,
        profit_ratio=f"{profit_ratio:.2f}%",
        position_ratio=f"{position_ratio:.2f}%",
        realized_profit=round(float(position.realized_profit or 0), 2),
        dividend_amount=round(float(position.dividend_amount or 0), 2),
        pb=_float_or_none(extra.get("pb")),
        pe=_float_or_none(extra.get("pe")),
        roe=fmt_pct(extra.get("roe")) if extra.get("roe") is not None else DASH,
        avg_pe=num_or_dash(extra.get("avg_pe")),
        eps=num_or_dash(extra.get("eps")),
        eps3y=num_or_dash(extra.get("eps_3y")),
        g=fmt_pct(extra.get("g")) if extra.get("g") is not None else DASH,
        # 前端原格式：peg 是字符串（(pe/g).toFixed(2)），avgPe/eps/eps3y 是数字或 "-"
        peg=fmt_num(extra.get("peg")) if extra.get("peg") is not None else DASH,
        expected_return=(
            fmt_pct(extra.get("expected_return")) if extra.get("expected_return") is not None else DASH
        ),
        updated_at=position.updated_at.isoformat() if position.updated_at else None,
    )


def _float_or_none(value: Any) -> float | None:
    number = parse_number(value)
    return round(float(number), 2) if number is not None else None


# 「已落袋」两列：COALESCE 写入 —— 前端未带字段（None）时保留库中原值，显式 0 才清零。
_LANDED_COLUMNS = ("realized_profit", "dividend_amount")

# 整表覆盖时「前端不带有效值就保留库中原值」的列。
# sector 也在此列：占位符 '-' 会被清洗成 None，若直接写 excluded 会把库里已有的真实板块清空。
_COALESCE_COLUMNS = (*_LANDED_COLUMNS, "sector")


def _conflict_set_map(
    statement: Any, table: Any, *, touch_updated_at: bool = False
) -> dict[str, Any]:
    """构造 ON CONFLICT DO UPDATE 的 set_ 映射。

    排除 id/code/created_at/updated_at，外加 **position_ratio**：
    该列是派生值，`_position_row()` 从不产出，若留在这里会写成
    `excluded.position_ratio`（INSERT 列表没有该列 → 默认值 NULL），
    导致每次整表保存都把全表仓位占比清空。统一由 `recalc_position_ratios()` 在
    upsert 之后按市值口径重算。
    """
    skip = {"id", "code", "created_at", "updated_at", "position_ratio"}
    names = [c.name for c in table.columns if c.name not in skip]
    set_map: dict[str, Any] = {
        name: (
            func.coalesce(statement.excluded[name], table.c[name])
            if name in _COALESCE_COLUMNS
            else statement.excluded[name]
        )
        for name in names
    }
    if touch_updated_at:
        # 用户主动「新增/修改持仓」：显式刷新 updated_at（隔离铁律的另一半）
        set_map["updated_at"] = func.now()
    return set_map


def _position_row(payload: PositionIn) -> dict[str, Any]:
    code = str(payload.code or "").strip()
    if not code:
        raise ValueError("持仓缺少 code")
    name = (payload.name or "").strip() or code
    shares = int(_float(payload.quantity))
    cost_price = _decimal(payload.cost_price)
    current_price = _decimal(payload.current_price)
    total_cost = float(cost_price or 0) * shares
    market_value = float(current_price or 0) * shares
    profit_amount = market_value - total_cost
    return {
        "code": code,
        "name": name,
        "sector": clean_industry_or_none(payload.sector),
        "shares": shares,
        "cost_price": cost_price,
        "current_price": current_price,
        "market_value": Decimal(str(round(market_value, 2))),
        "profit_amount": Decimal(str(round(profit_amount, 2))),
        "profit_ratio": (
            Decimal(str(round(profit_amount / total_cost * 100, 4))) if total_cost > 0 else None
        ),
        # None 表示前端未提供 → upsert 时用 COALESCE 保留库中原值（不被整数组覆盖清零）
        "realized_profit": _decimal(payload.realized_profit),
        "dividend_amount": _decimal(payload.dividend_amount),
        "extra": {
            "pb": _float_or_none(payload.pb),
            "pe": _float_or_none(payload.pe),
            "roe": _float_or_none(payload.roe),
            "avg_pe": _float_or_none(payload.avg_pe),
            "eps": _float_or_none(payload.eps),
            "eps_3y": _float_or_none(payload.eps3y),
            "g": _float_or_none(payload.g),
            "peg": _float_or_none(payload.peg),
            "expected_return": _float_or_none(payload.expected_return),
        },
    }


def _watchlist_to_out(item: WatchlistItem) -> WatchlistItemOut:
    return WatchlistItemOut(
        id=int(item.id),
        stock_code=item.stock_code,
        stock_name=item.stock_name,
        created_at=item.created_at.isoformat() if item.created_at else None,
        current_eps=num_or_dash(item.current_eps),
        target_eps=num_or_dash(item.target_eps),
        current_pe=num_or_dash(item.current_pe),
        historical_avg_pe=num_or_dash(item.historical_avg_pe),
        mean_pe=num_or_dash(item.mean_pe),
        hold_years=item.hold_years,
        g_percent=num_or_dash(item.g_percent),
        peg=num_or_dash(item.peg),
        annualized_return_percent=num_or_dash(item.annualized_return_percent),
        pass_count=item.pass_count,
        total_conditions=item.total_conditions,
        all_passed=bool(item.all_passed),
        details=item.details or [],
    )


def _trade_to_out(row: TradeHistory) -> TradeHistoryOut:
    return TradeHistoryOut(
        id=int(row.id),
        code=row.code,
        name=row.name,
        quantity=row.quantity,
        buy_price=_float_or_none(row.buy_price),
        sell_price=_float_or_none(row.sell_price),
        fee=_float_or_none(row.fee),
        buy_date=row.buy_date.isoformat() if row.buy_date else None,
        sell_date=row.sell_date.isoformat() if row.sell_date else None,
        profit_amount=_float_or_none(row.profit_amount),
        profit_ratio=_float_or_none(row.profit_ratio),
        hold_days=row.hold_days,
        note=row.note,
        created_at=row.created_at.isoformat() if row.created_at else None,
    )


def _parse_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    for parser in (
        datetime.fromisoformat,
        lambda t: datetime.strptime(t, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc),
        lambda t: datetime.strptime(t, "%Y-%m-%d").replace(tzinfo=timezone.utc),
    ):
        try:
            parsed = parser(text)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except (ValueError, TypeError):
            continue
    return None


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if not value:
        return None
    text = str(value).strip()[:10].replace("/", "-")
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# 持仓
# --------------------------------------------------------------------------- #
@router.get("/portfolio", response_model=list[PositionOut], summary="持仓列表")
async def list_positions(db: AsyncSession = Depends(get_db)) -> list[PositionOut]:
    rows = (await db.scalars(select(Position).order_by(Position.id))).all()
    # 分母与逐只 market_value 同口径（都先 ROUND 到分再加总），
    # 保证 Σposition_ratio 精确等于 100%，且与前端 Σrow.marketValue 完全一致。
    total_market_value = sum(
        round(float(row.current_price or 0) * int(row.shares or 0), 2) for row in rows
    )
    # 纯买价：一次查流水批量核算，作为只读附加字段挂在每行（旧前端忽略即可）
    pure_map = await build_pure_cost_map(db, list(rows))
    result: list[PositionOut] = []
    for row in rows:
        item = _position_to_out(row, total_market_value)
        item.pure_cost = pure_map.get(row.code)
        result.append(item)
    return result


@router.post("/portfolio", response_model=OkResponse, summary="整数组覆盖持仓")
async def replace_positions(
    payload: list[PositionIn],
    force: bool = Query(False, description="跳过防误删熔断（确认要批量清理时传 true）"),
    db: AsyncSession = Depends(get_db),
) -> OkResponse:
    """前端 Positions.vue 的「整表保存」入口：按 code 覆盖并删除未提交的行。

    ⚠️ 全量覆盖语义（`DELETE WHERE code NOT IN (...)`），误传局部数组会删掉其他持仓。
    为此加熔断：库存 >3 条且本次 <=1 条、或比库存骤减超过 50%，直接 400 拒绝，
    提示改用 `PATCH /api/portfolio/{code}`。确认要批量清理时加 `?force=true`。
    """
    existing = int(await db.scalar(select(func.count()).select_from(Position)) or 0)
    submitted = len(payload)
    shrunk_too_much = submitted < existing * 0.5
    if not force and existing > 3 and (submitted <= 1 or shrunk_too_much):
        raise HTTPException(
            status_code=400,
            detail=(
                f"拒绝执行：库内现有 {existing} 条持仓，本次仅提交 {submitted} 条"
                f"（全量覆盖会删除未提交的 {existing - submitted} 条）。"
                "单只股票修改请改用 PATCH /api/portfolio/{code}；"
                "确需批量清理请加 ?force=true 重试。"
            ),
        )

    merged: dict[str, dict[str, Any]] = {}
    for item in payload:
        try:
            row = _position_row(item)
        except ValueError:
            continue
        merged[row["code"]] = row

    if not merged:
        await db.execute(delete(Position))
        await db.commit()
        return OkResponse(message="持仓已清空")

    rows = list(merged.values())
    codes = list(merged.keys())

    await db.execute(delete(Position).where(Position.code.notin_(codes)))

    table = Position.__table__
    statement = pg_insert(table).values(rows)
    # 整数组覆盖仅同步行情/衍生字段，严禁刷新 updated_at（隔离铁律：
    # 前端「刷新现价/ROE」走此接口回写，绝不能污染「最近整理时间」）。
    statement = statement.on_conflict_do_update(
        index_elements=["code"],
        set_=_conflict_set_map(statement, table),
    )
    await db.execute(statement)
    # 整表覆盖后必须重算仓位占比：position_ratio 是派生列，不在 upsert 的 SET 里
    # （否则新插入行为 NULL、已有行停在旧值），这里复用 PATCH 的同一套市值口径。
    await recalc_position_ratios(db)
    await db.commit()

    # 同步股票主数据，保证筛选页能搜到持仓标的（含 ETF）
    await _sync_stocks_from_positions(db, rows)
    return OkResponse(message=f"已保存 {len(rows)} 条持仓")


@router.post(
    "/portfolio/positions", response_model=PositionOut, status_code=status.HTTP_201_CREATED,
    summary="新增/修改单条持仓",
)
async def upsert_position(
    payload: PositionIn, db: AsyncSession = Depends(get_db)
) -> PositionOut:
    try:
        row = _position_row(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    table = Position.__table__
    statement = pg_insert(table).values(row)
    # 用户主动「新增/修改持仓」：显式刷新 updated_at 为当前时间（隔离铁律的另一半）
    statement = statement.on_conflict_do_update(
        index_elements=["code"],
        set_=_conflict_set_map(statement, table, touch_updated_at=True),
    )
    await db.execute(statement)
    # 新增/改单会改变总市值，仓位占比需全表重算（同一套口径，见 position_metrics）
    await recalc_position_ratios(db)
    await db.commit()

    saved = await db.scalar(select(Position).where(Position.code == row["code"]))
    if saved is None:
        raise HTTPException(status_code=500, detail="持仓写入失败")
    total = sum(
        round(float(r.current_price or 0) * int(r.shares or 0), 2)
        for r in (await db.scalars(select(Position))).all()
    )
    await _sync_stocks_from_positions(db, [row])
    # 新股票自动入驻：异步拉日线 + 财报体检，不阻塞响应
    asyncio.create_task(onboarding.auto_onboard_stock(row["code"]))
    return _position_to_out(saved, float(total or 0))


@router.put("/portfolio/positions/{code}", response_model=PositionOut, summary="按代码修改持仓")
async def update_position(
    code: str, payload: PositionIn, db: AsyncSession = Depends(get_db)
) -> PositionOut:
    payload.code = code
    return await upsert_position(payload, db)


# PATCH 只认 ORM 字段名 → extra(jsonb) 内键名的映射
_EXTRA_FIELDS: dict[str, str] = {
    "pb": "pb",
    "pe": "pe",
    "roe": "roe",
    "avg_pe": "avg_pe",
    "eps": "eps",
    "eps3y": "eps_3y",
    "g": "g",
    "peg": "peg",
    "expected_return": "expected_return",
}


@router.patch(
    "/portfolio/{code}", response_model=PositionOut,
    summary="按代码局部更新持仓（只改单行，永不删除）",
)
async def patch_position(
    code: str, payload: PositionPatch, db: AsyncSession = Depends(get_db)
) -> PositionOut:
    """精准更新单只持仓的「本次提交」字段，未提交字段保持原值。

    与 `POST /api/portfolio`（全量覆盖 + DELETE 未提交行）彻底解耦：
    这里只有 `UPDATE positions WHERE code = :code`，不可能波及其他持仓。
    改完自动重算该行市值/盈亏/盈亏率，并刷新全表仓位占比（派生快照，不动别人 updated_at）。
    """
    pure = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
    if len(pure) != 6:
        raise HTTPException(status_code=400, detail="无效的股票代码")

    position = await db.scalar(select(Position).where(Position.code == pure))
    if position is None:
        raise HTTPException(
            status_code=404, detail=f"持仓不存在：{pure}（本接口只更新，不会新增或删除）"
        )

    data = payload.model_dump(exclude_unset=True)
    if not data:
        raise HTTPException(status_code=400, detail="未提交任何可更新字段")

    if isinstance(data.get("name"), str) and data["name"].strip():
        position.name = data["name"].strip()
    if "sector" in data:
        position.sector = clean_industry_or_none(data["sector"])
    if data.get("quantity") is not None:
        position.shares = int(_float(data["quantity"]))
    for field in ("cost_price", "current_price"):
        if data.get(field) is not None:
            value = _decimal(data[field])
            if value is not None:
                setattr(position, field, value)
    # 已落袋两列：显式传 0 即清零，传 '-'/空视为未修改
    for field in _LANDED_COLUMNS:
        if data.get(field) is not None:
            value = _decimal(data[field])
            if value is not None:
                setattr(position, field, value)

    extra_keys = [f for f in _EXTRA_FIELDS if f in data]
    if extra_keys:
        extra = dict(position.extra or {})
        for field in extra_keys:
            extra[_EXTRA_FIELDS[field]] = _float_or_none(data[field])
        position.extra = extra

    # 该行快照重算（口径与 _position_to_out / daily_sync 完全一致）
    quantity = int(position.shares or 0)
    cost_price = float(position.cost_price or 0)
    current_price = float(position.current_price or 0)
    total_cost = cost_price * quantity
    market_value = current_price * quantity
    profit_amount = market_value - total_cost
    position.market_value = Decimal(str(round(market_value, 2)))
    position.profit_amount = Decimal(str(round(profit_amount, 2)))
    position.profit_ratio = (
        Decimal(str(round(profit_amount / total_cost * 100, 4))) if total_cost > 0 else None
    )
    # 用户主动修改 → 刷新「最近整理时间」（后台刷新现价不走这里）
    position.updated_at = datetime.now(timezone.utc)
    await db.flush()

    # 仓位占比是全表派生值：批量重算（与其他写入口共用同一套口径），不触碰其他行 updated_at
    await recalc_position_ratios(db)
    total = sum(
        round(float(r.current_price or 0) * int(r.shares or 0), 2)
        for r in (await db.scalars(select(Position))).all()
    )
    await db.commit()
    await db.refresh(position)

    # 与 GET /api/portfolio 保持同一结构：单条更新也要回传最新 pureCost，
    # 否则前端用响应体整行替换后会丢掉副行（历史 Bug：改完成本/股数副行消失）。
    out = _position_to_out(position, total)
    trades = await _cost_trades_of(db, pure)
    out.pure_cost = build_pure_cost(position, trades)
    return out


# --------------------------------------------------------------------------- #
# 分红除权成本试算
# --------------------------------------------------------------------------- #
def _infer_report_label(ex_date: date | None) -> str:
    """除息日反推报告期（同花顺除复权接口不返回报告期，仅 ex_date）。

    惯例：5-7 月除息 -> 上一年年报；8-10 月 -> 当年中报；11-12 月 -> 当年三季报。
    """
    if not ex_date:
        return ""
    year, month = ex_date.year, ex_date.month
    if 5 <= month <= 7:
        return f"{year - 1}年报"
    if 8 <= month <= 10:
        return f"{year}中报"
    if 11 <= month <= 12:
        return f"{year}三季报"
    return f"{year - 1}三季报"


@router.get(
    "/portfolio/positions/{code}/dividend-preview", summary="单股分红除权成本试算",
)
async def dividend_preview(
    code: str,
    current_cost: float | None = Query(None, description="当前成本价，缺省读持仓表"),
    current_shares: int | None = Query(None, description="当前股数，缺省读持仓表"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """查询最近 1~2 年分红送转，按除权除息公式给出建议新成本/新股数。

    主通道同花顺 adjustment-factors，失败降级东财 RPT_SHAREBONUS_DET。
    """
    pure = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
    if len(pure) != 6:
        raise HTTPException(status_code=400, detail="无效的股票代码")

    # 当前成本/股数：优先用入参，缺省读持仓表
    position = await db.scalar(select(Position).where(Position.code == pure))
    cost = float(current_cost) if current_cost is not None else (
        float(position.cost_price) if position and position.cost_price is not None else 0.0
    )
    shares = int(current_shares) if current_shares is not None else (
        int(position.shares) if position else 0
    )

    # 近 2 年时间窗
    today = date.today()
    from_date = (today - timedelta(days=730)).isoformat()

    event: dict[str, Any] | None = None
    source = "ths"
    # 1) 主通道：同花顺除复权事件流（最新一条）
    try:
        events = await ths_client.get_adjustment_factors(pure, from_date=from_date)
        if events:
            first = events[0]
            ex_date = first.get("ex_date")
            event = {
                "report_label": _infer_report_label(ex_date),
                "ex_date": ex_date,
                "cash_div_per_share": first.get("cash_div_per_share") or 0.0,
                "bonus_share_ratio": first.get("bonus_share_ratio") or 0.0,
                "progress": "",
            }
    except (ThsUnavailableError, Exception) as exc:  # noqa: BLE001
        event = None

    # 2) 备用通道：东财分红配送（含精确报告期）
    if not event:
        source = "free_fallback"
        preview = await free_client.get_dividend_preview(pure)
        if preview:
            event = preview

    if not event:
        return {
            "code": pure,
            "found": False,
            "message": "近 2 年未查到分红送转记录",
            "current_cost": round(cost, 3),
            "current_shares": shares,
        }

    cash_div = float(event.get("cash_div_per_share") or 0.0)
    bonus_ratio = float(event.get("bonus_share_ratio") or 0.0)
    # 除权除息后理论成本 = (当前成本 - 每股派息) / (1 + 送转比例)
    new_cost = round((cost - cash_div) / (1 + bonus_ratio), 3) if (1 + bonus_ratio) > 0 else cost
    new_shares = int(shares * (1 + bonus_ratio))

    ex_date = event.get("ex_date")
    ex_date_str = ex_date.isoformat() if isinstance(ex_date, date) else str(ex_date or "")
    per10 = cash_div * 10
    report_label = event.get("report_label") or ""

    # 摘要：如 "2025年报 10派9.00元 (除息日 2026-06-05)"
    parts = [report_label] if report_label else []
    if per10 > 0:
        parts.append(f"10派{per10:.2f}元")
    if bonus_ratio > 0:
        parts.append(f"10送{bonus_ratio * 10:g}股")
    if ex_date_str:
        parts.append(f"除息日 {ex_date_str}")
    summary = " ".join(parts)

    return {
        "code": pure,
        "found": True,
        "source": source,
        "report_label": report_label,
        "ex_date": ex_date_str,
        "cash_div_per_share": round(cash_div, 4),
        "bonus_share_ratio": round(bonus_ratio, 4),
        "progress": event.get("progress") or "",
        "summary": summary,
        "current_cost": round(cost, 3),
        "current_shares": shares,
        "new_cost": new_cost,
        "new_shares": new_shares,
        "cost_delta": round(new_cost - cost, 3),
    }


@router.delete(
    "/portfolio/{code}", response_model=OkResponse, summary="删除持仓（可同时归档到清仓记录）"
)
async def delete_position(
    code: str,
    archive: bool = Query(True, description="是否写入 trade_history 清仓记录"),
    sell_price: float | None = Query(None, description="清仓价，默认用最新价"),
    fee: float = Query(0, description="手续费"),
    sell_date: date | None = Query(None, description="清仓日期，默认今天"),
    note: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> OkResponse:
    position = await db.scalar(select(Position).where(Position.code == code))
    if position is None:
        raise HTTPException(status_code=404, detail=f"持仓不存在：{code}")

    archived_id: int | None = None
    if archive:
        quantity = int(position.shares or 0)
        buy_price = float(position.cost_price or 0)
        exit_price = float(sell_price if sell_price is not None else (position.current_price or 0))
        exit_fee = float(fee or 0)
        profit = (exit_price - buy_price) * quantity - exit_fee
        cost_basis = buy_price * quantity
        trade = TradeHistory(
            code=position.code,
            name=position.name,
            quantity=quantity,
            buy_price=Decimal(str(round(buy_price, 4))),
            sell_price=Decimal(str(round(exit_price, 4))),
            fee=Decimal(str(round(exit_fee, 2))),
            sell_date=sell_date or date.today(),
            hold_days=None,
            profit_amount=Decimal(str(round(profit, 2))),
            profit_ratio=Decimal(str(round(profit / cost_basis * 100, 4))) if cost_basis else None,
            note=note or f"由持仓 {position.code} 清仓归档",
        )
        db.add(trade)
        await db.flush()
        archived_id = int(trade.id)

    await db.delete(position)
    await db.commit()
    return OkResponse(
        message=f"已删除持仓 {code}" + (f"，并归档为清仓记录 #{archived_id}" if archived_id else "")
    )


_FUND_CODE_PREFIXES = ("51", "15", "56", "58")


def _is_fund_code(code: str) -> bool:
    """ETF/LOF 代码段（51/15/56/58 开头）。"""
    return str(code or "")[:2] in _FUND_CODE_PREFIXES


async def _sync_stocks_from_positions(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """把持仓的行业/估值指标补进 stocks。

    注意：行业字段对 **ETF 一律不回写** —— 持仓里的「宽基ETF / 黄金 / 白酒」是组合口径的
    自定义板块，写进 stocks.industry 会污染全市场行业筛选。
    """
    from app.models import Stock

    values = []
    for row in rows:
        extra = row.get("extra") or {}
        values.append(
            {
                "code": row["code"],
                "name": row["name"],
                "industry": (
                    None if _is_fund_code(row["code"]) else clean_industry_or_none(row.get("sector"))
                ),
                "pe_ttm": extra.get("pe"),
                "pb": extra.get("pb"),
                "roe": extra.get("roe"),
                "eps_current": extra.get("eps"),
                "eps_forecast": extra.get("eps_3y"),
                "price": row.get("current_price"),
            }
        )
    if not values:
        return

    table = Stock.__table__
    statement = pg_insert(table).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=["code"],
        set_={
            "name": func.coalesce(statement.excluded.name, table.c.name),
            "industry": func.coalesce(statement.excluded.industry, table.c.industry),
            "pe_ttm": func.coalesce(statement.excluded.pe_ttm, table.c.pe_ttm),
            "pb": func.coalesce(statement.excluded.pb, table.c.pb),
            "roe": func.coalesce(statement.excluded.roe, table.c.roe),
            "eps_current": func.coalesce(statement.excluded.eps_current, table.c.eps_current),
            "eps_forecast": func.coalesce(statement.excluded.eps_forecast, table.c.eps_forecast),
            "price": func.coalesce(statement.excluded.price, table.c.price),
            "updated_at": func.now(),
        },
    )
    await db.execute(statement)
    await db.commit()


# --------------------------------------------------------------------------- #
# 自选股
# --------------------------------------------------------------------------- #
@router.get("/watchlist", response_model=list[WatchlistItemOut], summary="观察列表")
async def list_watchlist(db: AsyncSession = Depends(get_db)) -> list[WatchlistItemOut]:
    rows = (
        await db.scalars(select(WatchlistItem).order_by(WatchlistItem.created_at.desc()))
    ).all()
    return [_watchlist_to_out(row) for row in rows]


@router.post("/watchlist", response_model=OkResponse, summary="整数组覆盖观察列表")
async def replace_watchlist(
    payload: list[WatchlistItemIn], db: AsyncSession = Depends(get_db)
) -> OkResponse:
    await db.execute(delete(WatchlistItem))

    values: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in payload:
        code = "".join(ch for ch in str(item.stock_code or "") if ch.isdigit())[-6:]
        if not code:
            continue
        item_id = int(item.id) if item.id is not None else int(time.time() * 1000)
        if item_id in seen:
            continue
        seen.add(item_id)
        values.append(
            {
                "id": item_id,
                "stock_code": code,
                "stock_name": item.stock_name,
                "current_eps": _decimal(item.current_eps),
                "target_eps": _decimal(item.target_eps),
                "current_pe": _decimal(item.current_pe),
                "historical_avg_pe": _decimal(item.historical_avg_pe),
                "mean_pe": _decimal(item.mean_pe),
                "hold_years": int(_float(item.hold_years)) if item.hold_years is not None else None,
                "g_percent": _decimal(item.g_percent),
                "peg": _decimal(item.peg),
                "annualized_return_percent": _decimal(item.annualized_return_percent),
                "pass_count": int(_float(item.pass_count)) if item.pass_count is not None else None,
                "total_conditions": (
                    int(_float(item.total_conditions)) if item.total_conditions is not None else None
                ),
                "all_passed": bool(item.all_passed),
                "details": item.details or [],
                "created_at": _parse_datetime(item.created_at) or datetime.now(timezone.utc),
            }
        )

    if values:
        await db.execute(pg_insert(WatchlistItem.__table__).values(values))
    await db.commit()
    return OkResponse(message=f"已保存 {len(values)} 条观察项")


@router.post(
    "/watchlist/items", response_model=WatchlistItemOut, status_code=status.HTTP_201_CREATED,
    summary="新增单条观察项",
)
async def add_watchlist_item(
    payload: WatchlistItemIn, db: AsyncSession = Depends(get_db)
) -> WatchlistItemOut:
    code = "".join(ch for ch in str(payload.stock_code or "") if ch.isdigit())[-6:]
    if not code:
        raise HTTPException(status_code=400, detail="stockCode 必须是 6 位股票代码")

    item = WatchlistItem(
        id=int(payload.id) if payload.id is not None else int(time.time() * 1000),
        stock_code=code,
        stock_name=payload.stock_name,
        current_eps=_decimal(payload.current_eps),
        target_eps=_decimal(payload.target_eps),
        current_pe=_decimal(payload.current_pe),
        historical_avg_pe=_decimal(payload.historical_avg_pe),
        mean_pe=_decimal(payload.mean_pe),
        hold_years=int(_float(payload.hold_years)) if payload.hold_years is not None else None,
        g_percent=_decimal(payload.g_percent),
        peg=_decimal(payload.peg),
        annualized_return_percent=_decimal(payload.annualized_return_percent),
        pass_count=int(_float(payload.pass_count)) if payload.pass_count is not None else None,
        total_conditions=(
            int(_float(payload.total_conditions)) if payload.total_conditions is not None else None
        ),
        all_passed=bool(payload.all_passed),
        details=payload.details or [],
        created_at=_parse_datetime(payload.created_at) or datetime.now(timezone.utc),
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)
    # 新自选股自动入驻：异步拉日线 + 财报体检
    asyncio.create_task(onboarding.auto_onboard_stock(code))
    return _watchlist_to_out(item)


@router.delete("/watchlist/{item_id}", response_model=OkResponse, summary="删除观察项")
async def delete_watchlist_item(item_id: int, db: AsyncSession = Depends(get_db)) -> OkResponse:
    item = await db.scalar(select(WatchlistItem).where(WatchlistItem.id == item_id))
    if item is None:
        raise HTTPException(status_code=404, detail=f"观察项不存在：{item_id}")
    await db.delete(item)
    await db.commit()
    return OkResponse(message=f"已删除观察项 {item_id}")


# --------------------------------------------------------------------------- #
# 清仓记录
# --------------------------------------------------------------------------- #
@router.get("/closed-positions", response_model=list[TradeHistoryOut], summary="清仓记录列表")
async def list_closed_positions(db: AsyncSession = Depends(get_db)) -> list[TradeHistoryOut]:
    rows = (
        await db.scalars(
            select(TradeHistory).order_by(
                TradeHistory.sell_date.desc().nullslast(), TradeHistory.id.desc()
            )
        )
    ).all()
    return [_trade_to_out(row) for row in rows]


@router.post("/closed-positions", response_model=OkResponse, summary="整数组覆盖清仓记录")
async def replace_closed_positions(
    payload: list[TradeHistoryIn], db: AsyncSession = Depends(get_db)
) -> OkResponse:
    await db.execute(delete(TradeHistory))

    values: list[dict[str, Any]] = []
    for item in payload:
        code = str(item.code or "").strip()
        if not code:
            continue
        buy_date = _parse_date(item.buy_date)
        sell_date = _parse_date(item.sell_date)
        quantity = int(_float(item.quantity)) if item.quantity is not None else None
        buy_price = _decimal(item.buy_price)
        profit = _decimal(item.resolved_profit())
        profit_ratio = _decimal(item.profit_ratio)
        hold_days = int(_float(item.hold_days)) if item.hold_days is not None else None

        # 前端未传时服务端兜底推导，保证统计口径一致
        if hold_days is None and buy_date and sell_date:
            hold_days = (sell_date - buy_date).days
        if profit_ratio is None and profit is not None and buy_price and quantity:
            cost_basis = float(buy_price) * quantity
            if cost_basis:
                profit_ratio = Decimal(str(round(float(profit) / cost_basis * 100, 4)))

        values.append(
            {
                "id": int(item.id) if item.id is not None else None,
                "code": code,
                "name": (item.name or code).strip(),
                "quantity": quantity,
                "buy_price": buy_price,
                "sell_price": _decimal(item.sell_price),
                "fee": _decimal(item.fee) or Decimal("0"),
                "buy_date": buy_date,
                "sell_date": sell_date,
                "hold_days": hold_days,
                "profit_amount": profit,
                "profit_ratio": profit_ratio,
                "note": item.note,
                "source_key": None,
            }
        )

    # id 为空的行交给序列号；显式 id 与序列号共存不冲突（前端用毫秒时间戳）
    explicit = [row for row in values if row["id"] is not None]
    auto = [{k: v for k, v in row.items() if k != "id"} for row in values if row["id"] is None]

    if explicit:
        await db.execute(pg_insert(TradeHistory.__table__).values(explicit))
    if auto:
        await db.execute(pg_insert(TradeHistory.__table__).values(auto))
    await db.commit()
    return OkResponse(message=f"已保存 {len(values)} 条清仓记录")


# --------------------------------------------------------------------------- #
# 纯买价：买卖流水（position_cost_trades）
#   仅服务「持仓纯买价预览」页；旧 Positions.vue 不调用，接口与数据均向后兼容。
# --------------------------------------------------------------------------- #
_COST_DIRECTIONS = {"BUY", "SELL"}


def _cost_trade_out(row: PositionCostTrade) -> CostTradeOut:
    return CostTradeOut(
        id=row.id,
        code=row.code,
        trade_date=row.trade_date,
        direction=row.direction,
        price=round(float(row.price or 0), 4),
        quantity=int(row.quantity or 0),
        fee=round(float(row.fee or 0), 2),
    )


async def _require_position(db: AsyncSession, code: str) -> Position:
    position = await db.scalar(select(Position).where(Position.code == code))
    if position is None:
        raise HTTPException(status_code=404, detail=f"持仓 {code} 不存在")
    return position


async def _cost_trades_of(db: AsyncSession, code: str) -> list[PositionCostTrade]:
    return list(
        (
            await db.scalars(
                select(PositionCostTrade)
                .where(PositionCostTrade.code == code)
                .order_by(PositionCostTrade.trade_date, PositionCostTrade.id)
            )
        ).all()
    )


async def _cost_payload(db: AsyncSession, code: str) -> dict[str, Any]:
    position = await _require_position(db, code)
    rows = await _cost_trades_of(db, code)
    return {
        "code": code,
        "name": position.name,
        "trades": [_cost_trade_out(r).model_dump(by_alias=True) for r in rows],
        "pureCost": build_pure_cost(position, rows),
    }


@router.get("/portfolio/{code}/cost-trades", summary="买卖流水 + 实时纯买价核算")
async def list_cost_trades(code: str, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    return await _cost_payload(db, code)


@router.post("/portfolio/{code}/cost-trades", summary="新增买卖流水")
async def create_cost_trade(
    code: str, payload: CostTradeIn, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    await _require_position(db, code)
    direction = payload.direction.upper()
    if direction not in _COST_DIRECTIONS:
        raise HTTPException(status_code=400, detail="direction 只能是 BUY 或 SELL")
    if payload.price <= 0 or payload.quantity <= 0:
        raise HTTPException(status_code=400, detail="成交价与股数必须大于 0")
    row = PositionCostTrade(
        code=code,
        trade_date=payload.trade_date,
        direction=direction,
        price=Decimal(str(payload.price)),
        quantity=int(payload.quantity),
        fee=Decimal(str(payload.fee or 0)),
    )
    db.add(row)
    await db.commit()
    return await _cost_payload(db, code)


@router.patch("/portfolio/{code}/cost-trades/{trade_id}", summary="编辑买卖流水")
async def update_cost_trade(
    code: str, trade_id: int, payload: CostTradePatch, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    row = await db.scalar(
        select(PositionCostTrade).where(
            PositionCostTrade.id == trade_id, PositionCostTrade.code == code
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="流水不存在")
    data = payload.model_dump(exclude_unset=True)
    if "direction" in data and data["direction"]:
        direction = str(data["direction"]).upper()
        if direction not in _COST_DIRECTIONS:
            raise HTTPException(status_code=400, detail="direction 只能是 BUY 或 SELL")
        row.direction = direction
    if data.get("trade_date"):
        row.trade_date = data["trade_date"]
    if data.get("price") is not None:
        if data["price"] <= 0:
            raise HTTPException(status_code=400, detail="成交价必须大于 0")
        row.price = Decimal(str(data["price"]))
    if data.get("quantity") is not None:
        if data["quantity"] <= 0:
            raise HTTPException(status_code=400, detail="股数必须大于 0")
        row.quantity = int(data["quantity"])
    if data.get("fee") is not None:
        row.fee = Decimal(str(data["fee"]))
    await db.commit()
    return await _cost_payload(db, code)


@router.delete("/portfolio/{code}/cost-trades/{trade_id}", summary="删除买卖流水")
async def delete_cost_trade(
    code: str, trade_id: int, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    row = await db.scalar(
        select(PositionCostTrade).where(
            PositionCostTrade.id == trade_id, PositionCostTrade.code == code
        )
    )
    if row is None:
        raise HTTPException(status_code=404, detail="流水不存在")
    await db.delete(row)
    await db.commit()
    return await _cost_payload(db, code)


@router.post("/portfolio/{code}/cost-trades/import", summary="粘贴交割单批量导入")
async def import_cost_trades(
    code: str,
    payload: CostTradeImportIn,
    dry_run: bool = Query(False, description="只解析预览，不写库"),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """解析 CSV/TSV 交割单文本：只导 BUY/SELL，分红/税/利息等行自动忽略。"""
    await _require_position(db, code)
    rows, skipped = parse_broker_text(payload.text)
    if dry_run:
        return {"imported": 0, "skipped": skipped, "parsed": rows, "dryRun": True}
    for item in rows:
        db.add(
            PositionCostTrade(
                code=code,
                trade_date=date.fromisoformat(item["tradeDate"]),
                direction=item["direction"],
                price=Decimal(str(item["price"])),
                quantity=int(item["quantity"]),
                fee=Decimal(str(item.get("fee") or 0)),
            )
        )
    if rows:
        await db.commit()
    result = await _cost_payload(db, code)
    result["imported"] = len(rows)
    result["skipped"] = skipped
    result["parsed"] = rows
    return result
