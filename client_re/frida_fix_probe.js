// frida_fix_probe.js — READ-ONLY. Two diagnostics:
//  (C) vendor name source: track candidate name providers and print which had a
//      name when HandleMerchantOpen fires (Target is unreliable for some vendors).
//  (B) recipe ingredient quantity: dump each ingredient entry's full ints to find
//      the qty field (ground truth: Rawhide Bracelet = 1 Canvas, 2 Cloth Padding, 1 Rough Thread).
"use strict";
const MODULE = "GameAssembly.dll";
const RVA = {
    Target: 0x495740, Interact: 0x34c130, OnInteract: 0x353730, MerchantOpen: 0x47a140,
    HandleMerchantOpen: 0x32e3b0, HandleRecipeResponse: 0x331340,
};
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

// candidate vendor-name providers, last value each
const cand = { Target: null, Interact_a0: null, Interact_a1: null, MerchantOpen_a0: null, MerchantOpen_a1: null };
function entName(o) { return field(o, 0x98) || field(o, 0x20); }

function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }

    Interceptor.attach(base.add(RVA.Target), { onEnter: function (a) { const n = entName(a[0]); if (n) cand.Target = n; } });
    Interceptor.attach(base.add(RVA.Interact), { onEnter: function (a) { cand.Interact_a0 = entName(a[0]); cand.Interact_a1 = entName(a[1]); } });
    Interceptor.attach(base.add(RVA.OnInteract), { onEnter: function (a) { const n = entName(a[0]) || entName(a[1]); if (n) cand.Interact_a0 = cand.Interact_a0 || n; } });
    Interceptor.attach(base.add(RVA.MerchantOpen), { onEnter: function (a) { cand.MerchantOpen_a0 = entName(a[0]); cand.MerchantOpen_a1 = entName(a[1]); } });
    Interceptor.attach(base.add(RVA.HandleMerchantOpen), {
        onEnter: function () { log("info", "[VENDOR NAME SOURCES] " + JSON.stringify(cand)); },
    });

    // (B) recipe ingredient qty
    let done = false;
    Interceptor.attach(base.add(RVA.HandleRecipeResponse), {
        onEnter: function (a) {
            if (done) return;
            try {
                const list = a[1].add(0x30).readPointer();
                const items = list.add(0x10).readPointer(), size = list.add(0x18).readS32();
                let shown = 0;
                for (let i = 0; i < size && shown < 4; i++) {
                    const R = items.add(0x20 + i * 8).readPointer();
                    if (!isHeap(R)) continue;
                    const ingObj = R.add(0xa0).readPointer();
                    if (!isHeap(ingObj)) continue;
                    // result name (detail+0x10 +0x10)
                    const detail = R.add(0x10).readPointer();
                    const rname = isHeap(detail) ? field(detail, 0x10) : null;
                    // dump up to 4 ingredient entries' ints
                    const lines = [];
                    for (let j = 0; j < 4; j++) {
                        const b = ingObj.add(0x20 + j * 0x28);
                        const slug = field(b, 0);
                        if (!slug) break;
                        let ints = "";
                        for (let off = 0; off <= 0x24; off += 4) { try { ints += " +0x" + off.toString(16) + "=" + b.add(off).readS32(); } catch (e) {} }
                        lines.push("      " + field(b, 0x10) + " [" + slug + "]" + ints);
                    }
                    if (lines.length) { log("info", "[RECIPE QTY] result=" + rname); lines.forEach(function (x) { log("info", x); }); shown++; }
                }
                if (shown) done = true;
            } catch (e) { log("error", "qty probe: " + e); }
        },
    });
    log("info", "fix probe armed -- open a VENDOR (and re-open one), and open a CRAFTING station.");
}
main();
