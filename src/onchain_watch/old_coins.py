"""サトシ時代（初期）のコインの移動を検出する。

初期のコインの多くは P2PK（公開鍵がそのまま見える形式）で、量子コンピュータで秘密鍵が
求められるようになった場合に最初に狙われると考えられている。所有者が長年動かしていない
これらのコインが動くことは、「暗号が破られた」可能性を示す最も直接的な兆候の1つ。
（もちろん、正当な所有者が動かしただけのこともある。2020-05-20 の 50BTC の移動など）
"""
from __future__ import annotations

from dataclasses import dataclass

from onchain_watch.api import ChainAPI
from onchain_watch.rawblock import Tx, looks_like_p2pk_spend

SAT = 100_000_000


@dataclass
class OldCoinMove:
    block_height: int
    block_time: int
    txid: str
    vin: int
    prev_txid: str
    prev_vout: int
    prev_height: int
    prev_time: int
    prev_type: str
    value_btc: float
    from_coinbase: bool


def find_old_coin_moves(api: ChainAPI, txs: list[Tx], block_height: int, block_time: int,
                        max_prev_height: int = 100_000) -> list[OldCoinMove]:
    """ブロック内の取引から、max_prev_height 以前に作られた P2PK 出力の使用を探す。
    候補は scriptSig の形で絞り込み、元の出力を API で確認する（候補は通常ごく少数）。"""
    out = []
    for tx in txs:
        if tx.is_coinbase:
            continue
        for i, txin in enumerate(tx.inputs):
            if not looks_like_p2pk_spend(txin):
                continue
            prev = api.tx(txin.prev_txid)
            st = prev.get("status", {})
            vout = prev["vout"][txin.prev_vout]
            h = st.get("block_height")
            if vout.get("scriptpubkey_type") != "p2pk" or h is None or h > max_prev_height:
                continue
            is_cb = bool(prev["vin"]) and prev["vin"][0].get("is_coinbase", False)
            out.append(OldCoinMove(block_height, block_time, tx.txid, i, txin.prev_txid, txin.prev_vout,
                                   h, st.get("block_time", 0), "p2pk", vout["value"] / SAT, is_cb))
    return out


def classify(total_btc: float, warn_btc: float = 50, critical_btc: float = 500) -> str:
    """1回の確認で見つかった合計額から警戒レベルを決める。"""
    if total_btc >= critical_btc:
        return "critical"
    if total_btc >= warn_btc:
        return "warning"
    return "info" if total_btc > 0 else "none"
