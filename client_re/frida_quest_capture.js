/**
 * Quest-interaction capture for M&M (Option B + probe).
 *
 * Hooks every quest-relevant decoded handler into ONE timestamped stream so a
 * single quest run (read note -> hand to NPC -> response/item/XP/journal) lands
 * as one correlated timeline in data/client/quest_log.jsonl. Two classes of hook:
 *
 *   KNOWN  -- layout already reversed, fields parsed directly:
 *     SendMessageToChat(string msg, int channel, ...)   RVA 0x3172E0  (the chat SINK:
 *         network AND locally-generated lines exactly once -- NPC dialogue, "You
 *         receive X", XP/Loot/Faction/System/Action lines all pass through here).
 *     Client.Target(entity)                             RVA 0x495740  (which NPC you
 *         are interacting with -- name@entity+0x98, id@entity+0x90; null = cleared).
 *
 *   PROBE  -- layout NOT yet reversed (RVAs from methods_map.json, 105,761 methods).
 *     We don't know the arg offsets yet, so each fire emits a best-effort readout:
 *     for args[0..3] we try to read an IL2CPP string, scan the first 0x80 bytes of
 *     the likely packet object for embedded string pointers, and collect candidate
 *     int32s. One real quest run therefore becomes the data that pins the offsets
 *     (the repo's standard Ghidra-then-live-probe workflow). Trim PROBE_TARGETS
 *     once a handler's layout is known and promote it to a KNOWN hook.
 *
 * IL2CPP System.String layout: klass@0, length(i32)@0x10, UTF-16 chars@0x14.
 * Entity layout (from network-protocol notes): id@+0x90, name(String)@+0x98.
 * All RVAs are offsets from GameAssembly.dll image base (ASLR per boot).
 */
"use strict";

const MODULE = "GameAssembly.dll";

// Layout already known -> fields parsed directly.
const KNOWN = {
    SendMessageToChat: 0x3172E0, // (string msg, int channel, ...)  chat sink
    Target:            0x495740, // (entity)  current-target setter (null = clear)
};

// Layout unknown -> probe (best-effort string/int readout, timestamped).
// Names + RVAs from client_re/dumps/il2cpp/methods_map.json (the authoritative map).
const PROBE_TARGETS = [
    // --- the hand-in itself (THE trigger for a turn-in quest) ---
    { name: "HandleHandInItemsResponse",            rva: 0x32D4A0 },
    { name: "HandleAltarHandInItemsResponsePacket", rva: 0x3279F0 },
    // --- NPC conversation / dialogue ---
    { name: "HandleConversationStart",   rva: 0x62D3E0 }, // server
    { name: "HandleConversationStarted", rva: 0x544B10 }, // client UI
    { name: "HandleConversationEnd",     rva: 0x62D380 }, // server
    { name: "HandleConversationEnded",   rva: 0x544A20 }, // client UI
    // --- item reward / note removal ---
    { name: "HandleAddItemToInventory",      rva: 0x614780 }, // reward item arrives
    { name: "HandleRemoveItemFromInventory", rva: 0x614D20 }, // note leaves on turn-in
    { name: "LogItemTurnIn",                 rva: 0x5AFDC0 },
    { name: "LogItemLoot",                   rva: 0x5AFB80 },
    // --- experience ---
    { name: "HandleUpdateExperience", rva: 0x3340B0 }, // network XP update
    { name: "OnExperienceUpdated",    rva: 0x38A4F0 }, // XP changed event
    // --- quest log / journal ---
    { name: "HandleQuestLog",     rva: 0x331060 }, // quest-log network packet
    { name: "AddQuestLog",        rva: 0x3D6380 },
    { name: "CreateJournalEntry", rva: 0x3D71D0 }, // in-game journal entry created
];

function log(level, msg) { send({ type: "log", level: level, message: msg }); }
function mbase() { const m = Process.findModuleByName(MODULE); return m ? m.base : null; }

