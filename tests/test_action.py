import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from onchain_watch.action import  JST, daily_summary, decide  # noqa: E402
from onchain_watch.watchlist import OLD_COIN_ENTITY, EntityMove  # noqa: E402

NOW = datetime(2026, 12, 5, 22, 0, tzinfo=JST)


class Old:
    def __init__(self, btc):
        self.value_btc = btc


def mv(entity, sent, to_ex=0.0, likely=False):
    return EntityMove(entity=entity, category="government", txid="t", block_height=1, block_time=0,
                      sent_btc=sent, to_exchange_btc=to_ex, likely_exchange=likely)


def test_old_coin_move_alone_is_record_only():
    st = {}
    a = decide("warning", [Old(50)] * 7, [], st, NOW)
    assert a.level == "none" and a.active == "none"
    assert a.headline == "やること: なし（記録のみ）"
    assert "記録のみ" in a.reasons[0]


def test_old_coin_critical_is_stop():
    a = decide("critical", [Old(50)] * 12, [], {}, NOW)
    assert a.level == "stop" and a.until == "2026-12-12 22:00"


def test_old_coin_destination_to_exchange_is_caution():
    a = decide("none", [], [mv(OLD_COIN_ENTITY, 50, likely=True)], {}, NOW)
    assert a.level == "caution" and "推定" in a.reasons[0]
    assert "新しく買うのを控える" in a.headline and "【新規】" in a.headline


def test_entity_to_exchange_accumulates_per_day():
    st = {}
    a = decide("none", [], [mv("米国政府", 600, to_ex=600)], st, NOW)
    assert a.level == "none"
    a = decide("none", [], [mv("米国政府", 500, to_ex=500)], st, NOW + timedelta(hours=1))
    assert a.level == "stop" and "本日合計 1,100" in a.reasons[0]
    # 翌日は別に数える
    a = decide("none", [], [mv("米国政府", 600, to_ex=600)], st, NOW + timedelta(days=1))
    assert a.level == "none" and a.active == "stop"


def test_entity_send_not_to_exchange_is_record_only():
    a = decide("none", [], [mv("米国政府", 5000)], {}, NOW)
    assert a.level == "none" and a.active == "none"


def test_active_action_persists_then_expires():
    st = {}
    decide("none", [], [mv(OLD_COIN_ENTITY, 20, to_ex=20)], st, NOW)
    a = decide("none", [], [], st, NOW + timedelta(days=3))
    assert a.level == "none" and a.active == "caution" and "【継続中】" in a.headline
    a = decide("none", [], [], st, NOW + timedelta(days=7, minutes=1))
    assert a.active == "none"


def test_weaker_signal_does_not_override_stop():
    st = {}
    decide("critical", [Old(600)], [], st, NOW)
    a = decide("none", [], [mv(OLD_COIN_ENTITY, 20, to_ex=20)], st, NOW + timedelta(days=1))
    assert a.level == "caution" and a.active == "stop" and a.until == "2026-12-12 22:00"


def test_daily_summary(tmp_path):
    import json
    p = tmp_path / "alerts.jsonl"
    t = int(NOW.timestamp()) - 3600
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [
        {"block_time": t, "value_btc": 50.0, "level": "warning"},
        {"block_time": t, "kind": "watchlist", "entity": "米国政府", "sent_btc": 10, "to_exchange_btc": 10},
        {"block_time": t - 86400 * 2, "value_btc": 50.0},
    ]), encoding="utf-8")
    s = daily_summary(str(p), NOW)
    assert "1件・50 BTC" in s and "米国政府: 1件" in s
