// frida_craft_capture.js — capture crafting recipes (result + ingredients +qty,
// incl. skill-gated/hidden ones) from the live client. READ-ONLY.
//
// Source: HandleRecipeResponse(a0, a1, ..). a1+0x30 = List<Recipe> for the
// tradeskill (ALL recipes; the UI hides high-skill ones client-side).
//   List obj: _items@+0x10, _size@+0x18, elements @ items+0x20 (8B each).
//   Recipe R:
//     R+0x10 detail: result @ detail+0x10 (slug@+0x10 name@+0x18 tradeskill@+0x20);
//                    (detail also holds the upgrade chain at +0x70/+0xd0 — ignored)
//     R+0xa0 ingredients: count @ +0x18; entries @ +0x20 stride 0x28
//                    (slug@+0, code@+8, name@+0x10, qty@+0x18)
// SetRecipe(a0, a1, ..): a1+0x18 = skill requirement; a1+0x10 detail+0x10 = result
//   slug. Used only to attach skill_req (merged by result slug). Open stations and
//   scroll; DON'T click recipes (selection mutates the clicked entry's +0xa0).
"use strict";
const MODULE = "GameAssembly.dll";
const RVA = { HandleRecipeResponse: 0x331340, SetRecipe: 0x38e1d0, HandleCraftingWindowOpen: 0x32ae10 };

function send_(o) { o.type = "craft"; send(o); }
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
function i32(o, off) { try { return o.add(off).readS32(); } catch (e) { return null; } }
function pf(o, off) { try { const p = o.add(off).readPointer(); return isHeap(p) ? p : null; } catch (e) { return null; } }

// Parse the +0xa0 ingredient list of a recipe object (entries @ +0x20, stride 0x28:
// slug@+0, code@+8, name@+0x10). Iterate until null (count field is unreliable).
// qty: not yet located (not at +0x18/+0x20/+0x24) -> null.
function parseIngredients(R) {
    const out = [];
    const ingObj = pf(R, 0xa0);
    if (!ingObj) return out;
    for (let j = 0; j < 16; j++) {
        const b = ingObj.add(0x20 + j * 0x28);
        const slug = field(b, 0);
        if (!slug) break;
        // qty @ entry+0x1c (validated: Bracelet 1/2/1, Strap 2). +0x18 is a flag (always 1).
        out.push({ slug: slug, name: field(b, 0x10), qty: i32(b, 0x1c) });
    }
    return out;
}

function main() {
    const base = modBase(MODULE);
    if (!base) { log("error", MODULE + " not loaded"); return; }

    Interceptor.attach(base.add(RVA.HandleCraftingWindowOpen), {
        onEnter: function (a) { send_({ ev: "station", name: field(a[1], 0x10), code: field(a[1], 0x30) }); },
    });
    Interceptor.attach(base.add(RVA.HandleRecipeResponse), {
        onEnter: function (a) {
            try {
                const list = pf(a[1], 0x30);
                if (!list) return;
                const items = pf(list, 0x10), size = i32(list, 0x18);
                if (!items || !(size > 0 && size <= 256)) return;
                // Gather each row's result (detail entry0 @ +0x10) and its R (for +0xa0).
                const rows = [];
                for (let i = 0; i < size; i++) {
                    const R = pf(items, 0x20 + i * 8);
                    const detail = R ? pf(R, 0x10) : null;
                    rows.push({
                        R: R,
                        slug: detail ? field(detail, 0x10) : null,
                        name: detail ? field(detail, 0x18) : null,
                        tradeskill: detail ? field(detail, 0x20) : null,
                    });
                }
                // Pair result[i] with the NEXT row's ingredient list (+0xa0) — the +1
                // the data shows (validated: Strap<-Scraps, Bracelet<-Canvas/Padding/Thread).
                const out = [];
                for (let i = 0; i < size; i++) {
                    if (!rows[i].slug) continue;
                    const ings = (i + 1 < size && rows[i + 1].R) ? parseIngredients(rows[i + 1].R) : [];
                    out.push({
                        tradeskill: rows[i].tradeskill,
                        result: { slug: rows[i].slug, name: rows[i].name },
                        ingredients: ings,
                    });
                }
                if (out.length) send_({ ev: "recipes", recipes: out });
            } catch (e) { log("error", "response parse: " + e); }
        },
    });
    Interceptor.attach(base.add(RVA.SetRecipe), {
        onEnter: function (a) {
            try {
                const detail = pf(a[1], 0x10);
                if (!detail) return;
                const slug = field(detail, 0x10);
                if (slug) send_({ ev: "skill", slug: slug, skill_req: i32(a[1], 0x18) });
            } catch (e) {}
        },
    });
    log("info", "craft capture armed -- open crafting stations and scroll (do NOT click recipes).");
}
main();
