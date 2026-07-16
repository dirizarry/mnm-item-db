// frida_vendor_capture.js — capture full vendor (merchant) tables for the DB.
// READ-ONLY. Hooks the merchant pipeline and streams structured records to the
// Python runner (vendor_capture.py), which accumulates data/client/vendor_tables.json.
//
// Data shape discovered on this build:
//   SetMerchantItemAsync(a0=row, a1=entry): a1+0x10 slug, a1+0x18 "Name (qty)",
//       a1+0x30 PRICE PHRASE ("You can have that for 2 silver, and 20 copper coins.")
//   HandleMerchantOpen(a0=merchant entity, a1=packet): entity id@+0x90 name@+0x98;
//       packet+0x18 greeting.
//   MerchantQuote(a0=merchantId,...): authoritative merchant id.
//   HandleMerchantClose: end of interaction.
"use strict";
const MODULE = "GameAssembly.dll";
const RVA = {
    HandleMerchantOpen: 0x32e3b0,
    HandleMerchantClose: 0x32e330,
    SetMerchantItemAsync: 0x3f0e20,
    MerchantQuote: 0x47a430,
    RefreshMerchantContent: 0x47d0c0,
    Target: 0x495740,            // Client.Target(entity) setter (fires only on target CHANGE)
    get_Target: 0x388640,        // get_Target(any) -> CURRENT locked target globally (reliable at open)
};
const ENT = { id: 0x90, name: 0x98 };
const ITM = { slug: 0x10, name: 0x18, price: 0x30 };

function send_(o) { o.type = "vendor"; send(o); }
function log(l, m) { send({ type: "log", level: l, message: String(m) }); }
function modBase(n) { const m = Process.findModuleByName(n); return m ? m.base : null; }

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
function i32(o, off) { try { return o.add(off).readS32(); } catch (e) { return null; } }

// Vendor NPC name = the current locked target at merchant-open. get_Target reads
// it globally (works regardless of whether the Target setter fired this session);
// the Target setter is a fallback. get_TargetEntity crashes; get_TargetOrSelf would
// mislabel as the player when untargeted, so neither is used.
let lastTarget = { name: null, id: null };
let getTarget = null;

function targetNow(thisptr) {
    if (getTarget === null) return { name: null, id: null };
    try {
        const e = getTarget(thisptr);   // arg ignored by the getter (reads global target)
        if (e && !e.isNull()) {
            const nm = field(e, ENT.name);
            if (nm) return { name: nm, id: i32(e, ENT.id) };
        }
    } catch (err) {}
    return { name: null, id: null };
}

function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }
    try { getTarget = new NativeFunction(base.add(RVA.get_Target), 'pointer', ['pointer']); } catch (e) {}

    Interceptor.attach(base.add(RVA.Target), {
        onEnter: function (a) {
            const e = a[0];
            if (e && !e.isNull()) {
                const nm = field(e, ENT.name);
                if (nm) lastTarget = { name: nm, id: i32(e, ENT.id) };
            }
        },
    });
    Interceptor.attach(base.add(RVA.HandleMerchantOpen), {
        onEnter: function (a) {
            const t = targetNow(a[0]);                   // current target (reliable)
            const name = t.name || lastTarget.name;      // fallback to last setter value
            const eid = t.id != null ? t.id : lastTarget.id;
            send_({ ev: "open", entityId: eid, name: name,
                    greeting: field(a[1], 0x18), a1int: i32(a[1], 0x10) });
        },
    });
    Interceptor.attach(base.add(RVA.HandleMerchantClose), {
        onEnter: function () { send_({ ev: "close" }); },
    });
    Interceptor.attach(base.add(RVA.SetMerchantItemAsync), {
        onEnter: function (a) {
            const slug = field(a[1], ITM.slug);
            if (!slug) return;
            send_({ ev: "item", slug: slug, name: field(a[1], ITM.name), price: field(a[1], ITM.price) });
        },
    });
    Interceptor.attach(base.add(RVA.MerchantQuote), {
        onEnter: function (a) { try { send_({ ev: "quote", merchantId: a[0].toInt32() }); } catch (e) {} },
    });
    log("info", "vendor capture armed -- open vendors (scroll their full list to capture every item).");
}
main();
