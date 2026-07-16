#!/usr/bin/env python3
"""Runner for frida_item_inject.js (raw RVA, no bridge). Loads the MQ-style
item-description injector into mnm.exe and streams its log. Hover an item to
trigger the GetDescription hook (allocation runs on the game thread). Ctrl+C stops.
"""
import frida, sys, os

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'client_re/frida_item_inject.js')

dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower() == 'mnm.exe'), None)
print('pid', pid)
if not pid:
    print('mnm.exe NOT running'); sys.exit(2)

sess = dev.attach(pid)
sc = sess.create_script(open(SCRIPT, 'r', encoding='utf-8').read(), runtime='v8')


def on_message(m, d):
    if m.get('type') == 'error':
        print('ERROR', m.get('description') or m.get('stack') or m); return
    p = m.get('payload') or {}
    if p.get('type') == 'log':
        print('[%s] %s' % (p.get('level'), p.get('message')))
    else:
        print('MSG', m)


sc.on('message', on_message)
sc.load()
print('loaded; hover an item in-game. Ctrl+C to stop.')
try:
    sys.stdin.read()
except KeyboardInterrupt:
    pass
finally:
    sess.detach(); print('detached.')
