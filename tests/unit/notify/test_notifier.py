import base64
import hashlib
import hmac
from unittest.mock import MagicMock, patch

import pytest

from paper_observer.config.loader import _load_notify
from paper_observer.notify.notifier import (
    Notifier,
    _validate_dingtalk_webhook,
    _validate_lark_webhook,
)


def test_lark_webhook_rejects_non_https_or_unknown_host():
    with pytest.raises(ValueError):
        _validate_lark_webhook("http://open.feishu.cn/hook/x")
    with pytest.raises(ValueError):
        _validate_lark_webhook("https://evil.example/hook")


def test_dingtalk_webhook_rejects_non_https_or_unknown_host():
    with pytest.raises(ValueError):
        _validate_dingtalk_webhook(
            "http://oapi.dingtalk.com/robot/send?access_token=x"
        )
    with pytest.raises(ValueError):
        _validate_dingtalk_webhook(
            "https://evil.example/robot/send?access_token=x"
        )


def test_dingtalk_config_requires_webhook_and_secret_together():
    with pytest.raises(ValueError):
        _load_notify({"dingtalk_webhook_url": "https://oapi.dingtalk.com/robot/send"})
    with pytest.raises(ValueError):
        _load_notify({"dingtalk_secret": "SEC-test"})


def test_dingtalk_notification_adds_timestamp_and_signature():
    session = MagicMock()
    response = session.post.return_value
    response.json.return_value = {"errcode": 0}
    secret = "SEC-test"
    timestamp = 1_700_000_000_000
    notifier = Notifier(
        dingtalk_webhook_url=(
            "https://oapi.dingtalk.com/robot/send?access_token=token"
        ),
        dingtalk_secret=secret,
        session=session,
        clock_ms=lambda: timestamp,
    )

    notifier.notify("live opened IOTXUSDT short")

    call = session.post.call_args
    assert call.args[0] == (
        "https://oapi.dingtalk.com/robot/send?access_token=token"
    )
    assert call.kwargs["params"]["timestamp"] == str(timestamp)
    expected = base64.b64encode(
        hmac.new(
            secret.encode(),
            f"{timestamp}\n{secret}".encode(),
            hashlib.sha256,
        ).digest()
    ).decode()
    assert call.kwargs["params"]["sign"] == expected
    assert call.kwargs["json"] == {
        "msgtype": "text",
        "text": {"content": "[paper-observer] live opened IOTXUSDT short"},
    }


def test_notify_failure_posts_to_configured_channels():
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {"errcode": 0}
    session.post.return_value = resp
    notifier = Notifier(
        telegram_bot_token="123:ABC",
        telegram_chat_id="99",
        lark_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
        dingtalk_webhook_url=(
            "https://oapi.dingtalk.com/robot/send?access_token=token"
        ),
        dingtalk_secret="SEC-test",
        session=session,
    )
    notifier.notify_failure("live open failed BTCUSDT: boom")
    assert session.post.call_count == 3
    urls = [c.args[0] for c in session.post.call_args_list]
    assert any("api.telegram.org/bot123:ABC/sendMessage" in u for u in urls)
    assert any("open.feishu.cn" in u for u in urls)
    assert any("oapi.dingtalk.com" in u for u in urls)
    # token appears in telegram path by design; ensure secret-like fields not in JSON body dumps beyond chat
    for c in session.post.call_args_list:
        body = c.kwargs.get("json") or {}
        assert "api_secret" not in str(body)


def test_notify_noop_when_unconfigured():
    session = MagicMock()
    notifier = Notifier(session=session)
    notifier.notify_failure("x")
    session.post.assert_not_called()
