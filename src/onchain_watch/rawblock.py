"""ビットコインの生ブロック（バイナリ）を解析する最小限のパーサー。

1ブロックの全取引を API で1件ずつ取得すると数百回のリクエストになるため、
ブロックを1回だけ取得してここで解析する。外部ライブラリには依存しない。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class TxIn:
    prev_txid: str      # 表示用（バイト順を反転した16進）
    prev_vout: int
    script_sig: bytes
    witness: list[bytes] = field(default_factory=list)


@dataclass
class TxOut:
    value_sat: int
    script_pubkey: bytes


@dataclass
class Tx:
    txid: str
    inputs: list[TxIn]
    outputs: list[TxOut]

    @property
    def is_coinbase(self) -> bool:
        return len(self.inputs) == 1 and self.inputs[0].prev_txid == "00" * 32


class _Reader:
    def __init__(self, b: bytes):
        self.b, self.i = b, 0

    def read(self, n: int) -> bytes:
        if self.i + n > len(self.b):
            raise ValueError("ブロックデータが途中で終わっています")
        out = self.b[self.i:self.i + n]
        self.i += n
        return out

    def u32(self) -> int:
        return int.from_bytes(self.read(4), "little")

    def u64(self) -> int:
        return int.from_bytes(self.read(8), "little")

    def varint(self) -> int:
        n = self.read(1)[0]
        if n < 0xFD:
            return n
        return int.from_bytes(self.read({0xFD: 2, 0xFE: 4, 0xFF: 8}[n]), "little")


def _dsha(b: bytes) -> bytes:
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def _parse_tx(r: _Reader) -> Tx:
    start = r.i
    version = r.read(4)
    segwit = r.b[r.i] == 0 and r.b[r.i + 1] == 1
    if segwit:
        r.read(2)
    ins_start = r.i
    ins = []
    for _ in range(r.varint()):
        prev = r.read(32)[::-1].hex()
        vout = r.u32()
        script = r.read(r.varint())
        r.read(4)  # sequence
        ins.append(TxIn(prev, vout, script))
    outs = []
    for _ in range(r.varint()):
        value = r.u64()
        outs.append(TxOut(value, r.read(r.varint())))
    ins_end = r.i
    if segwit:
        for txin in ins:
            txin.witness = [r.read(r.varint()) for _ in range(r.varint())]
    locktime = r.read(4)
    # txid は witness を除いた形式のハッシュ
    if segwit:
        base = version + r.b[ins_start:ins_end] + locktime
    else:
        base = r.b[start:r.i]
    return Tx(_dsha(base)[::-1].hex(), ins, outs)


def parse_block(raw: bytes) -> tuple[str, list[Tx]]:
    """生ブロックを解析し、(ブロックハッシュ, 取引の一覧) を返す。"""
    r = _Reader(raw)
    header = r.read(80)
    txs = [_parse_tx(r) for _ in range(r.varint())]
    return _dsha(header)[::-1].hex(), txs


def parse_tx_hex(h: str) -> Tx:
    return _parse_tx(_Reader(bytes.fromhex(h)))


def script_pushes(script: bytes) -> list[bytes] | None:
    """スクリプトがデータの push だけで構成されていれば push の中身を返す。それ以外は None。"""
    out, i = [], 0
    while i < len(script):
        op = script[i]
        i += 1
        if 1 <= op <= 75:
            n = op
        elif op == 76:
            n, i = script[i], i + 1
        elif op == 77:
            n, i = int.from_bytes(script[i:i + 2], "little"), i + 2
        else:
            return None
        out.append(script[i:i + n])
        i += n
    return out


def looks_like_p2pk_spend(txin: TxIn) -> bool:
    """P2PK（公開鍵がそのまま見える古い形式）の出力を使う入力らしいか。

    P2PK の使用時の scriptSig は「署名1つだけの push」で、witness は空。
    P2PKH は署名と公開鍵の2つ、マルチシグは OP_0 から始まるので区別できる。
    確定はしないので、最終的には元の出力の種類を API で確認する。
    """
    if txin.witness and any(txin.witness):
        return False
    pushes = script_pushes(txin.script_sig)
    return (pushes is not None and len(pushes) == 1 and 9 <= len(pushes[0]) <= 73
            and pushes[0][:1] == b"\x30")
