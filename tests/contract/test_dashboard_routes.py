from pathlib import Path

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.observation.app import create_app
from paper_observer.patterns.types import PatternSide, PatternSignal, PatternTag
from datetime import datetime, timezone
from decimal import Decimal


def test_get_root_contains_required_columns(tmp_path: Path):
    example = Path("config/local.example.yaml")
    local = tmp_path / "local.yaml"
    db = tmp_path / "x.db"
    local.write_text(
        example.read_text(encoding="utf-8").replace("data/paper_observer.db", str(db)),
        encoding="utf-8",
    )
    config = load_config(local)
    conn = store.connect(db)
    store.init_db(conn)
    buy = store.insert_simulated_buy(
        conn,
        PatternSignal(
            symbol="BTCUSDT",
            pattern_tag=PatternTag.BOX_BREAKOUT,
            buy_price=Decimal("100"),
            projected_price=None,
            signal_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
            rule_version="v1",
        ),
        quote_usdt=Decimal("100"),
    )

    store.upsert_scan_universe(
        conn,
        manual_symbols=[],
        hot_symbols=["ETHUSDT", "SOLUSDT"],
        scan_symbols=["ETHUSDT", "SOLUSDT"],
        refreshed_at=datetime(2026, 1, 1, 8, 0, tzinfo=timezone.utc),
    )
    app = create_app(config, testing=True)
    app.config["PAPER_OBSERVER_PRICES"] = {"BTCUSDT": "105.25"}
    client = app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "当前扫描" in html
    assert "热门按 24h 成交笔数" in html
    assert "ETHUSDT" in html
    assert "SOLUSDT" in html
    for col in [
        "交易对",
        "形态",
        "预测价",
        "买入价",
        "买入金额 USDT",
        "当前价格",
        "保护价",
        "卖出价",
        "浮动涨跌幅 %",
        "最高涨幅 %",
        "最大回撤 %",
        "持有时长",
    ]:
        assert col in html
    assert "箱体突破" in html
    assert "当前持仓 +5.2500 USDT" in html
    assert 'data-sort-key="floating-change"' in html
    assert 'data-sort-value="5.2500"' in html
    assert 'class="trade-row pnl-positive"' in html
    assert 'data-pnl="open" class="pnl-positive"' in html
    assert 'data-tone="positive"' in html
    assert 'data-pnl="stop" class="pnl-neutral"' in html
    assert 'data-pnl="take" class="pnl-neutral"' in html
    assert ">100<" in html
    assert "105.25" in html
    assert "5.2500" in html
    store.upsert_buy_metrics(
        conn,
        buy.id,
        floating_change_pct="12.3400",
        max_gain_pct="15.0000",
        max_drawdown_pct="-1.2000",
        updated_at="2026-12-01T00:00:00+00:00",
    )
    app.config["PAPER_OBSERVER_PRICES"] = {}
    again = client.get("/")
    assert again.status_code == 200
    text = again.get_data(as_text=True)
    assert "12.3400" in text
    assert "5.2500" not in text

    health = client.get("/health")
    assert health.status_code == 200
    assert health.get_json()["bind"] == "127.0.0.1"


def test_page_splits_open_stop_and_take_profit(tmp_path: Path):
    example = Path("config/local.example.yaml")
    local = tmp_path / "local.yaml"
    db = tmp_path / "x.db"
    local.write_text(
        example.read_text(encoding="utf-8").replace("data/paper_observer.db", str(db)),
        encoding="utf-8",
    )
    config = load_config(local)
    conn = store.connect(db)
    store.init_db(conn)
    when = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def add(symbol: str, price: str) -> int:
        buy = store.insert_simulated_buy(
            conn,
            PatternSignal(
                symbol=symbol,
                pattern_tag=PatternTag.HIGHER_HIGH,
                buy_price=Decimal(price),
                projected_price=Decimal(price),
                signal_time=when,
                rule_version="v1",
            ),
            quote_usdt=Decimal("100"),
        )
        assert buy is not None
        return buy.id

    add("BTCUSDT", "100")
    stopped = add("ETHUSDT", "100")
    taken = add("SOLUSDT", "100")
    store.close_simulated_buy(
        conn, stopped, sell_price=Decimal("90"), sell_time=datetime(2026, 1, 2, tzinfo=timezone.utc)
    )
    store.close_simulated_buy(
        conn, taken, sell_price=Decimal("110"), sell_time=datetime(2026, 1, 2, tzinfo=timezone.utc)
    )

    app = create_app(config, testing=True)
    html = app.test_client().get("/").get_data(as_text=True)
    assert html.count("<h1>") == 1
    assert 'data-panel="open"' in html
    assert 'data-panel="stop"' in html
    assert 'data-panel="take"' in html
    assert 'href="/stops"' not in html
    open_at = html.index('data-panel-body="open"')
    stop_at = html.index('data-panel-body="stop"')
    take_at = html.index('data-panel-body="take"')
    assert "当前持仓 0.0000 USDT" in html
    assert "止损卖出 -10.0000 USDT" in html
    assert "止盈卖出 +10.0000 USDT" in html
    assert 'data-pnl="stop" class="pnl-negative"' in html
    assert 'data-pnl="take" class="pnl-positive"' in html
    assert 'data-sort-direction="desc"' in html
    assert open_at < html.index("BTCUSDT") < stop_at
    assert stop_at < html.index("ETHUSDT") < take_at
    assert html.index("SOLUSDT") > take_at


def test_short_profit_and_loss_are_classified_by_direction(tmp_path: Path):
    example = Path("config/local.example.yaml")
    local = tmp_path / "local.yaml"
    db = tmp_path / "short.db"
    local.write_text(
        example.read_text(encoding="utf-8").replace(
            "data/paper_observer.db", str(db)
        ),
        encoding="utf-8",
    )
    config = load_config(local)
    conn = store.connect(db)
    store.init_db(conn)
    when = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def add(symbol: str) -> int:
        buy = store.insert_simulated_buy(
            conn,
            PatternSignal(
                symbol=symbol,
                pattern_tag=PatternTag.LOWER_LOW,
                buy_price=Decimal("100"),
                projected_price=Decimal("105"),
                signal_time=when,
                rule_version="v3",
                protective_price=Decimal("105"),
                side=PatternSide.SHORT,
            ),
            quote_usdt=Decimal("100"),
        )
        assert buy is not None
        return buy.id

    taken = add("ETHUSDT")
    stopped = add("SOLUSDT")
    store.close_simulated_buy(
        conn, taken, sell_price=Decimal("90"), sell_time=when
    )
    store.close_simulated_buy(
        conn, stopped, sell_price=Decimal("110"), sell_time=when
    )

    app = create_app(config, testing=True)
    html = app.test_client().get("/").get_data(as_text=True)
    stop_at = html.index('data-panel-body="stop"')
    take_at = html.index('data-panel-body="take"')
    assert "方向" in html
    assert "做空" in html
    assert stop_at < html.index("SOLUSDT") < take_at
    assert html.index("ETHUSDT") > take_at
    assert "止损卖出 -10.0000 USDT" in html
    assert "止盈卖出 +10.0000 USDT" in html
