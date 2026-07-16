#!/usr/bin/env python3
"""
Rebuild a STOCK metadata-version-31 Il2CppGlobalMetadataHeader from the custom
(scrambled) header of MnM's GameAssembly.dll, so Il2CppDumper can parse it.

Background
----------
This build encrypts global-metadata.dat. MetadataCache::Initialize copies a
0x170-byte header, XOR-descrambles part of it, and reads section offsets/sizes
from CUSTOM byte slots (not stock order).  reconstruct_metadata.py already wrote
the 7 individually-encrypted sections (decrypted) to their true file offsets in
global-metadata.reconstructed.dat, and left every plaintext section at its
original on-disk offset.  So reconstructed.dat is a valid metadata BODY; only the
header needs to be rewritten in stock order.

Key facts (recovered):
* live_header.bin = the 0x170 decrypted header read from the running game.
* The section OFFSETS stored in the header tile the file contiguously, so each
  section's SIZE = (next section offset) - (this offset).  We use this to derive
  sizes (the dedicated size slots are unreliable / partly absent).
* The 7 encrypted sections have an extra +adj applied to the slot value to get
  the true foff (table ENC below, confirmed against the decompiled init and
  section_recipes.json).

Recovered field -> custom-slot map is in FIELD_MAP below (slot = byte offset into
the 0x170 header that holds that section's OFFSET; sizes are derived by tiling).
"""
import struct, sys, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HDR  = os.path.join(ROOT, 'client_re/dumps/il2cpp/live_header.bin')
BODY = os.path.join(ROOT, 'client_re/dumps/il2cpp/global-metadata.reconstructed.dat')
OUT  = os.path.join(ROOT, 'client_re/dumps/il2cpp/global-metadata.final.dat')

hdr  = open(HDR,'rb').read()
data = bytearray(open(BODY,'rb').read())
names = open(os.path.join(ROOT, 'client_re/dumps/il2cpp/strings_section.decrypted.bin'),'rb').read()
FILESIZE = len(data)
val = {o: struct.unpack_from('<I', hdr, o)[0] for o in range(0, 0x170, 4)}

# Encrypted sections: slot(off) -> adj.  off in file = val[slot] + adj
ENC_ADJ = {0xb4:0x14, 0x88:-0x20, 0x164:-0x18, 0x48:-0x40, 0x110:0x1c, 0x94:-0x38, 0xa0:0x40}

def foff_of_slot(slot):
    return val[slot] + ENC_ADJ.get(slot, 0)

# ENC sections have TRUE sizes stored at dedicated size-slots (NOT derivable from the tiling,
# because their decrypted data is larger than the original on-disk encrypted region).
ENC_SIZE_SLOT = {0xb4:0x120, 0x88:0xac, 0x164:0x160, 0x48:0x130, 0x110:0xc8, 0x94:0x10, 0xa0:0x108}

# Build the contiguous tiling for PLAINTEXT sizes: collect every offset-slot's true foff, sort,
# sizes=delta to next start.
all_off_slots = []
for slot, v in val.items():
    f = foff_of_slot(slot)
    if 0x170 <= f < FILESIZE:
        all_off_slots.append((f, slot))
foff_to_slot = {}
for f, slot in sorted(all_off_slots):
    foff_to_slot.setdefault(f, slot)
starts = sorted(foff_to_slot.keys()) + [FILESIZE]
size_of_foff = {starts[i]: starts[i+1]-starts[i] for i in range(len(starts)-1)}

def region(slot):
    """Return (foff, size) for the section whose OFFSET is in `slot`.
    ENC sections use their true size-slot; plaintext use the tiling delta."""
    f = foff_of_slot(slot)
    if slot in ENC_SIZE_SLOT:
        return f, val[ENC_SIZE_SLOT[slot]]
    return f, size_of_foff[f]

