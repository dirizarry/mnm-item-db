/**
 * frida_map.js  --  live world-state feed for the M&M map overlay (radar / track list).
 *
 * Emits {type:"map", kind:...} messages consumed by map_overlay.py:
 *   spawn   : id,name,etype,pos[x,y,z],heading,scale     (entity appears)
 *   pos     : id,pos[x,y,z],heading                      (NPC / other-entity movement)
 *   self    : id,pos[x,y,z]                              (the local player moved)
 *   selfid  : id                                         (game-confirmed local-player entity id)
 *   zone    : id,name,pos[x,y,z]                         (zone-in: clear entities, re-acquire self)
 *   despawn : id                                         (entity removed -- RANGE CULL, not death)
 *   death   : id, name                                   (Client.OnDeath -- authoritative kill)
 *   con     : name, channel                              (consider message -> con colour)
 *   target  : id                                         (current target entity id; null=cleared)
 *   enum    : id,name,guild,pos[x,y,z]                   (entity from the collection walk / target upsert; NO etype)
 *   mine    : name, value, guild                         (local player name + guild)
 *   party   : name, value                                (entity in/out of my party)
 *   guild   : name, guild                                (per-entity guild tag)
 *   log     : level,message
 *
 * The target/mine/party/guild kinds drive the overlay's target line + identity
 * colouring (group/guild green, other players magenta) via roster.py.
 * RVAs: Client.Target 0x495740 (a0=targeted entity, null=clear; entity+0x90=id),
 * get_IsInMyParty 0x5E8970 (AL-mask &0xff), UpdateGuild 0x5FF5F0 (guild@entity+0xa8).
 *
 * RPC exports (called from map_overlay.py):
 *   chatInputFocused() -> bool   (true when the in-game chat input box is active/typing)
 *
 * Offsets recovered from Ghidra (GameAssembly.dll, IL2CPP, base-relative RVAs):
 *
 *   SetEntityValuesFromPacket   0x590D00  a[0]=packet
 *       id i32 @+0x10 | type u16 @+0x14 | name String @+0x18
 *       (String: len i32 @+0x10, UTF-16 @+0x14)
 *       pos x f32 @+0x60  y @+0x64  z @+0x68 | heading f32 @+0x6c | scale f32 @+0xdc
 *
 *   HandleDespawnEntity         0x32B040  a[1]=packet, entity id i32 @+0x10
 *
 *   Client.UpdatePosition       0x62BB30  a[0]=entityId(i32), a[1]=PositionSyncGoalData*
 *       Per DoInterpolationMovement (0x578680) the goal struct holds the world
 *       position at struct+0x08/0x0c/0x10 and heading at +0x14:
 *           x f32 @+0x08  y @+0x0c  z @+0x10  heading(rad) @+0x14
 *       This is the inbound per-entity (NPC/other-player) movement path
 *       (HandlePositionUpdateNew 0x330940 -> UpdatePosition).
 *
 *   Client.UpdateMyPosition     0x62B2B0  a[0]=myEntityId(i32), a[3]=Vector3* {x,y,z}
 *       Local-player movement path (HandlePositionUpdate 0x330AF0 -> UpdateMyPosition).
 *       a[3] points at 3 contiguous floats: x@+0, y@+4, z@+8.
 *       PROBLEM: only fires on movement / server position-correction, NOT on
 *       zone-in, and the local entity id CHANGES every zone -- so on its own the
 *       overlay waits forever after a zone until the player moves. The hooks below
 *       (get_IsMine + self-entity spawn/pos + zone reset) fix that.
 *
 *   Client.get_IsMine(entity) -> bool   0x5E8AB0
 *       The game's own "is this the local player" check; called constantly by
 *       nameplate / UI code even AT REST (no movement needed). entity+0x90 = id
 *       (i32), entity+0x98 = name String. We capture the entity ptr onEnter, read
 *       the bool onLeave, and when true emit {kind:"selfid", id} so the overlay
 *       always knows the CURRENT local-player entity id -- including right after a
 *       zone, before UpdateMyPosition ever fires. (Mirrors frida_dps.js hookIsMine
 *       / roster.py.) Deduped: only re-emit when the id changes, so the hot
 *       per-frame getter does not flood the bridge.
 *       IMPORTANT: get_IsMine tail-calls UnityEngine.Object.op_Equality, which
 *       returns the bool in AL only -- the upper bits of RAX are garbage. Reading
 *       the full i32 return makes it look "true" for dozens of OTHER players'
 *       entities. We mask the LOW BYTE (retval & 0xff) -- verified live: that
 *       collapses ~30 false positives down to exactly the one local-player id.
 *
 *   LOCAL-PLAYER STATIC (primary, movement+hook independent)   RVA 0x564A6C8
 *       Per the get_IsMine decompile the local player is **(DAT_18564a6c8 + 0xb8):
 *           dat  = *(base + 0x564A6C8)        (class static storage)
 *           slot = *(dat  + 0xb8)             (Client field holding the local player)
 *           lp   = *slot                      (local-player entity)
 *       lp+0x90 = id, lp+0x98 = name. Verified live: stable at rest, no movement
 *       needed, and it tracks the CURRENT local player across zones. We poll it on
 *       a short interval and feed setSelfId() -- the most robust self source.
 *
 *   LIVE SELF POSITION (the radar-centre fix)   Transform.get_position
 *       The radar centre was frozen because every prior source was stale during
 *       movement: the spawn packet's +0x60 offset is garbage on the entity object;
 *       get_localInterpolatedServerPosition 0x601F70 returns the INTERPOLATED SERVER
 *       position, which lags the rendered position by ~146 units while the player
 *       moves; and UpdateMyPosition/UpdatePosition-self only fire on a server
 *       position ECHO, which does not happen continuously during client movement.
 *       FIX: poll the RENDERED Transform position every 100ms --
 *           tf  = Component.get_transform(entity)         0x37731C0  (entity, null)
 *           pos = Transform.get_position(retVec3*, tf)    0x37AAA40  (ret=arg0!)
 *       get_position forwards to get_position_Injected(handle, retVec3*) and fills
 *       the Vector3 buffer. Verified live: distinct per entity (self 898,-297 vs a
 *       mob 804,-337 -> ABI correct) and it CHANGES frame to frame, so it tracks
 *       movement. get_localInterpolatedServerPosition is kept only as a fallback.
 *       NOTE the 0x3723600 get_position overload is a plain struct getter that
 *       returns 0,0,0 -- must use 0x37AAA40.  Emitted as {kind:"self", src:"poll:transform"}.
 *
 *   LoadFromEnterZonePacket(packet)   0x58E180  a[0]=packet  <- zone entry
 *       packet+0x14 zoneId(i32)  +0x18 zone name(String)  +0x15c/+0x164/+0x168
 *       spawn pos (f32). We emit {kind:"zone", id, name, pos}; the overlay clears
 *       its (now-stale) entity table and re-acquires self for the new zone.
 *       (Pattern from frida_world_capture.js.)
 *
 *   SELF POSITION (robust, movement-independent): once the self entity id is known
 *       (from get_IsMine, or UpdateMyPosition), any spawn / UpdatePosition carrying
 *       that id is treated as the local player's position. So on zone-in the player
 *       entity spawns and the radar centres immediately. UpdateMyPosition is kept
 *       as an additional authoritative self source.
 *
 *   Client.ReceiveChatMessage   0x314100  a[0]=String msg, a[1]=channel(int)
 *       Static method. Consider lines arrive on channels 94..101 (GREY..RED);
 *       the considered creature's name is the text before " -- " in the message.
 *       We forward {kind:"con", name, channel} so the overlay can colour the dot.
 *
 *   Chat-mode (typing) flag -- read directly from the Client static-fields block.
 *       Client.ToggleChatMode (0x319DC0) and SetAsActiveWindowAndOpenChat (0x317BE0)
 *       both test the byte at  *(*(ClientStatic + 0xb8)) + 0x30  : non-zero == the
 *       chat input box is active (the player is typing). The ClientStatic class
 *       pointer is the global at RVA 0x56484C8 (Ghidra DAT_1856484c8). We deref:
 *           p1 = *(base + 0x56484C8)      (il2cpp class static-storage ptr)
 *           p2 = *(p1 + 0xb8)             (chat/UI controller object)
 *           typing = *(u8)(p2 + 0x30)     (chat-mode flag)
 *       Exposed over RPC as chatInputFocused(). Note get_CurrentInputChatView
 *       (0x31C750) returns *(p2 + 0x20), which is non-null even when not typing
 *       (it tracks the selected input target), so it is NOT a reliable typing
 *       signal -- the +0x30 byte is.
 *
 * HORIZONTAL PLANE: see map_overlay.py header. Unity convention X=east, Z=north, Y=up.
 * We forward all three components raw; the overlay plots (x,z) and labels y as height.
 */
