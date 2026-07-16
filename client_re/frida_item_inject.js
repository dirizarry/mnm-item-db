// frida_item_inject.js
// ---------------------------------------------------------------------------
// MQ-style item-description injection for Monsters and Memories.
//
// The il2cpp_* C API is name-obfuscated AND forwarded-by-number (251 stubs that
// decrypt only module names and dispatch via a numeric selector), so it's not a
// practical allocator source. Instead we use a MANAGED string allocator with a
// known RVA from methods_map.json:
//     System.String.FastAllocateString(int length)   mscorlib  RVA 0x2592700
// It allocates a blank String of `length` chars; we fill the UTF-16 buffer at
// +0x14 ourselves. Called ONLY from inside the GetDescription hook, which runs on
// the game's own (GC-attached) thread -- required for managed allocation.
//
// Pipeline (this build): Client.GetDescription RVA 0x48a220 returns System.String
// containing TMP rich text. We append our block and retval.replace() it; TMP +
// ContentSizeFitter reflows the window.
//
// MODES (start safe):
//   ALLOC_TEST=true  -> allocate a test string, read it back, log OK/FAIL. No UI change.
//   INJECT=true      -> actually append a line to every item description.
// Run ALLOC_TEST first; once it logs "ALLOC OK", flip to INJECT.
// ---------------------------------------------------------------------------
"use strict";

const ALLOC_TEST = true;   // verify FastAllocateString works (no UI change)
const INJECT     = true;   // append our block to the tooltip (ALLOC verified OK)

const MODULE = "GameAssembly.dll";
const RVA = {
    getDescription: 0x48a220,   // Client.GetDescription -> System.String
    fastAlloc:      0x2592700,  // System.String.FastAllocateString(int) -> String
};

function log(level, msg) { send({ type: "log", level: level, message: String(msg) }); }

function moduleBase(name) {
    const m = Process.findModuleByName(name);
    return m ? m.base : null;
}

// System.String: klass@0, monitor@8, length(i32)@0x10, UTF-16 chars@0x14.
function readIl2CppString(p) {
    try {
        if (p === null || p.isNull() || p.readPointer().isNull()) return null;
        const len = p.add(0x10).readS32();
        if (len < 0 || len > 0x40000) return null;
        return len === 0 ? "" : p.add(0x14).readUtf16String(len);
    } catch (e) { return null; }
}

let fastAlloc = null;            // NativeFunction(length:int, methodInfo:pointer) -> String*
let testedOK = false;
let injectedOnce = false;

// Allocate a managed System.String holding `text`. MUST run on a GC-attached
// (game) thread. Returns a String* NativePointer, or null on failure.
function allocString(text) {
    if (fastAlloc === null) return null;
    const n = text.length;
    const s = fastAlloc(n, ptr(0));         // FastAllocateString(n); methodInfo usually unused
    if (s.isNull()) return null;
    // FastAllocateString sets length; set it again defensively, then fill chars.
    s.add(0x10).writeS32(n);
    s.add(0x14).writeUtf16String(text);     // writes n chars + null terminator
    return s;
}

function hookGetDescription(base) {
    Interceptor.attach(base.add(RVA.getDescription), {
        onLeave: function (retval) {
            // We're on the game thread here -> safe to allocate managed objects.
            if (ALLOC_TEST && !testedOK) {
                try {
                    const probe = "MNMDB✔";   // includes a non-ASCII char to prove UTF-16
                    const s = allocString(probe);
                    const back = readIl2CppString(s);
                    if (back === probe) {
                        testedOK = true;
                        log("info", "ALLOC OK -- FastAllocateString works (read back: '" + back + "')");
                    } else {
                        log("error", "ALLOC FAIL -- read back: " + JSON.stringify(back));
                    }
                } catch (e) {
                    log("error", "ALLOC EXCEPTION: " + e);
                }
            }

            if (INJECT) {
                try {
                    const orig = readIl2CppString(retval);
                    if (orig === null) return;
                    const block = orig +
                        "\n<color=#555555>──────</color>" +
                        "\n<b><color=#7FD3FF>MnM-DB</color></b> <color=#9BE39B>injection live</color>";
                    const s = allocString(block);
                    if (s !== null && !s.isNull()) {
                        retval.replace(s);
                        if (!injectedOnce) { injectedOnce = true; log("info", "INJECT live -- first tooltip rewritten"); }
                    }
                } catch (e) { log("error", "INJECT EXCEPTION: " + e); }
            }
        },
    });
    log("info", "hooked Client.GetDescription @ " + base.add(RVA.getDescription));
}

function main() {
    log("info", "item-inject starting (ALLOC_TEST=" + ALLOC_TEST + " INJECT=" + INJECT + ")");
    const base = moduleBase(MODULE);
    if (base === null) { log("error", MODULE + " not loaded"); return; }
    log("info", MODULE + " base = " + base);
    try {
        fastAlloc = new NativeFunction(base.add(RVA.fastAlloc), 'pointer', ['int', 'pointer']);
        log("info", "FastAllocateString resolved @ " + base.add(RVA.fastAlloc));
    } catch (e) { log("error", "FastAllocateString resolve failed: " + e); }
    try { hookGetDescription(base); } catch (e) { log("error", "hook failed: " + e); }
    log("info", "armed. Hover an item in-game.");
}

main();
