"""向 Telegram / 飞书 / 钉钉推送运行通知。不发送密钥。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import time
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

import requests

logger = logging.getLogger("paper_observer.notify")

_LARK_HOSTS = (
    "open.feishu.cn",
    "open.larksuite.com",
    "open.feishu.net",
)
_DINGTALK_HOST = "oapi.dingtalk.com"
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


def _validate_dingtalk_webhook(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https":
        raise ValueError("dingtalk_webhook_url must use https")
    if (parsed.hostname or "").lower() != _DINGTALK_HOST:
        raise ValueError("dingtalk_webhook_url host is not allowed")
    if parsed.path != "/robot/send":
        raise ValueError("dingtalk_webhook_url path is invalid")
    if not parse_qs(parsed.query).get("access_token"):
        raise ValueError("dingtalk_webhook_url access_token is required")
    return url.strip()


class Notifier:
    def __init__(
        self,
        *,
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        lark_webhook_url: str = "",
        dingtalk_webhook_url: str = "",
        dingtalk_secret: str = "",
        session: requests.Session | None = None,
        timeout: float = 8.0,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self.telegram_bot_token = telegram_bot_token.strip()
        self.telegram_chat_id = telegram_chat_id.strip()
        self.lark_webhook_url = (
            _validate_lark_webhook(lark_webhook_url) if lark_webhook_url.strip() else ""
        )
        self.dingtalk_webhook_url = (
            _validate_dingtalk_webhook(dingtalk_webhook_url)
            if dingtalk_webhook_url.strip()
            else ""
        )
        self.dingtalk_secret = dingtalk_secret.strip()
        if self.telegram_bot_token and _TG_TOKEN_RE.fullmatch(self.telegram_bot_token) is None:
            raise ValueError("telegram_bot_token format invalid")
        if bool(self.telegram_bot_token) != bool(self.telegram_chat_id):
            raise ValueError("telegram_bot_token and telegram_chat_id must be set together")
        if bool(self.dingtalk_webhook_url) != bool(self.dingtalk_secret):
            raise ValueError(
                "dingtalk_webhook_url and dingtalk_secret must be set together"
            )
        self.session = session or requests.Session()
        self.timeout = timeout
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))

    @property
    def enabled(self) -> bool:
        return bool(
            self.telegram_bot_token
            or self.lark_webhook_url
            or self.dingtalk_webhook_url
        )

    def notify(self, message: str) -> None:
        text = (message or "").strip()
        if not text or not self.enabled:
            return
        text = text[:_MAX_TEXT]
        if self.telegram_bot_token:
            self._send_telegram(text)
        if self.lark_webhook_url:
            self._send_lark(text)
        if self.dingtalk_webhook_url:
            self._send_dingtalk(text)

    def notify_failure(self, message: str) -> None:
        """兼容旧调用；异常与交易事件统一走同一通知通道。"""
        self.notify(message)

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

    def _send_dingtalk(self, text: str) -> None:
        timestamp = self._clock_ms()
        string_to_sign = f"{timestamp}\n{self.dingtalk_secret}"
        signature = base64.b64encode(
            hmac.new(
                self.dingtalk_secret.encode(),
                string_to_sign.encode(),
                hashlib.sha256,
            ).digest()
        ).decode()
        payload: dict[str, Any] = {
            "msgtype": "text",
            "text": {"content": f"[paper-observer] {text}"},
        }
        try:
            resp = self.session.post(
                self.dingtalk_webhook_url,
                params={"timestamp": str(timestamp), "sign": signature},
                json=payload,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            result = resp.json()
            if not isinstance(result, dict) or result.get("errcode") != 0:
                raise ValueError("dingtalk returned an error")
        except Exception as exc:
            logger.error("dingtalk notify failed: %s", type(exc).__name__)
