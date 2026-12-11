"""生成仅供本机使用的 PostgreSQL 密码和连接 URL。"""

from __future__ import annotations

import argparse
import secrets
from pathlib import Path
from urllib.parse import quote


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    target = Path(".env.postgres")
    if target.exists() and not args.force:
        print(".env.postgres already exists")
        return 0

    password = secrets.token_urlsafe(32)
    encoded = quote(password, safe="")
    base = f"postgresql://paper_observer:{encoded}@127.0.0.1:5432"
    target.write_text(
        "\n".join(
            [
                f"POSTGRES_PASSWORD={password}",
                f"PAPER_OBSERVER_DATABASE_URL={base}/paper_observer",
                f"PAPER_OBSERVER_LIVE_DATABASE_URL={base}/paper_observer_live",
                f"PAPER_OBSERVER_TEST_DATABASE_URL={base}/paper_observer_test",
                "",
            ]
        ),
        encoding="utf-8",
    )
    target.chmod(0o600)
    print("created .env.postgres")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
