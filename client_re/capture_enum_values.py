#!/usr/bin/env python3
"""Runner: load frida-il2cpp-bridge bundle + frida_enum_values.js into mnm.exe, dump all enum
member values (byte-accurate via the runtime), write enum_values.json."""
import frida, sys, os, json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIDGE = os.path.join(ROOT, 'client_re/node_modules/frida-il2cpp-bridge/dist/index.js')
SCRIPT = os.path.join(ROOT, 'client_re/frida_enum_values.js')
OUT = os.path.join(ROOT, 'client_re/dumps/il2cpp/enum_values.json')

dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower() == 'mnm.exe'), None)
print('pid', pid)
if not pid:
    print('mnm.exe NOT running'); sys.exit(2)

code = open(BRIDGE, 'r', encoding='utf-8').read() + '\n' + open(SCRIPT, 'r', encoding='utf-8').read()
sess = dev.attach(pid)
sc = sess.create_script(code, runtime='v8')
msgs = []
def on_message(m, d):
    print('MSG', m.get('type'), m.get('description') or m.get('stack') or '')
sc.on('message', on_message)
sc.load()
print('script loaded; dumping enums...')
data = sc.exports_sync.dump()
print('enums returned:', len(data))
json.dump(data, open(OUT, 'w', encoding='utf-8'))
print('WROTE', OUT)
sess.detach()
