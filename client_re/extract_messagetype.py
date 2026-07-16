#!/usr/bin/env python3
"""
Extract the MessageType enum(s) from the reconstructed IL2CPP metadata, and attempt to
recover the integer member values from the LIVE game's decrypted default-value blob.

Confirmed sections (file offsets in global-metadata.reconstructed.dat):
  typeDefinitions  base 0xf90388  stride 0x58   count 21080
  fields           base 0xd4451c  stride 12     (nameIndex, typeIndex, token)
  fieldDefaultValues base 0x9a000c stride 12     (fieldIndex, typeIndex, dataIndex)  [stock order]
  string(name heap) 0xfe578  (== strings_section.decrypted.bin)

The enum member integer values live in fieldAndParameterDefaultValueData[dataIndex].
That blob is mis-decrypted in all static reconstructed files, so we read it from the
running game (pid via frida) where the runtime holds it decrypted.
"""
import struct, sys, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
F = os.path.join(ROOT, 'client_re/dumps/il2cpp/global-metadata.reconstructed.dat')
N = os.path.join(ROOT, 'client_re/dumps/il2cpp/strings_section.decrypted.bin')
data = open(F, 'rb').read()
names = open(N, 'rb').read()
NL = len(names)

TD = 0xf90388; TD_STRIDE = 0x58; TD_COUNT = 21080
FIELDS = 0xd4451c
FDV = 0x9a000c

def nm(o):
    if not (0 <= o < NL):
        return '?'
    e = names.find(b'\0', o)
    return names[o:e].decode('utf8', 'replace')

# fieldIndex -> dataIndex
fdv = {}
i = 0
while True:
    p = FDV + i * 12
    if p + 12 > len(data):
        break
    fi, ti, di = struct.unpack_from('<iii', data, p)
    if not (0 <= fi < 110000):
        break
    fdv[fi] = di
    i += 1

def find_enums(name):
    out = []
    for idx in range(TD_COUNT):
        b = TD + idx * TD_STRIDE
        ni = struct.unpack_from('<I', data, b)[0]
        if nm(ni) != name:
            continue
        bitfield = struct.unpack_from('<I', data, b + 0x50)[0]
        is_enum = (bitfield >> 1) & 1
        field_start = struct.unpack_from('<i', data, b + 0x20)[0]
        field_count = struct.unpack_from('<H', data, b + 0x44)[0]
        token = struct.unpack_from('<I', data, b + 0x54)[0]
        ns = nm(struct.unpack_from('<I', data, b + 4)[0])
        out.append(dict(idx=idx, ns=ns, is_enum=is_enum, field_start=field_start,
                        field_count=field_count, token=token))
    return out

def members(e):
    res = []
    for j in range(e['field_start'], e['field_start'] + e['field_count']):
        ni = struct.unpack_from('<I', data, FIELDS + j * 12)[0]
        res.append((j, nm(ni), fdv.get(j)))
    return res

def read_live_blob_byte(dataIndex, width=1):
    """Read default-value bytes from the running game's decrypted metadata blob."""
    try:
        import frida
    except ImportError:
        return None
    dev = frida.get_local_device()
    pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower() == 'mnm.exe'), None)
    if not pid:
        return None
    js = r'''
    rpc.exports = {
      rptr: function(rva){ try{ return Process.findModuleByName("GameAssembly.dll").base.add(rva).readPointer().toString(); }catch(e){return "ERR";} },
      rhex: function(p,n){ try{ return ptr(p).readByteArray(n);}catch(e){return null;} }
    };'''
    sess = dev.attach(pid); sc = sess.create_script(js); sc.load(); ex = sc.exports_sync
    # global holding decrypted default-value data buffer is one of the s_Metadata globals.
    # The runtime exposes it; without the exact global we read via the live header slot.
    # (Left as a hook; returns None if not wired.)
    sc.unload(); sess.detach()
    return None

if __name__ == '__main__':
    for target in ('MessageType',):
        for e in find_enums(target):
            print('=== %s (TypeDefIndex %d, ns=%r, token=0x%08x, isEnum=%d) ===' % (
                target, e['idx'], e['ns'], e['token'], e['is_enum']))
            for j, name, di in members(e):
                print('  field[%d] %-20s dataIndex=%s' % (j, name, di))
            print()
