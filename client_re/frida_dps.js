/**
 * Combat-event + identity hook for the M&M DPS overlay.
 *
 * Direct native-address hook (no frida-il2cpp-bridge, no metadata). Identical
 * technique to client_re/frida_chat_direct.js, but tuned for the DPS meter.
 *
 * TWO jobs:
 *  1. COMBAT FEED -- hook Client.ReceiveChatMessage(string, int) and forward
 *     every message + channel int so the Python side decides what is combat.
 *  2. IDENTITY FEED -- hook a handful of per-entity Client methods so the Python
 *     IdentityTracker (client_re/roster.py) can classify combatants by REAL
 *     group / guild / self membership and entity type, instead of a fragile
 *     name-article heuristic. All identity hooks are read-only and derive their
 *     answer from the game's OWN authoritative methods, so a named NPC such as
 *     "Thorne Grinholdt" is never mistaken for a friendly.
 *
 * Targets (from Ghidra, client_re/dumps/il2cpp/ghidra_out, this build):
 *   Client.ReceiveChatMessage(string msg, int channel)   RVA 0x314100
 *   SetEntityValuesFromPacket(packet, entity)            RVA 0x590D00 (spawn)
 *       packet+0x10 entityId(i32)  +0x14 type(u16)  +0x18 name(System.String*)
 *       etype: 0=player 1=NPC/mob 3=corpse 4=harvestable 6=object
 *   Client.UpdateName(entity, System.String name)         RVA 0x5FFD90
 *       entity+0x90 entityId(i32)  +0x98 name(String*)  +0xa8 guildName(String*)
 *   Client.get_IsMine(entity) -> bool                     RVA 0x5E8AB0
 *       true  <=>  entity == local player (the game's own check)
 *   Client.get_IsInMyParty(entity) -> bool                RVA 0x5E8970
 *       true  <=>  entity is the local player OR a current party member
 *   Client.UpdateGuild(entity, System.String guild, rank) RVA 0x5FF5F0
 *       sets entity+0xa8 = guild name; rank @ entity+0xb0
 *
 * Entity field layout (confirmed across UpdateName / GuildMessage / IsInMyParty):
 *   entity+0x90 entityId(i32)   entity+0x98 name(String*)   entity+0xa8 guild(String*)
 *
 * System.String layout: klass@0, length(i32)@0x10, UTF-16 chars@0x14.
 * static methods are x64 __fastcall (rcx=arg0); instance methods rcx=this.
 *
 * Multiple Frida sessions may be attached to the same pid simultaneously; this
 * agent only reads memory (Interceptor.attach, no replacement), so it is safe to
 * run alongside the existing chat / world capture.
 */
"use strict";

const MODULE = "GameAssembly.dll";

const RVA = {
    // Client.SendMessageToChat(string msg, int channel, ...) -- the COMMON chat
    // sink. ReceiveChatMessage (0x314100) is only the NETWORK-receive entry and
    // forwards here; the local player's own ability/spell damage is generated
    // client-side and calls SendMessageToChat DIRECTLY, bypassing ReceiveChatMessage.
    // Hooking the sink captures both paths exactly once (verified: self-spell
    // "Your Arcane Spear III hits ... for 104 points of Magic Damage" arrives here
    // on channel 35 = AbilityHitDetrimentMine, never on ReceiveChatMessage).
    chatSink: 0x3172E0,    // Client.SendMessageToChat(string, int, ...)
    spawn: 0x590D00,       // SetEntityValuesFromPacket(packet, entity)
    updateName: 0x5FFD90,  // Client.UpdateName(entity, string)
    isMine: 0x5E8AB0,      // Client.get_IsMine(entity) -> bool
    isInMyParty: 0x5E8970, // Client.get_IsInMyParty(entity) -> bool
    updateGuild: 0x5FF5F0, // Client.UpdateGuild(entity, string guild, rank)
    target: 0x495740,      // Client.Target(entity)  a0 = targeted entity (null=clear)
    onDeath: 0x5FAAB0,     // Client.OnDeath(entity)  a0 = dying entity; id@+0x90 name@+0x98
};
// NOTE: Client.get_TargetEntity 0x601F50 is NOT the locked target -- it's called
// for hover/nameplate/group-frame queries and thrashes between many entities, so
// it is deliberately NOT hooked. Client.Target (the setter) is the only reliable
// current-target signal; the pre-existing-target case is handled engine-side by a
// name-based OnDeath fallback.

// Entity field offsets (this build).
const ENT = { id: 0x90, name: 0x98, guild: 0xa8 };

