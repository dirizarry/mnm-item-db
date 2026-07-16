#!/usr/bin/env python3
"""Fold runtime-captured enum values (enum_values.json) into types_catalog.json, validate Channel,
and spot-check non-contiguous enums."""
import json, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.join(ROOT, 'client_re/dumps/il2cpp')
ev = json.load(open(os.path.join(D, 'enum_values.json'), encoding='utf-8'))
cat = json.load(open(os.path.join(D, 'types_catalog.json'), encoding='utf-8'))

# Index runtime enum values by (namespace, name) -> {member: value}
def key(ns, nm): return (ns or '', nm)
rt = {}
for e in ev:
    rt[key(e['namespace'], e['name'])] = {m[0]: m[1] for m in e['members']}

# Parse value strings to int where possible
def pv(s):
    if s is None: return None
    try: return int(s)
    except Exception:
        try: return int(s, 0)
        except Exception: return s

filled = 0
for t in cat:
    if not t.get('isEnum'):
        continue
    rv = rt.get(key(t['namespace'], t['name']))
    if not rv:
        continue
    for m in t.get('enumMembers', []):
        if m['name'] in rv:
            m['value'] = pv(rv[m['name']])
            filled += 1

json.dump(cat, open(os.path.join(D, 'types_catalog.json'), 'w', encoding='utf-8'))
print('folded runtime values into %d enum members' % filled)

# ---- VALIDATE Channel ----
ch = rt.get(('', 'Channel'))
if ch is None:
    # try any namespace
    for k, v in rt.items():
        if k[1] == 'Channel' and len(v) > 50:
            ch = v; break
assert ch, 'Channel enum not found in runtime dump'
# Build ordered list in definition order from catalog
chcat = next((t for t in cat if t['name'] == 'Channel' and t.get('isEnum') and len(t.get('enumMembers', [])) > 50), None)
order = [m['name'] for m in chcat['enumMembers']]
vals = [pv(ch[n]) for n in order]
print('Channel members:', len(vals))
print('Channel values (def order):', vals[:20], '...')
expected = list(range(len(vals)))
ok = vals == expected
print('Channel == 0..%d in definition order? %s' % (len(vals)-1, ok))
# empirical anchors
anchors = {'Say':6,'Tell':7,'Shout':10,'OOC':11,'Auction':12,'CombatMissMine':24,'Loot':88,'Skill':92,'ConsiderRED':101}
for n, exp in anchors.items():
    got = pv(ch.get(n))
    print('  anchor %-15s = %s (expect %s) %s' % (n, got, exp, 'OK' if got == exp else 'MISMATCH'))

# ---- SPOT-CHECK non-contiguous enums ----
print('\nNon-contiguous / [Flags] spot-checks:')
for nm in ['HideFlags', 'BindingFlags', 'Ak.Wwise', 'KeyCode']:
    for k, v in rt.items():
        if k[1] == nm:
            items = sorted(((pv(x), n) for n, x in v.items()), key=lambda z: (z[0] if isinstance(z[0], int) else 1<<62))
            print('  %s.%s:' % (k[0], k[1]), [(n, val) for val, n in items][:12])
            break
