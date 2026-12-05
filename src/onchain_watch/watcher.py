"""新しいブロックを順に確認する本体。確認済みのブロック高は JSON に保存する。"""
from __future__ import annotations

import json
import os
from dataclasses import asdict
from datetime import datetime, timezone

from onchain_watch.api import ChainAPI
from onchain_watch.old_coins import classify, find_old_coin_moves
from onchain_watch.rawblock import parse_block

LEVELS = ["none", "info", "warning", "critical"]


def _fmt_time(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M")


def scan_block(api: ChainAPI, height: int, max_prev_height: int) -> tuple[dict, list]:
    h = api.block_hash(height)
    info = api.block(h)
    block_hash, txs = parse_block(api.raw_block(h))
    if block_hash != h:
        raise RuntimeError(f"ブロック {height} のハッシュが一致しません")
    moves = find_old_coin_moves(api, txs, height, info["timestamp"], max_prev_height)
    return info, moves


def run_scan(api: ChainAPI, heights, cfg: dict, alert_log: str | None = None) -> tuple[str, list]:
    """指定したブロック高を順に確認し、(最も高い警戒レベル, 見つかった移動) を返す。"""
    all_moves = []
    for height in heights:
        info, moves = scan_block(api, height, cfg["max_prev_height"])
        total = sum(m.value_btc for m in moves)
        mark = f"  🔎 {len(moves)}件 {total:,.2f} BTC" if moves else ""
        print(f"  block {height} ({_fmt_time(info['timestamp'])}) 取引 {info['tx_count']}件{mark}")
        all_moves.extend(moves)
    total = sum(m.value_btc for m in all_moves)
    level = classify(total, cfg["warn_btc"], cfg["critical_btc"])
    if alert_log and all_moves:
        os.makedirs(os.path.dirname(alert_log) or ".", exist_ok=True)
        with open(alert_log, "a", encoding="utf-8") as f:
            for m in all_moves:
                f.write(json.dumps({**asdict(m), "level": level}, ensure_ascii=False) + "\n")
    return level, all_moves


def describe(moves: list) -> str:
    lines = []
    for m in moves[:20]:
        lines.append(f"- {m.value_btc:,.2f} BTC（{_fmt_time(m.prev_time)} 作成、ブロック {m.prev_height}"
                     f"{'、採掘報酬' if m.from_coinbase else ''}）→ ブロック {m.block_height} で移動"
                     f"\n  https://mempool.space/tx/{m.txid}")
    if len(moves) > 20:
        lines.append(f"…ほか {len(moves) - 20} 件")
    return "\n".join(lines)


class State:
    def __init__(self, path: str):
        self.path = path
        self.data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.data = json.load(f)

    @property
    def last_height(self):
        return self.data.get("last_height")

    def save(self, last_height: int) -> None:
        self.data["last_height"] = last_height
        self.data["updated_at"] = datetime.now(timezone.utc).isoformat()
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
