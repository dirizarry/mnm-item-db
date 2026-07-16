#!/usr/bin/env python3
"""Always-on capture: attach ALL capture hooks to mnm.exe in one process and
auto-rebuild game.db whenever new info lands. This realizes the "always scanning,
update on new" goal — start it once and keep playing.

What it does:
  1. Attaches the vendor + crafting Frida hooks (one session) and routes their
     events to the existing accumulators (vendor_capture / craft_capture), which
     merge/dedup into data/client/*.json as you revisit vendors/benches.
  2. Runs a debounced watcher: whenever a captured JSON changes (and settles for
     a few seconds), it re-runs build_relations.py so game.db is always current.

Add more sources by appending to HOOKS / WATCH below (e.g. a chat capture).

Run: python client_re/capture_all.py
       --no-rebuild   capture only, don't auto-rebuild the DB
       --debounce N   seconds of quiet after a change before rebuilding (default 6)
"""
import frida, sys, os, time, threading, subprocess

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

import vendor_capture as vc      # noqa: E402  (module-level handlers + state)
import craft_capture as cc       # noqa: E402
from capture_util import single_writer_lock  # noqa: E402

# (frida script path, payload-type, handler) for each capture source.
HOOKS = [
    (vc.SCRIPT, 'vendor', vc.on_vendor),
    (cc.SCRIPT, 'craft', cc.on_craft),
]
# Captured JSONs to watch for changes -> trigger a DB rebuild.
WATCH = [vc.OUT, cc.OUT,
         os.path.join(ROOT, 'data', 'client', 'chat-drops.json')]

ROUTER = {t: h for (_s, t, h) in HOOKS}
DEBOUNCE = 6
DO_REBUILD = '--no-rebuild' not in sys.argv
if '--debounce' in sys.argv:
    try:
        DEBOUNCE = int(sys.argv[sys.argv.index('--debounce') + 1])
    except Exception:
        pass


def mtimes():
    out = {}
    for f in WATCH:
        try:
            out[f] = os.path.getmtime(f)
        except OSError:
            pass
    return out


def rebuild():
    print('[rebuild] game.db ...', flush=True)
    try:
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'build_relations.py')],
                           cwd=ROOT, capture_output=True, text=True, encoding='utf-8', errors='replace')
        tail = [ln for ln in (r.stdout or '').splitlines() if ln.strip()][-4:]
        for ln in tail:
            print('  ' + ln, flush=True)
        if r.returncode != 0:
            print('  [rebuild FAILED rc=%s] %s' % (r.returncode, (r.stderr or '')[-300:]), flush=True)
    except Exception as e:
        print('  [rebuild error] %s' % e, flush=True)


def watcher(stop):
    """Debounced: rebuild once the captured JSONs change and then settle."""
    last = mtimes()
    change_at = None
    while not stop.is_set():
        time.sleep(2)
        cur = mtimes()
        if cur != last:
            last = cur
            change_at = time.time()
        elif change_at and (time.time() - change_at) >= DEBOUNCE:
            change_at = None
            rebuild()


def main():
    lock = single_writer_lock()
    lock.__enter__()   # refuse if another capture writer is running (anti-corruption)
    dev = frida.get_local_device()
    pid = next((q.pid for q in dev.enumerate_processes() if q.name.lower() == 'mnm.exe'), None)
    print('pid', pid)
    if not pid:
        print('mnm.exe NOT running'); sys.exit(2)
    sess = dev.attach(pid)

    def on_message(m, d):
        if m.get('type') == 'error':
            print('ERROR', m.get('description') or m.get('stack') or m); return
        p = m.get('payload') or {}
        t = p.get('type')
        if t in ROUTER:
            try:
                ROUTER[t](p)
            except Exception as e:
                print('[handler %s error] %s' % (t, e))
        elif t == 'log':
            print('[%s] %s' % (p.get('level'), p.get('message')))

    for script_path, _type, _h in HOOKS:
        sc = sess.create_script(open(script_path, encoding='utf-8').read(), runtime='v8')
        sc.on('message', on_message)
        sc.load()
        print('loaded', os.path.basename(script_path))

    stop = threading.Event()
    if DO_REBUILD:
        threading.Thread(target=watcher, args=(stop,), daemon=True).start()
        print('auto-rebuild ON (debounce %ds). Capturing — play normally. Ctrl+C to stop.' % DEBOUNCE)
    else:
        print('auto-rebuild OFF. Capturing. Ctrl+C to stop.')

    try:
        sys.stdin.read()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        try:
            vc.flush()
        except Exception:
            pass
        if DO_REBUILD:
            rebuild()   # final fold-in
        sess.detach()
        lock.__exit__(None, None, None)
        print('detached.')


if __name__ == '__main__':
    main()