"use strict";

const MODULE = "GameAssembly.dll";
const RVA = {
    spawn:   0x590D00,
    despawn: 0x32B040,
    updPos:  0x62BB30,   // UpdatePosition(entityId, goalStruct*)
    updMe:   0x62B2B0,   // UpdateMyPosition(myId, seq, id2, vec3*, facing, char)
    // CONSIDER SINK: SendMessageToChat 0x3172E0 is the COMMON chat sink -- it
    // captures BOTH network and LOCALLY-generated lines exactly once. Consider
    // results are generated client-side and call SendMessageToChat DIRECTLY,
    // bypassing ReceiveChatMessage (0x314100, network-receive only) -- which is
    // why hooking 0x314100 NEVER saw consider lines and the dot never recoloured.
    // static __fastcall: a0=String msg, a1=channel int.
    sendChat: 0x3172E0,
    recvChat: 0x314100,  // ReceiveChatMessage(String msg, int channel)  [static]
    isMine:  0x5E8AB0,   // get_IsMine(entity) -> bool  (entity+0x90 = id i32)
    isInMyParty: 0x5E8970, // get_IsInMyParty(entity) -> bool  (AL only; & 0xff)
    updGuild: 0x5FF5F0,  // UpdateGuild(entity, ...)  entity guild tag @entity+0xa8
    target:  0x495740,   // Client.Target(entity)  a0=targeted entity (null=clear)
    onDeath: 0x5FAAB0,   // Client.OnDeath(entity)  a0=dying entity (id@+0x90,name@+0x98)
                         // AUTHORITATIVE death signal (NOT range-cull despawn) ->
                         // used by the watchlist to learn respawn intervals.
    zone:    0x58E180,   // LoadFromEnterZonePacket(packet)  zone entry (PLAYER spawn;
                         // NOTE its id/name @+0x14/+0x18 are the PLAYER's, NOT the
                         // zone's -- there is NO zone name in this packet.)
    zoneName: 0x3E2860,  // Client.GetZoneName(this, keyString) -> resolved name.
                         // onEnter a[1]=raw zone KEY (stable id), onLeave ret=human
                         // name. Fires on zone-in / map-open / tooltips -> the
                         // reliable CURRENT-ZONE source (pattern from frida_world_capture).
    // LIVE self-position sources:
    //   getTransform 0x37731C0  Component.get_transform(entity) -> Transform
    //   getPosition  0x37AAA40  Transform.get_position(retVec3*, transform)  <- the
    //       RENDERED world position; updates every frame as the player moves. This
    //       is the PRIMARY self source. ABI: ret-buffer is arg0, transform is arg1;
    //       it forwards to get_position_Injected(handle, retVec3*). (The 0x3723600
    //       overload is a different struct getter that returns 0,0,0 -- do NOT use.)
    //   getLISP      0x601F70  get_localInterpolatedServerPosition(entity) -> the
    //       INTERPOLATED SERVER position. Proven STALE during client movement (it
    //       lagged the transform by ~146 units while standing), so it is only a
    //       fallback for when the transform is unavailable. (The spawn packet +0x60
    //       offset is NOT valid on the entity object -- reading it gives garbage.)
    getTransform: 0x37731C0,
    getPosition:  0x37AAA40,
    // Transform.get_eulerAngles(retVec3*, transform) -> live RENDERED rotation;
    // yaw = .y (deg). Same ABI as get_position (ret=arg0). Verified live: x=z=0,
    // y tracked turning (118.6 -> 78.0 -> 292.0). Drives the centre facing arrow.
    getEuler:     0x37AA040,
    getLISP:      0x601F70,
    isMine:  0x5E8AB0,
};
// Local-player static: lp = *(*(*(base+0x564A6C8) + 0xb8))  (see header).
const LOCAL_PLAYER_GLOBAL = 0x564A6C8;
const LOCAL_PLAYER_SLOT_OFF = 0xb8;
// Entity field offsets (this build): id i32 @+0x90, name String @+0x98,
// guild String @+0xa8. NOTE: Client.get_Level 0x5AE6A0 reads +0x38 of a CHARACTER/
// stats object, NOT of this entity -- reading entity+0x38 yields a flag (0x1000),
// not the level. The real level path is unresolved, so mob con colour cannot be
// defaulted from a level delta yet (see report).
//
// TYPE-CLASSIFIER fields (validated live in a populated town, 870 entities):
//   a4   u8 @+0xa4   PLAYER race/class id: real players = 111..117; ALL NPCs &
//                    objects = 0. THE decisive player signal (works enum-only).
//   race String @+0xb8  3-char model code ('hum','ogr','rat','fbt',...). NPCs have
//                    one too, so NOT player-exclusive -- used only to split NPC
//                    (has a model) from WORLD OBJECT (no model, no name).
//   gm   u8 @+0x494  GM flag: ==1 -> GM (validated: a GM had 1, normal players 0).
//                    The byte holds garbage on some entities, so only trust ==1 AND
//                    require the entity to be a player (a4 in range).
const ENT = { id: 0x90, name: 0x98, guild: 0xa8, a4: 0xa4, race: 0xb8, gm: 0x494 };

