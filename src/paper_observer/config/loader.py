"""配置与规则版本加载。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger("paper_observer")


@dataclass(frozen=True)
class BoxRules:
    lookback: int
    max_amplitude_pct: float
    min_valid_lows: int
    volume_multiple: float


@dataclass(frozen=True)
class PivotRules:
    left: int
    right: int


@dataclass(frozen=True)
class HigherHighRules:
    min_swing_highs: int
    min_swing_lows: int
    pullback_tolerance_pct: float


@dataclass(frozen=True)
class PatternRuleSet:
    rule_version: str
    interval: str
    box: BoxRules
    pivot: PivotRules
    higher_high: HigherHighRules


@dataclass(frozen=True)
class AppConfig:
    symbols: list[str]
    poll_interval_seconds: int
    request_delay_ms: int
    fetch_concurrency: int
    bind_host: str
    bind_port: int
    database_path: Path
    rules_path: Path
    rules: PatternRuleSet
    buy_quote_usdt: Decimal
    live_trading: bool
    api_key: str
    api_secret: str
    leverage: int
    margin_type: str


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


def _require_positive_float(value: Any, name: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or float(value) <= 0:
        raise ValueError(f"{name} must be a positive number")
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
    box_raw = raw.get("box") or {}
    pivot_raw = raw.get("pivot") or {}
    hh_raw = raw.get("higher_high") or {}

    box = BoxRules(
        lookback=_require_positive_int(box_raw.get("lookback"), "box.lookback"),
        max_amplitude_pct=_require_positive_float(
            box_raw.get("max_amplitude_pct"), "box.max_amplitude_pct"
        ),
        min_valid_lows=_require_positive_int(
            box_raw.get("min_valid_lows"), "box.min_valid_lows"
        ),
        volume_multiple=_require_positive_float(
            box_raw.get("volume_multiple"), "box.volume_multiple"
        ),
    )
    pivot = PivotRules(
        left=_require_positive_int(pivot_raw.get("left"), "pivot.left"),
        right=_require_positive_int(pivot_raw.get("right"), "pivot.right"),
    )
    higher_high = HigherHighRules(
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

    return PatternRuleSet(
        rule_version=rule_version,
        interval=interval,
        box=box,
        pivot=pivot,
        higher_high=higher_high,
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

    # 空列表表示扫描全部正在交易的 U 本位 USDT 永续，而不是固定白名单。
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

    database_raw = Path(str(raw.get("database_path") or "data/paper_observer.db"))
    database_path = (
        database_raw if database_raw.is_absolute() else (Path.cwd() / database_raw).resolve()
    )

    fetch_concurrency = int(raw.get("fetch_concurrency", 8))
    if not isinstance(fetch_concurrency, int) or isinstance(fetch_concurrency, bool):
        raise ValueError("fetch_concurrency must be an int from 1 to 10")
    if not 1 <= fetch_concurrency <= 10:
        raise ValueError("fetch_concurrency must be an int from 1 to 10")

    live_trading, api_key, api_secret, leverage, margin_type = _load_trading(raw)

    return AppConfig(
        symbols=list(symbols),
        poll_interval_seconds=_require_positive_int(
            int(raw.get("poll_interval_seconds", 60)), "poll_interval_seconds"
        ),
        request_delay_ms=max(0, int(raw.get("request_delay_ms", 80))),
        fetch_concurrency=fetch_concurrency,
        bind_host=bind_host,
        bind_port=_require_positive_int(int(raw.get("bind_port", 8765)), "bind_port"),
        database_path=database_path,
        rules_path=rules_path,
        rules=load_rules(rules_path),
        buy_quote_usdt=_require_positive_decimal(
            raw.get("buy_quote_usdt"), "buy_quote_usdt"
        ),
        live_trading=live_trading,
        api_key=api_key,
        api_secret=api_secret,
        leverage=leverage,
        margin_type=margin_type,
    )
