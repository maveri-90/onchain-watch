#!/usr/bin/env python3
"""研究用: 初期ブロック（既定 0〜100,000）の採掘報酬が「いつ使われたか」を公開 API で集める。

  python research/collect_old_coin_spends.py                 # 続きから集める
  python research/collect_old_coin_spends.py --max-minutes 100

出力: data/research/early_coinbase_spends.csv（1ブロック1行、途中で止めても続きから再開できる）
  height, block_time, coinbase_txid, n_outputs, spent_outputs, spend_txid, spend_height, spend_time

注意:
  - 対象は採掘報酬（coinbase）のみ。2010年の通常の取引で作られた P2PK は含まない
  - 金額は 50 BTC として扱う（初期は手数料がほぼゼロ）
  - 相手のサーバーに負担をかけないよう、同時接続数と間隔を抑える
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from onchain_watch.api import ChainAPI  # noqa: E402

OUT = ROOT / "data/research/early_coinbase_spends.csv"
COLS = ["height", "block_time", "coinbase_txid", "n_outputs", "spent_outputs",
        "spend_txid", "spend_height", "spend_time"]


def done_heights() -> set[int]:
    if not OUT.exists():
        return set()
    with open(OUT, encoding="utf-8") as f:
        return {int(r["height"]) for r in csv.DictReader(f)}


def one_block(api: ChainAPI, b: dict) -> dict:
    txid = b["merkle_root"] if b["tx_count"] == 1 else api._get(f"/block/{b['id']}/txid/0").decode().strip()
    outs = json.loads(api._get(f"/tx/{txid}/outspends"))
    spent = [o for o in outs if o.get("spent")]
    first = min(spent, key=lambda o: o.get("status", {}).get("block_height", 10**9)) if spent else None
    st = (first or {}).get("status", {})
    return {"height": b["height"], "block_time": b["timestamp"], "coinbase_txid": txid,
            "n_outputs": len(outs), "spent_outputs": len(spent),
            "spend_txid": (first or {}).get("txid", ""), "spend_height": st.get("block_height", ""),
            "spend_time": st.get("block_time", "")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-height", type=int, default=0)
    ap.add_argument("--to-height", type=int, default=100_000)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--max-minutes", type=float, default=110)
    a = ap.parse_args()

    api = ChainAPI(retries=6)
    done = done_heights()
    todo = [h for h in range(a.from_height, a.to_height + 1) if h not in done]
    print(f"済み {len(done):,} / 残り {len(todo):,} ブロック", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    new = not OUT.exists()
    t0 = time.time()
    n = 0
    with open(OUT, "a", newline="", encoding="utf-8") as f, ThreadPoolExecutor(a.workers) as ex:
        w = csv.DictWriter(f, fieldnames=COLS)
        if new:
            w.writeheader()
        # /blocks/<h> は h から下へ10ブロック分を返す
        i = 0
        while i < len(todo):
            if (time.time() - t0) / 60 > a.max_minutes:
                print("時間切れ。次回は続きから再開します", flush=True)
                break
            chunk = todo[i:i + 60]
            i += 60
            want = set(chunk)
            heads = {}
            for top in sorted({min(max(chunk) , a.to_height) - k * 10 for k in range(7)}, reverse=True):
                if top < min(chunk):
                    continue
                for b in json.loads(api._get(f"/blocks/{top}")):
                    heads[b["height"]] = b
            missing = want - set(heads)
            for h in sorted(missing):  # 念のため個別に取得
                heads[h] = json.loads(api._get(f"/blocks/{h}"))[0]
            rows = list(ex.map(lambda h: one_block(api, heads[h]), sorted(want)))
            for r in rows:
                w.writerow(r)
            f.flush()
            n += len(rows)
            if n % 1200 < 60:
                rate = n / max(time.time() - t0, 1)
                print(f"  {rows[-1]['height']:,} まで（今回 {n:,} 件、{rate:.1f} 件/秒）", flush=True)
    left = len(todo) - n
    print(f"今回 {n:,} 件。残り {left:,} 件", flush=True)
    return 0 if left == 0 else 3


if __name__ == "__main__":
    sys.exit(main())
