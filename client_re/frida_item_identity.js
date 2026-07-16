// frida_item_identity.js
// Read-only probe: at Client.GetDescription (RVA 0x48a220), discover which argument
// is the item and where its NAME (and vendor value) live, so we can key DB lookups.
//
// Strategy (no method calls -> no crash risk): scan the first 0x200 bytes of each
// candidate argument for pointers that dereference to a valid System.String, and
// for plausible 32-bit "value/price" ints. Logs offset+content so we can pick the
// stable join key (item name) and the vendor-price field.
"use strict";
const MODULE = "GameAssembly.dll";
const RVA = { getDescription: 0x48a220 };

function log(l, m) { send({ type: "log", level: l, message: String(m) }); }
function modBase(n) { const m = Process.findModuleByName(n); return m ? m.base : null; }

function readStr(p) {
    try {
        if (p === null || p.isNull() || p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 1 || len > 0x200) return null;
        const s = p.add(0x14).readUtf16String(len);
        if (s === null) return null;
        // printable-ish guard
        for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); if (c < 0x20 || c > 0x7e) return null; }
        return s;
    } catch (e) { return null; }
}

function scanObject(tag, obj) {
    if (obj === null || obj.isNull()) { log("info", tag + " = null"); return; }
    let out = tag + " @ " + obj + " strings:";
    let found = 0;
    for (let off = 0; off <= 0x200; off += 8) {
        try {
            const p = obj.add(off).readPointer();
            const s = readStr(p);
            if (s) { out += "\n    +0x" + off.toString(16) + " -> \"" + s + "\""; found++; }
        } catch (e) {}
    }
    if (!found) out += " (none)";
    log("info", out);
    // candidate value ints (small positive numbers that could be coin value)
    let ints = tag + " ints:";
    for (let off = 0; off <= 0x80; off += 4) {
        try {
            const v = obj.add(off).readS32();
            if (v > 0 && v < 1000000) ints += " +0x" + off.toString(16) + "=" + v;
        } catch (e) {}
    }
    log("info", ints);
}

let done = 0;
function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }
    Interceptor.attach(base.add(RVA.getDescription), {
        onEnter: function (args) {
            if (done >= 3) return;       // sample a few items only
            done++;
            log("info", "===== GetDescription call #" + done + " =====");
            scanObject("arg0", args[0]);
            scanObject("arg1", args[1]);
            scanObject("arg2", args[2]);
        },
    });
    log("info", "armed @ " + base.add(RVA.getDescription) + " -- hover 1-3 items.");
}
main();
