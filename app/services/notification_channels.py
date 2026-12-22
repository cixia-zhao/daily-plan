"""Server-only WeCom transport and shared reminder messages."""
from __future__ import annotations

import html
import json
import os
import time
from threading import Lock
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


def reminder_message(reminder, public_url: str | None):
    if reminder.get("kind") == "four_hours":
        title = "学习计时已满 4 小时"
        task = (reminder.get("task_title") or "当前任务")[:48]
        message = f"「{task}」已连续计时 4 小时，还在学吗？计时仍在继续。"
    else:
        title = "该回来学习了"
        message = f"{reminder['label_name'] or '休息'}时间到了，方便时回来继续学习。计时仍在继续。"
    link = f"{public_url}/execute?" + urlencode({"date": reminder["plan_date"]}) if public_url else None
    return title, message, link


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class WeComSender:
    channel = "wecom"
    origin = "https://qyapi.weixin.qq.com/cgi-bin"

    def __init__(self, corp_id: str, corp_secret: str, agent_id: int, to_user: str, public_url: str):
        self._corp_id = corp_id
        self._corp_secret = corp_secret
        self._agent_id = agent_id
        self._to_user = to_user
        self._public_url = public_url
        self._lock = Lock()
        self._token: str | None = None
        self._refresh_at = 0.0
        self._opener = build_opener(ProxyHandler({}), _NoRedirects())

    @classmethod
    def from_environment(cls):
        def setting(name):
            return os.getenv("DAILY_PLAN_WECOM_" + name, "").strip()

        corp_id, secret, to_user = setting("CORP_ID"), setting("CORP_SECRET"), setting("TO_USER")
        public_url = (setting("PUBLIC_URL") or os.getenv("DAILY_PLAN_PUBLIC_URL", "").strip()).rstrip("/")
        try:
            agent = int(setting("AGENT_ID"))
            url = urlsplit(public_url)
            if not (0 < agent <= 2_147_483_647 and corp_id and secret and to_user and "@all" not in to_user.split("|")
                    and url.scheme == "https" and url.hostname and url.username is None and not url.query and not url.fragment):
                return None
        except ValueError:
            return None
        return cls(corp_id, secret, agent, to_user, public_url)

    def _request(self, path, query, payload=None):
        url = f"{self.origin}/{path}?" + urlencode(query)
        # urllib does not log request URLs. No response or exception carrying credentials leaves this method.
        try:
            data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
            request = Request(url, data=data, headers={"Content-Type": "application/json"})
            with self._opener.open(request, timeout=3) as response:
                result = json.loads(response.read(32_768))
            if isinstance(result, dict):
                return result
        except (OSError, ValueError):
            pass
        raise RuntimeError("企业微信请求未确认") from None

    def _access_token(self, rejected=None):
        with self._lock:
            if self._token is not None and self._token != rejected and time.monotonic() < self._refresh_at:
                return self._token
            data = self._request("gettoken", {"corpid": self._corp_id, "corpsecret": self._corp_secret})
            token, duration = data.get("access_token"), data.get("expires_in")
            if data.get("errcode") != 0 or not isinstance(token, str) or not token or not isinstance(duration, int) or duration <= 0:
                raise RuntimeError("企业微信令牌未确认")
            self._token = token
            self._refresh_at = time.monotonic() + (duration - min(60, duration / 2))
            return token

    def __call__(self, reminder):
        title, message, link = reminder_message(reminder, self._public_url)
        payload = {
            "touser": self._to_user, "agentid": self._agent_id, "msgtype": "textcard",
            "textcard": {"title": title, "description": html.escape(message), "url": link, "btntxt": "打开今日航线"},
        }
        token = self._access_token()
        result = self._request("message/send", {"access_token": token}, payload)
        if result.get("errcode") in (40014, 42001):
            result = self._request("message/send", {"access_token": self._access_token(rejected=token)}, payload)
        if result.get("errcode") != 0 or result.get("invaliduser") or result.get("unlicenseduser"):
            raise RuntimeError("企业微信未确认收件")


class PushPlusSender:
    channel = "pushplus"

    def __init__(self, token: str, public_url: str):
        self._token = token
        self._base = public_url.rstrip("/")
        self._link = html.escape(public_url.rstrip("/") + "/execute", quote=True)
        self._opener = build_opener(ProxyHandler({}), _NoRedirects())

    @classmethod
    def from_environment(cls):
        token = os.getenv("DAILY_PLAN_PUSHPLUS_TOKEN", "").strip()
        base = os.getenv("DAILY_PLAN_PUBLIC_URL", "").strip()
        try:
            url = urlsplit(base)
            if (not token or url.scheme != "https" or not url.hostname or url.username is not None
                    or url.query or url.fragment):
                return None
        except ValueError:
            return None
        return cls(token, base)

    def send(self, title: str, *, link=None):
        target = self._link if not link else html.escape(self._base+link if link.startswith("/") else link, quote=True)
        caption = "打开 Hub" if link and link.startswith("https://") else "打开今日航线"
        payload = {
            "token": self._token, "channel": "wechat", "template": "html",
            "title": title, "content": f'<p>{html.escape(title)}</p><a href="{target}">{caption}</a>',
        }
        request = Request("https://www.pushplus.plus/send", data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=5) as response:
                result = json.loads(response.read(32768))
        except (OSError, ValueError):
            raise RuntimeError("PushPlus 请求未确认") from None
        if not isinstance(result, dict):
            raise RuntimeError("PushPlus 响应无效")
        code = result.get("code")
        if code != 200 or not result.get("data"):
            if code == 905:
                raise RuntimeError("PushPlus 要求先完成实名认证")
            raise RuntimeError("PushPlus 未确认受理，请检查令牌及发送额度")

    def __call__(self, reminder):
        # Only the fixed reminder type leaves the server, never activity names or records.
        title = "学习计时已满 4 小时，请核对" if reminder.get("kind") == "four_hours" else "休息或生活计时已到，请核对"
        self.send(title)
