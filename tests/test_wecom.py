import io
import json
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import pytest

from app.services.notification_channels import WeComSender
from app.services.reminders import NtfySender, configured_sender


def test_selection_and_legacy_ntfy_configuration(monkeypatch):
    for key, value in {
        "DAILY_PLAN_NOTIFICATION_CHANNEL": "auto", "DAILY_PLAN_NTFY_URL": "https://push.example.test",
        "DAILY_PLAN_NTFY_TOPIC": "demo", "DAILY_PLAN_NTFY_TOKEN": "ntfy-dummy",
        "DAILY_PLAN_PUBLIC_URL": "https://daily.example.test", "DAILY_PLAN_WECOM_PUBLIC_URL": "",
        "DAILY_PLAN_WECOM_CORP_ID": "corp", "DAILY_PLAN_WECOM_CORP_SECRET": "dummy",
        "DAILY_PLAN_WECOM_AGENT_ID": "42", "DAILY_PLAN_WECOM_TO_USER": "member",
    }.items():
        monkeypatch.setenv(key, value)
    assert isinstance(configured_sender(), WeComSender)
    monkeypatch.setenv("DAILY_PLAN_NOTIFICATION_CHANNEL", "ntfy")
    assert isinstance(configured_sender(), NtfySender)
    monkeypatch.setenv("DAILY_PLAN_NOTIFICATION_CHANNEL", "auto")
    monkeypatch.setenv("DAILY_PLAN_WECOM_AGENT_ID", "bad")
    assert isinstance(configured_sender(), NtfySender)


def test_token_cache_refresh_and_direct_execution_link():
    sender = WeComSender("fake-corp", "fake-secret", 42, "member", "https://daily.example.test")
    tokens, deliveries = [], []

    class LocalOpener:
        def open(self, request, timeout):
            url = urlsplit(request.full_url)
            assert url.netloc == "qyapi.weixin.qq.com" and timeout == 3
            query = parse_qs(url.query)
            if url.path.endswith("/gettoken"):
                assert request.get_method() == "GET"
                assert query == {"corpid": ["fake-corp"], "corpsecret": ["fake-secret"]}
                tokens.append(f"token-{len(tokens) + 1}")
                response = {"errcode": 0, "access_token": tokens[-1], "expires_in": 7200}
            else:
                assert request.get_method() == "POST"
                deliveries.append((query["access_token"][0], json.loads(request.data)))
                response = {"errcode": 42001} if len(deliveries) == 3 else {"errcode": 0}
            return io.BytesIO(json.dumps(response).encode())

    sender._opener = LocalOpener()
    reminder = {"kind": "four_hours", "task_title": "学习<数学>", "plan_date": "2026-12-10"}
    sender(reminder)
    sender({"label_name": "午休", "plan_date": "2026-12-10"})
    sender(reminder)
    assert tokens == ["token-1", "token-2"]
    assert [token for token, _ in deliveries] == ["token-1", "token-1", "token-1", "token-2"]
    card = deliveries[0][1]["textcard"]
    assert "4 小时" in card["title"] and "&lt;数学&gt;" in card["description"]
    assert card["url"] == "https://daily.example.test/execute?date=2026-12-10"
    assert "午休" in deliveries[1][1]["textcard"]["description"]


def test_transport_exception_redacts_credentials():
    sender = WeComSender("fake-corp", "fake-secret", 42, "member", "https://daily.example.test")

    class FailedOpener:
        def open(self, request, timeout):
            raise URLError(request.full_url)

    sender._opener = FailedOpener()
    with pytest.raises(RuntimeError, match="企业微信请求未确认") as failure:
        sender({"label_name": "午休", "plan_date": "2026-12-10"})
    assert "fake-secret" not in str(failure.value)
