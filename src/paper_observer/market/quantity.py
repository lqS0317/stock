"""合约数量与价格精度处理。"""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN


def quantize_to_step(value: Decimal, step: Decimal) -> Decimal:
    """按交易所 step/tick 向下取整。"""
    if step <= 0:
        raise ValueError("step must be positive")
    if value <= 0:
        return Decimal("0")
    units = (value / step).to_integral_value(rounding=ROUND_DOWN)
    return units * step


def quantity_from_quote(
    *,
    quote_usdt: Decimal,
    price: Decimal,
    step_size: Decimal,
    min_qty: Decimal,
) -> Decimal:
    """用报价金额换算可下单数量。"""
    if quote_usdt <= 0 or price <= 0:
        raise ValueError("quote_usdt and price must be positive")
    raw = quote_usdt / price
    qty = quantize_to_step(raw, step_size)
    if qty < min_qty:
        raise ValueError("quantity below exchange minimum")
    return qty