// ---- ENTITY COLLECTION (enumerate pre-existing entities) -------------------
// Per Client.GetEntityById 0x62A700 / Client.AddEntity 0x628B00: the client's
// entity Dictionary<int,Entity> lives at  *(*(GA_base + 0x55D1BE0) + 0xb8) + 0x18
//   ENTITY_CLIENT_STATIC 0x55D1BE0  -> class static storage
//   +0xb8                            -> the Client object
//   +0x18                            -> Dictionary<int,Entity>
// il2cpp Dictionary layout (verified live: key==value.id matched 780 entries):
//   dict+0x18 = _entries array (il2cpp array: len@+0x18, data@+0x20)
//   dict+0x20 = _count
//   entry stride 0x18: key(i32)@+0x08, value(Entity*)@+0x10
// Enumerating this on attach makes entities that existed BEFORE we hooked (and
// players we never saw spawn) appear -- spawns only fire for NEW spawns.
const ENTITY_CLIENT_STATIC = 0x55D1BE0;
const DICT_OFF = 0x18;          // Client+0x18 -> Dictionary
const DICT_ENTRIES = 0x18;      // dict+0x18 -> entries array
const DICT_COUNT = 0x20;        // dict+0x20 -> count
const ARR_LEN = 0x18, ARR_DATA = 0x20;
const ENTRY_STRIDE = 0x18, ENTRY_KEY = 0x08, ENTRY_VAL = 0x10;

// Resolve the local-player ENTITY pointer (not just its id) from the static the
// game's own get_IsMine compares against. Returns the entity ptr or null.
function readLocalPlayerEnt() {
    const b = mbase();
    if (!b) return null;
    try {
        const dat = b.add(LOCAL_PLAYER_GLOBAL).readPointer();
        if (dat.isNull()) return null;
        const slot = dat.add(LOCAL_PLAYER_SLOT_OFF).readPointer();
        if (slot.isNull()) return null;
        const lp = slot.readPointer();
        return lp.isNull() ? null : lp;
    } catch (e) { return null; }
}
function readLocalPlayerId() {
    const lp = readLocalPlayerEnt();
    return lp ? rI32(lp, ENT.id) : null;
}

