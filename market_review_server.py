#!/usr/bin/env python3
"""Local HTTP server backing the market match review UI.

Serves the repo root and exposes:
  GET  /api/market-review/status               -> { aliases_path, items:[...catalog names] }
  POST /api/market-review/alias  { phrase, item }   -> append to data/item_aliases.json
  POST /api/market-review/skip   { phrase }         -> append to data/client/market_skips.json

Confirmed aliases use the SAME normalization as the miner, so a re-run of
`python client_re/mine_market.py` immediately resolves them as listings.

Run:
  python market_review_server.py            # http://localhost:8765/site/market-review/
  python market_review_server.py --port 9000
"""

from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "client_re"))
from mine_market import _norm, load_canonical  # noqa: E402

ALIASES = ROOT / "data" / "item_aliases.json"
SKIPS = ROOT / "data" / "client" / "market_skips.json"
API = "/api/market-review"


def _read_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return default
    return default


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


class Handler(SimpleHTTPRequestHandler):
    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length", 0))
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def do_GET(self):  # noqa: N802
        if urlparse(self.path).path == f"{API}/status":
            canon = load_canonical()
            return self._send(200, {
                "ok": True,
                "aliases_path": str(ALIASES.relative_to(ROOT)),
                "alias_count": len(_read_json(ALIASES, {})),
                "items": sorted(set(canon.values())),
            })
        return super().do_GET()

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        body = self._body()
        phrase = (body.get("phrase") or "").strip()
        if not phrase:
            return self._send(400, {"ok": False, "error": "missing phrase"})

        if path == f"{API}/alias":
            item = (body.get("item") or "").strip()
            if not item:
                return self._send(400, {"ok": False, "error": "missing item"})
            aliases = _read_json(ALIASES, {})
            aliases[_norm(phrase)] = item
            _write_json(ALIASES, aliases)
            return self._send(200, {"ok": True, "alias": {_norm(phrase): item}, "total": len(aliases)})

        if path == f"{API}/skip":
            skips = _read_json(SKIPS, [])
            key = _norm(phrase)
            if key not in skips:
                skips.append(key)
                _write_json(SKIPS, skips)
            return self._send(200, {"ok": True, "skipped": key, "total": len(skips)})

        return self._send(404, {"ok": False, "error": "unknown endpoint"})

    def log_message(self, *_a):  # quieter console
        pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)

    handler = partial(Handler, directory=str(ROOT))
    srv = ThreadingHTTPServer((args.host, args.port), handler)
    url = f"http://{args.host}:{args.port}/site/market-review/index.html"
    print(f"Market review server on {url}")
    print("  POST aliases -> data/item_aliases.json   (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
