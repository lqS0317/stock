"""向 Telegram / 飞书推送失败通知。不发送密钥。"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import urlparse

import requests

logger = logging.getLogger("paper_observer.notify")

_LARK_HOSTS = (
    "open.feishu.cn",
    "open.larksuite.com",
    "open.feishu.net",
)
_TG_TOKEN_RE = re.compile(r"^\d+:[A-Za-z0-9_-]+$")
_MAX_TEXT = 1500


def _validate_lark_webhook(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise ValueError("lark_webhook_url must use https")
    host = (parsed.hostname or "").lower()
    if host not in _LARK_HOSTS:
        raise ValueError("lark_webhook_url host is not allowed")
    if not parsed.path:
        raise ValueError("lark_webhook_url path required")
    return url.strip()


class Notifier:
    def __init__(
        self,
        *,
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        lark_webhook_url: str = "",
        session: requests.Session | None = None,
        timeout: float = 8.0,
    ) -> None:
        self.telegram_bot_token = telegram_bot_token.strip()
        self.telegram_chat_id = telegram_chat_id.strip()
        self.lark_webhook_url = (
            _validate_lark_webhook(lark_webhook_url) if lark_webhook_url.strip() else ""
        )
        if self.telegram_bot_token and _TG_TOKEN_RE.fullmatch(self.telegram_bot_token) is None:
            raise ValueError("telegram_bot_token format invalid")
        if bool(self.telegram_bot_token) != bool(self.telegram_chat_id):
            raise ValueError("telegram_bot_token and telegram_chat_id must be set together")
        self.session = session or requests.Session()
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return bool(self.telegram_bot_token or self.lark_webhook_url)

    def notify_failure(self, message: str) -> None:
        text = (message or "").strip()
        if not text or not self.enabled:
            return
        text = text[:_MAX_TEXT]
        if self.telegram_bot_token:
            self._send_telegram(text)
        if self.lark_webhook_url:
            self._send_lark(text)

    def _send_telegram(self, text: str) -> None:
        url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
        try:
            resp = self.session.post(
                url,
                json={"chat_id": self.telegram_chat_id, "text": f"[paper-observer] {text}"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error("telegram notify failed: %s", type(exc).__name__)

    def _send_lark(self, text: str) -> None:
        payload: dict[str, Any] = {
            "msg_type": "text",
            "content": {"text": f"[paper-observer] {text}"},
        }
        try:
            resp = self.session.post(
                self.lark_webhook_url,
                json=payload,
                timeout=self.timeout,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.error("lark notify failed: %s", type(exc).__name__)
