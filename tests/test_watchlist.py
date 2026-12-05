import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from onchain_watch.watchlist import (Entity, check_watchlist, classify_moves, describe_moves,  # noqa: E402
                                     load_watchlist)

S = 100_000_000
GOV = "bc1q" + "g" * 38
GOV2 = "1GovSecondAddressXXXXXXXXXXXXXXXXX"
EX = "bc1q" + "x" * 38
NEW = "bc1q" + "n" * 38
OTHER = "3OtherPersonAddressXXXXXXXXXXXXXXX"


def tx(txid, h, vin, vout):
    return {"txid": txid, "status": {"confirmed": True, "block_height": h, "block_time": 1_700_000_000},
            "vin": [{"prevout": {"scriptpubkey_address": a, "value": v}} for a, v in vin],
            "vout": [{"scriptpubkey_address": a, "value": v} for a, v in vout]}


class FakeAPI:
    def __init__(self, txs_by_addr):
        self.txs = txs_by_addr
        self.calls = []

    def address_txs(self, address, after_txid=None):
        self.calls.append((address, after_txid))
        lst = self.txs.get(address, [])
        if after_txid:
            i = [t["txid"] for t in lst].index(after_txid)
            lst = lst[i + 1:]
        return lst[:25]


def ents(follow=True):
    return [Entity("政府A", "government", [GOV, GOV2], ["https://example.org/a"], follow=follow),
            Entity("取引所X", "exchange", [EX], ["https://example.org/x"], monitor=False, follow=False)]


def test_outflow_change_and_exchange():
    t = tx("t1", 105, [(GOV, 1000 * S)], [(EX, 300 * S), (OTHER, 5 * S), (GOV, 695 * S)])
    api = FakeAPI({GOV: [t]})
    moves = check_watchlist(api, ents(follow=False), 100, 110, {}, pause=0)
    assert len(moves) == 1
    m = moves[0]
    assert m.sent_btc == pytest.approx(305)
    assert m.to_exchange_btc == pytest.approx(300)
    assert m.destinations[0]["label"] == "取引所X"
    assert classify_moves(moves) == "warning"
    assert "取引所へ 300.00 BTC" in describe_moves(moves)


def test_inflow_and_out_of_range_ignored():
    inflow = tx("in", 105, [(OTHER, 10 * S)], [(GOV, 10 * S)])
    old = tx("old", 90, [(GOV, 50 * S)], [(OTHER, 50 * S)])
    future = tx("fut", 120, [(GOV, 50 * S)], [(OTHER, 50 * S)])
    api = FakeAPI({GOV: [future, inflow, old]})
    assert check_watchlist(api, ents(), 100, 110, {}, pause=0) == []


def test_internal_shuffle_is_not_a_send():
    t = tx("t", 105, [(GOV, 100 * S)], [(GOV2, 100 * S)])
    api = FakeAPI({GOV: [t], GOV2: [t]})
    moves = check_watchlist(api, ents(), 100, 110, {}, pause=0)
    assert len(moves) == 1 and moves[0].sent_btc == 0
    assert classify_moves(moves) == "none"


def test_follow_large_unknown_destination():
    t1 = tx("t1", 105, [(GOV, 1000 * S)], [(NEW, 999 * S)])
    t2 = tx("t2", 108, [(NEW, 999 * S)], [(EX, 999 * S)])
    api = FakeAPI({GOV: [t1], NEW: [t2]})
    derived = {}
    moves = check_watchlist(api, ents(), 100, 110, derived, pause=0)
    assert NEW in derived and derived[NEW]["from_txid"] == "t1"
    assert moves[0].followed == [NEW]
    # 次回: 追跡中のアドレスから取引所へ
    moves2 = check_watchlist(api, ents(), 106, 110, derived, pause=0)
    assert [m.txid for m in moves2] == ["t2"]
    assert moves2[0].entity == "政府A" and moves2[0].to_exchange_btc == pytest.approx(999)


def test_small_destination_not_followed():
    t = tx("t1", 105, [(GOV, 50 * S)], [(NEW, 50 * S)])
    derived = {}
    check_watchlist(FakeAPI({GOV: [t]}), ents(), 100, 110, derived, pause=0)
    assert derived == {}


def test_pagination():
    many = [tx(f"t{i}", 200 - i, [(OTHER, S)], [(GOV, S)]) for i in range(30)]
    many.append(tx("send", 150, [(GOV, 200 * S)], [(OTHER, 200 * S)]))
    api = FakeAPI({GOV: many})
    moves = check_watchlist(api, ents(), 140, 200, {}, pause=0)
    assert [m.txid for m in moves] == ["send"]
    assert len([c for c in api.calls if c[0] == GOV]) == 2


