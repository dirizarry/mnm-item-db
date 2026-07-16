import frida, json, struct, sys

dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower()=='mnm.exe'), None)
print('mnm.exe pid:', pid)
if not pid: sys.exit(1)

recipes = [r for r in json.load(open('client_re/dumps/il2cpp/section_recipes.json')) if r['offslot'] is not None]
HDR_COPY = 0x5925728

js = r'''
rpc.exports = {
  rptr: function(rva){ try{ return Process.findModuleByName("GameAssembly.dll").base.add(rva).readPointer().toString(); }catch(e){return "ERR";} },
  rhex: function(absptr, n){ try{ return ptr(absptr).readByteArray(n); }catch(e){ return null; } }
};'''
sess = dev.attach(pid); sc = sess.create_script(js); sc.load(); ex = sc.exports_sync
def deref(rva):
    v = ex.rptr(rva); return int(v,16) if v.startswith('0x') else None
def readbuf(absptr, size):
    out=bytearray(); off=0; CH=1<<20
    while off<size:
        n=min(CH, size-off)
        b=ex.rhex(absptr+off, n)
        if not b: raise RuntimeError('read fail @%x'%(absptr+off))
        out+=bytes(b); off+=n
    return bytes(out)

# Use our xordec file as the plaintext base (header dword2+ already matches runtime)
meta = bytearray(open('client_re/dumps/il2cpp/global-metadata.xordec.dat','rb').read())
print('base file size', len(meta))
def hu32(o): return struct.unpack_from('<I', meta, o)[0]

for r in recipes:
    rva = r['global'] - 0x180000000 if r['global']>0x180000000 else r['global']
    foff = hu32(r['offslot']) + (r['adj'] or 0)
    size = hu32(r['sizeslot'])
    bufptr = deref(rva)
    buf = readbuf(bufptr, size)
    if foff+size > len(meta):
        meta.extend(b'\x00'*(foff+size-len(meta)))
    meta[foff:foff+size] = buf
    print('overwrote section global 0x%08x  foff=0x%x size=0x%x  head=%s' % (r['global'], foff, size, buf[:16].hex()))

# patch magic + version to stock
struct.pack_into('<I', meta, 0, 0xFAB11BAF)
struct.pack_into('<I', meta, 4, 39)
out='client_re/dumps/il2cpp/global-metadata.reconstructed.dat'
open(out,'wb').write(meta)
print('WROTE', out, len(meta), 'bytes')
sc.unload(); sess.detach()