// NativeFunction wrappers, lazily bound once the module is loaded.
//   getTransform(entity, null) -> Transform   (Component.get_transform)
//   getPosition(retVec3*, transform)          (Transform.get_position; ret=arg0)
//   getEuler(retVec3*, transform)             (Transform.get_eulerAngles; ret=arg0; yaw=.y)
//   getLISP(retVec3*, entity, null)           (interpolated server pos; fallback)
// il2cpp struct returns (Vector3, 12 bytes) come back via a hidden first pointer
// arg. Verified live: getPosition gives DISTINCT positions per entity (898,-297 for
// self; 804,-337 for a mob) -> ABI correct; getLISP lagged it by ~146 units; getEuler
// yaw tracked turning (118.6 -> 78.0 -> 292.0) with x/z roll/pitch = 0.
let _fnTf = null, _fnPos = null, _fnEuler = null, _fnLISP = null, _retbuf = null;
function bindNatives() {
    const b = mbase();
    if (!b || _fnPos) return;
    try {
        _fnTf  = new NativeFunction(b.add(RVA.getTransform), 'pointer', ['pointer', 'pointer']);
        _fnPos = new NativeFunction(b.add(RVA.getPosition),  'pointer', ['pointer', 'pointer']);
        _fnEuler = new NativeFunction(b.add(RVA.getEuler),   'pointer', ['pointer', 'pointer']);
        _fnLISP = new NativeFunction(b.add(RVA.getLISP), 'pointer', ['pointer', 'pointer', 'pointer']);
        _retbuf = Memory.alloc(32);
    } catch (e) { _fnPos = null; }
}
// Read the local player's live POSE (position + facing yaw) from the RENDERED
// Transform -- both update every frame as the player moves/turns (unlike the stale
// interpolated-server values). Returns {pos:[x,y,z], yaw:deg|null, src} or null.
let _lastPosSrc = null;
function readLocalPlayerPose(lp) {
    if (!lp) return null;
    // PRIMARY: the rendered Transform (tracks live movement + facing).
    if (_fnTf && _fnPos) {
        try {
            const tf = _fnTf(lp, ptr(0));
            if (!tf.isNull()) {
                _fnPos(_retbuf, tf);
                const x = rF(_retbuf, 0), y = rF(_retbuf, 4), z = rF(_retbuf, 8);
                if (plausible(x) && plausible(y) && plausible(z) &&
                    (x !== 0 || y !== 0 || z !== 0)) {
                    let yaw = null;
                    if (_fnEuler) {
                        try {
                            _fnEuler(_retbuf, tf);
                            const yy = rF(_retbuf, 4);     // eulerAngles.y = yaw (deg)
                            if (yy !== null) yaw = ((yy % 360) + 360) % 360;
                        } catch (e) { /* yaw optional */ }
                    }
                    _lastPosSrc = "transform";
                    return { pos: [x, y, z], yaw: yaw, src: "transform" };
                }
            }
        } catch (e) { /* fall through to LISP */ }
    }
    // FALLBACK: interpolated server position (no reliable yaw here).
    if (_fnLISP) {
        try {
            _fnLISP(_retbuf, lp, ptr(0));
            const x = rF(_retbuf, 0), y = rF(_retbuf, 4), z = rF(_retbuf, 8);
            if (plausible(x) && plausible(y) && plausible(z)) {
                _lastPosSrc = "lisp";
                return { pos: [x, y, z], yaw: null, src: "lisp" };
            }
        } catch (e) { /* ignore */ }
    }
    return null;
}
// Read any entity's RENDERED world position via its Transform. Returns [x,y,z] or
// null. Same path the self uses, valid for any entity in the collection.
function readEntityPos(ent) {
    if (!ent || ent.isNull() || !_fnTf || !_fnPos) return null;
    try {
        const tf = _fnTf(ent, ptr(0));
        if (tf.isNull()) return null;
        _fnPos(_retbuf, tf);
        const x = rF(_retbuf, 0), y = rF(_retbuf, 4), z = rF(_retbuf, 8);
        if (plausible(x) && plausible(y) && plausible(z)) return [x, y, z];
    } catch (e) { /* ignore */ }
    return null;
}

// Resolve the client entity Dictionary (or null). See ENTITY_CLIENT_STATIC above.
function entityDict() {
    const b = mbase();
    if (!b) return null;
    try {
        const st = b.add(ENTITY_CLIENT_STATIC).readPointer();
        if (st.isNull()) return null;
        const client = st.add(0xb8).readPointer();
        if (client.isNull()) return null;
        const dict = client.add(DICT_OFF).readPointer();
        return dict.isNull() ? null : dict;
    } catch (e) { return null; }
}

