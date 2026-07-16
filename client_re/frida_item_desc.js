// frida_item_desc.js
// ---------------------------------------------------------------------------
// Item-tooltip pipeline probe for Monsters and Memories (IL2CPP / Unity).
//
// This build STRIPS the il2cpp_* exports, so frida-il2cpp-bridge cannot init
// (il2cpp_get_corlib won't resolve). Like frida_dps.js / frida_chat_direct.js,
// we hook RAW NATIVE ADDRESSES by RVA instead. READ-ONLY -- safe to run beside
// the other capture agents.
//
// Purpose: CONFIRM the MQ-style "splice DB data into the item description box"
// hook point. We hook the description builders and read their return value as a
// System.String:
//   * if the hook fires when you hover/inspect an item            -> right entry point
//   * if the return value reads back as text                      -> returns String (editable)
//   * the logged text is the EXACT string a Tier-1 hook would append to
//
// RVAs from client_re/dumps/il2cpp/methods_map.json (this build):
//   Client.GetDescription          0x48a180   (also 0x48a220 -- overload/variant)
//   Client.GetDescriptionMerchant  0x489a70
//   Client.ShowItemDescriptionAsync 0x388cb0  (display entry; flow marker)
// Re-extract after any client patch.
// ---------------------------------------------------------------------------
"use strict";

const MODULE = "GameAssembly.dll";

const RVA = {
    getDescription:   0x48a180, // Client.GetDescription  -> (expected) System.String
    getDescription2:  0x48a220, // second GetDescription entry (overload/variant)
    getDescMerchant:  0x489a70, // Client.GetDescriptionMerchant
    showDescAsync:    0x388cb0, // Client.ShowItemDescriptionAsync (display)
};

function log(level, msg) {
    send({ type: "log", level: level, message: String(msg) });
}

function moduleBase(name) {
    const m = Process.findModuleByName(name);
    return m ? m.base : null;
}

// System.String layout: klass@0, length(i32)@0x10, UTF-16 chars@0x14.
function readIl2CppString(p) {
    try {
        if (p === null || p.isNull()) return null;
        if (p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x40000) return null;
        if (len === 0) return "";
        return p.add(0x14).readUtf16String(len);
    } catch (e) {
        return null;
    }
}

// Hook a description builder. Reads the return value as a System.String; if it
// reads back as text, the method returns a String we can edit (Tier-1 viable).
function hookBuilder(base, name, rva) {
    const addr = base.add(rva);
    Interceptor.attach(addr, {
        onLeave: function (retval) {
            const text = readIl2CppString(retval);
            send({
                type: "desc",
                name: name,
                rva: "0x" + rva.toString(16),
                isString: text !== null,
                text: text, // null => return value is NOT a System.String (e.g. Task<string>)
            });
        },
    });
    log("info", "hooked " + name + " @ " + addr + " (RVA 0x" + rva.toString(16) + ")");
}

// Flow marker: confirms the display path runs when a tooltip opens.
function hookShow(base, rva) {
    const addr = base.add(rva);
    Interceptor.attach(addr, {
        onEnter: function () { send({ type: "show", rva: "0x" + rva.toString(16) }); },
    });
    log("info", "hooked ShowItemDescriptionAsync @ " + addr);
}

function main() {
    log("info", "item-description probe (raw RVA, read-only) starting...");
    const base = moduleBase(MODULE);
    if (base === null) {
        log("error", MODULE + " not loaded. Past the loading screen?");
        return;
    }
    log("info", MODULE + " base = " + base);

    try { hookBuilder(base, "GetDescription",        RVA.getDescription);  } catch (e) { log("error", "GetDescription hook failed: " + e); }
    try { hookBuilder(base, "GetDescription#2",      RVA.getDescription2); } catch (e) { log("error", "GetDescription#2 hook failed: " + e); }
    try { hookBuilder(base, "GetDescriptionMerchant", RVA.getDescMerchant); } catch (e) { log("error", "GetDescriptionMerchant hook failed: " + e); }
    try { hookShow(base, RVA.showDescAsync); } catch (e) { log("error", "ShowItemDescriptionAsync hook failed: " + e); }

    log("info", "probe armed. Hover an item / open the inspect window in-game.");
}

main();