def test_load_watchlist_validation(tmp_path):
    good = {"entities": [{"label": "政府A", "category": "government", "addresses": [GOV],
                          "sources": ["https://example.org"]}]}
    p = tmp_path / "w.json"
    p.write_text(json.dumps(good), encoding="utf-8")
    assert load_watchlist(str(p))[0].monitor is True
    bad = {"entities": [{"label": "出典なし", "category": "government", "addresses": [GOV]},
                        {"label": "形式違い", "category": "government", "addresses": ["0xabc"], "sources": ["x"]}]}
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="出典"):
        load_watchlist(str(p))


def test_repo_watchlist_is_valid():
    load_watchlist(str(Path(__file__).resolve().parents[1] / "watchlist.json"))


def test_addresses_file_and_old_coin_entity(tmp_path):
    (tmp_path / "ex.json").write_text(json.dumps({"addresses": [EX]}), encoding="utf-8")
    w = {"entities": [{"label": "取引所X", "category": "exchange", "addresses_file": "ex.json", "sources": ["s"]}]}
    (tmp_path / "w.json").write_text(json.dumps(w), encoding="utf-8")
    es = load_watchlist(str(tmp_path / "w.json"))
    assert es[0].addresses == [EX] and es[0].monitor is False
    assert es[-1].category == "old_coins"


def test_follow_old_coin_destination_to_exchange(tmp_path):
    from types import SimpleNamespace
    from onchain_watch.watchlist import OLD_COIN_ENTITY, follow_old_coin_moves
    old_move = SimpleNamespace(txid="old", block_height=105)
    t2 = tx("t2", 108, [(NEW, 50 * S)], [(EX, 50 * S)])

    class API(FakeAPI):
        def tx(self, txid):
            return {"vout": [{"scriptpubkey_address": NEW, "value": 50 * S}]}

    api = API({NEW: [t2]})
    derived = {}
    assert follow_old_coin_moves(api, [old_move], derived) == [NEW]
    es = ents() + [Entity(OLD_COIN_ENTITY, "old_coins", [], ["x"])]
    moves = check_watchlist(api, es, 105, 110, derived, pause=0)
    assert moves[0].entity == OLD_COIN_ENTITY and moves[0].to_exchange_btc == pytest.approx(50)
    assert classify_moves(moves) == "warning"


def test_sweep_like_consolidation_is_flagged():
    from onchain_watch.watchlist import OLD_COIN_ENTITY
    sweep_in = [(NEW, 50 * S)] + [(f"3Deposit{i:02d}AddressXXXXXXXXXXXXXXXXX"[:34], S) for i in range(12)]
    t = tx("sweep", 108, sweep_in, [("bc1q" + "h" * 38, 62 * S)])
    derived = {NEW: {"entity": OLD_COIN_ENTITY, "from_txid": "old", "added_height": 105}}
    es = ents() + [Entity(OLD_COIN_ENTITY, "old_coins", [], ["x"])]
    moves = check_watchlist(FakeAPI({NEW: [t]}), es, 105, 110, derived, pause=0)
    m = moves[0]
    assert m.likely_exchange and m.other_inputs == 12 and m.to_exchange_btc == 0
    assert classify_moves(moves) == "warning"
    assert "推定" in describe_moves(moves)
    # 少数の入力なら推定しない
    t2 = tx("small", 108, [(NEW, 50 * S), (OTHER, S)], [("bc1q" + "h" * 38, 51 * S)])
    m2 = check_watchlist(FakeAPI({NEW: [t2]}), es, 105, 110, dict(derived), pause=0)[0]
    assert not m2.likely_exchange


def test_old_coin_chain_follows_smaller_amounts():
    from onchain_watch.watchlist import OLD_COIN_ENTITY
    nxt = "bc1q" + "k" * 38
    t = tx("hop", 108, [(NEW, 50 * S)], [(nxt, 50 * S)])
    derived = {NEW: {"entity": OLD_COIN_ENTITY, "from_txid": "old", "added_height": 105}}
    es = ents() + [Entity(OLD_COIN_ENTITY, "old_coins", [], ["x"])]
    check_watchlist(FakeAPI({NEW: [t]}), es, 105, 110, derived, pause=0)
    assert derived[nxt]["entity"] == OLD_COIN_ENTITY