function log(level, msg) {
    send({ type: "log", level: level, message: msg });
}

/** Frida 17: module lookup lives on Process.*; returns base NativePointer or null. */
function moduleBase(name) {
    const m = Process.findModuleByName(name);
    return m ? m.base : null;
}

/** Read an IL2CPP System.String*; returns JS string or null if it isn't one. */
function readIl2CppString(p) {
    try {
        if (p === null || p.isNull()) return null;
        const klass = p.readPointer();
        if (klass.isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x10000) return null;
        if (len === 0) return "";
        return p.add(0x14).readUtf16String(len);
    } catch (e) {
        return null;
    }
}

/** Read a String* stored at (ptr + off). Returns JS string or null. */
function readStringField(ptr, off) {
    try {
        if (ptr === null || ptr.isNull()) return null;
        return readIl2CppString(ptr.add(off).readPointer());
    } catch (e) {
        return null;
    }
}

function readI32Field(ptr, off) {
    try { return ptr.add(off).readS32(); } catch (e) { return null; }
}

/** static: args[0]=msg, args[1]=channel ; instance fallback shifts by one. */
function parseChatArgs(args) {
    let text = readIl2CppString(args[0]);
    if (text !== null) {
        return { text: text, channel: args[1].toInt32() };
    }
    text = readIl2CppString(args[1]);
    if (text !== null) {
        return { text: text, channel: args[2].toInt32() };
    }
    return null;
}

// ---------------------------------------------------------------------------
// Identity dedup: only emit an identity message when something CHANGES, so the
// hot per-frame getters (get_IsMine / get_IsInMyParty) don't flood the bridge.
// ---------------------------------------------------------------------------
const _lastMine = {};   // name -> bool last reported
const _lastParty = {};  // name -> bool last reported
const _lastGuild = {};  // name -> guild last reported
const _lastEtype = {};  // name -> etype last reported

function sendIdentity(obj) {
    obj.type = "identity";
    send(obj);
}

function hookCombat(base) {
    const addr = base.add(RVA.chatSink);
    Interceptor.attach(addr, {
        onEnter(args) {
            const parsed = parseChatArgs(args);
            if (parsed === null || !parsed.text) return;
            send({
                type: "combat",
                ts: Date.now() / 1000.0,
                text: parsed.text,
                channel: parsed.channel,
            });
        },
    });
    log("info", "Hooked Client.SendMessageToChat @ " + addr);
}

