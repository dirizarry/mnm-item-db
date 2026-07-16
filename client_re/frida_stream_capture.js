/**
 * Full WebSocket stream capture for M&M (Phoenix Channels / JSON).
 *
 * Universal inbound: endel.nativewebsocket.DispatchMessageQueue(this)  RVA 0x7E8BE0
 *   - runs per-frame for EVERY socket instance (lobby + game/zone).
 *   - this+0x88 = received List<byte[]> (_items@0x10, _size@0x18); each item is a UTF-8 JSON byte[].
 * Universal outbound: endel.nativewebsocket.SendText(this, string)    RVA 0x7E9100
 *
 * Every message is a Phoenix frame [join_ref, ref, topic, event, payload], plaintext JSON.
 */
"use strict";

const MODULE = "GameAssembly.dll";
const DISPATCH_RVA = 0x7E8BE0; // DispatchMessageQueue(this)
const SENDTEXT_RVA = 0x7E9100; // SendText(this, string)

function mbase() { const m = Process.findModuleByName(MODULE); return m ? m.base : null; }
function log(level, msg) { send({ type: "log", level: level, message: msg }); }

// IL2CPP System.String: len@0x10, UTF-16 chars@0x14
function readStr(p) {
    try {
        if (p.isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x200000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}
// IL2CPP System.Byte[]: max_length@0x18, elements@0x20
function readBytes(p) {
    try {
        if (p.isNull()) return null;
        const len = p.add(0x18).readU32();
        if (len <= 0 || len > 0x4000000) return null;
        return p.add(0x20).readByteArray(len);
    } catch (e) { return null; }
}

function main() {
    const b = mbase();
    if (!b) { log("error", MODULE + " not loaded"); return; }

    Interceptor.attach(b.add(DISPATCH_RVA), {
        onEnter(a) {
            try {
                const self = a[0];
                const list = self.add(0x88).readPointer();
                if (list.isNull()) return;
                const size = list.add(0x18).readS32();
                if (size <= 0 || size > 2000) return;
                const items = list.add(0x10).readPointer();
                if (items.isNull()) return;
                for (let i = 0; i < size; i++) {
                    const ba = items.add(0x20 + i * 8).readPointer();
                    const buf = readBytes(ba);
                    if (buf) send({ type: "ws", dir: "in" }, buf);
                }
            } catch (e) {}
        }
    });

    Interceptor.attach(b.add(SENDTEXT_RVA), {
        onEnter(a) { const s = readStr(a[1]); if (s) send({ type: "ws", dir: "out", text: s }); }
    });

    log("info", "WS universal hooks: dispatch@" + b.add(DISPATCH_RVA) + " sendtext@" + b.add(SENDTEXT_RVA));
}
main();