// Walk the entity Dictionary and emit a {kind:"enum"} message per NEARBY entity
// (id, name, guild, pos). Only accepts entries where the dict KEY == entity.id
// (filters empty/garbage slots) AND within ENUM_RADIUS of the player (the radar
// only shows nearby entities -- this keeps a ~780-entity town from flooding the
// bridge each tick). etype is NOT on the entity in a recoverable field, so it is
// omitted -- the overlay keeps a known spawn etype, else renders neutral.
const ENUM_RADIUS = 700.0;          // world units; > a generous radar range
const ENUM_R2 = ENUM_RADIUS * ENUM_RADIUS;
function enumerateEntities() {
    const dict = entityDict();
    if (!dict) return 0;
    let entries, arrLen;
    try {
        entries = dict.add(DICT_ENTRIES).readPointer();
        if (entries.isNull()) return 0;
        arrLen = entries.add(ARR_LEN).readS32();
    } catch (e) { return 0; }
    if (arrLen <= 0 || arrLen > 200000) return 0;
    // player position to range-filter against (skip filter if unknown).
    let pp = null;
    try { const lp = readLocalPlayerEnt(); if (lp) pp = readEntityPos(lp); } catch (e) {}
    const dataBase = entries.add(ARR_DATA);
    let n = 0;
    for (let i = 0; i < arrLen; i++) {
        try {
            const ep = dataBase.add(i * ENTRY_STRIDE);
            const key = ep.add(ENTRY_KEY).readS32();
            const v = ep.add(ENTRY_VAL).readPointer();
            if (v.isNull()) continue;
            const id = rI32(v, ENT.id);
            if (id === null || id !== key || id <= 0) continue;   // real-entry filter
            const pos = readEntityPos(v);
            if (pp && pos) {                       // range filter (X,Z plane)
                const dx = pos[0] - pp[0], dz = pos[2] - pp[2];
                if (dx * dx + dz * dz > ENUM_R2) continue;
            }
            const name = rStr(v.add(ENT.name).readPointer());
            const guild = rStr(v.add(ENT.guild).readPointer());
            const a4 = rU8(v, ENT.a4);
            const race = rStr(v.add(ENT.race).readPointer());
            const gmByte = rU8(v, ENT.gm);
            send({ type: "map", kind: "enum", id: id, name: name,
                   guild: guild, pos: pos, a4: a4, race: race,
                   gm: gmByte === 1 });
            n++;
        } catch (e) { /* skip bad slot */ }
    }
    return n;
}

// Client static-class storage global (Ghidra DAT_1856484c8 -> RVA 0x56484C8).
const CLIENT_STATIC_GLOBAL = 0x56484C8;
const CHAT_CTRL_OFF = 0xb8;   // *(static)+0xb8 -> chat/UI controller object
const CHAT_MODE_OFF = 0x30;   // controller+0x30 (u8) != 0 -> typing in chat box

// Consider channel ids -> con colour name (the python side owns the hex palette).
// From the IL2CPP Channel enum (channel_enum.json): consider lines are on
// ConsiderGREY..ConsiderRED = 124,126,128,130,132,134,136,138 (even spacing, all 8
// present -- the authoritative source). The legacy 94..101 numbering was actually
// the BuffFadeDetriment* channels, so it is NOT included (it would mis-flag buff
// traffic). The live integer could not be confirmed headless (no consider could be
// triggered); if it turns out different, the --debug log of every consider-FORMAT
// line's channel (see the sink hook) will reveal the real id for a one-line fix.
const CON_CHANNELS = { 124: "grey", 126: "lightgreen", 128: "green", 130: "lightblue",
                       132: "blue", 134: "white", 136: "yellow", 138: "red" };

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
function rU8(p, off)  { try { return p.add(off).readU8(); } catch (e) { return null; } }
function rU16(p, off) { try { return p.add(off).readU16(); } catch (e) { return null; } }
function rF(p, off)   { try { const v = p.add(off).readFloat(); return Number.isFinite(v) ? v : null; } catch (e) { return null; } }

// Sanity bound for world coordinates. M&M zones observed in the ~[-2600, 4800]
// range (world_log.jsonl, 53k spawns). The server emits an "unpositioned"
// sentinel at the +/-10000 corners (exactly +/-10000.0 on X/Z) for entities that
// have spawned but not yet been placed; those would otherwise plot as a dot
// stuck in a far corner and (if it were the self entity) poison the horizontal-
// plane variance detector. Reject anything at/over the sentinel magnitude while
// still allowing generous head-room for any larger zone.
function plausible(v) { return v !== null && v > -9999 && v < 9999; }

// --- consider-line parsing -------------------------------------------------
// The considered creature's name is the subject before " -- ", e.g.
//   "a timber wolf seethes at you, ready to strike -- ..."  -> "a timber wolf"
//   "Willowcat -- They look weak..."                        -> "Willowcat"
// For the "<name> <verb-phrase> -- ..." form we keep the leading subject up to
// and including a leading article ("a"/"an"/"the") + the noun phrase; the verb
// clause is dropped at the first sign of a consider verb. To stay robust we use
// the part before " -- " and, if it still has a trailing consider verb clause,
// trim from a small set of consider verbs.
const CON_VERBS = [
    " seethes", " glares", " glowers", " looks", " regards", " sizes you up",
    " could probably", " would take", " ready to attack", " ready to strike",
    " considers", " scoffs", " sneers", " eyes you", " watches you",
    // observed live (chat_snapshot): "a silent bandit seems indifferent to your
    // presence -- ..." -> name = "a silent bandit".
    " seems ", " appears ", " glowers at", " snarls", " growls", " is ",
    " pays you", " ignores you", " takes notice", " bristles",
];
function parseConsideredName(msg) {
    if (!msg) return null;
    let head = msg;
    const sep = msg.indexOf(" -- ");
    if (sep >= 0) head = msg.slice(0, sep);
    head = head.trim();
    // Drop a trailing consider-verb clause if present (the "<subject> <verb> ..." form).
    let cut = head.length;
    const low = head.toLowerCase();
    for (const v of CON_VERBS) {
        const i = low.indexOf(v);
        if (i >= 0 && i < cut) cut = i;
    }
    head = head.slice(0, cut).trim();
    // Strip trailing punctuation.
    head = head.replace(/[.,!?:;]+$/, "").trim();
    if (!head || head.length > 64) return null;
    return head;
}

