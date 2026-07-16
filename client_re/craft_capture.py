#!/usr/bin/env python3
"""Capture crafting recipes from the live client into the DB feed.

Hooks the crafting pipeline (frida_craft_capture.js) and accumulates every
recipe a station exposes — INCLUDING skill-gated ones the UI hides, since recipe
filtering is client-side. Writes data/client/recipe_tables.json. Feeds
build_relations.py -> game.db, then wiki-migration review (not the overlay).

Open each crafting station and scroll the full recipe list. Recipes dedupe by
(tradeskill, result slug). Quantities are not yet captured (the formatted-text
path doesn't fire on browse) — components are the slug+name graph for now.

Run: python client_re/craft_capture.py   # Ctrl+C to stop (autosaves continuously)
"""
import frida, sys, os, json
from capture_util import atomic_write_json, single_writer_lock
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPT = os.path.join(HERE, 'frida_craft_capture.js')
OUT = os.path.join(ROOT, 'data', 'client', 'recipe_tables.json')

TRADESKILL_NAMES = {}  # code -> full name (e.g. ltr -> Leatherworking), learned from stations


def load():
    try:
        return json.load(open(OUT, encoding='utf-8'))
    except Exception:
        return {"stations": {}, "recipes": {}}


db = load()


def save():
    atomic_write_json(OUT, db)


db.setdefault('skills', {})  # result_slug -> skill_req (from SetRecipe)


def on_craft(p):
    ev = p.get('ev')
    if ev == 'station':
        code, name = p.get('code'), p.get('name')
        if code and name:
            db['stations'][code] = name
            TRADESKILL_NAMES[code] = name
            print('STATION: %s (%s)' % (name, code))
    elif ev == 'skill':
        slug, sk = p.get('slug'), p.get('skill_req')
        if slug is not None:
            db['skills'][slug] = sk
            for r in db['recipes'].values():
                if r['result'].get('slug') == slug:
                    r['skill_req'] = sk
    elif ev == 'recipes':
        added = 0
        for r in p.get('recipes') or []:
            res = r.get('result') or {}
            ts = r.get('tradeskill')
            slug = res.get('slug')
            if not slug:
                continue
            key = '%s:%s' % (ts, slug)
            db['recipes'][key] = {
                'tradeskill': ts,
                'tradeskill_name': db['stations'].get(ts) or TRADESKILL_NAMES.get(ts),
                'skill_req': db['skills'].get(slug),
                'result': res,
                'ingredients': r.get('ingredients') or [],
            }
            added += 1
        save()
        print('  +%d recipes (total %d)' % (added, len(db['recipes'])))
        for r in (p.get('recipes') or [])[:6]:
            ings = ', '.join(i.get('name') or i.get('slug') for i in (r.get('ingredients') or []))
            print('     %-26s <- %s' % ((r.get('result') or {}).get('name'), ings or '(none)'))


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
        pl = m.get('payload') or {}
        if pl.get('type') == 'craft':
            on_craft(pl)
        elif pl.get('type') == 'log':
            print('[%s] %s' % (pl.get('level'), pl.get('message')))

    sc.on('message', on_message)
    sc.load()
    print('capturing; open crafting stations and scroll. Ctrl+C to stop.')
    try:
        sys.stdin.read()
    except KeyboardInterrupt:
        pass
    finally:
        save()
        print('saved %s : %d recipes, %d stations' % (OUT, len(db['recipes']), len(db['stations'])))
        sess.detach()
        lock.__exit__(None, None, None)


if __name__ == '__main__':
    main()
