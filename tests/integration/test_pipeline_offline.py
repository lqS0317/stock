from pathlib import Path

from paper_observer.config.loader import load_config
from paper_observer.journal import store
from paper_observer.scheduler.runner import run_once


def test_offline_box_breakout_persists_one_buy(tmp_path: Path, monkeypatch):
    # 使用 example 配置，但数据库指到临时路径
    example = Path("config/local.example.yaml")
    text = example.read_text(encoding="utf-8")
    local = tmp_path / "local.yaml"
    db = tmp_path / "obs.db"
    local.write_text(
        text.replace("data/paper_observer.db", str(db)),
        encoding="utf-8",
    )
    config = load_config(local)

    n = run_once(config, fixtures_dir=Path("tests/fixtures/candles"))
    assert n >= 1

    conn = store.connect(db)
    buys = store.list_buys(conn)
    assert any(b.pattern_tag == "box_breakout" and b.rule_version == "v1" for b in buys)

    # 缺棒样本不得额外破坏；重复运行不得改写历史
    prices = {b.id: b.buy_price for b in buys}
    run_once(config, fixtures_dir=Path("tests/fixtures/candles"))
    buys2 = store.list_buys(conn)
    assert {b.id: b.buy_price for b in buys2} == prices
