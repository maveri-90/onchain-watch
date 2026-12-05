"""mempool.space 互換の公開 API（APIキー不要）へのアクセス。

既定は https://mempool.space/api 。環境変数 ONCHAIN_API_BASE で差し替えられる
（例: https://blockstream.info/api 、自前の mempool サーバー）。
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.request

DEFAULT_BASE = "https://mempool.space/api"


class ChainAPI:
    def __init__(self, base: str | None = None, retries: int = 4, timeout: int = 30):
        self.base = (base or os.environ.get("ONCHAIN_API_BASE") or DEFAULT_BASE).rstrip("/")
        self.retries, self.timeout = retries, timeout
        ca = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        self._ctx = ssl.create_default_context(cafile=ca) if ca else None
        self._tx_cache: dict[str, dict] = {}

    def _get(self, path: str) -> bytes:
        url = f"{self.base}{path}"
        last = None
        for i in range(self.retries + 1):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "onchain-watch"})
                with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as r:
                    return r.read()
            except Exception as e:  # 一時的なエラーは間隔をあけて再試行
                last = e
                if i < self.retries:
                    time.sleep(2 * (i + 1))
        raise RuntimeError(f"API の取得に失敗しました: {url}: {last}")

    def tip_height(self) -> int:
        return int(self._get("/blocks/tip/height"))

    def block_hash(self, height: int) -> str:
        return self._get(f"/block-height/{height}").decode().strip()

    def block(self, block_hash: str) -> dict:
        return json.loads(self._get(f"/block/{block_hash}"))

    def raw_block(self, block_hash: str) -> bytes:
        return self._get(f"/block/{block_hash}/raw")

    def tx(self, txid: str) -> dict:
        if txid not in self._tx_cache:
            self._tx_cache[txid] = json.loads(self._get(f"/tx/{txid}"))
        return self._tx_cache[txid]

    def address_txs(self, address: str, after_txid: str | None = None) -> list[dict]:
        """アドレスの確定済み取引（新しい順に最大25件）。after_txid を渡すとその続き。"""
        path = f"/address/{address}/txs/chain" + (f"/{after_txid}" if after_txid else "")
        return json.loads(self._get(path))
