from unittest.mock import MagicMock, patch

import pytest

from paper_observer.notify.notifier import Notifier, _validate_lark_webhook


def test_lark_webhook_rejects_non_https_or_unknown_host():
    with pytest.raises(ValueError):
        _validate_lark_webhook("http://open.feishu.cn/hook/x")
    with pytest.raises(ValueError):
        _validate_lark_webhook("https://evil.example/hook")


def test_notify_failure_posts_to_configured_channels():
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    session.post.return_value = resp
    notifier = Notifier(
        telegram_bot_token="123:ABC",
        telegram_chat_id="99",
        lark_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
        session=session,
    )
    notifier.notify_failure("live open failed BTCUSDT: boom")
    assert session.post.call_count == 2
    urls = [c.args[0] for c in session.post.call_args_list]
    assert any("api.telegram.org/bot123:ABC/sendMessage" in u for u in urls)
    assert any("open.feishu.cn" in u for u in urls)
    # token appears in telegram path by design; ensure secret-like fields not in JSON body dumps beyond chat
    for c in session.post.call_args_list:
        body = c.kwargs.get("json") or {}
        assert "api_secret" not in str(body)


def test_notify_noop_when_unconfigured():
    session = MagicMock()
    notifier = Notifier(session=session)
    notifier.notify_failure("x")
    session.post.assert_not_called()
