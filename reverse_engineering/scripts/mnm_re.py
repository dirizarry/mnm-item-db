# mnm_re.py - Ghidra headless driver for the MnM chat-decrypt RE effort.
#
# Runs inside Ghidra (Jython 2.7) via analyzeHeadless -postScript.
# Two jobs, selected by the first script arg:
#   decompile   -> dump pseudocode for the chat/metadata seed functions (+callees) to .c files
#   rename      -> apply names from methods_map.json to the analyzed GameAssembly.dll
#   both        -> rename then decompile
#
# Args: <mode> <out_dir> <methods_map.json> [callee_depth]
# All addresses below are RVAs from client_re/dumps/il2cpp/chat_rvas.md (image base + RVA).
import json, os
from ghidra.program.model.symbol import SourceType
from ghidra.app.decompiler import DecompInterface
from ghidra.util.task import ConsoleTaskMonitor

args = getScriptArgs()
mode = args[0] if len(args) > 0 else "decompile"
OUT = args[1] if len(args) > 1 else r"C:\Users\84dan\Projects\mnm-item-db\client_re\dumps\il2cpp\ghidra_out"
MAP = args[2] if len(args) > 2 else r"C:\Users\84dan\Projects\mnm-item-db\client_re\dumps\il2cpp\methods_map.json"
DEPTH = int(args[3]) if len(args) > 3 else 2
TARGETS_FILE = args[4] if len(args) > 4 else None  # optional JSON [{"rva":..,"label":..}] to override SEEDS

base = currentProgram.getImageBase()
fm = currentProgram.getFunctionManager()
monitor = ConsoleTaskMonitor()

# (RVA, label). MetadataCache_Initialize RVA is a mid-function write site -> use getFunctionContaining.
SEEDS = [
    (0x314100, "ReceiveChatMessage"),
    (0x310300, "HandleLocalChatMessage"),
    (0x424A391, "MetadataCache_Initialize"),
    (0x5B8BA0, "DecodeString"),
    (0x5B8970, "DecodeShortData"),
    (0x5B85D0, "DecodeAction"),
    (0x5B8C50, "DecodeZone"),
    (0x5B86C0, "DecodeCurrencyBreakdown"),
    (0x5B9780, "GetDecodedFieldName"),
    (0x626B70, "CreateFromDecodedKeys"),
    # --- channel/message-type enum inventory ---
    (0x30EE70, "GetChannelName"),
    (0x30E9F0, "GetChannelNameConsider"),
    (0x30E150, "GetChannelDefaults"),
    (0x310C40, "MessageTypeColor_Internal"),
    (0x4489F0, "GetMessageTypeColor"),
    (0x726330, "IsChatChannel"),
    (0x460A90, "FormatChannelName"),
    # --- inbound network pipeline (WebSocket transport) ---
    (0x62E260, "OnWebSocketMessage"),
    (0x62E3F0, "OnWebSocketOpen"),
    (0x62E8C0, "SendWebSocketMessage"),
    (0x2DCB820, "CreateClientWebSocket"),
    (0x32C270, "HandleEnterZone"),
    (0x332230, "HandleSpawnEntity"),
    (0x32B040, "HandleDespawnEntity"),
    (0x58E180, "LoadFromEnterZonePacket"),
    (0x58E920, "LoadFromSpawnEntityPacket"),
    (0x325E70, "GetTerrainSurfaceResult"),
    # --- websocket plumbing: find the GAME socket's inbound handler ---
    (0x4F7240, "ConnectToServerAsync"),
    (0x4E8A90, "ConnectCharacterToZone"),
    (0x62D230, "Connect"),
    (0x7E8BE0, "WS_DispatchMessageQueue"),
    (0x7E8ED0, "WS_Receive"),
    (0x7E9DD0, "WS_add_OnMessage"),
]

def ensure_dir(p):
    if not os.path.isdir(p):
        os.makedirs(p)

def do_rename():
    data = json.load(open(MAP))
    print("[rename] %d entries" % len(data))
    n = 0
    for i, e in enumerate(data):
        try:
            addr = base.add(e["rva"])
            name = e["label"]
            f = fm.getFunctionAt(addr)
            if f is None:
                f = createFunction(addr, name)
            if f is not None:
                f.setName(name, SourceType.USER_DEFINED)
                n += 1
            else:
                createLabel(addr, name, True)
                n += 1
        except Exception as ex:
            pass
        if i % 10000 == 0:
            print("[rename] %d/%d (applied %d)" % (i, len(data), n))
    print("[rename] done: %d applied" % n)

def do_decompile():
    ensure_dir(OUT)
    decomp = DecompInterface()
    decomp.openProgram(currentProgram)

    def func_at(rva):
        a = base.add(rva)
        f = fm.getFunctionContaining(a)
        if f is None:
            f = fm.getFunctionAt(a)
        return f

    targets = SEEDS
    if TARGETS_FILE:
        td = json.load(open(TARGETS_FILE))
        targets = [(int(t["rva"], 16) if isinstance(t["rva"], str) else int(t["rva"]), t["label"]) for t in td]

    seen = set()
    queue = []
    for rva, lbl in targets:
        f = func_at(rva)
        if f is None:
            print("[decompile] NO FUNCTION at RVA 0x%X (%s)" % (rva, lbl))
            continue
        queue.append((f, lbl, 0))

    manifest = []
    while queue:
        f, lbl, depth = queue.pop(0)
        ep = f.getEntryPoint()
        key = ep.toString()
        if key in seen:
            continue
        seen.add(key)
        rva = ep.subtract(base)
        try:
            res = decomp.decompileFunction(f, 120, monitor)
            code = res.getDecompiledFunction().getC() if res and res.decompileCompleted() else "// decompile failed"
        except Exception as ex:
            code = "// decompile exception: %s" % ex
        gname = f.getName()
        fname = "%s_rva_%X.c" % (lbl if depth == 0 else gname, rva)
        fname = fname.replace("<", "_").replace(">", "_").replace(":", "_").replace("?", "_").replace("*", "_").replace("|", "_").replace("\"", "_").replace("/", "_").replace("\\", "_")
        path = os.path.join(OUT, fname)
        fh = open(path, "w")
        fh.write("// %s  RVA 0x%X  depth=%d  ghidra=%s\n%s\n" % (lbl, rva, depth, ep.toString(), code))
        fh.close()
        manifest.append({"label": lbl, "ghidra_name": gname, "rva": rva, "depth": depth, "file": fname})
        print("[decompile] %s RVA 0x%X depth=%d -> %s" % (lbl, rva, depth, fname))
        if depth < DEPTH:
            try:
                callees = f.getCalledFunctions(monitor)
            except Exception:
                callees = []
            for c in callees:
                if c.isThunk():
                    c = c.getThunkedFunction(True) or c
                if c.getEntryPoint().toString() not in seen:
                    queue.append((c, c.getName(), depth + 1))

    mh = open(os.path.join(OUT, "_manifest.json"), "w")
    json.dump(manifest, mh, indent=2)
    mh.close()
    print("[decompile] wrote %d functions to %s" % (len(manifest), OUT))

print("[mnm_re] mode=%s depth=%d base=%s" % (mode, DEPTH, base.toString()))
if mode in ("rename", "both"):
    do_rename()
if mode in ("decompile", "both"):
    do_decompile()
print("[mnm_re] complete")
