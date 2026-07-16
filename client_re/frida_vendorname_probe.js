// frida_vendorname_probe.js — test calling target getters at HandleMerchantOpen
// to read the CURRENT target (independent of the Target setter firing). Open a vendor.
"use strict";
const MODULE = "GameAssembly.dll";
const RVA = { HandleMerchantOpen: 0x32e3b0, get_Target: 0x388640, get_TargetEntity: 0x601f50, get_TargetOrSelf: 0x388500 };
function log(l, m) { send({ type: "log", level: l, message: String(m) }); }
function modBase(n) { const m = Process.findModuleByName(n); return m ? m.base : null; }
function isHeap(p) { return p && !p.isNull() && p.compare(ptr(0x10000000000)) > 0 && p.compare(ptr(0x7fffffffffff)) < 0; }
function readStr(p) {
    try {
        if (p === null || p.isNull() || p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 1 || len > 0x200) return null;
        const s = p.add(0x14).readUtf16String(len);
        if (s === null) return null;
        for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); if (c < 0x20 || c > 0x7e) return null; }
        return s;
    } catch (e) { return null; }
}
function field(o, off) { try { return readStr(o.add(off).readPointer()); } catch (e) { return null; } }

let getTarget, getTargetEntity, getTargetOrSelf, done = 0;
function tryCall(fn, label, thisptr) {
    try {
        const e = fn(thisptr);
        if (isHeap(e)) {
            const nm = field(e, 0x98), nm20 = field(e, 0x20);
            log("info", "    " + label + " -> ent@" + e + " name@0x98=" + JSON.stringify(nm) + " @0x20=" + JSON.stringify(nm20));
        } else {
            log("info", "    " + label + " -> " + e);
        }
    } catch (err) { log("info", "    " + label + " threw " + err); }
}
function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }
    getTarget = new NativeFunction(base.add(RVA.get_Target), 'pointer', ['pointer']);
    getTargetEntity = new NativeFunction(base.add(RVA.get_TargetEntity), 'pointer', ['pointer']);
    getTargetOrSelf = new NativeFunction(base.add(RVA.get_TargetOrSelf), 'pointer', ['pointer']);
    Interceptor.attach(base.add(RVA.HandleMerchantOpen), {
        onEnter: function (a) {
            if (done++ > 2) return;
            log("info", "=== HandleMerchantOpen: calling target getters on a0/a1/a2 ===");
            for (let i = 0; i < 3; i++) {
                if (!isHeap(a[i])) { log("info", "  a" + i + " not heap"); continue; }
                log("info", "  using a" + i + " as this:");
                tryCall(getTarget, "get_Target", a[i]);
                tryCall(getTargetEntity, "get_TargetEntity", a[i]);
                tryCall(getTargetOrSelf, "get_TargetOrSelf", a[i]);
            }
        },
    });
    log("info", "armed -- open ONE vendor (without re-targeting if possible).");
}
main();
