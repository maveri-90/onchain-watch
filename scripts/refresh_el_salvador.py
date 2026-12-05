#!/usr/bin/env python3
"""エルサルバドル政府の公式サイト（bitcoin.gob.sv）からアドレス一覧を取り直し、監視リストとの差を表示する。

  python scripts/refresh_el_salvador.py          # 差を表示するだけ
  python scripts/refresh_el_salvador.py --apply  # 監視リストを更新する（追加・削除したアドレスを表示）
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from onchain_watch.api import ChainAPI  # noqa: E402

LABEL = "エルサルバドル政府（国家ビットコイン局）"
OFFICIAL = "https://bitcoin.gob.sv/api"


def main() -> int:
    official = sorted(json.loads(ChainAPI(base=OFFICIAL)._get("/v1/wallet/ONBTC")))
    path = ROOT / "watchlist.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    ent = next(e for e in data["entities"] if e["label"] == LABEL)
    added = sorted(set(official) - set(ent["addresses"]))
    removed = sorted(set(ent["addresses"]) - set(official))
    print(f"公式サイト: {len(official)}件 / 監視リスト: {len(ent['addresses'])}件")
    for a in added:
        print(f"  ＋ {a}")
    for a in removed:
        print(f"  － {a}（公式サイトの一覧から外れた。監視は続けたほうが安全）")
    if not added and not removed:
        print("差はありません")
    elif "--apply" in sys.argv:
        ent["addresses"] = sorted(set(ent["addresses"]) | set(added))  # 外れたものも監視を続ける
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print("監視リストを更新しました（外れたアドレスは残しています）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
