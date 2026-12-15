"""配置与规则版本加载。"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from dotenv import load_dotenv

logger = logging.getLogger("paper_observer")


@dataclass(frozen=True)
class BoxRules:
    lookback: int
    min_lookback: int
    max_amplitude_pct: float
    min_valid_lows: int
    min_valid_highs: int
    volume_multiple: float
    retest_tolerance_pct: float
    retest_max_bars: int


@dataclass(frozen=True)
class PivotRules:
    left: int
    right: int
    min_wick_ratio: Decimal


@dataclass(frozen=True)
class HigherHighRules:
    lookback: int
    min_swing_highs: int
    min_swing_lows: int
    pullback_tolerance_pct: float


@dataclass(frozen=True)
class ReclaimRules:
    """见底/见顶后突破前横盘或前波段：腿长与最小波幅。"""

    min_wave_leg_bars: int
    min_bounce_pct: float


@dataclass(frozen=True)
class PatternRuleSet:
    rule_version: str
    interval: str
    structure_reset_lookback: int
    box: BoxRules
    pivot: PivotRules
    higher_high: HigherHighRules
    reclaim: ReclaimRules
    filter_interval: str = ""
    enable_reset_box_break: bool = False
    min_protective_distance_pct: float = 0.0
    max_protective_distance_pct: float = 0.0
    structure_interval: str = ""


@dataclass(frozen=True)
class NotifyConfig:
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    lark_webhook_url: str = ""
    dingtalk_webhook_url: str = ""
    dingtalk_secret: str = ""


@dataclass(frozen=True)
class AppConfig:
    symbols: list[str]
    poll_interval_seconds: int
    request_delay_ms: int
    fetch_concurrency: int
    bind_host: str
    bind_port: int
    database_url: str
    scheduler_lock_path: Path
    rules_path: Path
    rules: PatternRuleSet
    buy_quote_usdt: Decimal
    live_trading: bool
    api_key: str
    api_secret: str
    leverage: int
    auto_cap_leverage: bool
    margin_type: str
    max_open_per_side: int = 0
    hot_symbols_top: int = 0
    hot_symbols_refresh_seconds: int = 1800
    notify: NotifyConfig = NotifyConfig()
    strong_structure_quote_multiple: Decimal = Decimal("1.5")
    # 仅由调度器设置，不写入 YAML。
    entries_after: datetime | None = None


def setup_logging(level: int = logging.INFO) -> None:
    """初始化日志；禁止打印密钥类字段。"""
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s %(name)s %(message)s",
        )


def _require_positive_int(value: Any, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{name} must be a positive int")
    return value


def _require_positive_decimal(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name} must be a positive number")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a positive number") from exc
    if amount <= 0:
        raise ValueError(f"{name} must be a positive number")
    return amount


def _require_quote_multiple(value: Any) -> Decimal:
    """强结构开仓倍数，至少为 1。"""
    if isinstance(value, bool) or value is None:
        raise ValueError("strong_structure_quote_multiple must be >= 1")
    try:
        multiple = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("strong_structure_quote_multiple must be >= 1") from exc
    if multiple < 1:
        raise ValueError("strong_structure_quote_multiple must be >= 1")
    return multiple


def _require_positive_float(value: Any, name: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or float(value) <= 0:
        raise ValueError(f"{name} must be a positive number")
    return float(value)


def _require_non_negative_float(value: Any, name: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or float(value) < 0:
        raise ValueError(f"{name} must be a non-negative number")
    return float(value)


def load_rules(path: Path | str) -> PatternRuleSet:
    """加载版本化形态规则。"""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("rules file must be a mapping")

    rule_version = str(raw.get("rule_version") or "").strip()
    if not rule_version:
        raise ValueError("rule_version is required")

    interval = str(raw.get("interval") or "15m")
    filter_interval = str(raw.get("filter_interval") or "").strip()
    if filter_interval and filter_interval not in {"1m", "5m", "15m"}:
        raise ValueError("filter_interval must be 1m, 5m, or 15m")
    if interval not in {"1m", "5m", "15m"}:
        raise ValueError("interval must be 1m, 5m, or 15m")
    structure_interval = str(raw.get("structure_interval") or "").strip()
    if structure_interval and (
        structure_interval != "1h" or interval != "15m"
        or rule_version != "v3" or filter_interval
    ):
        raise ValueError("structure_interval requires v3, 1h structure, 15m entry and no filter_interval")
    enable_reset_box_break = raw.get("enable_reset_box_break", False)
    if not isinstance(enable_reset_box_break, bool):
        raise ValueError("enable_reset_box_break must be true or false")
    min_protective_distance_pct = float(raw.get("min_protective_distance_pct") or 0)
    if min_protective_distance_pct < 0:
        raise ValueError("min_protective_distance_pct must be >= 0")
    max_protective_distance_pct = float(raw.get("max_protective_distance_pct") or 0)
    if max_protective_distance_pct < 0:
        raise ValueError("max_protective_distance_pct must be >= 0")
    if (
        max_protective_distance_pct > 0
        and min_protective_distance_pct > max_protective_distance_pct
    ):
        raise ValueError(
            "min_protective_distance_pct must be <= max_protective_distance_pct"
        )
    box_raw = raw.get("box") or {}
    pivot_raw = raw.get("pivot") or {}
    hh_raw = raw.get("higher_high") or {}

    box = BoxRules(
        lookback=_require_positive_int(box_raw.get("lookback"), "box.lookback"),
        min_lookback=_require_positive_int(
            box_raw.get("min_lookback", 20),
            "box.min_lookback",
        ),
        max_amplitude_pct=_require_non_negative_float(
            box_raw.get("max_amplitude_pct"), "box.max_amplitude_pct"
        ),
        min_valid_lows=_require_positive_int(
            box_raw.get("min_valid_lows"), "box.min_valid_lows"
        ),
        min_valid_highs=_require_positive_int(
            box_raw.get("min_valid_highs", box_raw.get("min_valid_lows")),
            "box.min_valid_highs",
        ),
        volume_multiple=_require_positive_float(
            box_raw.get("volume_multiple"), "box.volume_multiple"
        ),
        retest_tolerance_pct=_require_positive_float(
            box_raw.get("retest_tolerance_pct", 1.0),
            "box.retest_tolerance_pct",
        ),
        retest_max_bars=_require_positive_int(
            box_raw.get("retest_max_bars", 4),
            "box.retest_max_bars",
        ),
    )
    pivot = PivotRules(
        left=_require_positive_int(pivot_raw.get("left"), "pivot.left"),
        right=_require_positive_int(pivot_raw.get("right"), "pivot.right"),
        min_wick_ratio=_require_positive_decimal(
            pivot_raw.get("min_wick_ratio", 0.30),
            "pivot.min_wick_ratio",
        ),
    )
    if pivot.min_wick_ratio > 1:
        raise ValueError("pivot.min_wick_ratio must be <= 1")
    higher_high = HigherHighRules(
        lookback=_require_positive_int(
            hh_raw.get("lookback", box.lookback),
            "higher_high.lookback",
        ),
        min_swing_highs=_require_positive_int(
            hh_raw.get("min_swing_highs"), "higher_high.min_swing_highs"
        ),
        min_swing_lows=_require_positive_int(
            hh_raw.get("min_swing_lows"), "higher_high.min_swing_lows"
        ),
        pullback_tolerance_pct=_require_positive_float(
            hh_raw.get("pullback_tolerance_pct"),
            "higher_high.pullback_tolerance_pct",
        ),
    )
    if higher_high.min_swing_highs < 2 or higher_high.min_swing_lows < 2:
        raise ValueError("higher_high minima must be >= 2")
    if box.min_lookback > box.lookback:
        raise ValueError("box.min_lookback must be <= box.lookback")

    reclaim_raw = raw.get("reclaim") or {}
    reclaim = ReclaimRules(
        min_wave_leg_bars=_require_positive_int(
            reclaim_raw.get("min_wave_leg_bars", 8),
            "reclaim.min_wave_leg_bars",
        ),
        min_bounce_pct=_require_positive_float(
            reclaim_raw.get("min_bounce_pct", 0.8),
            "reclaim.min_bounce_pct",
        ),
    )

    return PatternRuleSet(
        rule_version=rule_version,
        interval=interval,
        filter_interval=filter_interval,
        structure_interval=structure_interval,
        enable_reset_box_break=enable_reset_box_break,
        min_protective_distance_pct=min_protective_distance_pct,
        max_protective_distance_pct=max_protective_distance_pct,
        structure_reset_lookback=_require_positive_int(
            raw.get("structure_reset_lookback", max(box.lookback * 3, higher_high.lookback * 3)),
            "structure_reset_lookback",
        ),
        box=box,
        pivot=pivot,
        higher_high=higher_high,
        reclaim=reclaim,
    )


def _require_secret(value: Any, name: str) -> str:
    """读取密钥。报错不带回填内容，避免密钥进日志。"""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    secret = value.strip()
    if not secret or any(ch.isspace() for ch in secret):
        raise ValueError(f"{name} is required when live_trading is true")
    return secret


def _load_trading(raw: dict[str, Any]) -> tuple[bool, str, str, int, str]:
    live = raw.get("live_trading", False)
    if not isinstance(live, bool):
        raise ValueError("live_trading must be true or false")

    leverage = raw.get("leverage", 1)
    if not isinstance(leverage, int) or isinstance(leverage, bool) or not 1 <= leverage <= 125:
        raise ValueError("leverage must be an int from 1 to 125")

    margin_raw = raw.get("margin_type", "ISOLATED")
    if not isinstance(margin_raw, str):
        raise ValueError("margin_type must be ISOLATED or CROSSED")
    margin_type = margin_raw.strip().upper()
    if margin_type not in {"ISOLATED", "CROSSED"}:
        raise ValueError("margin_type must be ISOLATED or CROSSED")

    if live:
        api_key = _require_secret(raw.get("api_key"), "api_key")
        api_secret = _require_secret(raw.get("api_secret"), "api_secret")
    else:
        api_key = str(raw.get("api_key") or "").strip()
        api_secret = str(raw.get("api_secret") or "").strip()
    return live, api_key, api_secret, leverage, margin_type


def load_config(path: Path | str) -> AppConfig:
    """加载本地运行配置并嵌套加载规则版本。"""
    config_path = Path(path)
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("config file must be a mapping")

    # symbols 只放手动关注；热门池由 hot_symbols_top 按成交笔数（人气）自动补齐。
    symbols_raw = raw.get("symbols") or []
    if not isinstance(symbols_raw, list) or not all(
        isinstance(item, str) and item.strip() for item in symbols_raw
    ):
        raise ValueError("symbols must be a list of non-empty strings")
    symbols = [item.strip().upper() for item in symbols_raw]

    bind_host = str(raw.get("bind_host") or "127.0.0.1")
    if bind_host != "127.0.0.1":
        raise ValueError("bind_host must be 127.0.0.1")

    rules_raw = Path(str(raw.get("rules_path") or "config/rules/v1.yaml"))
    rules_path = rules_raw if rules_raw.is_absolute() else (Path.cwd() / rules_raw).resolve()

    fetch_concurrency = int(raw.get("fetch_concurrency", 8))
    if not isinstance(fetch_concurrency, int) or isinstance(fetch_concurrency, bool):
        raise ValueError("fetch_concurrency must be an int from 1 to 10")
    if not 1 <= fetch_concurrency <= 10:
        raise ValueError("fetch_concurrency must be an int from 1 to 10")

    live_trading, api_key, api_secret, leverage, margin_type = _load_trading(raw)
    auto_cap_leverage = raw.get("auto_cap_leverage", True)
    if not isinstance(auto_cap_leverage, bool):
        raise ValueError("auto_cap_leverage must be true or false")
    load_dotenv(Path(__file__).resolve().parents[3] / ".env.postgres")
    database_env = (
        "PAPER_OBSERVER_LIVE_DATABASE_URL"
        if live_trading
        else "PAPER_OBSERVER_DATABASE_URL"
    )
    database_url = os.getenv(database_env, "").strip()
    _validate_database_url(database_url, database_env)
    if live_trading:
        paper_url = os.getenv("PAPER_OBSERVER_DATABASE_URL", "").strip()
        if paper_url and _database_identity(paper_url) == _database_identity(database_url):
            raise ValueError("paper and live PostgreSQL databases must be isolated")
    lock_raw = Path(
        str(
            raw.get("scheduler_lock_path")
            or (
                "data/paper_observer.live.scheduler.lock"
                if live_trading
                else "data/paper_observer.scheduler.lock"
            )
        )
    )
    scheduler_lock_path = (
        lock_raw if lock_raw.is_absolute() else (Path.cwd() / lock_raw).resolve()
    )
    notify = _load_notify(raw.get("notify") or {})

    max_open_raw = raw.get("max_open_per_side", 0)
    if (
        not isinstance(max_open_raw, int)
        or isinstance(max_open_raw, bool)
        or max_open_raw < 0
    ):
        raise ValueError("max_open_per_side must be an int >= 0")

    hot_top = raw.get("hot_symbols_top", 0)
    if not isinstance(hot_top, int) or isinstance(hot_top, bool) or hot_top < 0:
        raise ValueError("hot_symbols_top must be an int >= 0")
    if hot_top > 100:
        raise ValueError("hot_symbols_top must be <= 100")

    hot_refresh = raw.get("hot_symbols_refresh_seconds", 1800)
    if (
        not isinstance(hot_refresh, int)
        or isinstance(hot_refresh, bool)
        or hot_refresh < 60
    ):
        raise ValueError("hot_symbols_refresh_seconds must be an int >= 60")
    if live_trading:
        if max_open_raw <= 0:
            raise ValueError(
                "max_open_per_side must be positive when live_trading is true"
            )
        if not symbols and hot_top == 0:
            raise ValueError(
                "symbols or hot_symbols_top is required when live_trading is true"
            )
        if margin_type != "ISOLATED":
            raise ValueError("margin_type must be ISOLATED when live_trading is true")
        if not (
            notify.telegram_bot_token
            or notify.lark_webhook_url
            or notify.dingtalk_webhook_url
        ):
            raise ValueError("notify is required when live_trading is true")

    return AppConfig(
        symbols=list(symbols),
        poll_interval_seconds=_require_positive_int(
            int(raw.get("poll_interval_seconds", 60)), "poll_interval_seconds"
        ),
        request_delay_ms=max(0, int(raw.get("request_delay_ms", 80))),
        fetch_concurrency=fetch_concurrency,
        bind_host=bind_host,
        bind_port=_require_positive_int(int(raw.get("bind_port", 8765)), "bind_port"),
        database_url=database_url,
        scheduler_lock_path=scheduler_lock_path,
        rules_path=rules_path,
        rules=load_rules(rules_path),
        buy_quote_usdt=_require_positive_decimal(
            raw.get("buy_quote_usdt"), "buy_quote_usdt"
        ),
        live_trading=live_trading,
        api_key=api_key,
        api_secret=api_secret,
        leverage=leverage,
        auto_cap_leverage=auto_cap_leverage,
        margin_type=margin_type,
        max_open_per_side=max_open_raw,
        hot_symbols_top=hot_top,
        hot_symbols_refresh_seconds=hot_refresh,
        notify=notify,
        strong_structure_quote_multiple=_require_quote_multiple(
            raw.get("strong_structure_quote_multiple", "1.5")
        ),
    )


def _validate_database_url(value: str, env_name: str) -> None:
    parsed = urlsplit(value)
    if parsed.scheme not in {"postgresql", "postgres"} or not parsed.path.strip("/"):
        raise ValueError(f"{env_name} must be a PostgreSQL URL")
    if parsed.hostname != "127.0.0.1":
        raise ValueError(f"{env_name} must use 127.0.0.1")


def _database_identity(value: str) -> tuple[str | None, int | None, str, str]:
    parsed = urlsplit(value)
    return parsed.hostname, parsed.port, parsed.path.rstrip("/"), parsed.query


def _load_notify(raw: Any) -> NotifyConfig:
    if raw is None:
        return NotifyConfig()
    if not isinstance(raw, dict):
        raise ValueError("notify must be a mapping")
    token = str(raw.get("telegram_bot_token") or "").strip()
    chat_id = str(raw.get("telegram_chat_id") or "").strip()
    lark = str(raw.get("lark_webhook_url") or "").strip()
    dingtalk = str(raw.get("dingtalk_webhook_url") or "").strip()
    dingtalk_secret = str(raw.get("dingtalk_secret") or "").strip()
    if bool(token) != bool(chat_id):
        raise ValueError("telegram_bot_token and telegram_chat_id must be set together")
    if lark:
        from paper_observer.notify.notifier import _validate_lark_webhook

        lark = _validate_lark_webhook(lark)
    if bool(dingtalk) != bool(dingtalk_secret):
        raise ValueError(
            "dingtalk_webhook_url and dingtalk_secret must be set together"
        )
    if dingtalk:
        from paper_observer.notify.notifier import _validate_dingtalk_webhook

        dingtalk = _validate_dingtalk_webhook(dingtalk)
    return NotifyConfig(
        telegram_bot_token=token,
        telegram_chat_id=chat_id,
        lark_webhook_url=lark,
        dingtalk_webhook_url=dingtalk,
        dingtalk_secret=dingtalk_secret,
    )
