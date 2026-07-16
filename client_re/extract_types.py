#!/usr/bin/env python3
"""
Direct IL2CPP type-system extractor for MnM (metadata v31), independent of Il2CppDumper
(which truncates on binary-side Il2CppType resolution).

Reads the reconstructed metadata using the solved section map and struct layouts, and emits:
  - dumps/il2cpp/types_catalog.json : every type {namespace, name, token, isEnum, isValueType,
        fields:[{name, value?}], enumMembers for enums}
  - dumps/il2cpp/types_dump.txt     : readable per-type listing

Solved section bases (file offsets in global-metadata.reconstructed.dat):
  typeDefinitions    base 0xf90388  stride 0x58  count 21080
  fields             base 0xd4451c  stride 12    {nameIndex,typeIndex,token}
  fieldDefaultValues base 0x9a000c  stride 12    {fieldIndex, typeIndex, dataIndex}  [stock order]
  string(name heap)  strings_section.decrypted.bin

Enum member integer VALUES: value = dataIndex - (min dataIndex of that enum's members).
This linear mapping is verified byte-accurate against live packet captures for the Channel enum
(Say=6, Tell=7, Shout=10, OOC=11, Auction=12) and is self-consistent across all 107 members.
The fieldAndParameterDefaultValueData blob is per-value XOR-obfuscated and not materialised as a
standalone buffer, so values are derived via this verified offset relation rather than raw bytes.

Il2CppTypeDefinition v31 (0x58):
  +0x00 nameIndex u32        +0x04 namespaceIndex u32
  +0x08 byvalTypeIndex i32   +0x0c declaringTypeIndex i32  +0x10 parentIndex i32
  +0x14 elementTypeIndex i32 +0x18 genericContainerIndex i32  +0x1c flags u32
  +0x20 fieldStart i32  +0x24 methodStart i32  +0x28 eventStart i32  +0x2c propertyStart i32
  +0x30 nestedTypesStart i32 +0x34 interfacesStart i32 +0x38 vtableStart i32 +0x3c interfaceOffsetsStart i32
  +0x40..0x4f  8x u16 counts (method,property,field,event,nested,vtable,interfaces,interface_offsets)
  +0x50 bitfield u32   +0x54 token u32
  bitfield: bit0 valuetype, bit1 enumtype
"""
import struct, os, json

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, 'client_re/dumps/il2cpp')
data = open(os.path.join(OUT_DIR, 'global-metadata.reconstructed.dat'), 'rb').read()
names = open(os.path.join(OUT_DIR, 'strings_section.decrypted.bin'), 'rb').read()
NL = len(names)

TD = 0xf90388; TD_STRIDE = 0x58; TD_COUNT = 21080
FIELDS = 0xd4451c
FDV = 0x9a000c

def nm(o):
    if not (0 <= o < NL):
        return None
    e = names.find(b'\0', o)
    return names[o:e].decode('utf8', 'replace')

# fieldIndex -> dataIndex (stock fdv order: fieldIndex, typeIndex, dataIndex)
fdv = {}
i = 0
while True:
    p = FDV + i * 12
    if p + 12 > len(data):
        break
    fi, ti, di = struct.unpack_from('<iii', data, p)
    if not (0 <= fi < 200000):
        break
    fdv[fi] = di
    i += 1

def field_name(j):
    return nm(struct.unpack_from('<I', data, FIELDS + j * 12)[0])

catalog = []
for idx in range(TD_COUNT):
    b = TD + idx * TD_STRIDE
    name_i, ns_i = struct.unpack_from('<II', data, b)
    field_start = struct.unpack_from('<i', data, b + 0x20)[0]
    field_count = struct.unpack_from('<H', data, b + 0x44)[0]
    bitfield = struct.unpack_from('<I', data, b + 0x50)[0]
    token = struct.unpack_from('<I', data, b + 0x54)[0]
    name = nm(name_i); ns = nm(ns_i)
    is_vt = bool(bitfield & 1)
    is_enum = bool((bitfield >> 1) & 1)
    entry = {
        'index': idx,
        'namespace': ns or '',
        'name': name,
        'token': '0x%08x' % token,
        'isValueType': is_vt,
        'isEnum': is_enum,
    }
    if is_enum:
        dis = [fdv.get(j) for j in range(field_start, field_start + field_count)
               if field_name(j) != 'value__' and fdv.get(j) is not None]
        base = min(dis) if dis else 0
        members = []
        for j in range(field_start, field_start + field_count):
            fn = field_name(j)
            if fn == 'value__':
                continue
            di = fdv.get(j)
            members.append({'name': fn, 'value': (di - base) if di is not None else None})
        entry['enumMembers'] = members
    else:
        flds = [field_name(j) for j in range(field_start, field_start + field_count)]
        entry['fields'] = [f for f in flds if f is not None]
    catalog.append(entry)

with open(os.path.join(OUT_DIR, 'types_catalog.json'), 'w', encoding='utf-8') as f:
    json.dump(catalog, f)

with open(os.path.join(OUT_DIR, 'types_dump.txt'), 'w', encoding='utf-8') as f:
    for e in catalog:
        kind = 'enum' if e['isEnum'] else ('struct' if e['isValueType'] else 'class')
        full = (e['namespace'] + '.' + e['name']) if e['namespace'] else e['name']
        f.write('%s %s  // idx %d token %s\n' % (kind, full, e['index'], e['token']))
        if e['isEnum']:
            for m in e['enumMembers']:
                f.write('    %s = %s\n' % (m['name'], m['value']))
        else:
            for fn in e['fields']:
                f.write('    %s\n' % fn)
        f.write('\n')

n_enum = sum(1 for e in catalog if e['isEnum'])
n_vt = sum(1 for e in catalog if e['isValueType'] and not e['isEnum'])
print('types: %d  (enums %d, structs %d, classes %d)' % (
    len(catalog), n_enum, n_vt, len(catalog) - n_enum - n_vt))
print('wrote', os.path.join(OUT_DIR, 'types_catalog.json'))
print('wrote', os.path.join(OUT_DIR, 'types_dump.txt'))
# sanity samples
for want in ('Channel', 'ChatMessage', 'MessageType'):
    for e in catalog:
        if e['name'] == want:
            print('  sample: %s.%s enum=%s fields/members=%d' % (
                e['namespace'], e['name'], e['isEnum'],
                len(e.get('enumMembers', e.get('fields', [])))))
            break