// Current game-confirmed local-player entity id (from get_IsMine). Changes every
// zone. null until the first get_IsMine(true) or UpdateMyPosition arrives.
let selfId = null;

// Current zone (from the GetZoneName hook). Module scope so the zoneName() RPC can
// return it on attach even if the message preceded the overlay's handler.
let lastZoneKey = null, lastZoneName = null;
function emitZone(key, name) {
    if (!key || (key === lastZoneKey && name === lastZoneName)) return;
    lastZoneKey = key; lastZoneName = name || null;
    send({ type: "map", kind: "zonename", key: key, name: lastZoneName });
}

function setSelfId(id) {
    if (id === null || id === selfId) return;   // dedupe -- don't flood the bridge
    selfId = id;
    send({ type: "map", kind: "selfid", id: id });
}

// Current target entity id (from Client.Target). Module scope so both the Target
// hook and the consider hook (which keys con colour on the target) can read it.
let lastTargetId = null;
function emitTarget(id) {
    if (id === lastTargetId) return;            // dedupe re-targets
    lastTargetId = id;
    send({ type: "map", kind: "target", id: id });   // id null -> cleared
}

function main() {
    const b = mbase();
    if (!b) { log("error", MODULE + " not loaded"); return; }

    // ---- spawns -----------------------------------------------------------
    Interceptor.attach(b.add(RVA.spawn), {
        onEnter(a) {
            const pkt = a[0];
            const id = rI32(pkt, 0x10);
            if (id === null) return;
            const pos = [rF(pkt, 0x60), rF(pkt, 0x64), rF(pkt, 0x68)];
            const heading = rF(pkt, 0x6c);
            send({
                type: "map", kind: "spawn",
                id: id,
                etype: rU16(pkt, 0x14),
                name: rStr(pkt.add(0x18).readPointer()),
                pos: pos,
                heading: heading,
                scale: rF(pkt, 0xdc),
            });
            // If the self entity (re)spawns -- e.g. on zone-in -- forward its
            // position as the authoritative player position so the radar centres
            // immediately, without waiting for UpdateMyPosition (movement).
            if (selfId !== null && id === selfId &&
                plausible(pos[0]) && plausible(pos[1]) && plausible(pos[2])) {
                send({ type: "map", kind: "self", id: id, pos: pos, heading: heading, src: "spawn" });
            }
        }
    });

    // ---- despawns ---------------------------------------------------------
    Interceptor.attach(b.add(RVA.despawn), {
        onEnter(a) {
            const id = rI32(a[1], 0x10);
            if (id !== null) send({ type: "map", kind: "despawn", id: id });
        }
    });

    // ---- death (authoritative) -- Client.OnDeath(entity) ------------------
    // a0 = the dying entity (id@+0x90, name@+0x98). This is the REAL death (a kill),
    // unlike despawn which is range-culling. The overlay records death timestamps
    // per watched name to LEARN the respawn interval.
    Interceptor.attach(b.add(RVA.onDeath), {
        onEnter(a) {
            try {
                const ent = a[0];
                if (ent.isNull()) return;
                const id = rI32(ent, ENT.id);
                const name = rStr(ent.add(ENT.name).readPointer());
                if (id !== null) send({ type: "map", kind: "death", id: id, name: name });
            } catch (e) { /* ignore */ }
        }
    });

    // ---- per-entity (NPC / other player) movement -------------------------
    Interceptor.attach(b.add(RVA.updPos), {
        onEnter(a) {
            const id = a[0].toInt32();
            const goal = a[1];
            if (goal.isNull()) return;
            const x = rF(goal, 0x08), y = rF(goal, 0x0c), z = rF(goal, 0x10);
            if (!plausible(x) || !plausible(y) || !plausible(z)) return;
            const heading = rF(goal, 0x14);
            send({
                type: "map", kind: "pos",
                id: id,
                pos: [x, y, z],
                heading: heading,
            });
            // The self entity's UpdatePosition is also an authoritative self pos --
            // this is the SAME struct/stream the mobs use, so self can never be on a
            // staler clock than the mob dots.
            if (selfId !== null && id === selfId) {
                send({ type: "map", kind: "self", id: id, pos: [x, y, z], heading: heading, src: "UpdatePosition" });
            }
        }
    });

    // ---- local player movement (authoritative self source) ----------------
    Interceptor.attach(b.add(RVA.updMe), {
        onEnter(a) {
            const id = a[0].toInt32();
            const vec = a[3];
            if (vec.isNull()) return;
            const x = rF(vec, 0x00), y = rF(vec, 0x04), z = rF(vec, 0x08);
            if (!plausible(x) || !plausible(y) || !plausible(z)) return;
            setSelfId(id);   // keep selfId fresh from this path too
            send({ type: "map", kind: "self", id: id, pos: [x, y, z], src: "UpdateMyPosition" });
        }
    });

    // ---- get_IsMine: game-confirmed local-player entity id ----------------
    // Called constantly (nameplates/UI) even AT REST. onEnter capture the entity
    // ptr; onLeave read the bool; if true read entity+0x90 (id) and publish it.
    // setSelfId dedupes so this hot getter does not flood the bridge, but it can
    // still UPDATE selfId after a zone (new entity id) -- not latched forever.
    let selfNameSent = null;
    Interceptor.attach(b.add(RVA.isMine), {
        onEnter(a) { this.ent = a[0]; },
        onLeave(retval) {
            try {
                // bool is in AL only -- mask the low byte (upper RAX is garbage,
                // else this reads "true" for many other players' entities).
                if ((retval.toInt32() & 0xff) === 0) return;
                if (this.ent.isNull()) return;
                const id = rI32(this.ent, ENT.id);
                if (id !== null) setSelfId(id);
                // also publish the local player's NAME + guild so the overlay's
                // IdentityTracker can canonicalise "You" and match guildmates.
                const name = rStr(this.ent.add(ENT.name).readPointer());
                if (name && name !== selfNameSent) {
                    selfNameSent = name;
                    const guild = rStr(this.ent.add(ENT.guild).readPointer());
                    send({ type: "map", kind: "mine", name: name, value: true, guild: guild });
                }
            } catch (e) { /* ignore */ }
        }
    });

    // ---- local-player static poll (primary self-id + LIVE pose) -------------
    // Independent of movement AND of get_IsMine being called. Re-acquires the
    // local player after a zone (the static tracks the current local player).
    // Emits the player's LIVE position AND facing yaw every 100ms from the RENDERED
    // Transform (get_position / get_eulerAngles) -- both update every frame as the
    // player moves/turns -- falling back to the interpolated-server position (no
    // yaw) only if the transform read fails. src = "poll:transform" | "poll:lisp".
    bindNatives();
    setInterval(function () {
        try {
            const lp = readLocalPlayerEnt();
            if (!lp) return;
            const id = rI32(lp, ENT.id);
            setSelfId(id);
            const pose = readLocalPlayerPose(lp);
            if (id !== null && pose) {
                send({ type: "map", kind: "self", id: id, pos: pose.pos,
                       heading: pose.yaw, src: "poll:" + pose.src });
            }
        } catch (e) { /* ignore */ }
    }, 100);

    // ---- entity-collection enumeration (capture PRE-EXISTING entities) ------
    // Spawns only fire for NEW spawns, so entities already present when we attached
    // (and players we never saw spawn) were invisible. Enumerate the client's
    // entity Dictionary on a slow timer to surface them (fresh positions update via
    // the live UpdatePosition stream anyway). First pass shortly after load; then
    // every 3s to reconcile (cheap: a few hundred entries, key-validated).
    setTimeout(function () { try { enumerateEntities(); } catch (e) {} }, 800);
    setInterval(function () { try { enumerateEntities(); } catch (e) {} }, 3000);

    // ---- zone entry: clear stale entities + re-acquire self ----------------
    Interceptor.attach(b.add(RVA.zone), {
        onEnter(a) {
            const pkt = a[0];
            // A zone changes the local-player entity id; forget the old one so
            // get_IsMine (which fires immediately for the new entity) re-publishes.
            selfId = null;
            // NOTE: pkt+0x14/+0x18 are the PLAYER's id/name, NOT the zone's. We emit
            // the kind:"zone" event only to CLEAR stale entities + re-acquire self
            // and carry the spawn pos; the real zone NAME comes from the GetZoneName
            // hook below (which also re-fires on zone-in).
            send({
                type: "map", kind: "zone",
                pos: [rF(pkt, 0x15c), rF(pkt, 0x164), rF(pkt, 0x168)],
            });
            // re-enumerate shortly after the new zone's entity collection fills,
            // so pre-existing entities in the new zone surface without waiting for
            // the 3s reconcile tick.
            setTimeout(function () { try { enumerateEntities(); } catch (e) {} }, 1500);
        }
    });

    // ---- CURRENT ZONE identity (reliable, on-demand) -----------------------
    // Client.GetZoneName(this, key) 0x3E2860 resolves a zone KEY -> human name. It
    // is hit on zone-in AND from map/tooltip UI, so it surfaces the current zone
    // even when we attached MID-ZONE (no fresh LoadFromEnterZonePacket). We emit
    // {kind:"zonename", key, name} on change. The raw KEY is a STABLE per-zone id
    // (use it as the file slug); name is the pretty display. (Pattern proven in
    // frida_world_capture.js.) The overlay persists this so a restart mid-zone can
    // still match the saved map, and asks for it via the zoneName() RPC on attach.
    Interceptor.attach(b.add(RVA.zoneName), {
        onEnter(a) { this.zoneKey = rStr(a[1]); },
        onLeave(ret) {
            try { emitZone(this.zoneKey, rStr(ptr(ret))); } catch (e) {}
        }
    });

    // ---- chat: consider lines -> con colour -------------------------------
    // Hook the COMMON SINK SendMessageToChat 0x3172E0 (static: a0=String msg,
    // a1=channel int) -- NOT ReceiveChatMessage, because the consider result is a
    // LOCAL line that calls the sink directly and never passes through the network
    // receive path. We forward {kind:"con", name, channel, targetId}: the overlay
    // colours the considered mob, keyed primarily on the CURRENT TARGET id (the
    // entity you just /con'd) and falling back to the parsed name.
    //
    // The consider channel integer is reported BOTH as 124..138 (Channel enum,
    // channel_enum.json) and historically 99..101 (legacy inventory) -- the live
    // value is unverified (could not trigger a consider headless), so we accept
    // EITHER range and let the python side map it. Including the legacy range costs
    // nothing because those ids don't otherwise reach this name-parse path.
    Interceptor.attach(b.add(RVA.sendChat), {
        onEnter(a) {
            try {
                const channel = a[1].toInt32();
                const msg = rStr(a[0]);
                if (channel in CON_CHANNELS) {
                    const name = parseConsideredName(msg);
                    if (name) {
                        send({ type: "map", kind: "con", name: name,
                               channel: channel, targetId: lastTargetId });
                    }
                    return;
                }
                // DIAGNOSTIC: a consider-FORMAT line ("... -- It might prove ...")
                // on a channel we don't recognise means our CON_CHANNELS ids are
                // wrong. Log the real channel int so a live /con reveals it.
                if (msg && msg.indexOf(" -- ") >= 0 &&
                    /(?:battle|fight|risky|difficult|prove to be|even match|hopeless|kill you|take you apart|barely)/i.test(msg)) {
                    log("info", "consider-format line on channel " + channel +
                        " (not in CON_CHANNELS): " + msg.slice(0, 60));
                }
            } catch (e) { /* ignore malformed lines */ }
        }
    });

    // ---- current target -> draw a line from self to the target ------------
    // Client.Target(entity) 0x495740: a[0] is the entity being targeted, or null
    // to CLEAR the target. ROBUSTNESS FIX: we receive the target ENTITY pointer
    // directly, so we read its id + name + guild + pos straight from it and UPSERT
    // it into world state. This guarantees a target line (and a dot) even for an
    // entity we never saw spawn -- the cause of "no target line to Shamsham". The
    // target id is still emitted separately so the overlay tracks the current target.
    Interceptor.attach(b.add(RVA.target), {
        onEnter(a) {
            try {
                const ent = a[0];
                if (ent.isNull()) { emitTarget(null); return; }
                const id = rI32(ent, ENT.id);
                if (id === null) { emitTarget(null); return; }
                // upsert the full entity so the overlay always has it.
                send({ type: "map", kind: "enum", id: id,
                       name: rStr(ent.add(ENT.name).readPointer()),
                       guild: rStr(ent.add(ENT.guild).readPointer()),
                       pos: readEntityPos(ent),
                       a4: rU8(ent, ENT.a4),
                       race: rStr(ent.add(ENT.race).readPointer()),
                       gm: rU8(ent, ENT.gm) === 1 });
                emitTarget(id);
            } catch (e) { /* ignore */ }
        }
    });

    // ---- group membership: get_IsInMyParty(entity) -> bool ----------------
    // Like get_IsMine, the bool is in AL only (mask & 0xff). Reads the local
    // player's party member list (localPlayer+0x2e8 -> ContainsEntityId). We
    // capture the entity ptr onEnter, read the result onLeave, and emit the
    // entity's NAME + in-party flag so the overlay can colour group members.
    // (Mirrors roster.py's IdentityTracker "party" signal.)
    Interceptor.attach(b.add(RVA.isInMyParty), {
        onEnter(a) { this.ent = a[0]; },
        onLeave(retval) {
            try {
                if (this.ent.isNull()) return;
                const name = rStr(this.ent.add(ENT.name).readPointer());
                if (!name) return;
                const inParty = (retval.toInt32() & 0xff) !== 0;
                send({ type: "map", kind: "party", name: name, value: inParty });
            } catch (e) { /* ignore */ }
        }
    });

    // ---- guild: UpdateGuild(entity, ...) per-entity guild tag -------------
    // The entity's guild name lives at entity+0xa8 (String). On UpdateGuild we
    // emit the entity name + its guild; the overlay (reusing roster.py logic)
    // marks an entity as a guildmate when its guild == the local player's guild.
    Interceptor.attach(b.add(RVA.updGuild), {
        onEnter(a) {
            try {
                const ent = a[0];
                if (ent.isNull()) return;
                const name = rStr(ent.add(ENT.name).readPointer());
                if (!name) return;
                const guild = rStr(ent.add(ENT.guild).readPointer());
                send({ type: "map", kind: "guild", name: name, guild: guild });
            } catch (e) { /* ignore */ }
        }
    });

    const d0 = entityDict();
    log("info",
        "Map hooks active: spawn@" + b.add(RVA.spawn) +
        " despawn@" + b.add(RVA.despawn) +
        " updPos@" + b.add(RVA.updPos) +
        " updMe@" + b.add(RVA.updMe) +
        " isMine@" + b.add(RVA.isMine) +
        " target@" + b.add(RVA.target) +
        " party@" + b.add(RVA.isInMyParty) +
        " guild@" + b.add(RVA.updGuild) +
        " death@" + b.add(RVA.onDeath) +
        " zone@" + b.add(RVA.zone) +
        " sendChat@" + b.add(RVA.sendChat) +
        " entityDict=" + (d0 ? d0 : "null"));
}

// ---- RPC: is the in-game chat input box focused / typing? ------------------
// Reads the chat-mode byte at  *(*(ClientStatic+0xb8)) + 0x30  (see header).
function chatInputFocusedImpl() {
    const b = mbase();
    if (!b) return false;
    try {
        const p1 = b.add(CLIENT_STATIC_GLOBAL).readPointer();   // class static storage
        if (p1.isNull()) return false;
        const p2 = p1.add(CHAT_CTRL_OFF).readPointer();         // chat/UI controller
        if (p2.isNull()) return false;
        return p2.add(CHAT_MODE_OFF).readU8() !== 0;            // chat-mode flag
    } catch (e) {
        return false;
    }
}

rpc.exports = {
    chatInputFocused: function () { return chatInputFocusedImpl(); },
    // Current zone {key, name} from the GetZoneName hook (null until it fires).
    zoneName: function () { return { key: lastZoneKey, name: lastZoneName }; },
};

main();
