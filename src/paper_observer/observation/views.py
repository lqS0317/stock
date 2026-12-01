"""只读观察页视图。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from decimal import Decimal, InvalidOperation

from flask import current_app, render_template_string

from paper_observer.journal import store
from paper_observer.journal.models import SimulatedBuy
from paper_observer.metrics.performance import format_hold_duration, price_change_pct

_TEMPLATE_PATH = Path(__file__).parent / "templates" / "entries.html"
_SHANGHAI = ZoneInfo("Asia/Shanghai")
_PATTERN_LABELS = {
    "box_breakout": "箱体突破",
    "higher_high": "高低点抬高",
}
_MISSING = "—"
logger = logging.getLogger("paper_observer.observation")


def render_entries_page() -> str:
    """涨跌幅用当前成交价相对买入价计算。最高涨幅和最大回撤仍来自已收盘 K 线。"""
    config = current_app.config["PAPER_OBSERVER_CONFIG"]
    conn = store.connect(config.database_path)
    store.init_db(conn)
    buys = store.list_buys(conn)
    saved = store.list_buy_metrics(conn)
    prices = _last_prices()
    now = datetime.now(timezone.utc)
    rows = []
    for buy in buys:
        metrics = saved.get(buy.id)
        entry = buy.entry_time if buy.entry_time.tzinfo else buy.entry_time.replace(tzinfo=timezone.utc)
        closed = buy.status == "closed" and buy.sell_time is not None and buy.sell_price is not None
        end = buy.sell_time if closed else now
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        hold_seconds = max(int((end - entry).total_seconds()), 0)
        change_price = str(buy.sell_price) if closed else prices.get(buy.symbol)
        rows.append(
            {
                "symbol": buy.symbol,
                "pattern_tag": _PATTERN_LABELS.get(buy.pattern_tag, buy.pattern_tag),
                "projected_price": (
                    str(buy.projected_price) if buy.projected_price is not None else ""
                ),
                "buy_price": str(buy.buy_price),
                "quote_usdt": str(buy.quote_usdt) if buy.quote_usdt is not None else _MISSING,
                "last_price": prices.get(buy.symbol, _MISSING),
                "protective_price": (
                    str(buy.protective_price) if buy.protective_price is not None else _MISSING
                ),
                "sell_price": str(buy.sell_price) if buy.sell_price is not None else _MISSING,
                "sell_time": _format_entry_time(buy.sell_time) if buy.sell_time else _MISSING,
                "floating_change_pct": _floating_change(buy, change_price, metrics),
                "max_gain_pct": str(metrics["max_gain_pct"]) if metrics else _MISSING,
                "max_drawdown_pct": (
                    str(metrics["max_drawdown_pct"]) if metrics else _MISSING
                ),
                "hold_duration": format_hold_duration(hold_seconds),
                "rule_version": buy.rule_version,
                "entry_time": _format_entry_time(buy.entry_time),
            }
        )
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    try:
        return render_template_string(template, rows=rows)
    finally:
        conn.close()


def _floating_change(buy: SimulatedBuy, last_price: str | None, metrics) -> str:
    """有当前价时按价差计算；没有当前价时退回扫描写下的收盘涨跌幅。"""
    if last_price:
        try:
            pct = price_change_pct(buy.buy_price, Decimal(last_price))
        except (InvalidOperation, ValueError):
            pct = None
        if pct is not None:
            return f"{pct:.4f}"
    if metrics is not None:
        return str(metrics["floating_change_pct"])
    return _MISSING


def _last_prices() -> dict[str, str]:
    """最新成交价。测试可注入，正式环境只打一次批量行情接口。"""
    injected = current_app.config.get("PAPER_OBSERVER_PRICES")
    if current_app.config.get("TESTING"):
        return dict(injected or {})
    try:
        from paper_observer.market.binance_um import BinanceUMPublicClient

        return BinanceUMPublicClient().fetch_last_prices()
    except Exception as exc:
        logger.warning("last price unavailable: %s", exc)
        return {}


def _format_entry_time(value: datetime) -> str:
    """观察页用北京时间显示买入时刻。"""
    moment = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return moment.astimezone(_SHANGHAI).strftime("%Y-%m-%d %H:%M")
