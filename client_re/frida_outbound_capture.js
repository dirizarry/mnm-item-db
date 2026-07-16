/**
 * OUTBOUND network capture for M&M -- what the client SENDS to the servers.
 *
 * Two transports (mirrors the inbound captures):
 *   (1) endel.nativewebsocket WebSocket -> Phoenix Channels JSON  (lobby / social)
 *   (2) LiteNetLib (reliable UDP)        -> the real game / zone server
 *
 * Hook layers (all in GameAssembly.dll):
 *
 *  --- LOBBY (websocket) ---------------------------------------------------
 *   Client.SendWebSocketMessage(this, string)   RVA 0x62E8C0  -> wraps SendText.
 *      We hook the inner endel.nativewebsocket.SendText(this, string) RVA 0x7E9100
 *      so we catch ALL outbound websocket text (heartbeats included). arg[1]=string.
 *
 *  --- GAME (LiteNetLib) ---------------------------------------------------
 *   Universal chokepoint: every Client.SendXxx() builds a packet object then calls
 *     Client.Send(packet, byte deliveryMethod)  RVA 0x3401B0
 *   which serializes via a virtual method, gets the first peer, and calls
 *     LiteNetLib.NetPeer.Send(peer, NetDataWriter, byte deliveryMethod) RVA 0x23E1460
 *       -> LiteNetLib.NetPeer.SendInternal(peer, byte[] data, int start, int length,
 *                                          byte channel, byte deliveryMethod, userData)
 *          RVA 0x23E0090  (the lowest universal layer: raw wire bytes + channel + method)
 *
 *   We hook BOTH:
 *     (a) Client.Send (0x3401B0): reads the packet OBJECT's IL2CPP class NAME (so every
 *         outbound game command is labeled, e.g. "CmdPositionUpdate") + delivery method
 *         + a hex dump of the object's field block. Universal & human-readable.
 *     (b) NetPeer.SendInternal (0x23E0090): the raw byte[] actually put on the wire,
 *         with channel + delivery method. Universal & complete (binary).
 *
 *  --- STRUCTURED (high-value Client senders, readable args) ---------------
 *     SendPositionUpdatePacket(this)                         RVA 0x5D9DE0  (entry marker)
 *     SendClientInfo()                                       RVA 0x633260  (entry marker)
 *     SendInventoryItemPickup(this, ushort slot)            RVA 0x3CDF00
 *     SendInventoryItemPlace(this, int from, ptr, u16, u16) RVA 0x3CE020
 *     SendDiceRoll(this, ushort a, ushort b, ushort c)      RVA 0x564960
 *
 * Frida 17.x. IL2CPP layout:
 *   System.String : len i32 @+0x10, UTF-16 chars @+0x14
 *   System.Byte[] : max_length u32 @+0x18, elements @+0x20
 *   object        : Il2CppClass* @+0x00 ; Il2CppClass.name char* @+0x10
 */
"use strict";

const MODULE = "GameAssembly.dll";

const RVA = {
    // websocket (lobby)
    sendText: 0x7E9100,            // endel.nativewebsocket.SendText(this, string)
    // game (LiteNetLib) universal
    // Client.Send(packet, byte deliveryMethod) has 3 compiled overloads; hook all.
    clientSend: [0x3401B0, 0x33A880, 0x636030],
    sendInternal: 0x23E0090,       // NetPeer.SendInternal(peer, byte[], start, len, ch, dm, ud)
    // structured Client senders
    posUpdate: 0x5D9DE0,           // SendPositionUpdatePacket(this)
    clientInfo: 0x633260,          // SendClientInfo()
    invPickup: 0x3CDF00,           // SendInventoryItemPickup(this, ushort slot)
    invPlace: 0x3CE020,            // SendInventoryItemPlace(this, int from, ptr, u16, u16)
    diceRoll: 0x564960,            // SendDiceRoll(this, ushort, ushort, ushort)
};

// LiteNetLib DeliveryMethod enum
const DELIVERY = {
    0: "Unreliable", 1: "ReliableUnordered", 2: "Sequenced",
    3: "ReliableOrdered", 4: "ReliableSequenced",
};

function mbase() { const m = Process.findModuleByName(MODULE); return m ? m.base : null; }
function log(level, msg) { send({ type: "log", level: level, message: msg }); }

