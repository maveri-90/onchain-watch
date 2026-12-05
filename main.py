#!/usr/bin/env python3
"""onchain-watch: ブロックチェーン上の重要な動きを監視して通知する。

  python main.py watch            # 新しいブロックを1分ごとに確認し続ける
  python main.py watch --once     # 前回の続きから最新ブロックまで1回だけ確認（定期実行用）
  python main.py scan --from 631058 --to 631058   # 過去のブロックを指定して確認（検証用）

終了コード（scan）: 0 = 異常なし・参考情報のみ, 10 = 警告, 20 = 重大, 1 = エラー
終了コード（watch --once）: 「やること」で返す。0 = なし（記録のみ）, 10 = 買うのを控える, 20 = 買わない・保有0%へ, 1 = エラー
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from onchain_watch import notify  # noqa: E402
from onchain_watch.action import daily_summary, decide, jst_now, write_action_file  # noqa: E402
from onchain_watch.api import ChainAPI  # noqa: E402
from onchain_watch.watcher import LEVELS, State, describe, run_scan  # noqa: E402
from onchain_watch.watchlist import check_watchlist, follow_old_coin_moves, classify_moves, describe_moves, load_watchlist, to_record  # noqa: E402

EXIT = {"none": 0, "info": 0, "warning": 10, "critical": 20}
ACTION_EXIT = {"none": 0, "caution": 10, "stop": 20}


def _cfg(a) -> dict:
    return {"max_prev_height": a.max_prev_height, "warn_btc": a.warn_btc, "critical_btc": a.critical_btc}


def _alert(level: str, moves: list, a) -> None:
    if not moves:
        return
    total = sum(m.value_btc for m in moves)
    title = f"サトシ時代（ブロック {a.max_prev_height:,} 以前）のコインが動きました: {len(moves)}件 / 合計 {total:,.2f} BTC"
    notify.send(level, title, describe(moves))
    if level == "critical" and a.halt_file:
        os.makedirs(os.path.dirname(a.halt_file) or ".", exist_ok=True)
        Path(a.halt_file).write_text(f"onchain-watch: {title}\n", encoding="utf-8")
        print(f"⛔ 緊急停止ファイルを作成しました: {a.halt_file}")


def _watchlist(api, a, after: int, to: int, derived: dict) -> tuple[str, list]:
    """監視リストのアドレスの動きを確認し、(警戒レベル, 動き) を返す（監視リストが空なら何もしない）。"""
    entities = load_watchlist(a.watchlist)
    if not any(e.monitor for e in entities):
        return "none", []
    n = sum(len(e.addresses) for e in entities if e.monitor) + sum(
        1 for d in derived.values() if any(e.label == d["entity"] and e.monitor for e in entities))
    print(f"👀 監視リスト: {len([e for e in entities if e.monitor])}件の対象・{n}アドレス（ブロック {after + 1}〜{to}）")
    moves = check_watchlist(api, entities, after, to, derived, follow_min_btc=a.follow_min_btc)
    level = classify_moves(moves, a.wl_info_btc, a.wl_warn_btc, a.wl_warn_exchange_btc)
    if moves:
        if a.alert_log:
            os.makedirs(os.path.dirname(a.alert_log) or ".", exist_ok=True)
            with open(a.alert_log, "a", encoding="utf-8") as f:
                for m in moves:
                    f.write(json.dumps(to_record(m, level), ensure_ascii=False) + "\n")
        total = sum(m.sent_btc for m in moves)
        title = f"監視リストの対象が送金しました: {len(moves)}件 / 合計 {total:,.2f} BTC"
        if level == "none":
            print(title + "（小口のため通知なし）")
        else:
            notify.send(level, title, describe_moves(moves))
    else:
        print("  監視リストの対象に動きはありません")
    return level, moves


def _report_action(a, state, act) -> int:
    """「やること」を表示・保存し、終了コードを返す。新しいブロックがなかった回も、継続中の合図を表示する。"""
    if act is None:
        act = decide("none", [], [], state.data, stop_exchange_btc=a.stop_exchange_btc)
        state.save(state.last_height)
    print()
    print(act.headline)
    for r in act.reasons:
        print(f"  - {r}")
    if act.active != "none" and act.level == "none":
        print(f"  （理由: {act.active_reason}）")
    print(f"ACTION={act.active} NEW={act.level}")
    if a.action_file:
        write_action_file(a.action_file, act)
    if a.summary:
        print()
        print(daily_summary(a.alert_log, hours=a.summary_hours))
    return ACTION_EXIT[act.level]


def cmd_scan(a) -> int:
    api = ChainAPI()
    print(f"🔍 ブロック {a.from_height} 〜 {a.to_height} を確認します")
    level, moves = run_scan(api, range(a.from_height, a.to_height + 1), _cfg(a), a.alert_log)
    _alert(level, moves, a)
    print(f"結果: {level}（{len(moves)}件）")
    wl, _ = _watchlist(api, a, a.from_height - 1, a.to_height, {})
    return max(EXIT[level], EXIT[wl])


def cmd_watch(a) -> int:
    api = ChainAPI()
    state = State(a.state)
    worst = "none"
    old_level, old_all, wl_all = "none", [], []
    while True:
        try:
            tip = api.tip_height()
            start = state.last_height + 1 if state.last_height is not None else (a.start_height or tip)
            end = min(tip, start + a.max_blocks - 1)
            if start <= end:
                level, moves = run_scan(api, range(start, end + 1), _cfg(a), a.alert_log)
                _alert(level, moves, a)
                derived = state.data.setdefault("watch_derived", {})
                if moves:
                    added = follow_old_coin_moves(api, moves, derived)
                    if added:
                        print(f"  ＋ 移動先 {len(added)}件を追跡対象に加えました")
                wl, wl_moves = _watchlist(api, a, start - 1, end, derived)
                old_level = max(old_level, level, key=LEVELS.index)
                old_all += moves
                wl_all += wl_moves
                if a.once:  # 「やること」を決めてから状態を保存する
                    act = decide(old_level, old_all, wl_all, state.data, stop_exchange_btc=a.stop_exchange_btc)
                state.save(end)
                worst = max(worst, level, wl, key=LEVELS.index)
                if end < tip:
                    print(f"  （未確認のブロックが {tip - end} 件残っています。次回続きから確認します）")
                    if not a.once:
                        continue
            elif a.once:
                print(f"新しいブロックはありません（最新 {tip}）")
        except Exception as e:
            print(f"❌ エラー: {e}")
            sys.stdout.flush()
            if a.once:
                return 1
        sys.stdout.flush()
        if a.once:
            return _report_action(a, state, locals().get("act"))
        time.sleep(a.interval)


def main() -> int:
    ap = argparse.ArgumentParser(description="ブロックチェーン監視")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ["watch", "scan"]:
        p = sub.add_parser(name)
        p.add_argument("--max-prev-height", type=int, default=100_000,
                       help="この高さ以前に作られた P2PK のコインを「サトシ時代」とみなす（既定 100,000 ≒ 2010年末）")
        p.add_argument("--warn-btc", type=float, default=50, help="合計がこの BTC 以上で警告")
        p.add_argument("--critical-btc", type=float, default=500, help="合計がこの BTC 以上で重大")
        p.add_argument("--alert-log", default="state/alerts.jsonl", help="検出した移動の記録先")
        p.add_argument("--watchlist", default="watchlist.json", help="重要人物・機関の監視リスト")
        p.add_argument("--wl-info-btc", type=float, default=10, help="監視リスト: 1対象の送金合計がこの BTC 以上で参考情報")
        p.add_argument("--wl-warn-btc", type=float, default=100, help="監視リスト: 1対象の送金合計がこの BTC 以上で警告")
        p.add_argument("--wl-warn-exchange-btc", type=float, default=50,
                       help="監視リスト: 1対象から取引所への送金がこの BTC 以上で警告")
        p.add_argument("--follow-min-btc", type=float, default=100,
                       help="監視リスト: この BTC 以上の送り先（未知のアドレス）を自動で追跡対象に加える")
        p.add_argument("--halt-file", default=None,
                       help="重大レベルで作成するファイル（例: ひげとりbot の trading_data/HALT）")
    w = sub.choices["watch"]
    w.add_argument("--once", action="store_true", help="1回だけ確認して終了")
    w.add_argument("--interval", type=int, default=60, help="確認の間隔（秒）")
    w.add_argument("--state", default="state/watch_state.json")
    w.add_argument("--start-height", type=int, default=None, help="初回に確認を始めるブロック高（既定: 最新）")
    w.add_argument("--max-blocks", type=int, default=12, help="1回に確認する最大ブロック数")
    w.add_argument("--action-file", default=None, help="いま有効な「やること」を保存する JSON")
    w.add_argument("--stop-exchange-btc", type=float, default=1000,
                   help="監視対象から取引所へ、同じ日にこの BTC 以上で「買わない・保有0%%へ」")
    w.add_argument("--summary", action="store_true", help="直近のまとめも表示する（定時報告用）")
    w.add_argument("--summary-hours", type=int, default=24, help="まとめの対象期間（時間）")
    s = sub.choices["scan"]
    s.add_argument("--from", dest="from_height", type=int, required=True)
    s.add_argument("--to", dest="to_height", type=int, required=True)
    a = ap.parse_args()
    try:
        return cmd_scan(a) if a.cmd == "scan" else cmd_watch(a)
    except KeyboardInterrupt:
        print("\n✋ 停止しました")
        return 0


if __name__ == "__main__":
    sys.exit(main())
