// frida_item_overlay.js
// MQ-style item-description overlay: append MnM-DB data (drops / drop-rate /
// tradeskill / quest / flags / market) inside the game's item box.
//
// The runner (overlay_inject.py) prepends two globals before this script:
//     var OVERLAY = { norm_name: {type, base, market} , ... };
//     var PREMIUM = true|false;   // entitlement for the gated market section
//
// Allocation uses System.String.FastAllocateString (RVA 0x2592700) on the game
// thread inside the hook (verified). Item is arg0 of GetDescription; name @ +0x20.
"use strict";

const VENDOR = false;   // call get_Value(item) for live vendor price (enable after probe)

const MODULE = "GameAssembly.dll";
const RVA = {
    getDescription: 0x48a220,   // Client.GetDescription -> System.String
    fastAlloc:      0x2592700,  // System.String.FastAllocateString(int)
    getValue:       0x484140,   // Client.get_Value  (item vendor value?) -- VENDOR flag
};
const OFF = { name: 0x20 };
const SEP = '<color=#555555>──────────</color>';
const FOOT = '<color=#666666>MnM-DB</color>';
const TEASER = '<color=#9BE39B>Market:</color> <color=#888888>premium — unlock at mnm-db.gg</color>';

function log(l, m) { send({ type: "log", level: l, message: String(m) }); }
function modBase(n) { const m = Process.findModuleByName(n); return m ? m.base : null; }

function readStr(p) {
    try {
        if (p === null || p.isNull() || p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x40000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}

// Read a System.String stored in a field at (obj + off) -> JS string or null.
function readField(obj, off) {
    try { return readStr(obj.add(off).readPointer()); } catch (e) { return null; }
}

// norm() MUST match build_item_overlay.py norm(): lower, non-alnum->space, collapse.
function norm(s) {
    return s.toLowerCase().replace(/[^a-z0-9 ]+/g, " ").replace(/\s+/g, " ").trim();
}

let fastAlloc = null, getValue = null;

function allocString(text) {
    const n = text.length;
    const s = fastAlloc(n, ptr(0));
    if (s.isNull()) return null;
    s.add(0x10).writeS32(n);
    s.add(0x14).writeUtf16String(text);
    return s;
}

function coinStr(copper) {
    let c = Math.round(copper), out = [];
    const ladder = [["p", 1000], ["g", 100], ["s", 10], ["c", 1]];
    for (const [sym, val] of ladder) {
        if (c >= val) { out.push((Math.floor(c / val)) + sym); c %= val; }
    }
    return out.length ? out.slice(0, 2).join(" ") : "0c";
}

function fmtAge(epochSec) {
    const d = (Date.now() / 1000) - epochSec;
    if (d < 90) return "just now";
    if (d < 3600) return Math.round(d / 60) + "m ago";
    if (d < 86400) return Math.round(d / 3600) + "h ago";
    return Math.round(d / 86400) + "d ago";
}

function vendorStr(item) {
    if (!VENDOR || getValue === null) return null;
    try {
        const v = getValue(item).toNumber ? getValue(item).toNumber() : getValue(item);
        if (typeof v === "number" && v > 0 && v < 1e8) return coinStr(v);
    } catch (e) {}
    return null;
}

function renderMarket(m) {
    const segs = [];
    if (m.wts) {
        let s = "WTS " + m.wts.med_str + " (n=" + m.wts.n;
        if (m.wts.lo !== m.wts.hi) s += ", " + m.wts.lo_str + "–" + m.wts.hi_str;
        segs.push(s + ")");
    }
    if (m.wtb) segs.push("WTB " + m.wtb.med_str + " (n=" + m.wtb.n + ")");
    const age = m.last_epoch ? "  ·  " + fmtAge(m.last_epoch) : "";
    return "<color=#9BE39B>Market:</color> " + segs.join("   ") + age;
}

function buildBlock(item) {
    const name = readField(item, OFF.name);
    const e = name ? OVERLAY[norm(name)] : null;
    const parts = [];

    const vend = vendorStr(item);
    if (vend) parts.push("<color=#9BE39B>Vendor:</color> " + vend);
    if (e && e.base) parts.push(e.base);
    if (e && e.market) parts.push(PREMIUM ? renderMarket(e.market) : TEASER);

    if (parts.length === 0) return null;
    return "\n" + SEP + "\n" + parts.join("\n") + "\n" + FOOT;
}

let injected = 0, dbg = 0;
function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }
    fastAlloc = new NativeFunction(base.add(RVA.fastAlloc), 'pointer', ['int', 'pointer']);
    if (VENDOR) getValue = new NativeFunction(base.add(RVA.getValue), 'int64', ['pointer']);

    const keys = (typeof OVERLAY === "object") ? Object.keys(OVERLAY).length : 0;
    log("info", "overlay loaded: " + keys + " items | PREMIUM=" + (typeof PREMIUM !== "undefined" ? PREMIUM : "undef") + " | VENDOR=" + VENDOR);

    Interceptor.attach(base.add(RVA.getDescription), {
        onEnter: function (args) { this.item = args[0]; },
        onLeave: function (retval) {
            try {
                if (dbg < 8) {
                    dbg++;
                    const nm = readField(this.item, OFF.name);
                    const key = nm ? norm(nm) : null;
                    log("info", "DBG name=" + JSON.stringify(nm) + " norm=" + JSON.stringify(key) +
                        " hit=" + (key && OVERLAY[key] ? "YES(base=" + ((OVERLAY[key].base || "").length) + ",mkt=" + (!!OVERLAY[key].market) + ")" : "no"));
                }
                const block = buildBlock(this.item);
                if (block === null) return;
                const orig = readStr(retval);
                if (orig === null) return;
                const s = allocString(orig + block);
                if (s !== null && !s.isNull()) {
                    retval.replace(s);
                    if (injected < 3) { injected++; log("info", "injected: " + readField(this.item, OFF.name)); }
                }
            } catch (e) { log("error", "inject: " + e); }
        },
    });
    log("info", "armed @ " + base.add(RVA.getDescription) + " -- hover items.");
}
main();
