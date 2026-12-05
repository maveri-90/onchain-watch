"""ネットワーク不要の単体テスト。実行: python -m pytest -q"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from onchain_watch.old_coins import classify, find_old_coin_moves  # noqa: E402
from onchain_watch.rawblock import TxIn, looks_like_p2pk_spend, parse_tx_hex, script_pushes  # noqa: E402

FX = json.loads((ROOT / "tests" / "fixtures" / "block631058.json").read_text())
SPEND_TXID = "cb1440c787d8a46977886405a34da89939e1b04907f567bf182ef27ce53a8d71"
PREV_TXID = "f38d6f043c070ce9805ee81f46db4d32d0c9f148d62bbfbc0378bc5847c7dc70"


class FakeAPI:
    def __init__(self, txs):
        self.txs = txs
        self.calls = 0

    def tx(self, txid):
        self.calls += 1
        return self.txs[txid]


def test_txid_computation_legacy_and_segwit():
    assert parse_tx_hex(FX["spend_hex"]).txid == SPEND_TXID
    assert parse_tx_hex(FX["segwit_hex"]).txid == FX["segwit_txid"]


def test_detects_2020_satoshi_era_move():
    """2020-05-20 に 2009年2月（ブロック3654）の採掘報酬 50BTC が動いた実例。"""
    tx = parse_tx_hex(FX["spend_hex"])
    assert looks_like_p2pk_spend(tx.inputs[0])
    moves = find_old_coin_moves(FakeAPI({PREV_TXID: FX["prev_json"]}), [tx], 631058, 1589979285)
    assert len(moves) == 1
    m = moves[0]
    assert m.prev_height == 3654 and m.value_btc == 50.0 and m.from_coinbase
    # 基準の高さより新しいコインなら対象外
    assert find_old_coin_moves(FakeAPI({PREV_TXID: FX["prev_json"]}), [tx], 631058, 0, max_prev_height=3000) == []


def test_segwit_and_p2pkh_inputs_are_not_candidates():
    tx = parse_tx_hex(FX["segwit_hex"])
    api = FakeAPI({})
    assert find_old_coin_moves(api, [tx], 1, 0) == []
    assert api.calls == 0  # 候補でない入力では API を呼ばない
    sig = b"\x30" + b"\x01" * 70
    pub = b"\x02" + b"\x03" * 32
    p2pkh = TxIn("aa" * 32, 0, bytes([len(sig)]) + sig + bytes([len(pub)]) + pub)
    assert not looks_like_p2pk_spend(p2pkh)
    multisig = TxIn("aa" * 32, 0, b"\x00" + bytes([len(sig)]) + sig)
    assert not looks_like_p2pk_spend(multisig)


def test_script_pushes_rejects_opcodes():
    assert script_pushes(b"\x02\xaa\xbb") == [b"\xaa\xbb"]
    assert script_pushes(b"\x76\xa9") is None


@pytest.mark.parametrize("btc,level", [(0, "none"), (10, "info"), (50, "warning"), (500, "critical")])
def test_classify(btc, level):
    assert classify(btc) == level
