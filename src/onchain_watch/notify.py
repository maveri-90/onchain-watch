"""通知: 画面表示に加え、環境変数で指定された Discord / Slack の Webhook に送る。

  DISCORD_WEBHOOK_URL  : Discord の Webhook URL
  SLACK_WEBHOOK_URL    : Slack の Incoming Webhook URL
Webhook URL は秘密情報なので、コードや設定ファイルには書かず環境変数で渡すこと。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

LEVEL_MARK = {"info": "ℹ️", "warning": "⚠️", "critical": "🚨"}


def _post(url: str, payload: dict) -> None:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "onchain-watch"})
    urllib.request.urlopen(req, timeout=15).read()


def send(level: str, title: str, body: str) -> list[str]:
    """通知を送り、送信に失敗した先の一覧を返す（失敗しても処理は止めない）。"""
    text = f"{LEVEL_MARK.get(level, '')} [{level.upper()}] {title}\n{body}"
    print(text)
    sys.stdout.flush()
    failed = []
    targets = {"discord": (os.environ.get("DISCORD_WEBHOOK_URL"), lambda t: {"content": t[:1900]}),
               "slack": (os.environ.get("SLACK_WEBHOOK_URL"), lambda t: {"text": t})}
    for name, (url, fmt) in targets.items():
        if not url:
            continue
        try:
            _post(url, fmt(text))
        except Exception as e:
            failed.append(name)
            print(f"⚠️ {name} への通知に失敗しました: {type(e).__name__}")
    return failed
