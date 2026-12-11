"""Flask 应用工厂；强制仅绑定 127.0.0.1。"""

from __future__ import annotations

from flask import Flask

from paper_observer.config.loader import AppConfig
from paper_observer.journal import store
from paper_observer.observation.views import render_entries_page


def assert_localhost(host: str) -> None:
    """拒绝非本机回环绑定。"""
    if host != "127.0.0.1":
        raise ValueError("bind host must be 127.0.0.1")


def create_app(config: AppConfig, *, testing: bool = False) -> Flask:
    conn = store.connect(config.database_url)
    try:
        store.init_db(conn)
    finally:
        conn.close()
    app = Flask(__name__)
    app.config["PAPER_OBSERVER_CONFIG"] = config
    app.config["TESTING"] = testing

    @app.get("/health")
    def health():
        return {"status": "ok", "bind": "127.0.0.1"}

    @app.get("/")
    def index():
        return render_entries_page()

    return app


def run_app(app: Flask, *, host: str, port: int) -> None:
    assert_localhost(host)
    app.run(host=host, port=port, debug=False, use_reloader=False)
