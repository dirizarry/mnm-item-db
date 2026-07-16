// frida_craft_probe.js — find the true INGREDIENT list. Ground truth:
//   Rawhide Strap   = 2 Rawhide Scraps
//   Rawhide Bracelet= 1 Rawhide Canvas + 2 Cloth Padding + 1 Rough Thread
// Neither SetRecipe a1+0x10 (scroll buffer) nor a1+0xa0 held these. Deep-dump
// HandleRecipeResponse (server recipe detail) + the rawhide_fore recipe object.
"use strict";
const MODULE = "GameAssembly.dll";
const RVA = { SetRecipe: 0x38e1d0, HandleRecipeResponse: 0x331340, RequestRecipes: 0x3fb940, GetFormattedRecipeText: 0x34f8c0, Combine: 0x34f270 };

function log(l, m) { send({ type: "log", level: l, message: String(m) }); }
function modBase(n) { const m = Process.findModuleByName(n); return m ? m.base : null; }
function isHeap(p) { return p && !p.isNull() && p.compare(ptr(0x10000000000)) > 0 && p.compare(ptr(0x7fffffffffff)) < 0; }
function readStr(p) {
    try {
        if (p === null || p.isNull() || p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 1 || len > 0x400) return null;
        const s = p.add(0x14).readUtf16String(len);
        if (s === null) return null;
        for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); if (c < 0x20 || c > 0x7e) return null; }
        return s;
    } catch (e) { return null; }
}
function field(o, off) { try { return readStr(o.add(off).readPointer()); } catch (e) { return null; } }

const seen = {};
function deep(tag, o, lvl) {
    if (!o || !isHeap(o)) return;
    const k = o.toString();
    if (seen[k] && lvl < 2) return; seen[k] = 1;
    let strs = "", ints = "";
    for (let off = 0; off <= 0x120; off += 8) { const s = field(o, off); if (s) strs += " +0x" + off.toString(16) + "=\"" + s + "\""; }
    for (let off = 0; off <= 0x40; off += 4) { try { const v = o.add(off).readS32(); if (v !== 0 && v > -8 && v < 100000) ints += " +0x" + off.toString(16) + "=" + v; } catch (e) {} }
    if (strs || ints) log("info", tag + "@" + o + (strs ? "  str:" + strs : "") + (ints ? "  int:" + ints : ""));
    if (lvl <= 0) return;
    for (let off = 0; off <= 0x100; off += 8) {
        try {
            const p = o.add(off).readPointer();
            if (!isHeap(p)) continue;
            // List<T>? _items@+0x10, _size@+0x18, data @ +0x20
            const arr = p.add(0x10).readPointer(), size = p.add(0x18).readS32();
            if (isHeap(arr) && size > 0 && size <= 32 && !field(p, 0x10) && !field(p, 0x20)) {
                log("info", tag + "+0x" + off.toString(16) + " LIST[" + size + "]");
                for (let i = 0; i < size && i < 12; i++) { const el = arr.add(0x20 + i * 8).readPointer(); if (isHeap(el)) deep(tag + "+0x" + off.toString(16) + "[" + i + "]", el, lvl - 1); }
            } else if (field(p, 0x10) || field(p, 0x18) || field(p, 0x20)) {
                deep(tag + "+0x" + off.toString(16), p, lvl - 1);
            }
        } catch (e) {}
    }
}

let rr = 0, sr = 0;
function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }
    Interceptor.attach(base.add(RVA.HandleRecipeResponse), {
        onEnter: function (a) { if (rr++ > 6) return; log("info", "===== HandleRecipeResponse #" + rr + " ====="); for (let i = 0; i < 4; i++) deep("a" + i, a[i], 3); },
    });
    Interceptor.attach(base.add(RVA.SetRecipe), {
        onEnter: function (a) {
            try {
                const detail = a[1].add(0x10).readPointer();
                if (field(detail, 0x10) === "rawhide_fore" && sr++ < 1) { log("info", "===== SetRecipe rawhide_fore (Bracelet) ====="); deep("a1", a[1], 4); }
            } catch (e) {}
        },
    });
    Interceptor.attach(base.add(RVA.GetFormattedRecipeText), { onLeave: function (rv) { const s = readStr(rv); if (s) log("info", "[GetFormattedRecipeText] -> " + JSON.stringify(s)); } });
    Interceptor.attach(base.add(RVA.Combine), { onEnter: function (a) { log("info", "===== Combine clicked ====="); for (let i = 0; i < 3; i++) deep("c" + i, a[i], 3); } });
    log("info", "armed -- open the leatherworking station, then CLICK 'Rawhide Bracelet'.");
}
main();
