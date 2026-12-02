"""券商交割单文本解析（纯买价流水批量导入）。

支持 CSV / TSV / 制表符缩进文本，自动识别表头列；无表头时按「日期 + 买卖 + 价格 + 数量」位置兜底。
只保留 BUY / SELL，分红、红利税、利息、转账等非买卖行自动忽略。
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

_DATE_RE = re.compile(r"(20\d{2})\s*[-/.年]?\s*(\d{1,2})\s*[-/.月]?\s*(\d{1,2})")

# 表头关键词 -> 字段（越靠前越优先）
_HEADER_KEYS: dict[str, tuple[str, ...]] = {
    "date": ("成交日期", "发生日期", "交易日期", "清算日期", "日期"),
    "direction": ("买卖标志", "买卖方向", "业务名称", "操作", "摘要", "买卖"),
    "price": ("成交均价", "成交价格", "成交价", "价格", "均价"),
    "quantity": ("成交数量", "成交股数", "股票数量", "数量", "股数", "成交量"),
}

# 费用可能拆成多列（佣金 / 净佣金 / 印花税 / 过户费 / 其他费），命中即累加
_FEE_WORDS: tuple[str, ...] = (
    "手续费",
    "佣金",
    "印花税",
    "过户费",
    "其他费",
    "交易费用",
    "规费",
    "费用",
)

# 这些行不是买卖：分红 / 红利税 / 利息 / 转账 / 申购赎回
_SKIP_WORDS = (
    "分红",
    "红利",
    "股息",
    "利息",
    "税费",
    "扣税",
    "银行转",
    "银证转",
    "证转银",
    "申购",
    "赎回",
    "中签",
    "配号",
)
_BUY_WORDS = ("证券买入", "买入", "担保品买入", "买券还券", "BUY")
_SELL_WORDS = ("证券卖出", "卖出", "担保品卖出", "卖券还款", "SELL")

_NUM_CLEAN = str.maketrans({"¥": "", "￥": "", ",": "", "%": "", "元": "", "股": "", "份": "", " ": ""})


def _split_line(line: str, delim: str | None) -> list[str]:
    if delim:
        cells = line.split(delim)
    else:
        cells = re.split(r"\s{2,}|\t", line.strip())
    return [c.strip().strip('"').strip("'") for c in cells]


def _detect_delim(lines: list[str]) -> str | None:
    head = lines[0]
    if head.count("\t") >= 2:
        return "\t"
    if head.count(",") >= 2:
        return ","
    if head.count(";") >= 2:
        return ";"
    return None


def _parse_date(cell: str) -> date | None:
    m = _DATE_RE.search(cell or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _parse_number(cell: str) -> float | None:
    text = (cell or "").translate(_NUM_CLEAN)
    if not text:
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


def _direction_of(text: str) -> str | None:
    upper = (text or "").upper()
    if any(w.upper() in upper for w in _BUY_WORDS):
        return "BUY"
    if any(w.upper() in upper for w in _SELL_WORDS):
        return "SELL"
    return None


def _is_skip_line(text: str) -> bool:
    if _direction_of(text):
        return False
    return any(w in text for w in _SKIP_WORDS)


def parse_broker_text(text: str) -> tuple[list[dict[str, Any]], int]:
    """返回 (有效买卖行, 被忽略的行数)。

    每行：{"tradeDate": "2026-10-30", "direction": "BUY", "price": 15.02, "quantity": 200, "fee": 5.0}
    """
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return [], 0

    delim = _detect_delim(lines)
    colmap: dict[str, int] = {}
    fee_indices: list[int] = []
    start = 0
    for i, line in enumerate(lines[:6]):
        cells = _split_line(line, delim)
        found: dict[str, int] = {}
        fees: list[tuple[int, str]] = []
        for idx, cell in enumerate(cells):
            for key, words in _HEADER_KEYS.items():
                if key in found:
                    continue
                if any(w in cell for w in words):
                    found[key] = idx
            if any(w in cell for w in _FEE_WORDS):
                fees.append((idx, cell))
        if {"date", "direction", "price", "quantity"} <= found.keys():
            colmap, start = found, i + 1
            # 「佣金」与「净佣金」同时存在时只取其中一个，避免重复计入
            has_commission = any("佣金" in name and "净佣金" not in name for _, name in fees)
            fee_indices = [
                idx
                for idx, name in fees
                if not (has_commission and "净佣金" in name)
            ]
            if fee_indices:
                found["fee"] = fee_indices[0]
            break

    rows: list[dict[str, Any]] = []
    skipped = 0
    for line in lines[start:]:
        cells = _split_line(line, delim)
        joined = " ".join(cells)
        if _is_skip_line(joined):
            skipped += 1
            continue

        if colmap:
            def cell(key: str) -> str:
                idx = colmap.get(key)
                return cells[idx] if idx is not None and idx < len(cells) else ""

            trade_date = _parse_date(cell("date")) or _parse_date(joined)
            direction = _direction_of(cell("direction")) or _direction_of(joined)
            price = _parse_number(cell("price"))
            quantity = _parse_number(cell("quantity"))
            # 多列费用求和（佣金 + 印花税 + 过户费 …）
            fee = sum(
                (_parse_number(cells[idx]) or 0.0)
                for idx in fee_indices
                if idx < len(cells)
            )
        else:
            trade_date = _parse_date(joined)
            direction = _direction_of(joined)
            numbers: list[float] = []
            for c in cells:
                if _parse_date(c) and len(c) <= 12:
                    continue
                n = _parse_number(c)
                if n is not None:
                    numbers.append(n)
            price = numbers[0] if numbers else None
            quantity = numbers[1] if len(numbers) > 1 else None
            fee = numbers[2] if len(numbers) > 2 else 0.0

        if not trade_date or not direction:
            skipped += 1
            continue
        if not price or not quantity or price <= 0 or quantity <= 0:
            skipped += 1
            continue
        # 价格/数量颠倒时纠正（券商导出偶有「数量」列在前）
        if quantity < price and float(quantity).is_integer() is False:
            price, quantity = quantity, price

        rows.append(
            {
                "tradeDate": trade_date.isoformat(),
                "direction": direction,
                "price": round(float(price), 4),
                "quantity": int(quantity),
                "fee": round(abs(float(fee or 0)), 2),
            }
        )

    return rows, skipped
