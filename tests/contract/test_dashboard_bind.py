from pathlib import Path

import pytest

from paper_observer.config.loader import load_config
from paper_observer.observation.app import assert_localhost, create_app, run_app


def _config(tmp_path: Path):
    example = Path("config/local.example.yaml")
    local = tmp_path / "local.yaml"
    db = tmp_path / "x.db"
    local.write_text(
        example.read_text(encoding="utf-8").replace("data/paper_observer.db", str(db)),
        encoding="utf-8",
    )
    return load_config(local)


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "10.0.0.2"])
def test_assert_localhost_rejects_non_loopback(host: str):
    with pytest.raises(ValueError):
        assert_localhost(host)


def test_run_app_rejects_non_localhost(tmp_path: Path):
    app = create_app(_config(tmp_path))
    with pytest.raises(ValueError):
        run_app(app, host="0.0.0.0", port=8765)
