#!/usr/bin/env python3
"""Capture full vendor (merchant) tables from the live client into the DB feed.

Hooks the merchant pipeline (frida_vendor_capture.js) and accumulates every
vendor's wares into data/client/vendor_tables.json. This is a CAPTURE source —
it feeds build_relations.py -> game.db, then a wiki-migration review. It is NOT
wired into the in-game overlay.

Open each vendor and scroll their full list (the UI virtualizes long lists, so
scrolling ensures every row fires SetMerchantItemAsync). Items dedupe by slug.

Prices are stored as SEPARATE coin components (platinum/silver/copper) plus the
raw phrase — the silver<->copper ratio is not yet confirmed, so we avoid lossy
single-number conversion here. Side (sell vs buy) is inferred from the phrase;
unknown phrasings are kept verbatim for review.

Run: python client_re/vendor_capture.py     # Ctrl+C to stop (autosaves on close/exit)
"""
import frida, sys, os, json, re
from capture_util import atomic_write_json, single_writer_lock
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(HERE, 'frida_vendor_capture.js')
OUT = os.path.join(ROOT, 'data', 'client', 'vendor_tables.json')

QTY_RE = re.compile(r'\s*\((\d+)\)\s*$')
COIN_RE = re.compile(r'(\d+)\s*(platinum|plat|gold|silver|copper)', re.I)
SELL_KW = ("sell this to you", "you can have that", "you can purchase", "this costs",
           "is this worth", "offer this to you", "i'll sell", "i can offer this")
BUY_KW = ("i'll give you", "i can pay", "buy that", "give you", "i'll buy", "pay you")


def parse_name_qty(name):
    if not name:
        return name, None
    m = QTY_RE.search(name)
    if m:
        return QTY_RE.sub('', name).strip(), int(m.group(1))
    return name.strip(), None


def parse_price(phrase):
    coins = {}
    if phrase:
        for amt, unit in COIN_RE.findall(phrase):
            u = unit.lower()
            u = {'plat': 'platinum'}.get(u, u)
            coins[u] = coins.get(u, 0) + int(amt)
    return coins  # e.g. {"silver":2,"copper":20}


def classify_side(phrase):
    p = (phrase or '').lower()
    if any(k in p for k in BUY_KW):
        return 'buy'
    if any(k in p for k in SELL_KW):
        return 'sell'
    return 'unknown'


def load():
    try:
        return json.load(open(OUT, encoding='utf-8'))
    except Exception:
        return {}


vendors = load()           # {vid: {name, greeting, entityId, merchantId, items:{slug:{...}}, last_seen}}
cur = {'key': None, 'data': None}
NOW = None  # stamped by frida message ts (Date.now not available offline-safe; use msg)


def vid_key(d):
    return str(d.get('merchantId') or d.get('entityId') or d.get('name') or 'unknown')


def flush():
    if cur['data'] and cur['data']['items']:
        k = vid_key(cur['data'])
        existing = vendors.get(k, {})
        items = existing.get('items', {})
        items.update(cur['data']['items'])
        cur['data']['items'] = items
        vendors[k] = {**existing, **cur['data']}
        atomic_write_json(OUT, vendors)
        print('  saved vendor %s "%s": %d items' % (k, cur['data'].get('name'), len(items)))


def on_vendor(p):
    ev = p.get('ev')
    if ev == 'open':
        flush()
        cur['data'] = {'entityId': p.get('entityId'), 'name': p.get('name'),
                       'greeting': p.get('greeting'), 'merchantId': p.get('a1int'),
                       'items': {}}
        print('VENDOR OPEN: id=%s name=%s greeting=%r' % (p.get('entityId'), p.get('name'), p.get('greeting')))
    elif ev == 'quote':
        if cur['data'] and p.get('merchantId'):
            cur['data']['merchantId'] = p['merchantId']
    elif ev == 'item':
        if not cur['data']:
            cur['data'] = {'items': {}}
        name, qty = parse_name_qty(p.get('name'))
        slug = p.get('slug')
        cur['data']['items'][slug] = {
            'slug': slug, 'name': name, 'qty': qty,
            'price': parse_price(p.get('price')), 'price_raw': p.get('price'),
            'side': classify_side(p.get('price')),
        }
    elif ev == 'close':
        flush()
        print('VENDOR CLOSE (saved).')
        cur['data'] = None


def main():
    lock = single_writer_lock()
    lock.__enter__()
    dev = frida.get_local_device()
    pid = next((q.pid for q in dev.enumerate_processes() if q.name.lower() == 'mnm.exe'), None)
    print('pid', pid)
    if not pid:
        print('mnm.exe NOT running'); sys.exit(2)
    sess = dev.attach(pid)
    sc = sess.create_script(open(SCRIPT, encoding='utf-8').read(), runtime='v8')

    def on_message(m, d):
        if m.get('type') == 'error':
            print('ERROR', m.get('description') or m.get('stack') or m); return
        p = m.get('payload') or {}
        if p.get('type') == 'vendor':
            on_vendor(p)
        elif p.get('type') == 'log':
            print('[%s] %s' % (p.get('level'), p.get('message')))

    sc.on('message', on_message)
    sc.load()
    print('capturing; open vendors and scroll their lists. Ctrl+C to stop.')
    try:
        sys.stdin.read()
    except KeyboardInterrupt:
        pass
    finally:
        flush()
        sess.detach()
        lock.__exit__(None, None, None)
        print('detached. wrote', OUT)


if __name__ == '__main__':
    main()