/** Read an IL2CPP System.String*; null if it doesn't look like one. */
function rStr(p) {
    try {
        if (p === null || p.isNull()) return null;
        const klass = p.readPointer();
        if (klass.isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x4000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}
function rI32(p, off) { try { return p.add(off).readS32(); } catch (e) { return null; } }

/**
 * Best-effort structural probe of a pointer argument: walk the first `span`
 * bytes as qwords, deref each as a candidate String*, and record any that read
 * as plausible text; also record the raw int32 at each offset. Returns null if
 * `p` isn't a readable pointer.
 */
function probeObj(p, span) {
    try {
        if (p === null || p.isNull()) return null;
        p.readPointer(); // probe readability
    } catch (e) { return null; }
    const strings = [];
    const ints = [];
    const N = span || 0x80;
    for (let off = 0; off < N; off += 8) {
        // candidate embedded String*
        try {
            const cand = p.add(off).readPointer();
            const s = rStr(cand);
            if (s !== null && s.length > 0 && s.length <= 200 && /[ -~]/.test(s)) {
                strings.push({ off: off, val: s });
            }
        } catch (e) {}
        // candidate int32 (small, plausible id / count / amount)
        try {
            const v = p.add(off).readS32();
            if (v > 0 && v < 0x10000000) ints.push({ off: off, val: v });
        } catch (e) {}
    }
    let hex = null;
    try { hex = hexdump(p, { length: N, header: false, ansi: false }); } catch (e) {}
    return { strings: strings, ints: ints, hex: hex };
}

function attachKnownChat(base) {
    Interceptor.attach(base.add(KNOWN.SendMessageToChat), {
        onEnter(a) {
            // static __fastcall: a[0]=String* msg, a[1]=int channel
            let text = rStr(a[0]);
            let channel = a[1] ? a[1].toInt32() : null;
            if (text === null) { // instance fallback
                text = rStr(a[1]);
                channel = a[2] ? a[2].toInt32() : null;
            }
            if (text === null || text === "") return;
            send({ type: "quest", kind: "chat", text: text, channel: channel });
        }
    });
}

function attachKnownTarget(base) {
    Interceptor.attach(base.add(KNOWN.Target), {
        onEnter(a) {
            const ent = a[0];
            if (!ent || ent.isNull()) { send({ type: "quest", kind: "target", cleared: true }); return; }
            send({
                type: "quest", kind: "target",
                npc_id: rI32(ent, 0x90),
                npc_name: rStr(ent.add(0x98).readPointer()),
            });
        }
    });
}

function attachProbe(base, t) {
    try {
        Interceptor.attach(base.add(t.rva), {
            onEnter(a) {
                const args = [];
                for (let i = 0; i < 4; i++) {
                    const p = a[i];
                    const direct = rStr(p);               // arg as a String*
                    const obj = direct === null ? probeObj(p, 0x80) : null; // else structural probe
                    args.push({
                        i: i,
                        ptr: p ? p.toString() : null,
                        str: direct,
                        strings: obj ? obj.strings : null,
                        ints: obj ? obj.ints : null,
                        hex: (i === 0 && obj) ? obj.hex : null, // hex only for arg0 to bound volume
                    });
                }
                send({ type: "quest", kind: "probe", method: t.name, args: args });
            }
        });
        return true;
    } catch (e) {
        log("warn", "probe hook failed " + t.name + " @0x" + t.rva.toString(16) + ": " + e);
        return false;
    }
}

// Quest-IDENTITY hooks (Phase-0): unlike PROBE_TARGETS these also capture the
// RETURN value -- EncodeQuestIdentifier/SerializeQuestData hand their result back
// on return, which is exactly where a canonical quest id/blob should appear.
// (CreateJournalEntry is already in PROBE_TARGETS -> not repeated here to avoid
//  double-hooking; these three are the unique return-capturing quest-id methods.)
const QID_TARGETS = [
    { name: "EncodeQuestIdentifier",   rva: 0x5B93B0 },
    { name: "SerializeQuestData",      rva: 0x5BA3A0 },
    { name: "RefreshQuestDescription", rva: 0x3D94D0 },
];

/** Deep readout of one value: scalar / String / object map / il2cpp array. */
function dumpVal(p, span) {
    const out = { raw: p ? p.toString() : null, int: null, str: null, obj: null };
    if (!p) return out;
    try { out.int = p.toInt32(); } catch (e) {}
    out.str = rStr(p);
    if (out.str !== null) return out;
    let readable = false;
    try { p.readPointer(); readable = true; } catch (e) {}
    if (!readable) return out;
    const N = span || 0x80, ints = [], strs = [];
    for (let off = 0; off < N; off += 4) {
        try { const v = p.add(off).readS32(); if (v !== 0 && v > -0x40000000 && v < 0x40000000) ints.push({ off: off, val: v }); } catch (e) {}
    }
    for (let off = 0; off < N; off += 8) {
        try { const s = rStr(p.add(off).readPointer()); if (s !== null && s.length > 0 && s.length <= 256) strs.push({ off: off, val: s }); } catch (e) {}
    }
    let arr = null;
    try { const alen = p.add(0x18).readS32(); if (alen > 0 && alen < 0x10000) arr = { len: alen }; } catch (e) {}
    out.obj = { ints: ints, strs: strs, arr: arr };
    return out;
}

function attachQid(base, t) {
    try {
        Interceptor.attach(base.add(t.rva), {
            onEnter(a) {
                this.args = [];
                for (let i = 0; i < 4; i++) this.args.push(dumpVal(a[i], i === 0 ? 0x100 : 0x40));
            },
            onLeave(retval) {
                send({ type: "quest", kind: "probe", method: t.name,
                       args: this.args, ret: dumpVal(ptr(retval), 0x80) });
            },
        });
        return true;
    } catch (e) {
        log("warn", "qid hook failed " + t.name + " @0x" + t.rva.toString(16) + ": " + e);
        return false;
    }
}

function main() {
    const base = mbase();
    if (!base) { log("error", MODULE + " not loaded (past loading screen?)"); return; }
    log("info", MODULE + " base = " + base);

    attachKnownChat(base);
    attachKnownTarget(base);
    let ok = 0;
    for (const t of PROBE_TARGETS) if (attachProbe(base, t)) ok++;
    let qok = 0;
    for (const t of QID_TARGETS) if (attachQid(base, t)) qok++;

    log("info", "Quest hooks active: chat sink + target + " + ok + "/" +
        PROBE_TARGETS.length + " probe + " + qok + "/" + QID_TARGETS.length +
        " quest-id (with returns). One process, no desync. Do the quest now.");
}

main();