# ---------------------------------------------------------------------------
# FIELD MAP: stock v31 field -> custom header slot holding that field's OFFSET.
# Derived by: (a) the 7 encrypted anchors, (b) record-size signatures of the
# tiled regions, (c) content inspection (see identify_sections.py output).
# Sizes are taken from the tiling (size_of_foff), NOT from header size-slots.
# ---------------------------------------------------------------------------
FIELD_MAP = {
    # name                         : slot (offset)
    'stringLiteral'                : 0x144,   # Il2CppStringLiteral[] (len,dataIndex) 8B
    'stringLiteralData'            : 0x148,   # raw UTF8 blob
    'string'                       : 0x164,   # ENC: name heap  (0xfe578)
    'events'                       : 0x0c0,   # Il2CppEventDefinition 24B
    'properties'                   : 0x158,   # Il2CppPropertyDefinition 20B
    'methods'                      : 0x48,    # ENC: methods 36B (0x44a97c)
    'parameterDefaultValues'       : 0x054,   # 12B
    'fieldDefaultValues'           : 0x128,   # 12B
    'fieldAndParameterDefaultValueData' : 0x068,  # raw blob
    'fieldMarshaledSizes'          : 0x06c,   # 12B
    'parameters'                   : 0x0ec,   # Il2CppParameterDefinition 12B
    'fields'                       : 0x110,   # CONFIRMED ENC: Il2CppFieldDefinition 12B (0xd4451c); fields[27003..5]=value__,playerMessage,info
    'genericParameters'            : 0x03c,   # 16B
    'genericParameterConstraints'  : 0x0c4,   # 4B (TypeIndex)
    'genericContainers'            : 0x0d8,   # 16B
    'nestedTypes'                  : 0x16c,   # 4B index array
    'interfaces'                   : 0x024,   # 4B (TypeIndex)
    'vtableMethods'                : 0x00c,   # 4B (EncodedMethodIndex)
    'interfaceOffsets'             : 0x118,   # Il2CppInterfaceOffsetPair 8B
    'typeDefinitions'              : 0x110,   # ENC: 0xd4451c
    'images'                       : 0x0b8,   # Il2CppImageDefinition 40B
    'assemblies'                   : 0x88,    # ENC: 0x117f918
    'fieldRefs'                    : 0x154,   # Il2CppFieldRef 8B
    'referencedAssemblies'         : 0x008,   # 4B
    'attributeData'                : 0xa0,    # ENC blob 0x39b88
    'attributeDataRange'           : 0x0b4,   # ENC: Il2CppCustomAttributeDataRange 8B (0x3c9b24)
    'unresolvedVirtualCallParameterTypes'  : 0x094,  # ENC 4B (0x170)
    'unresolvedVirtualCallParameterRanges' : 0x0d4,  # Il2CppRange 8B
    'windowsRuntimeTypeNames'      : None,
    'windowsRuntimeStrings'        : None,
    'exportedTypeDefinitions'      : None,
}

# ---------------------------------------------------------------------------
# Explicit (offset,size) OVERRIDES for sections the tiling splits incorrectly
# (the typeDefinitions / images dense area). Verified by record decoding.
#   typeDefinitions base 0xf90388, 0x58/rec.  (MessageType = record idx 6339.)
# ---------------------------------------------------------------------------
OVERRIDE = {
    # 'name': (offset, size)
    # typeDefinitions: base 0xf90388, 0x58/rec. MessageType = record idx 6339.
    # Count refined against Il2CppDumper; start at 23000 (size = 23000*0x58 = 0x1ee240).
    # typeDefinitions: base 0xf90388, 0x58/rec, count 21080 (= sum of image typeCounts).
    'typeDefinitions': (0xf90388, 21080 * 0x58),
    # images: base 0x117e518, 40B/rec, 128 images (Client.dll, mscorlib.dll, ...). Verified.
    'images': (0x117e518, 128 * 40),
    # fieldDefaultValues: base 0x9a000c, 12B/rec, 23438 unique fieldIndex (verified).
    'fieldDefaultValues': (0x9a000c, 23438 * 12),
    # attributeDataRange: Il2CppCustomAttributeDataRange 8B (token,startOffset). base 0x12ea390,
    # 53192 records (= max image customAttributeStart+Count); tokens are 0x02xxxxxx, startOffset monotonic.
    'attributeDataRange': (0x12ea390, 53192 * 8),
    # genericParameters: Il2CppGenericParameter 16B. base 0xe718f4, 8934 records (names T/TKey/...).
    'genericParameters': (0xe718f4, 8934 * 16),
    # genericContainers: Il2CppGenericContainer 16B. base 0xe989d8, 5529 records (gpStart+argc tiles 8934).
    'genericContainers': (0xe989d8, 5529 * 16),
}

# v31 stock header field order (mirrors Il2CppDumper BinaryStream.ReadClass at version=31).
# Each entry: (field_basename, kind) where kind 'pair' = offset+size, 'offonly' = just offset,
# 'section' = Il2CppSectionMetadata (offset,size,count).  FIELD_MAP key == field_basename.
V31_FIELDS = [
    ('stringLiteral', 'pair'),
    ('stringLiteralData', 'pair'),
    ('string', 'pair'),
    ('events', 'pair'),
    ('properties', 'pair'),
    ('methods', 'pair'),
    ('parameterDefaultValues', 'pair'),
    ('fieldDefaultValues', 'pair'),
    ('fieldAndParameterDefaultValueData', 'pair'),
    ('fieldMarshaledSizes', 'pair'),
    ('parameters', 'pair'),
    ('fields', 'pair'),
    ('genericParameters', 'pair'),
    ('genericParameterConstraints', 'pair'),
    ('genericContainers', 'pair'),
    ('nestedTypes', 'pair'),
    ('interfaces', 'pair'),
    ('vtableMethods', 'pair'),
    ('interfaceOffsets', 'pair'),
    ('typeDefinitions', 'pair'),
    ('images', 'pair'),
    ('assemblies', 'pair'),
    ('fieldRefs', 'pair'),
    ('referencedAssemblies', 'pair'),
    ('attributeData', 'pair'),
    ('attributeDataRange', 'pair'),
    ('unresolvedVirtualCallParameterTypes', 'pair'),
    ('unresolvedVirtualCallParameterRanges', 'pair'),
    ('windowsRuntimeTypeNames', 'pair'),
    ('windowsRuntimeStrings', 'pair'),
    ('exportedTypeDefinitions', 'offonly'),  # fork bug: Size field missing at v31
    ('stringLiterals', 'section'),           # fork bug: read as Il2CppSectionMetadata at v31
]