function hookSpawn(base) {
    // SetEntityValuesFromPacket(packet, entity): name@pkt+0x18, etype@pkt+0x14, id@pkt+0x10
    Interceptor.attach(base.add(RVA.spawn), {
        onEnter(args) {
            try {
                const pkt = args[0];
                if (pkt.isNull()) return;
                const name = readStringField(pkt, 0x18);
                if (!name) return;
                const etype = pkt.add(0x14).readU16();
                const id = pkt.add(0x10).readS32();
                if (_lastEtype[name] === etype) return;
                _lastEtype[name] = etype;
                sendIdentity({ kind: "etype", name: name, etype: etype, id: id });
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked SetEntityValuesFromPacket (spawn/etype) @ " + base.add(RVA.spawn));
}

function hookUpdateName(base) {
    // UpdateName(entity, name): map entityId <-> name (entity+0x90 / arg1).
    Interceptor.attach(base.add(RVA.updateName), {
        onEnter(args) {
            try {
                const entity = args[0];
                const name = readIl2CppString(args[1]);
                if (!name) return;
                const id = readI32Field(entity, ENT.id);
                sendIdentity({ kind: "name", name: name, id: id });
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.UpdateName (id<->name) @ " + base.add(RVA.updateName));
}

function hookIsMine(base) {
    // get_IsMine(entity) -> bool. Capture entity name onEnter, result onLeave.
    Interceptor.attach(base.add(RVA.isMine), {
        onEnter(args) {
            this.name = readStringField(args[0], ENT.name);
            this.guild = readStringField(args[0], ENT.guild);
        },
        onLeave(retval) {
            const name = this.name;
            if (!name) return;
            const mine = (retval.toInt32() & 0xff) !== 0;
            // Publish this entity's guild tag regardless (catches guildmates).
            publishGuildField(name, this.guild);
            if (_lastMine[name] === mine) return;
            _lastMine[name] = mine;
            // When the game confirms an entity is the local player, also publish
            // that player's own guild so guildmates can be matched.
            sendIdentity({ kind: "mine", name: name, value: mine, guild: this.guild || null });
        },
    });
    log("info", "Hooked Client.get_IsMine (self) @ " + base.add(RVA.isMine));
}

/** Passively publish an entity's guild tag (entity+0xa8) if it changed. This
 *  lets guildmates resolve even when no explicit UpdateGuild call fires while we
 *  are attached -- their nameplate membership getters run regularly. */
function publishGuildField(name, guild) {
    if (!name) return;
    if (_lastGuild[name] === guild) return;
    _lastGuild[name] = guild;
    sendIdentity({ kind: "guild", name: name, guild: guild });
}

function hookIsInMyParty(base) {
    // get_IsInMyParty(entity) -> bool (true for self OR a current party member).
    Interceptor.attach(base.add(RVA.isInMyParty), {
        onEnter(args) {
            this.name = readStringField(args[0], ENT.name);
            this.guild = readStringField(args[0], ENT.guild);
        },
        onLeave(retval) {
            const name = this.name;
            if (!name) return;
            publishGuildField(name, this.guild);
            const inParty = (retval.toInt32() & 0xff) !== 0;
            if (_lastParty[name] === inParty) return;
            _lastParty[name] = inParty;
            sendIdentity({ kind: "party", name: name, value: inParty });
        },
    });
    log("info", "Hooked Client.get_IsInMyParty (group) @ " + base.add(RVA.isInMyParty));
}

function hookUpdateGuild(base) {
    // UpdateGuild(entity, guildName, rank): per-entity guild membership.
    Interceptor.attach(base.add(RVA.updateGuild), {
        onEnter(args) {
            try {
                const entity = args[0];
                const name = readStringField(entity, ENT.name);
                if (!name) return;
                const guild = readIl2CppString(args[1]); // "" clears guild
                if (_lastGuild[name] === guild) return;
                _lastGuild[name] = guild;
                sendIdentity({ kind: "guild", name: name, guild: guild });
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.UpdateGuild (guild) @ " + base.add(RVA.updateGuild));
}

function hookTarget(base) {
    // Client.Target(entity): your current target. a0 = entity (null clears).
    // Gives the entity id (+0x90) so YOUR damage can be tied to a specific mob.
    Interceptor.attach(base.add(RVA.target), {
        onEnter(args) {
            try {
                const e = args[0];
                if (e === null || e.isNull()) {
                    send({ type: "target", ts: Date.now() / 1000.0, id: null, name: null });
                    return;
                }
                send({
                    type: "target",
                    ts: Date.now() / 1000.0,
                    id: readI32Field(e, ENT.id),
                    name: readStringField(e, ENT.name),
                });
            } catch (e2) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.Target (current target id) @ " + base.add(RVA.target));
}

function hookDeath(base) {
    // Client.OnDeath(entity): fires for every death. a0 = dying entity; id@+0x90,
    // name@+0x98. Lets the meter end a per-mob encounter exactly when its id dies.
    Interceptor.attach(base.add(RVA.onDeath), {
        onEnter(args) {
            try {
                const e = args[0];
                if (e === null || e.isNull()) return;
                send({
                    type: "death",
                    ts: Date.now() / 1000.0,
                    id: readI32Field(e, ENT.id),
                    name: readStringField(e, ENT.name),
                });
            } catch (e2) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.OnDeath (entity death) @ " + base.add(RVA.onDeath));
}

function main() {
    log("info", "DPS combat+identity hook starting...");
    const base = moduleBase(MODULE);
    if (base === null) {
        log("error", MODULE + " not loaded yet. Is the game past the loading screen?");
        return;
    }
    log("info", MODULE + " base = " + base);

    // Combat feed is the critical path -- never let an identity-hook failure
    // take the meter down; each hook is independently guarded.
    try { hookCombat(base); } catch (e) { log("error", "combat hook failed: " + e); }
    try { hookSpawn(base); } catch (e) { log("error", "spawn hook failed: " + e); }
    try { hookUpdateName(base); } catch (e) { log("error", "updateName hook failed: " + e); }
    try { hookIsMine(base); } catch (e) { log("error", "isMine hook failed: " + e); }
    try { hookIsInMyParty(base); } catch (e) { log("error", "isInMyParty hook failed: " + e); }
    try { hookUpdateGuild(base); } catch (e) { log("error", "updateGuild hook failed: " + e); }
    try { hookTarget(base); } catch (e) { log("error", "target hook failed: " + e); }
    try { hookDeath(base); } catch (e) { log("error", "death hook failed: " + e); }

    log("info", "Hooked DPS combat + identity + target/death feeds.");
}

main();
