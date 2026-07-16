/**
 * Aggro-tracker hook for the M&M aggro overlay.
 *
 * Builds, on the Python side, a live "which monsters have aggro on me or my party"
 * list. Read-only native attaches (same technique as frida_dps.js).
 *
 * DESIGN NOTE (why combat-log, not target packets):
 *   The first version keyed on Client.HandleChangeTargetFromServer (the per-entity
 *   target feed). Live testing proved that path CANNOT see the mob that is on you:
 *     - it is edge-triggered (fires only when a target CHANGES), so a mob locked
 *       onto you and swinging sends nothing after the initial acquire;
 *     - in practice the mob target-changes we receive are for mobs targeting OTHER
 *       players, never the local client; the actual attacker never appeared.
 *     - PositionSyncFlags.IsInCombat also fired for only ~3% of mobs and missed
 *       the real attacker.
 *   The combat log is ground truth: "a fire beetle bites YOU" unambiguously means
 *   that mob has aggro on you. So this hook forwards combat lines (same sink as the
 *   DPS meter) plus identity + death, and the Python engine derives aggro from
 *   victim==you/party.
 *
 * Targets (Ghidra, this build):
 *   Client.SendMessageToChat(string msg, int channel, ...)  RVA 0x3172E0  (combat sink)
 *   SetEntityValuesFromPacket(packet, entity)               RVA 0x590D00  (spawn/etype)
 *       packet+0x10 id(i32)  +0x14 etype(u16)  +0x18 name(String*)
 *   Client.UpdateName(entity, String name)                  RVA 0x5FFD90
 *   Client.get_IsMine(entity) -> bool                       RVA 0x5E8AB0
 *   Client.get_IsInMyParty(entity) -> bool                  RVA 0x5E8970
 *   Client.UpdateGuild(entity, String guild, rank)          RVA 0x5FF5F0
 *   Client.OnDeath(entity)                                  RVA 0x5FAAB0  (id@+0x90 name@+0x98)
 *
 * Entity field layout (this build): id@+0x90  name@+0x98  guild@+0xa8.
 * System.String: klass@0, length(i32)@0x10, UTF-16 chars@0x14.
 */
"use strict";

const MODULE = "GameAssembly.dll";

const RVA = {
    chatSink: 0x3172E0,      // Client.SendMessageToChat(string, int, ...)
    spawn: 0x590D00,         // SetEntityValuesFromPacket(packet, entity)
    updateName: 0x5FFD90,    // UpdateName(entity, name)
    isMine: 0x5E8AB0,        // get_IsMine(entity) -> bool
    isInMyParty: 0x5E8970,   // get_IsInMyParty(entity) -> bool
    updateGuild: 0x5FF5F0,   // UpdateGuild(entity, guild, rank)
    onDeath: 0x5FAAB0,       // OnDeath(entity)
    despawn: 0x32B040,       // HandleDespawnEntity(this, packet)  id@pkt+0x10
};

const ENT = { id: 0x90, name: 0x98, guild: 0xa8 };

function log(level, msg) { send({ type: "log", level: level, message: msg }); }

function moduleBase(name) {
    const m = Process.findModuleByName(name);
    return m ? m.base : null;
}