// IL2CPP System.String -> JS string
function rStr(p) {
    try {
        if (p.isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x200000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}

// Read a NUL-terminated C string (for Il2CppClass.name)
function rCStr(p) {
    try {
        if (p.isNull()) return null;
        return p.readCString();
    } catch (e) { return null; }
}

// IL2CPP object -> class name.  klass ptr @ obj+0x00.
// This build's Il2CppClass layout (verified live on mnm.exe): namespaze char* @ klass+0x18,
// name char* @ klass+0x48 (the canonical +0x10 name slot reads null for these types).
// We try +0x48 first, fall back to +0x10, and prefix the namespace when present.
function objClassName(obj) {
    try {
        if (obj.isNull()) return null;
        const klass = obj.readPointer();
        if (klass.isNull()) return null;
        let name = rCStr(klass.add(0x48).readPointer());
        if (!name) name = rCStr(klass.add(0x10).readPointer());
        const ns = rCStr(klass.add(0x18).readPointer());
        if (name && ns) return ns + "." + name;
        return name || ns || null;
    } catch (e) { return null; }
}

// IL2CPP System.Byte[] -> ArrayBuffer (the actual elements). Honors start/length window.
function rByteArray(p, start, length) {
    try {
        if (p.isNull()) return null;
        const cap = p.add(0x18).readU32();
        if (cap > 0x4000000) return null;
        let off = (typeof start === "number" && start >= 0) ? start : 0;
        let n = (typeof length === "number" && length >= 0) ? length : cap;
        if (off + n > cap) n = cap - off;
        if (n <= 0) return null;
        return p.add(0x20 + off).readByteArray(n);
    } catch (e) { return null; }
}

// Dump a flat block of an object's fields (after the 0x10 header) as bytes, for unlabeled packets.
function rFieldBlock(obj, nbytes) {
    try {
        if (obj.isNull()) return null;
        return obj.add(0x10).readByteArray(nbytes);
    } catch (e) { return null; }
}

function rI32(p, off) { try { return p.add(off).readS32(); } catch (e) { return null; } }
function rU16(p, off) { try { return p.add(off).readU16(); } catch (e) { return null; } }

function main() {
    const b = mbase();
    if (!b) { log("error", MODULE + " not loaded"); return; }

    // (1) LOBBY: outbound websocket text (Phoenix JSON). arg[1] = System.String
    Interceptor.attach(b.add(RVA.sendText), {
        onEnter(a) {
            const s = rStr(a[1]);
            if (s !== null) send({ type: "out", layer: "ws", text: s });
        }
    });

    // (2a) GAME universal (labeled): Client.Send(packet, byte deliveryMethod)
    // Reads the packet OBJECT's IL2CPP class name -> every game command is labeled
    // (e.g. "CmdPositionUpdate"). 3 compiled overloads, all hooked.
    RVA.clientSend.forEach(function (rva) {
        Interceptor.attach(b.add(rva), {
            onEnter(a) {
                try {
                    const pkt = a[0];
                    const cls = objClassName(pkt);
                    const dm = a[1].toInt32() & 0xff;
                    // Dump the object's field block (best-effort, 0x40 bytes after header).
                    const block = rFieldBlock(pkt, 0x40);
                    const msg = {
                        type: "out", layer: "game", src: "Client.Send",
                        pkt: cls, delivery: DELIVERY[dm] || ("?" + dm),
                    };
                    if (block) send(msg, block); else send(msg);
                } catch (e) {}
            }
        });
    });

    // (2b) GAME universal (raw wire bytes): NetPeer.SendInternal(peer, byte[], start, len, ch, dm, ud)
    Interceptor.attach(b.add(RVA.sendInternal), {
        onEnter(a) {
            try {
                const data = a[1];
                const start = a[2].toInt32();
                const length = a[3].toInt32();
                const channel = a[4].toInt32() & 0xff;
                const dm = a[5].toInt32() & 0xff;
                const buf = rByteArray(data, start, length);
                const msg = {
                    type: "out", layer: "wire", src: "NetPeer.SendInternal",
                    channel: channel, delivery: DELIVERY[dm] || ("?" + dm), len: length,
                };
                if (buf) send(msg, buf); else send(msg);
            } catch (e) {}
        }
    });

    // (3) STRUCTURED senders (readable args)
    Interceptor.attach(b.add(RVA.posUpdate), {
        onEnter(a) { send({ type: "out", layer: "game", src: "SendPositionUpdatePacket", pkt: "CmdPositionUpdate(entry)" }); }
    });
    Interceptor.attach(b.add(RVA.clientInfo), {
        onEnter(a) { send({ type: "out", layer: "game", src: "SendClientInfo", pkt: "CmdClientInfo(entry)" }); }
    });
    Interceptor.attach(b.add(RVA.invPickup), {
        onEnter(a) {
            send({ type: "out", layer: "game", src: "SendInventoryItemPickup",
                   pkt: "CmdInventoryItemPickup", slot: a[1].toInt32() & 0xffff });
        }
    });
    Interceptor.attach(b.add(RVA.invPlace), {
        onEnter(a) {
            send({ type: "out", layer: "game", src: "SendInventoryItemPlace", pkt: "CmdInventoryItemPlace",
                   fromContainer: a[1].toInt32(), toSlot: a[3].toInt32() & 0xffff, flag: a[4].toInt32() & 0xffff });
        }
    });
    Interceptor.attach(b.add(RVA.diceRoll), {
        onEnter(a) {
            send({ type: "out", layer: "game", src: "SendDiceRoll", pkt: "CmdDiceRoll",
                   a: a[1].toInt32() & 0xffff, b: a[2].toInt32() & 0xffff, c: a[3].toInt32() & 0xffff });
        }
    });

    log("info", "OUTBOUND hooks active:");
    log("info", "  ws.sendText@"        + b.add(RVA.sendText));
    log("info", "  Client.Send@"        + RVA.clientSend.map(function (r) { return b.add(r); }).join(","));
    log("info", "  NetPeer.SendInternal@" + b.add(RVA.sendInternal));
    log("info", "  posUpdate@" + b.add(RVA.posUpdate) + " clientInfo@" + b.add(RVA.clientInfo));
    log("info", "  invPickup@" + b.add(RVA.invPickup) + " invPlace@" + b.add(RVA.invPlace) + " diceRoll@" + b.add(RVA.diceRoll));
}
main();
