// frida_vendor_probe.js  — READ-ONLY map of the merchant/vendor data flow.
// Hooks the merchant pipeline and logs argument shapes so we can see where the
// vendor SELL table (their inventory + prices) and BUY quotes (what they pay for
// our items) live, plus the vendor identity. No writes. Open a vendor in-game.
//
// RVAs (Client.dll, this build):
//   HandleMerchantOpen 0x32e3b0  HandleMerchantStockUpdate 0x32e5b0
//   HandleMerchantQuote 0x32e500 HandleMerchantClose 0x32e330
//   SetMerchantItemAsync 0x3f0e20  MerchantQuote 0x47a430
//   BuyItem 0x478d50  SellItem 0x47e300  GetDescriptionMerchant 0x489a70
"use strict";
const MODULE = "GameAssembly.dll";
const HOOKS = [
    ["HandleMerchantOpen", 0x32e3b0, 4],
    ["HandleMerchantStockUpdate", 0x32e5b0, 4],
    ["HandleMerchantQuote", 0x32e500, 4],
    ["SetMerchantItemAsync", 0x3f0e20, 5],
    ["MerchantQuote", 0x47a430, 4],
    ["BuyItem", 0x478d50, 4],
    ["SellItem", 0x47e300, 4],
];
const GET_DESC_MERCHANT = 0x489a70;

function log(l, m) { send({ type: "log", level: l, message: String(m) }); }
function modBase(n) { const m = Process.findModuleByName(n); return m ? m.base : null; }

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
function field(obj, off) { try { return readStr(obj.add(off).readPointer()); } catch (e) { return null; } }

// If p looks like an item object (name@+0x20), describe it.
function itemDesc(p) {
    if (p === null || p.isNull()) return null;
    const name = field(p, 0x20), slug = field(p, 0x10), id = field(p, 0x18);
    if (name || slug) return "{name=" + name + " slug=" + slug + " id=" + id + "}";
    return null;
}

function describeArg(p) {
    if (p === null) return "null";
    const asI = p.toUInt32 ? p.toInt32() : 0;
    let out = p.toString();
    // small int interpretation (prices/counts)
    if (!p.isNull() && p.compare(ptr(0x1000000)) < 0) out += " (int=" + p.toInt32() + ")";
    const it = itemDesc(p);
    if (it) out += " ITEM" + it;
    else {
        const s = readStr(p);
        if (s) out += " str=\"" + s + "\"";
    }
    return out;
}

let counts = {};
function hook(base, name, rva, nargs) {
    Interceptor.attach(base.add(rva), {
        onEnter: function (args) {
            counts[name] = (counts[name] || 0) + 1;
            if (counts[name] > 50) return;    // capture both panes (sell + buy)
            let parts = [];
            for (let i = 0; i < nargs; i++) parts.push("a" + i + "=" + describeArg(args[i]));
            log("info", "[" + name + " #" + counts[name] + "] " + parts.join("  "));
            // dump a1 (item object): string fields + pointer-targets that look like
            // a coin breakdown (small int triple) -> finds the price object.
            try {
                const o = args[1];
                if (o && !o.isNull() && o.compare(ptr(0x10000)) > 0) {
                    let strs = "    str:";
                    let ptrs = "    coinptr:";
                    for (let off = 0; off <= 0x140; off += 8) {
                        try {
                            const p = o.add(off).readPointer();
                            const s = readStr(p);
                            if (s) { strs += " +0x" + off.toString(16) + "=\"" + s + "\""; continue; }
                            // heap pointer -> peek first 6 ints (coin breakdown candidate)
                            if (!p.isNull() && p.compare(ptr(0x10000000000)) > 0 && p.compare(ptr(0x7fffffffffff)) < 0) {
                                const a = [];
                                for (let j = 0; j < 6; j++) { try { a.push(p.add(j * 4).readS32()); } catch (e) { a.push("?"); } }
                                // only show if it looks numeric/small (coin-ish)
                                if (a.slice(0, 4).every(function (x) { return typeof x === "number" && x >= 0 && x < 1000000; }))
                                    ptrs += " +0x" + off.toString(16) + "->[" + a.join(",") + "]";
                            }
                        } catch (e) {}
                    }
                    log("info", strs);
                    log("info", ptrs);
                }
            } catch (e) {}
        },
    });
    log("info", "hooked " + name + " @ " + base.add(rva));
}

function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }
    HOOKS.forEach(function (h) { try { hook(base, h[0], h[1], h[2]); } catch (e) { log("error", h[0] + ": " + e); } });
    // merchant tooltip text
    Interceptor.attach(base.add(GET_DESC_MERCHANT), {
        onLeave: function (rv) { const s = readStr(rv); if (s) log("info", "[GetDescriptionMerchant] -> " + JSON.stringify(s)); },
    });
    log("info", "vendor probe armed -- open a vendor, mouse over items to buy, and click your items to sell.");
}
main();
