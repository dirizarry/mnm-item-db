/**
 * Direct native-address hook for M&M chat capture.
 *
 * No frida-il2cpp-bridge, no metadata, no decryption. We attach straight to the
 * resolved IL2CPP method in GameAssembly.dll and read its System.String argument.
 *
 * Target (from Ghidra, client_re/dumps/il2cpp/chat_pipeline.md):
 *   Client.SendMessageToChat(string msg, int channel, ...)    RVA 0x3172E0  <-- SINK
 *   - the COMMON chat sink. ReceiveChatMessage 0x314100 is ONLY the network-receive
 *     entry and just forwards here; the local player's OWN ability/spell damage is
 *     generated client-side and calls SendMessageToChat DIRECTLY, bypassing
 *     ReceiveChatMessage. Hooking the network entry dropped your self-cast spell
 *     lines (e.g. "Your Arcane Spear III hits X for 104 points of Magic Damage",
 *     channel 35 AbilityHitDetrimentMine). Hooking the sink captures network AND
 *     local exactly once (ReceiveChatMessage -> SendMessageToChat, 1:1).
 *   - static method => x64 __fastcall: rcx = String* msg, rdx = int channel
 *   - System.String layout: klass@0, length(i32)@0x10, UTF-16 chars@0x14
 *
 * Chat reaches this function ALREADY as plaintext UTF-16 (the Decode* methods are
 * just Base64/UTF-8; the socket bytes are decrypted upstream). So reading args[0]
 * here = the message exactly as the client displayed it.
 */
"use strict";

const MODULE = "GameAssembly.dll";

// RVAs resolved from the renamed Ghidra project.
const TARGETS = {
    SendMessageToChat:  0x3172E0, // (string msg, int channel, ...)   <-- primary (sink)
    ReceiveChatMessage: 0x314100, // (string msg, int channel)   network-receive entry only
    StoreMessage:       0x4B71D0, // (string text, int channel, color, ...)  finer-grained, optional
};

function log(level, msg) {
    send({ type: "log", level: level, message: msg });
}

/** Frida 17 moved module lookup to Process.* ; returns base NativePointer or null. */
function moduleBase(name) {
    const m = Process.findModuleByName(name);
    return m ? m.base : null;
}

/**
 * Read an IL2CPP System.String*; returns the JS string, or null if it doesn't
 * look like a valid string object (used to auto-detect the arg slot).
 */
function readIl2CppString(p) {
    try {
        if (p === null || p.isNull()) return null;
        const klass = p.readPointer();
        if (klass.isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x10000) return null; // sanity bound
        if (len === 0) return "";
        return p.add(0x14).readUtf16String(len);
    } catch (e) {
        return null;
    }
}

/**
 * Find which argument is the message string (handles static vs. instance just in
 * case) and return { text, channel }.
 */
function parseChatArgs(args) {
    // Static layout: args[0] = msg, args[1] = channel
    let text = readIl2CppString(args[0]);
    if (text !== null) {
        return { text: text, channel: args[1].toInt32() };
    }
    // Instance fallback: args[0] = this, args[1] = msg, args[2] = channel
    text = readIl2CppString(args[1]);
    if (text !== null) {
        return { text: text, channel: args[2].toInt32() };
    }
    return null;
}

function hook(name, rva) {
    const base = moduleBase(MODULE);
    if (base === null) {
        log("error", MODULE + " not loaded yet");
        return false;
    }
    const addr = base.add(rva);
    try {
        Interceptor.attach(addr, {
            onEnter(args) {
                const parsed = parseChatArgs(args);
                if (parsed === null || !parsed.text) return;
                send({
                    type: "chat",
                    timestamp: new Date().toISOString(),
                    data: {
                        text: parsed.text,
                        channel: parsed.channel,
                        raw: parsed.text,
                        source: name,
                    },
                });
            },
        });
        log("info", "Hooked " + name + " @ " + addr + " (base " + base + " + 0x" + rva.toString(16) + ")");
        return true;
    } catch (e) {
        log("error", "Failed to hook " + name + ": " + e);
        return false;
    }
}

function main() {
    log("info", "Direct chat hook starting (no il2cpp-bridge)...");
    const base = moduleBase(MODULE);
    if (base === null) {
        log("error", MODULE + " not found. Is the game past the loading screen?");
        return;
    }
    log("info", MODULE + " base = " + base);
    // Hook the common sink so we capture network AND locally-generated lines
    // (self-cast spell/ability damage) exactly once. ReceiveChatMessage forwards
    // here, so hooking both would double-count -- sink only.
    hook("SendMessageToChat", TARGETS.SendMessageToChat);
}

rpc.exports = {
    hookStoreMessage: function () {
        return hook("StoreMessage", TARGETS.StoreMessage);
    },
};

main();
