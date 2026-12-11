from pathlib import Path
from datetime import timedelta

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.scheduler.runner import run_once
from tests.helpers import dump_candles, load_candles, make_candle


def test_offline_box_breakout_persists_one_buy(tmp_path: Path, monkeypatch):
    # 使用 example 配置，但数据库指到临时路径
    example = Path("config/local.example.yaml")
    text = example.read_text(encoding="utf-8").replace(
        "config/rules/v3.yaml", "config/rules/v2.yaml"
    )
    local = tmp_path / "local.yaml"
    db = tmp_path / "obs.db"
    local.write_text(
        text.replace("data/paper_observer.db", str(db)),
        encoding="utf-8",
    )
    config = load_config(local)

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    candles = load_candles("box_breakout_ok.json")
    last = candles[-1]
    candles.append(
        make_candle(
            last.symbol,
            last.open_time + timedelta(minutes=15),
            open_="101.50",
            high="101.60",
            low="100.90",
            close="101.30",
            volume="1000",
        )
    )
    dump_candles(fixtures / "box_retest.json", candles)

    n = run_once(config, fixtures_dir=fixtures)
    assert n >= 1

    conn = store.connect(db)
    buys = store.list_buys(conn)
    assert any(b.pattern_tag == "box_breakout" and b.rule_version == "v2" for b in buys)

    # 缺棒样本不得额外破坏；重复运行不得改写历史
    prices = {b.id: b.buy_price for b in buys}
    run_once(config, fixtures_dir=fixtures)
    buys2 = store.list_buys(conn)
    assert {b.id: b.buy_price for b in buys2} == prices