function readIl2CppString(p) {
    try {
        if (p === null || p.isNull()) return null;
        if (p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x10000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}
function readStringField(ptr, off) {
    try {
        if (ptr === null || ptr.isNull()) return null;
        return readIl2CppString(ptr.add(off).readPointer());
    } catch (e) { return null; }
}
function readI32(ptr, off) { try { return ptr.add(off).readS32(); } catch (e) { return null; } }

const _lastMine = {}, _lastParty = {}, _lastGuild = {}, _lastEtype = {};
function sendIdentity(o) { o.type = "identity"; send(o); }

function parseChatArgs(args) {
    let text = readIl2CppString(args[0]);
    if (text !== null) return { text: text, channel: args[1].toInt32() };
    text = readIl2CppString(args[1]);
    if (text !== null) return { text: text, channel: args[2].toInt32() };
    return null;
}

function hookCombat(base) {
    Interceptor.attach(base.add(RVA.chatSink), {
        onEnter(args) {
            const parsed = parseChatArgs(args);
            if (parsed === null || !parsed.text) return;
            send({ type: "combat", ts: Date.now() / 1000.0,
                   text: parsed.text, channel: parsed.channel });
        },
    });
    log("info", "Hooked Client.SendMessageToChat (combat) @ " + base.add(RVA.chatSink));
}

function hookSpawn(base) {
    Interceptor.attach(base.add(RVA.spawn), {
        onEnter(a) {
            try {
                const pkt = a[0];
                if (pkt.isNull()) return;
                const name = readStringField(pkt, 0x18);
                if (!name) return;
                const etype = pkt.add(0x14).readU16();
                const id = pkt.add(0x10).readS32();
                if (_lastEtype[name] !== etype) {
                    _lastEtype[name] = etype;
                    sendIdentity({ kind: "etype", name: name, etype: etype, id: id });
                }
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked SetEntityValuesFromPacket (spawn) @ " + base.add(RVA.spawn));
}

function hookUpdateName(base) {
    Interceptor.attach(base.add(RVA.updateName), {
        onEnter(a) {
            try {
                const name = readIl2CppString(a[1]);
                if (!name) return;
                sendIdentity({ kind: "name", name: name, id: readI32(a[0], ENT.id) });
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.UpdateName @ " + base.add(RVA.updateName));
}

function publishGuildField(name, guild) {
    if (!name) return;
    if (_lastGuild[name] === guild) return;
    _lastGuild[name] = guild;
    sendIdentity({ kind: "guild", name: name, guild: guild });
}

function hookIsMine(base) {
    Interceptor.attach(base.add(RVA.isMine), {
        onEnter(a) {
            this.name = readStringField(a[0], ENT.name);
            this.guild = readStringField(a[0], ENT.guild);
            this.id = readI32(a[0], ENT.id);
        },
        onLeave(r) {
            const name = this.name;
            if (!name) return;
            const mine = (r.toInt32() & 0xff) !== 0;
            publishGuildField(name, this.guild);
            if (_lastMine[name] === mine) return;
            _lastMine[name] = mine;
            sendIdentity({ kind: "mine", name: name, value: mine, id: this.id, guild: this.guild || null });
        },
    });
    log("info", "Hooked Client.get_IsMine @ " + base.add(RVA.isMine));
}

function hookIsInMyParty(base) {
    Interceptor.attach(base.add(RVA.isInMyParty), {
        onEnter(a) {
            this.name = readStringField(a[0], ENT.name);
            this.guild = readStringField(a[0], ENT.guild);
            this.id = readI32(a[0], ENT.id);
        },
        onLeave(r) {
            const name = this.name;
            if (!name) return;
            publishGuildField(name, this.guild);
            const inParty = (r.toInt32() & 0xff) !== 0;
            if (_lastParty[name] === inParty) return;
            _lastParty[name] = inParty;
            sendIdentity({ kind: "party", name: name, value: inParty, id: this.id });
        },
    });
    log("info", "Hooked Client.get_IsInMyParty @ " + base.add(RVA.isInMyParty));
}

function hookUpdateGuild(base) {
    Interceptor.attach(base.add(RVA.updateGuild), {
        onEnter(a) {
            try {
                const name = readStringField(a[0], ENT.name);
                if (!name) return;
                const guild = readIl2CppString(a[1]);
                if (_lastGuild[name] === guild) return;
                _lastGuild[name] = guild;
                sendIdentity({ kind: "guild", name: name, guild: guild });
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.UpdateGuild @ " + base.add(RVA.updateGuild));
}

function hookDeath(base) {
    Interceptor.attach(base.add(RVA.onDeath), {
        onEnter(a) {
            try {
                const e = a[0];
                if (e === null || e.isNull()) return;
                send({ type: "death", ts: Date.now() / 1000.0,
                       id: readI32(e, ENT.id), name: readStringField(e, ENT.name) });
            } catch (e2) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.OnDeath @ " + base.add(RVA.onDeath));
}

function hookDespawn(base) {
    // HandleDespawnEntity(this, packet): the mob left view/range -> drop it.
    Interceptor.attach(base.add(RVA.despawn), {
        onEnter(a) {
            try {
                const pkt = a[1];
                if (pkt === null || pkt.isNull()) return;
                send({ type: "despawn", ts: Date.now() / 1000.0, id: readI32(pkt, 0x10) });
            } catch (e) { /* ignore */ }
        },
    });
    log("info", "Hooked Client.HandleDespawnEntity @ " + base.add(RVA.despawn));
}

function main() {
    log("info", "Aggro hook starting...");
    const base = moduleBase(MODULE);
    if (base === null) {
        log("error", MODULE + " not loaded yet. Is the game past the loading screen?");
        return;
    }
    log("info", MODULE + " base = " + base);

    const hooks = [
        ["combat", hookCombat],
        ["spawn", hookSpawn],
        ["updateName", hookUpdateName],
        ["isMine", hookIsMine],
        ["isInMyParty", hookIsInMyParty],
        ["updateGuild", hookUpdateGuild],
        ["death", hookDeath],
        ["despawn", hookDespawn],
    ];
    for (const [name, fn] of hooks) {
        try { fn(base); } catch (e) { log("error", name + " hook failed: " + e); }
    }
    log("info", "Hooked aggro combat + identity + death + despawn feeds.");
}

main();
