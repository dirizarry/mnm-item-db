/**
 * Phase-0 quest-identity SPIKE for M&M.
 *
 * Goal: discover whether the game exposes a clean, stable QUEST ID + step list we
 * can hang the quest schema on (vs. inferring identity from chat). Unlike the
 * capture agent, this hooks the quest-id candidates with DEEP readout AND return
 * values -- EncodeQuestIdentifier/SerializeQuestData hand their result back on
 * return, which is exactly where the canonical id/blob should appear.
 *
 * Targets (RVAs from client_re/dumps/il2cpp/methods_map.json):
 *   EncodeQuestIdentifier  0x5B93B0  ret  -- expect: quest id (int/obj) -> encoded String
 *   SerializeQuestData     0x5BA3A0  ret  -- expect: quest-state obj -> bytes/String blob
 *   RefreshQuestDescription 0x3D94D0       -- expect: takes quest id / desc object
 *   HandleQuestLog         0x331060        -- known [npc,line]; deep-dump for id/step ints
 *   AddQuestLog            0x3D6380        -- journal add; id/title/step
 *   CreateJournalEntry     0x3D71D0        -- in-game journal entry (id, title, body, done)
 *
 * For every arg (and the return) we record: the raw pointer, an int reading (for
 * scalar args), a String reading, and -- if it points at a readable object -- a
 * full offset->int32 and offset->String map plus a hex window. That map is what
 * lets us locate a quest-id field and a step index by eye after one quest.
 *
 * System.String: klass@0, len(i32)@0x10, UTF-16@0x14. il2cpp byte[]: len@0x18, data@0x20.
 */
"use strict";

const MODULE = "GameAssembly.dll";

const TARGETS = [
    { name: "EncodeQuestIdentifier",   rva: 0x5B93B0, ret: true },
    { name: "SerializeQuestData",      rva: 0x5BA3A0, ret: true },
    { name: "RefreshQuestDescription", rva: 0x3D94D0, ret: true },
    { name: "HandleQuestLog",          rva: 0x331060, ret: false },
    { name: "AddQuestLog",             rva: 0x3D6380, ret: false },
    { name: "CreateJournalEntry",      rva: 0x3D71D0, ret: true },
];

function log(level, msg) { send({ type: "log", level: level, message: msg }); }
function mbase() { const m = Process.findModuleByName(MODULE); return m ? m.base : null; }

function rStr(p) {
    try {
        if (!p || p.isNull()) return null;
        if (p.readPointer().isNull()) return null;       // klass ptr
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x4000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}

/** Deep structural readout of a pointer: scalar/string/object views. */
function dump(p, span) {
    const out = { raw: null, int: null, uint: null, str: null, obj: null };
    if (!p) return out;
    out.raw = p.toString();
    try { out.int = p.toInt32(); } catch (e) {}
    try { out.uint = p.toUInt32(); } catch (e) {}   // scalar args: meaningful; pointers: ignore
    out.str = rStr(p);
    if (out.str !== null) return out;                // it's a String*, no need to walk it
    // Try to treat it as an object pointer and map its first `span` bytes.
    let readable = false;
    try { p.readPointer(); readable = true; } catch (e) {}
    if (!readable) return out;
    const N = span || 0x100;
    const ints = [], strs = [];
    for (let off = 0; off < N; off += 4) {
        try {
            const v = p.add(off).readS32();
            if (v !== 0 && v > -0x40000000 && v < 0x40000000) ints.push({ off: off, val: v });
        } catch (e) {}
    }
    for (let off = 0; off < N; off += 8) {
        try {
            const s = rStr(p.add(off).readPointer());
            if (s !== null && s.length > 0 && s.length <= 256) strs.push({ off: off, val: s });
        } catch (e) {}
    }
    // il2cpp byte[]/array view (in case this is a serialized buffer)
    let arr = null;
    try {
        const alen = p.add(0x18).readS32();
        if (alen > 0 && alen < 0x10000) {
            arr = { len: alen, hex: hexdump(p.add(0x20), { length: Math.min(alen, 64), header: false, ansi: false }) };
        }
    } catch (e) {}
    let hex = null;
    try { hex = hexdump(p, { length: N, header: false, ansi: false }); } catch (e) {}
    out.obj = { ints: ints, strs: strs, arr: arr, hex: hex };
    return out;
}

function attach(base, t) {
    try {
        Interceptor.attach(base.add(t.rva), {
            onEnter(a) {
                this.t0 = Date.now();
                const args = [];
                for (let i = 0; i < 4; i++) args.push(dump(a[i], i === 0 ? 0x100 : 0x40));
                this.args = args;
            },
            onLeave(retval) {
                const rec = { type: "qid", method: t.name, args: this.args };
                if (t.ret) rec.ret = dump(ptr(retval), 0x80);
                send(rec);
            },
        });
        return true;
    } catch (e) {
        log("warn", "hook failed " + t.name + " @0x" + t.rva.toString(16) + ": " + e);
        return false;
    }
}

function main() {
    const base = mbase();
    if (!base) { log("error", MODULE + " not loaded (past loading screen?)"); return; }
    log("info", MODULE + " base = " + base);
    let ok = 0;
    for (const t of TARGETS) if (attach(base, t)) ok++;
    log("info", "Quest-id SPIKE active: " + ok + "/" + TARGETS.length +
        " hooks. Trigger a quest (start/advance/turn-in) to surface the id + steps.");
}
main();
