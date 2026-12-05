#!/usr/bin/env python3
"""onchain-watch: ブロックチェーン上の重要な動きを監視して通知する。

  python main.py watch            # 新しいブロックを1分ごとに確認し続ける
  python main.py watch --once     # 前回の続きから最新ブロックまで1回だけ確認（定期実行用）
  python main.py scan --from 631058 --to 631058   # 過去のブロックを指定して確認（検証用）

終了コード（watch --once / scan）: 0 = 異常なし・参考情報のみ, 10 = 警告, 20 = 重大, 1 = エラー
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from onchain_watch import notify  # noqa: E402
from onchain_watch.api import ChainAPI  # noqa: E402
from onchain_watch.watcher import LEVELS, State, describe, run_scan  # noqa: E402
from onchain_watch.watchlist import check_watchlist, follow_old_coin_moves, classify_moves, describe_moves, load_watchlist, to_record  # noqa: E402

EXIT = {"none": 0, "info": 0, "warning": 10, "critical": 20}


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


def _watchlist(api, a, after: int, to: int, derived: dict) -> str:
    """監視リストのアドレスの動きを確認し、警戒レベルを返す（監視リストが空なら何もしない）。"""
    entities = load_watchlist(a.watchlist)
    if not any(e.monitor for e in entities):
        return "none"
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
    return level


def cmd_scan(a) -> int:
    api = ChainAPI()
    print(f"🔍 ブロック {a.from_height} 〜 {a.to_height} を確認します")
    level, moves = run_scan(api, range(a.from_height, a.to_height + 1), _cfg(a), a.alert_log)
    _alert(level, moves, a)
    print(f"結果: {level}（{len(moves)}件）")
    wl = _watchlist(api, a, a.from_height - 1, a.to_height, {})
    return max(EXIT[level], EXIT[wl])


def cmd_watch(a) -> int:
    api = ChainAPI()
    state = State(a.state)
    worst = "none"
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
                wl = _watchlist(api, a, start - 1, end, derived)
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
            return EXIT[worst]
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
