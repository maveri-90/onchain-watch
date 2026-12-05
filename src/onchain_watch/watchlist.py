"""段階2: 重要人物・機関のアドレスの監視。

対象は watchlist.json に載せたアドレスだけ。各エントリには必ず出典（source）を付ける。
所有者が公表している、または信頼できる情報源で広く特定されているアドレスに限り、
一般の個人を特定・追跡する目的では使わない（docs/roadmap.md）。

仕組み:
  - monitor=true のエントリのアドレスについて、確認範囲のブロックに入った取引を公開 API で取得する
  - そのアドレスのコインが使われた取引（＝出ていく動き）を「移動」として記録する
  - 送り先が category=exchange のエントリのアドレスなら「取引所へ」と明記する
  - follow=true のエントリは、大口の送り先（取引所・既知のアドレス以外）を自動で追跡対象に加える
    （政府などは保管先を移し替えることが多いため）。追加した理由の取引は状態ファイルに残す
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass, field

SATS = 100_000_000
CATEGORIES = {"government", "trustee", "exchange", "etf", "fund", "company", "public_figure", "old_coins"}
OLD_COIN_ENTITY = "サトシ時代のコインの移動先"
_ADDR_RE = re.compile(r"^(bc1[02-9ac-hj-np-z]{11,87}|[13][1-9A-HJ-NP-Za-km-z]{25,34})$")


@dataclass
class Entity:
    label: str
    category: str
    addresses: list[str]
    sources: list[str]
    note: str = ""
    monitor: bool = True
    follow: bool = True


@dataclass
class EntityMove:
    entity: str
    category: str
    txid: str
    block_height: int
    block_time: int
    sent_btc: float                 # このエンティティから外へ出た量（お釣りを除く）
    to_exchange_btc: float          # うち取引所のアドレスへ
    destinations: list = field(default_factory=list)  # [{"address", "btc", "label"}]
    followed: list = field(default_factory=list)      # 新たに追跡対象にしたアドレス
    other_inputs: int = 0           # 同じ取引に入っていた、ほかのアドレスの数
    likely_exchange: bool = False   # 取引所の入金の集約に似た取引（推定）


def load_watchlist(path: str) -> list[Entity]:
    """watchlist.json を読み、形式を確認する。出典のないエントリや不正なアドレスはエラーにする。"""
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    out, errors = [], []
    base = os.path.dirname(os.path.abspath(path))
    for i, e in enumerate(raw.get("entities", raw) if isinstance(raw, dict) else raw):
        name = e.get("label") or f"#{i}"
        if e.get("addresses_file"):  # 件数の多い一覧は別ファイル（{"addresses": [...]} か配列）
            with open(os.path.join(base, e["addresses_file"]), encoding="utf-8") as f:
                extra = json.load(f)
            e = {**e, "addresses": list(e.get("addresses", [])) + list(
                extra["addresses"] if isinstance(extra, dict) else extra)}
        sources = e.get("sources") or ([e["source"]] if e.get("source") else [])
        cat = e.get("category", "")
        if cat not in CATEGORIES:
            errors.append(f"{name}: category が不正です（{cat}）")
        if not sources:
            errors.append(f"{name}: 出典（sources）がありません")
        bad = [a for a in e.get("addresses", []) if not _ADDR_RE.match(a)]
        if bad:
            errors.append(f"{name}: アドレスの形式が不正です: {bad}")
        is_ex = cat == "exchange"
        out.append(Entity(label=name, category=cat, addresses=list(e.get("addresses", [])), sources=sources,
                          note=e.get("note", ""), monitor=e.get("monitor", not is_ex),
                          follow=e.get("follow", not is_ex)))
    out.append(Entity(label=OLD_COIN_ENTITY, category="old_coins", addresses=[],
                      sources=["onchain-watch の検出（段階1）"],
                      note="サトシ時代のコインが移された先。検出時に自動で追跡対象に加える"))
    if errors:
        raise ValueError("watchlist.json に誤りがあります:\n  " + "\n  ".join(errors))
    return out


def _addr_txs_since(api, address: str, after_height: int, max_pages: int = 20) -> list[dict]:
    """address の確定済み取引のうち、after_height より後のブロックのものを返す（新しい順）。"""
    txs, last = [], None
    for _ in range(max_pages):
        page = api.address_txs(address, last)
        if not page:
            break
        txs.extend(page)
        last = page[-1]["txid"]
        if page[-1]["status"].get("block_height", 0) <= after_height or len(page) < 25:
            break
    return [t for t in txs if t["status"].get("block_height", 0) > after_height]


def check_watchlist(api, entities: list[Entity], after_height: int, to_height: int,
                    derived: dict, follow_min_btc: float = 100.0, max_derived: int = 200,
                    pause: float = 0.2, sweep_min_inputs: int = 10) -> list[EntityMove]:
    """after_height < 高さ <= to_height の取引から、監視対象のエンティティの「出ていく動き」を探す。

    derived: 自動で追跡対象に加えたアドレス {address: {"entity", "from_txid", "added_height"}}（更新される）
    """
    owner: dict[str, Entity] = {}
    for e in entities:
        for a in e.addresses:
            owner[a] = e
    by_label = {e.label: e for e in entities}
    for a, d in derived.items():
        if d["entity"] in by_label:
            owner.setdefault(a, by_label[d["entity"]])

    moves, seen = [], set()
    for e in entities:
        if not e.monitor:
            continue
        mine = {a for a, o in owner.items() if o is e}
        for addr in sorted(mine):
            for tx in _addr_txs_since(api, addr, after_height):
                h = tx["status"].get("block_height", 0)
                if h > to_height or (e.label, tx["txid"]) in seen:
                    continue
                seen.add((e.label, tx["txid"]))
                spent = sum(v["prevout"]["value"] for v in tx.get("vin", [])
                            if v.get("prevout") and v["prevout"].get("scriptpubkey_address") in mine)
                if spent == 0:
                    continue  # 入金のみ
                # 取引所は、利用者ごとの入金アドレスに入ったコインを、多数まとめて保管用アドレスへ移す。
                # ほかの多数のアドレスと一緒に使われたら「取引所の入金だった可能性」とみなす（推定）
                others = {v["prevout"].get("scriptpubkey_address") for v in tx.get("vin", [])
                          if v.get("prevout") and v["prevout"].get("scriptpubkey_address") not in mine}
                others.discard(None)
                dests, to_ex, out_total = [], 0, 0
                followed = []
                for o in tx.get("vout", []):
                    a = o.get("scriptpubkey_address")
                    if a in mine:
                        continue  # お釣り
                    out_total += o["value"]
                    known = owner.get(a)
                    label = known.label if known else ""
                    if known and known.category == "exchange":
                        to_ex += o["value"]
                    dests.append({"address": a, "btc": o["value"] / SATS, "label": label})
                    min_btc = min(follow_min_btc, 10.0) if e.category == "old_coins" else follow_min_btc
                    if (e.follow and a and not known and o["value"] >= min_btc * SATS
                            and len(derived) < max_derived):
                        derived[a] = {"entity": e.label, "from_txid": tx["txid"], "added_height": h}
                        owner[a] = e
                        followed.append(a)
                sent = min(spent, out_total)
                moves.append(EntityMove(entity=e.label, category=e.category, txid=tx["txid"],
                                        block_height=h, block_time=tx["status"].get("block_time", 0),
                                        sent_btc=sent / SATS, to_exchange_btc=min(to_ex, sent) / SATS,
                                        destinations=sorted(dests, key=lambda d: -d["btc"]),
                                        followed=followed, other_inputs=len(others),
                                        likely_exchange=len(others) >= sweep_min_inputs))
            if pause:
                time.sleep(pause)
    return sorted(moves, key=lambda m: (m.block_height, m.entity))


def follow_old_coin_moves(api, moves, derived: dict, max_derived: int = 500) -> list[str]:
    """サトシ時代のコインの移動先（取引の出力）を追跡対象に加える。加えたアドレスを返す。"""
    added = []
    for m in moves:
        for o in api.tx(m.txid).get("vout", []):
            a = o.get("scriptpubkey_address")
            if a and a not in derived and len(derived) < max_derived:
                derived[a] = {"entity": OLD_COIN_ENTITY, "from_txid": m.txid, "added_height": m.block_height}
                added.append(a)
    return added


def classify_moves(moves: list[EntityMove], info_btc: float = 10.0, warn_btc: float = 100.0,
                   warn_exchange_btc: float = 50.0) -> str:
    """監視リストの動きの警戒レベル。「重大」（緊急停止）はサトシ時代のコイン専用なので、ここでは使わない。"""
    if not moves:
        return "none"
    by_entity: dict[str, list[float]] = {}
    for m in moves:
        s = by_entity.setdefault(m.entity, [0.0, 0.0])
        s[0] += m.sent_btc
        s[1] += m.sent_btc if m.likely_exchange else m.to_exchange_btc  # 推定も取引所と同じ扱いで警戒
    if any(sent >= warn_btc or ex >= warn_exchange_btc for sent, ex in by_entity.values()):
        return "warning"
    if any(sent >= info_btc for sent, _ in by_entity.values()):
        return "info"
    return "none"


def describe_moves(moves: list[EntityMove], limit: int = 20) -> str:
    lines = []
    for m in moves[:limit]:
        ex = f"（うち取引所へ {m.to_exchange_btc:,.2f} BTC）" if m.to_exchange_btc else ""
        lines.append(f"- {m.entity}: {m.sent_btc:,.2f} BTC を送金{ex} ブロック {m.block_height}"
                     f"\n  https://mempool.space/tx/{m.txid}")
        if m.likely_exchange:
            lines.append(f"    ※ ほかの {m.other_inputs} アドレスと一緒にまとめられた取引。"
                         f"取引所の入金だった可能性があります（推定）")
        for d in m.destinations[:3]:
            lines.append(f"    → {d['btc']:,.2f} BTC {d['label'] or '（未知のアドレス）'} {d['address']}")
        if m.followed:
            lines.append(f"    ＋ 追跡対象に追加: {', '.join(m.followed)}")
    if len(moves) > limit:
        lines.append(f"…ほか {len(moves) - limit} 件")
    return "\n".join(lines)


def to_record(m: EntityMove, level: str) -> dict:
    return {**asdict(m), "kind": "watchlist", "level": level}
