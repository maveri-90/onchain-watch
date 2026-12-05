#!/usr/bin/env python3
"""onchain-watch: ブロックチェーン上の重要な動きを監視して通知する。

  python main.py watch            # 新しいブロックを1分ごとに確認し続ける
  python main.py watch --once     # 前回の続きから最新ブロックまで1回だけ確認（定期実行用）
  python main.py scan --from 631058 --to 631058   # 過去のブロックを指定して確認（検証用）

終了コード（watch --once / scan）: 0 = 異常なし・参考情報のみ, 10 = 警告, 20 = 重大, 1 = エラー
"""
import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from onchain_watch import notify  # noqa: E402
from onchain_watch.api import ChainAPI  # noqa: E402
from onchain_watch.watcher import LEVELS, State, describe, run_scan  # noqa: E402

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


def cmd_scan(a) -> int:
    api = ChainAPI()
    print(f"🔍 ブロック {a.from_height} 〜 {a.to_height} を確認します")
    level, moves = run_scan(api, range(a.from_height, a.to_height + 1), _cfg(a), a.alert_log)
    _alert(level, moves, a)
    print(f"結果: {level}（{len(moves)}件）")
    return EXIT[level]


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
                state.save(end)
                worst = max(worst, level, key=LEVELS.index)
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
