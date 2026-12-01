from pathlib import Path

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.observation.app import create_app
from paper_observer.patterns.types import PatternSignal, PatternTag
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

    app = create_app(config, testing=True)
    app.config["PAPER_OBSERVER_PRICES"] = {"BTCUSDT": "105.25"}
    client = app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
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
