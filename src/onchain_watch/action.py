"""検出した動きを「やること」に変換する。

メールで「動きました」と知らせるだけでは行動に移せないため、毎回の確認結果を次の3段階にまとめる。
検証前の暫定ルール（docs/action_rules.md）。検証（研究ログ #7）の結果で更新する。

  none    : やること なし（記録のみ）。通知しない
  caution : 7日間、新しく買わない（持っていればそのまま）
  stop    : 7日間、持っていれば全部売る・新しく買わない

ルール:
  1. サトシ時代のコインの移動そのもの（取引所ではない新しいアドレスへ）      → none
     ただし JST の1日に、初期の採掘報酬（ブロック 0〜100,000）が4件以上使われた
     （研究ログ #7 の E1。事前登録の基準で「3日間 保有0%」を採用。7日以内の再発は数えない） → stop（3日間）
     1回の確認で合計 critical_btc（既定500 BTC）以上                         → stop（7日間）
  2. サトシ時代のコインの移動先（追跡中）から取引所へ（推定を含む）            → caution
  3. 政府などの監視対象から取引所へ（推定を含む）、同じ対象・同じ日（JST）に
     合計 1,000 BTC 以上                                                      → stop（事前登録 H-B）
  4. それ以外                                                                 → none

一度出した caution / stop は期限まで続く。期限内に、より強い合図か、同じ強さで期限の遅い合図が出たら置き換える。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
RANK = {"none": 0, "caution": 1, "stop": 2}
TEXT = {
    "none": "なし（記録のみ）",
    "caution": "新しく買わない（持っていればそのまま）",
    "stop": "持っていれば全部売る・新しく買わない",
}
HOLD_DAYS = 7
E1_COUNT, E1_HOLD_DAYS, E1_COOLDOWN = 4, 3, 7   # 研究ログ #7（変更しない）


@dataclass
class Action:
    level: str = "none"          # 今回の確認で新たに出た合図
    reasons: list = field(default_factory=list)
    active: str = "none"         # 期限内のものを含めた、いま有効な合図
    until: str = ""              # 有効な合図の期限（JST、YYYY-MM-DD HH:MM）
    active_reason: str = ""

    @property
    def headline(self) -> str:
        if self.active == "none":
            return f"やること: {TEXT['none']}"
        new = "【新規】" if self.level != "none" else "【継続中】"
        return f"やること: {new}{self.until} JST まで、{TEXT[self.active]}"


def jst_now(ts: float | None = None) -> datetime:
    return datetime.fromtimestamp(ts, JST) if ts is not None else datetime.now(JST)


def decide(old_level: str, old_moves: list, wl_moves: list, state: dict,
           now: datetime | None = None, stop_exchange_btc: float = 1000.0) -> Action:
    """今回の確認結果から合図を決め、state["action"] と state["exchange_daily"] を更新する。"""
    from onchain_watch.watchlist import OLD_COIN_ENTITY

    now = now or jst_now()
    act = Action()

    days = {"v": 0}

    def raise_to(level: str, reason: str, hold: int = HOLD_DAYS) -> None:
        act.reasons.append(reason)
        if RANK[level] > RANK[act.level] or (level == act.level and hold > days["v"]):
            if RANK[level] > RANK[act.level]:
                days["v"] = 0
            act.level = level
            days["v"] = max(days["v"], hold)

    # 1. サトシ時代のコインそのもの
    if old_moves:
        total = sum(m.value_btc for m in old_moves)
        od = state.setdefault("old_daily", {})
        for m in old_moves:
            if m.from_coinbase and m.prev_height <= 100_000:
                day = jst_now(m.block_time).strftime("%Y-%m-%d")
                od[day] = od.get(day, 0) + 1
        for d in list(od):
            if d < (now - timedelta(days=10)).strftime("%Y-%m-%d"):
                del od[d]
        e1_days = sorted(d for d, n in od.items() if n >= E1_COUNT)
        last = state.get("e1_last", "")
        fired = [d for d in e1_days if not last or d > (datetime.strptime(last, "%Y-%m-%d")
                                                         + timedelta(days=E1_COOLDOWN)).strftime("%Y-%m-%d")]
        if old_level == "critical":
            raise_to("stop", f"サトシ時代のコインが1回の確認で合計 {total:,.0f} BTC 動いた（大量）")
        if fired:
            state["e1_last"] = fired[-1]
            raise_to("stop", f"初期の採掘報酬が {fired[-1]} に {od[fired[-1]]}件 使われた（E1: 1日4件以上。"
                             f"過去の検証で、その後3日間は平常時より下がる傾向）", E1_HOLD_DAYS)
        elif old_level != "critical":
            act.reasons.append(f"サトシ時代のコインが {len(old_moves)}件・{total:,.0f} BTC 動いた"
                               f"（取引所ではない新しいアドレスへ。保管先の移し替えとみなし記録のみ）")

    # 2・3. 監視リスト
    daily = state.setdefault("exchange_daily", {})
    today = now.strftime("%Y-%m-%d")
    for d in list(daily):
        if d < (now - timedelta(days=3)).strftime("%Y-%m-%d"):
            del daily[d]
    for m in wl_moves:
        to_ex = m.sent_btc if m.likely_exchange else m.to_exchange_btc
        if to_ex <= 0:
            continue
        guess = "（推定）" if m.likely_exchange and not m.to_exchange_btc else ""
        if m.entity == OLD_COIN_ENTITY:
            raise_to("caution", f"サトシ時代のコインの移動先から取引所へ {to_ex:,.2f} BTC{guess}")
            continue
        day = daily.setdefault(today, {})
        day[m.entity] = day.get(m.entity, 0.0) + to_ex
        if day[m.entity] >= stop_exchange_btc:
            raise_to("stop", f"{m.entity} から取引所へ 本日合計 {day[m.entity]:,.0f} BTC{guess}")
        else:
            act.reasons.append(f"{m.entity} から取引所へ {to_ex:,.2f} BTC{guess}"
                               f"（本日合計 {day[m.entity]:,.0f} BTC。{stop_exchange_btc:,.0f} BTC 未満のため記録のみ）")

    # 期限つきで保持する
    cur = state.get("action") or {}
    if cur and cur.get("until", "") <= now.strftime("%Y-%m-%d %H:%M"):
        cur = {}
    new_until = (now + timedelta(days=days["v"] or HOLD_DAYS)).strftime("%Y-%m-%d %H:%M")
    cur_rank = RANK.get(cur.get("level", "none"), 0)
    if act.level != "none" and (RANK[act.level] > cur_rank
                                or (RANK[act.level] == cur_rank and new_until > cur.get("until", ""))):
        cur = {"level": act.level, "until": new_until,
               "reason": act.reasons[-1] if act.reasons else "", "since": now.strftime("%Y-%m-%d %H:%M")}
    state["action"] = cur
    act.active = cur.get("level", "none")
    act.until = cur.get("until", "")
    act.active_reason = cur.get("reason", "")
    return act


def write_action_file(path: str, act: Action, now: datetime | None = None) -> None:
    """ほかの仕組み（売買ボットなど）が読めるよう、いま有効な合図を JSON で保存する。"""
    now = now or jst_now()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"active": act.active, "until_jst": act.until, "reason": act.active_reason,
                   "text": TEXT[act.active], "updated_jst": now.strftime("%Y-%m-%d %H:%M")},
                  f, ensure_ascii=False, indent=1)


def daily_summary(alert_log: str, now: datetime | None = None, hours: int = 24) -> str:
    """直近 hours 時間に記録した動きのまとめ（1日1回の報告用）。"""
    now = now or jst_now()
    since = (now - timedelta(hours=hours)).timestamp()
    old, wl = [], {}
    if os.path.exists(alert_log):
        with open(alert_log, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("block_time", 0) < since:
                    continue
                if r.get("kind") == "watchlist":
                    s = wl.setdefault(r["entity"], [0, 0.0, 0.0])
                    s[0] += 1
                    s[1] += r.get("sent_btc", 0)
                    s[2] += r.get("sent_btc", 0) if r.get("likely_exchange") else r.get("to_exchange_btc", 0)
                else:
                    old.append(r)
    span = f"{hours // 24}日間" if hours % 24 == 0 and hours > 24 else f"{hours}時間"
    lines = [f"直近{span}のまとめ:"]
    if old:
        lines.append(f"- サトシ時代のコイン: {len(old)}件・{sum(r.get('value_btc', 0) for r in old):,.0f} BTC が移動")
    for ent, (n, sent, ex) in wl.items():
        lines.append(f"- {ent}: {n}件・{sent:,.2f} BTC を送金（うち取引所へ {ex:,.2f} BTC）")
    if len(lines) == 1:
        lines.append("- 記録した動きはありません")
    return "\n".join(lines)