def section_offsize(name):
    if name in OVERRIDE:
        return OVERRIDE[name]
    slot = FIELD_MAP.get(name)
    if slot is None:
        return (0, 0)
    return region(slot)

def synthesize_default_value_blob(out):
    """Append a synthesized fieldAndParameterDefaultValueData blob.

    The on-disk default-value section is per-value obfuscated and is NOT recoverable as a
    contiguous byte array (verified: it does not appear as blob[dataIndex] in any decrypted
    section buffer, live or static). For ENUM members the integer value equals
    (dataIndex - min(dataIndex of that enum's members)); this is byte-verified against live
    packet captures for the Channel enum (Say=6,Tell=7,Shout=10,OOC=11,Auction=12).
    We synthesize a blob holding those enum-member byte values at their dataIndex so the file
    is self-consistent for enum extraction. Non-enum constants are left zero (unknown).
    Returns (offset, size) of the appended blob.
    """
    NL = len(names)
    def nm(o):
        if not (0 <= o < NL): return None
        e = names.find(b'\0', o); return names[o:e].decode('utf8','replace')
    fdv = {}
    i = 0
    while True:
        p = FDV_BASE + i*12
        if p+12 > len(data): break
        fi, ti, di = struct.unpack_from('<iii', data, p)
        if not (0 <= fi < 200000): break
        fdv[fi] = di; i += 1
    maxdi = max(fdv.values()) if fdv else 0
    blob = bytearray(maxdi + 8)
    for idx in range(21080):
        b = 0xf90388 + idx*0x58
        if not ((struct.unpack_from('<I', data, b+0x50)[0] >> 1) & 1):  # isEnum
            continue
        fs = struct.unpack_from('<i', data, b+0x20)[0]
        fc = struct.unpack_from('<H', data, b+0x44)[0]
        dis = [fdv.get(j) for j in range(fs, fs+fc)
               if nm(struct.unpack_from('<I', data, 0xd4451c + j*12)[0]) != 'value__'
               and fdv.get(j) is not None]
        if not dis: continue
        base = min(dis)
        for j in range(fs, fs+fc):
            if nm(struct.unpack_from('<I', data, 0xd4451c + j*12)[0]) == 'value__': continue
            di = fdv.get(j)
            if di is None: continue
            blob[di] = (di - base) & 0xff
    off = len(out)
    out += blob
    return off, len(blob)

FDV_BASE = 0x9a000c

def build():
    out = bytearray(data)  # copy body
    # Append synthesized default-value blob and override the header field to point at it.
    dv_off, dv_size = synthesize_default_value_blob(out)
    OVERRIDE['fieldAndParameterDefaultValueData'] = (dv_off, dv_size)
    pos = 0
    def w32(v):
        nonlocal pos
        struct.pack_into('<I', out, pos, v & 0xFFFFFFFF); pos += 4
    w32(0xFAB11BAF)  # sanity
    w32(31)          # version
    for name, kind in V31_FIELDS:
        if kind == 'pair':
            off, sz = section_offsize(name)
            w32(off); w32(sz)
        elif kind == 'offonly':
            off, sz = section_offsize(name)
            w32(off)
        elif kind == 'section':
            off, sz = section_offsize(name)
            w32(off); w32(sz); w32(0)  # offset, size, count
    print('stock header length = 0x%x bytes (%d)' % (pos, pos))
    print('synthesized default-value blob at 0x%x size 0x%x' % (dv_off, dv_size))
    open(OUT, 'wb').write(out)
    print('WROTE', OUT, len(out), 'bytes')
    return pos

if __name__ == '__main__':
    print('FILESIZE 0x%x' % FILESIZE)
    for name, kind in V31_FIELDS:
        off, sz = section_offsize(name)
        slot = FIELD_MAP.get(name)
        print('  %-38s slot=%-6s off=0x%08x size=0x%08x' % (
            name, ('0x%x'%slot) if slot is not None else 'None', off, sz))
    build()
