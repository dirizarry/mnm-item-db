#!/usr/bin/env python3
"""Generic Frida runner: python run_frida.py <script.js>  (attaches to mnm.exe, streams logs)."""
import frida, sys, os
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass
script = sys.argv[1] if len(sys.argv) > 1 else 'frida_item_identity.js'
path = script if os.path.isabs(script) else os.path.join(os.path.dirname(os.path.abspath(__file__)), script)
dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower() == 'mnm.exe'), None)
print('pid', pid)
if not pid:
    print('mnm.exe NOT running'); sys.exit(2)
sess = dev.attach(pid)
sc = sess.create_script(open(path, 'r', encoding='utf-8').read(), runtime='v8')
def on_message(m, d):
    if m.get('type') == 'error':
        print('ERROR', m.get('description') or m.get('stack') or m); return
    p = m.get('payload') or {}
    print('[%s] %s' % (p.get('level'), p.get('message')) if p.get('type') == 'log' else ('MSG %s' % m))
sc.on('message', on_message)
sc.load()
print('loaded %s; hover items. Ctrl+C to stop.' % script)
try:
    sys.stdin.read()
except KeyboardInterrupt:
    pass
finally:
    sess.detach(); print('detached.')
