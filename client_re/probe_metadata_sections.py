import frida, json, struct, sys, math

dev = frida.get_local_device()
pid = next((p.pid for p in dev.enumerate_processes() if p.name.lower()=='mnm.exe'), None)
print('mnm.exe pid:', pid)
if not pid: sys.exit(1)

recipes = json.load(open('client_re/dumps/il2cpp/section_recipes.json'))
HDR_COPY = 0x5925728   # global holding ptr to decrypted 0x170 header
S_GLOBAL = 0x59256C8   # global holding ptr to raw file buffer

js = r'''
rpc.exports = {
  base: function(){ return Process.findModuleByName("GameAssembly.dll").base.toString(); },
  rptr: function(rva){ try{ return Process.findModuleByName("GameAssembly.dll").base.add(rva).readPointer().toString(); }catch(e){return "ERR";} },
  rhex: function(absptr, n){ try{ return ptr(absptr).readByteArray(n); }catch(e){ return null; } }
};
'''
sess = dev.attach(pid); sc = sess.create_script(js); sc.load(); ex = sc.exports_sync
base = int(ex.base(),16)
print('base 0x%x' % base)

def deref(rva):
    v = ex.rptr(rva); return int(v,16) if v.startswith('0x') else None

hp = deref(HDR_COPY)
hdr = bytes(ex.rhex(hp, 0x170))
H = struct.unpack_from('<%dI'%(len(hdr)//4), hdr)   # 92 dwords
def hu32(byteoff):  # read uint32 at byte offset in header
    return struct.unpack_from('<I', hdr, byteoff)[0]

def ent(b):
    if not b: return 0
    from collections import Counter
    c=Counter(b); n=len(b)
    return -sum((v/n)*math.log2(v/n) for v in c.values())

print('\n=== recipes: section file-offset/size + live decrypted-buffer preview ===')
for r in recipes:
    g=r['global']; rva=g-0  # globals ARE rvas already? earlier HDR_COPY worked as rva. but g here is like 93476640=0x5925720
    rva = g - 0x180000000 if g>0x180000000 else g
    bufptr = deref(rva)
    line = 'global 0x%08x rva 0x%x -> buf %s' % (g, rva, hex(bufptr) if bufptr else 'NULL')
    if r['offslot'] is not None:
        foff = hu32(r['offslot']) + (r['adj'] or 0)
        size = hu32(r['sizeslot'])
        line += '  foff=0x%x size=0x%x' % (foff, size)
        if bufptr and 0 < size < 64*1024*1024:
            prev = ex.rhex(bufptr, min(48, size))
            pv = bytes(prev) if prev else b''
            line += '  ent=%.2f head=%s' % (ent(bytes(ex.rhex(bufptr, min(4096,size))) or b''), pv[:24].hex())
    else:
        line += '  (no slots parsed)'
        if bufptr:
            prev = ex.rhex(bufptr, 48)
            if prev: line += '  head=%s' % bytes(prev)[:24].hex()
    print(' ', line)

print('\n=== full decrypted header dwords (offset: val) ===')
for i in range(0, 0x170, 8):
    print('  +0x%03x: %08x %08x' % (i, hu32(i), hu32(i+4)))
sc.unload(); sess.detach()
