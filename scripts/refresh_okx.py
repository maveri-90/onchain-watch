#!/usr/bin/env python3
"""OKX の準備金の証明ファイル（公開・ログイン不要）から BTC のアドレス一覧を取り直す。

  python scripts/refresh_okx.py                       # data/exchanges/okx_btc.json を更新
  python scripts/refresh_okx.py --out state/okx.json  # 出力先を指定

新しいファイルがなければ何もしない。件数や合計が前回から大きく変わった場合は更新せずに止める
（ファイル形式の変更などで一覧が壊れるのを防ぐ）。
終了コード: 0 = 更新した、または更新なし / 1 = 失敗
"""
import csv
import io
import json
import os
import re
import ssl
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = "https://www.okx.com/en-us/proof-of-reserves/download"
CDN = "https://static.okx.com/cdn/okx/por/chain/"
ADDR = re.compile(r"^(bc1[02-9ac-hj-np-z]{11,87}|[13][1-9A-HJ-NP-Za-km-z]{25,34})$")


def _ctx():
    ca = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    return ssl.create_default_context(cafile=ca) if ca else None


def _get(url, dest=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (onchain-watch)"})
    with urllib.request.urlopen(req, timeout=300, context=_ctx()) as r:
        if dest is None:
            return r.read()
        with open(dest, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)


def parse(zip_path):
    addrs, total = {}, 0.0
    with zipfile.ZipFile(zip_path) as z:
        with z.open(z.namelist()[0]) as raw:
            for row in csv.reader(io.TextIOWrapper(raw, encoding="utf-8", errors="replace")):
                if len(row) >= 7 and row[0] == "BTC" and row[2] == "BTC" and ADDR.match(row[4]):
                    if row[4] not in addrs:
                        addrs[row[4]] = row[3]
                    total += float(row[5] or 0)
    return addrs, total


def main() -> int:
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else ROOT / "data/exchanges/okx_btc.json"
    cur = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    if not cur and (ROOT / "data/exchanges/okx_btc.json").exists():
        cur = json.loads((ROOT / "data/exchanges/okx_btc.json").read_text(encoding="utf-8"))
    names = sorted(set(re.findall(r"por_csv_\d{10}_V\d+\.zip", _get(PAGE).decode("utf-8", "replace"))))
    if not names:
        print("❌ OKX のダウンロードページにファイルが見つかりません（ページの形式が変わった可能性）")
        return 1
    latest = names[-1]
    if cur.get("source", "").endswith(latest):
        print(f"OKX: 最新ファイル {latest} は取り込み済みです（{cur.get('count')}件）")
        return 0
    print(f"OKX: 新しいファイル {latest} を取得します")
    with tempfile.TemporaryDirectory() as d:
        zp = os.path.join(d, latest)
        _get(CDN + latest, zp)
        addrs, total = parse(zp)
    n0, t0 = cur.get("count", 0), cur.get("total_btc_at_snapshot", 0)
    if len(addrs) < 1000 or (n0 and not 0.5 <= len(addrs) / n0 <= 2) or (t0 and not 0.5 <= total / t0 <= 2):
        print(f"❌ 件数または合計が前回から大きく変わったため更新しません（{n0}→{len(addrs)}件、{t0:,.0f}→{total:,.0f} BTC）")
        return 1
    height = max(addrs.values(), key=int)
    m = re.search(r"(\d{4})(\d{2})(\d{2})", latest)
    data = {**{k: v for k, v in cur.items() if k not in ("addresses",)},
            "exchange": "OKX", "chain": "bitcoin", "source": CDN + latest, "source_page": PAGE,
            "snapshot": f"{m[1]}-{m[2]}-{m[3]}（ブロック {int(height):,}）",
            "count": len(addrs), "total_btc_at_snapshot": round(total, 2), "addresses": sorted(addrs)}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    old = set(cur.get("addresses", []))
    print(f"✅ OKX: {len(addrs)}件（追加 {len(set(addrs) - old)}・削除 {len(old - set(addrs))}）合計 {total:,.0f} BTC → {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
