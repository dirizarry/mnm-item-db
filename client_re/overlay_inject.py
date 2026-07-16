#!/usr/bin/env python3
"""Runner for the MQ-style item overlay. Builds the lookup, checks the premium
entitlement, embeds both as JS globals, then loads frida_item_overlay.js into
mnm.exe. Hover items to see MnM-DB data appear in the description box.

Premium gate: data is shown if PREMIUM is true. Entitlement comes from
  %USERPROFILE%/.mnm-itemdb/premium.json   -> {"premium": true}   (or env MNM_PREMIUM=1)
This is the local check; swap in a signed-token / server validation later.

Run: python client_re/overlay_inject.py            # rebuilds overlay first
     python client_re/overlay_inject.py --no-build  # use existing overlay json
"""
import frida, sys, os, json, subprocess
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OVERLAY = os.path.join(ROOT, 'data', 'client', 'item_overlay.json')
SCRIPT = os.path.join(HERE, 'frida_item_overlay.js')


def is_premium():
    if os.environ.get('MNM_PREMIUM') in ('1', 'true', 'True'):
        return True
    path = os.path.join(os.path.expanduser('~'), '.mnm-itemdb', 'premium.json')
    try:
        return bool(json.load(open(path)).get('premium'))
    except Exception:
        return False


if '--no-build' not in sys.argv:
    print('building overlay...')
    subprocess.run([sys.executable, os.path.join(HERE, 'build_item_overlay.py')], check=False)

overlay = json.load(open(OVERLAY, encoding='utf-8'))
premium = is_premium()
print('overlay items:', len(overlay), '| premium:', premium)

dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower() == 'mnm.exe'), None)
print('pid', pid)
if not pid:
    print('mnm.exe NOT running'); sys.exit(2)

globals_js = "var OVERLAY=%s;\nvar PREMIUM=%s;\n" % (
    json.dumps(overlay, ensure_ascii=False), 'true' if premium else 'false')
code = globals_js + open(SCRIPT, 'r', encoding='utf-8').read()

sess = dev.attach(pid)
sc = sess.create_script(code, runtime='v8')


def on_message(m, d):
    if m.get('type') == 'error':
        print('ERROR', m.get('description') or m.get('stack') or m); return
    p = m.get('payload') or {}
    print('[%s] %s' % (p.get('level'), p.get('message')) if p.get('type') == 'log' else ('MSG %s' % m))


sc.on('message', on_message)
sc.load()
print('loaded; hover items in-game. Ctrl+C to stop.')
try:
    sys.stdin.read()
except KeyboardInterrupt:
    pass
finally:
    sess.detach(); print('detached.')
