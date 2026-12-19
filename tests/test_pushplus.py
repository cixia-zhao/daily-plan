import io
import json
from unittest.mock import Mock

import pytest

from app.services.reminders import configured_sender


def test_pushplus_private_messages_and_selection(monkeypatch):
    monkeypatch.setenv("DAILY_PLAN_NOTIFICATION_CHANNEL", "pushplus")
    monkeypatch.setenv("DAILY_PLAN_PUSHPLUS_TOKEN", "dummy")
    for invalid in ("", "http://example.org", "https://name:secret@example.org", "https://example.org/?key=x"):
        monkeypatch.setenv("DAILY_PLAN_PUBLIC_URL", invalid)
        assert configured_sender() is None
    monkeypatch.setenv("DAILY_PLAN_PUBLIC_URL", "https://example.org/")
    sender = configured_sender()
    assert sender.channel == "pushplus"
    sender._opener = Mock()
    for kind in ("four_hours", "rest"):
        sender._opener.open.return_value = io.BytesIO(b'{"code":200,"data":"serial"}')
        sender({"kind": kind, "task_title": "private", "label_name": "private"})
        request = sender._opener.open.call_args.args[0]
        assert request.full_url == "https://www.pushplus.plus/send"
        assert request.get_method() == "POST"
        body = json.loads(request.data)
        assert set(body) == {"title", "content", "template", "channel", "token"}
        assert body["token"] == "dummy" and body["channel"] == "wechat"
        assert "https://example.org/execute" in body["content"] and "private" not in str(body)
        assert ("4 小时" in body["title"]) == (kind == "four_hours")
    monkeypatch.setenv("DAILY_PLAN_NOTIFICATION_CHANNEL", "auto")
    assert getattr(configured_sender(), "channel", None) != "pushplus"


@pytest.mark.parametrize("response", [b'{"code":905,"msg":"secret"}', b'{"code":200}', b"secret", b"[]", OSError("secret")])
def test_pushplus_failures_are_redacted(response):
    from app.services.notification_channels import PushPlusSender

    sender = PushPlusSender("secret", "https://example.org")
    sender._opener = Mock()
    if isinstance(response, Exception):
        sender._opener.open.side_effect = response
    else:
        sender._opener.open.return_value = io.BytesIO(response)
    with pytest.raises(RuntimeError) as failure:
        sender({})
    assert "secret" not in str(failure.value)


def test_pushplus_configuration_guides_stay_in_sync():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]

    def section(path):
        content = (root / path).read_text(encoding="utf-8")
        return content.split("## PushPlus 微信通知\n", 1)[1].split("\n## ", 1)[0].strip()

    summary = section("README.md")
    assert summary == section("docs/pushplus.md")
    example = (root / "deploy/daily-plan.env.example").read_text(encoding="utf-8")
    for key in ("DAILY_PLAN_NOTIFICATION_CHANNEL", "DAILY_PLAN_PUSHPLUS_TOKEN", "DAILY_PLAN_PUBLIC_URL"):
        assert key in summary
        assert f"\n{key}=" in example
    assert "\nDAILY_PLAN_PUSHPLUS_TOKEN=\n" in example
