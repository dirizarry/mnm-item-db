#!/usr/bin/env python3
"""Runner: load frida_item_desc.js (raw RVA, read-only) into mnm.exe and stream
the item-tooltip probe output.

This build strips the il2cpp_* exports, so frida-il2cpp-bridge can't init; the
probe hooks raw native addresses by RVA, exactly like frida_dps.py. It confirms
the MQ-style item-description injection point:
  * the hook fires when you hover/inspect an item  -> right entry point
  * the return value reads back as text            -> GetDescription returns String (editable)
  * the logged text is the exact string a Tier-1 hook would append to

Run it, then hover items / open the inspect window in-game. Ctrl+C to stop.
"""
import frida, sys, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'client_re/frida_item_desc.js')

dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower() == 'mnm.exe'), None)
print('pid', pid)
if not pid:
    print('mnm.exe NOT running'); sys.exit(2)

code = open(SCRIPT, 'r', encoding='utf-8').read()
sess = dev.attach(pid)
sc = sess.create_script(code, runtime='v8')


def on_message(m, d):
    if m.get('type') == 'error':
        print('ERROR', m.get('description') or m.get('stack') or m)
        return
    p = m.get('payload') or {}
    t = p.get('type')
    if t == 'log':
        print('[%s] %s' % (p.get('level'), p.get('message')))
    elif t == 'show':
        print('ShowItemDescriptionAsync fired (%s)' % p.get('rva'))
    elif t == 'desc':
        tag = 'STRING' if p.get('isString') else 'NOT-A-STRING (return is not System.String)'
        print('\n--- %s (%s) [%s] ---\n%s\n------------------------' % (
            p.get('name'), p.get('rva'), tag, p.get('text')))
    else:
        print('MSG', m)


sc.on('message', on_message)
sc.load()
print('script loaded; hover items / open inspect window in-game. Ctrl+C to stop.')
try:
    sys.stdin.read()
except KeyboardInterrupt:
    pass
finally:
    sess.detach()
    print('detached.')
