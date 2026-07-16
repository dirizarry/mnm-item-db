/**
 * Structured world-data capture for M&M (Option B): hook the decoded packet parsers
 * and read their fields. No decryption; field offsets recovered from Ghidra.
 *
 *  SetEntityValuesFromPacket(packet, entity)  RVA 0x590D00   <- NPC/player spawns
 *      packet+0x10 entityId(i32)  +0x14 type(u16)  +0x18 name(string)
 *      packet+0x58 .. +0xb8  = 13-qword PositionSyncGoalData block (struct size 0x68),
 *                  copied verbatim into the entity via set_CurrentPositionSyncGoalData
 *                  (RVA 0x6025B0). Within that struct/block the world position lives at
 *                  sub-offset +0x08/+0x0c/+0x10 (NOT +0x00), so in packet coords:
 *                    x = packet+0x60   y = packet+0x64   z = packet+0x68
 *                    heading(rad) = packet+0x6c
 *                  struct+0x00/+0x04 (packet+0x58/+0x5c) are sequence/flag fields that
 *                  read as 0 -- that is why the old +0x58 read gave [0,0,X].
 *                  Confirmed live: DoInterpolationMovement (RVA 0x578680) reads goal
 *                  x@struct+0x08, y@struct+0x0c, z@struct+0x10, heading@struct+0x14.
 *      packet+0xdc model scale(f32)
 *      packet+0x48/4c/50/54 vitals(i32)
 *  LoadFromEnterZonePacket(packet)            RVA 0x58E180   <- zone entry
 *      packet+0x14 zoneId(i32)  +0x18 zone name(string)  +0x15c/0x164/0x168 spawn pos
 *  HandleDespawnEntity(self, packet)          RVA 0x32B040   <- despawns (id @ +0x10)
 */
"use strict";

const MODULE = "GameAssembly.dll";
const RVA = { spawn: 0x590D00, zone: 0x58E180, despawn: 0x32B040, zonename: 0x3E2860 };

function mbase() { const m = Process.findModuleByName(MODULE); return m ? m.base : null; }
function log(level, msg) { send({ type: "log", level: level, message: msg }); }

function rStr(p) {
    try {
        if (p.isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x4000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}
function rI32(p, off) { try { return p.add(off).readS32(); } catch (e) { return null; } }
function rU16(p, off) { try { return p.add(off).readU16(); } catch (e) { return null; } }
function rF32(p, off) { try { return Math.round(p.add(off).readFloat() * 1000) / 1000; } catch (e) { return null; } }

function main() {
    const b = mbase();
    if (!b) { log("error", MODULE + " not loaded"); return; }

    Interceptor.attach(b.add(RVA.spawn), {
        onEnter(a) {
            const pkt = a[0];
            send({
                type: "world", kind: "spawn",
                id: rI32(pkt, 0x10), etype: rU16(pkt, 0x14), name: rStr(pkt.add(0x18).readPointer()),
                // Position lives inside the PositionSyncGoalData block (struct+0x08/0c/10),
                // which begins at packet+0x58 -> x=+0x60 y=+0x64 z=+0x68, heading=+0x6c.
                pos: [rF32(pkt, 0x60), rF32(pkt, 0x64), rF32(pkt, 0x68)],
                rot: rF32(pkt, 0x6c), scale: rF32(pkt, 0xdc),
                vitals: [rI32(pkt, 0x48), rI32(pkt, 0x4c), rI32(pkt, 0x50), rI32(pkt, 0x54)],
            });
        }
    });

    Interceptor.attach(b.add(RVA.zone), {
        onEnter(a) {
            const pkt = a[0];
            // LoadFromEnterZonePacket spawns the LOCAL player into the new zone:
            // there is NO zone-name field here -- id/name are the player's. This
            // still marks a zone transition (used to segment the log). pos is the
            // entry transform: X@0x15c Y@0x160 Z@0x164 heading@0x168 (the old code
            // read 0x15c/0x164/0x168 = X,Z,heading and dropped Y -- axis bug).
            send({
                type: "world", kind: "zone",
                playerId: rI32(pkt, 0x14), playerName: rStr(pkt.add(0x18).readPointer()),
                pos: [rF32(pkt, 0x15c), rF32(pkt, 0x160), rF32(pkt, 0x164)], rot: rF32(pkt, 0x168),
            });
        }
    });

    Interceptor.attach(b.add(RVA.despawn), {
        onEnter(a) { send({ type: "world", kind: "despawn", id: rI32(a[1], 0x10) }); }
    });

    // Client__GetZoneName(this, key) -> resolved display name. The game resolves
    // key->name itself, so no offline id->name table is needed. This resolver is
    // also hit from UI/tooltip paths, so only emit when the key actually changes
    // (debounce) -- correlate with the kind:"zone" self-spawn for true zone-in.
    let lastZoneKey = null;
    Interceptor.attach(b.add(RVA.zonename), {
        onEnter(a) { this.zoneKey = rStr(a[1]); },
        onLeave(ret) {
            if (this.zoneKey === lastZoneKey) return;
            lastZoneKey = this.zoneKey;
            send({
                type: "world", kind: "zonename",
                key: this.zoneKey,                 // raw zone code (use as zone id)
                name: rStr(ptr(ret)),              // resolved human-readable zone name
            });
        }
    });

    log("info", "World hooks active: spawn@" + b.add(RVA.spawn) + " zone@" + b.add(RVA.zone)
        + " zonename@" + b.add(RVA.zonename) + " despawn@" + b.add(RVA.despawn));
}
main();
