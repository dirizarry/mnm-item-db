/**
 * Frida script to intercept chat messages as they're added to the UI.
 *
 * Strategy: Hook IL2CPP string creation/manipulation functions and
 * filter for chat-like content.
 */

"use strict";

var seenMessages = {};
var messageQueue = [];

function log(msg) {
    send({ type: "log", level: "info", message: msg });
}

function emitChat(text, extra) {
    if (!text || text.length < 5 || text.length > 1000) return;

    // Skip duplicates
    var key = text.substring(0, 100);
    var now = Date.now();
    if (seenMessages[key] && (now - seenMessages[key]) < 5000) return;
    seenMessages[key] = now;

    send({
        type: "chat",
        data: {
            text: text,
            timestamp: now,
            extra: extra || null
        }
    });
}

function isChatMessage(text) {
    if (!text || text.length < 10 || text.length > 500) return false;

    // Must have letters
    if (!/[a-zA-Z]{3,}/.test(text)) return false;

    // Skip code/paths
    if (text.indexOf("\\") >= 0) return false;
    if (text.indexOf("://") >= 0) return false;
    if (text.indexOf("{") >= 0 && text.indexOf("}") >= 0) return false;

    // Chat patterns
    if (/ says,/.test(text)) return true;
    if (/ shouts,/.test(text)) return true;
    if (/ auctions,/.test(text)) return true;
    if (/out of character,/.test(text)) return true;
    if (/ tells you,/.test(text)) return true;
    if (/\bWTS\b/.test(text)) return true;
    if (/\bWTB\b/.test(text)) return true;
    if (/ hits .* for \d+/.test(text)) return true;
    if (/ points of damage/.test(text)) return true;
    if (/You have entered/.test(text)) return true;
    if (/You receive/.test(text)) return true;

    return false;
}

function readIl2CppString(ptr) {
    if (ptr.isNull()) return null;
    try {
        // IL2CPP string layout:
        // +0x00: Il2CppObject header (2 pointers = 16 bytes on x64)
        // +0x10: int32 length
        // +0x14: char16_t[] chars (UTF-16)
        var len = ptr.add(0x10).readS32();
        if (len <= 0 || len > 2000) return null;
        var chars = ptr.add(0x14).readUtf16String(len);
        return chars;
    } catch (e) {
        return null;
    }
}

function hookGameAssembly() {
    var ga = Process.findModuleByName("GameAssembly.dll");
    if (!ga) {
        log("GameAssembly.dll not found");
        return;
    }
    log("GameAssembly.dll at " + ga.base + " (size: " + ga.size + ")");

    // Scan for exported functions
    var exports = ga.enumerateExports();
    log("Found " + exports.length + " exports");

    // Look for string-related exports
    var stringFuncs = exports.filter(function(e) {
        return e.name.toLowerCase().indexOf("string") >= 0;
    });
    log("String-related exports: " + stringFuncs.length);

    stringFuncs.slice(0, 5).forEach(function(e) {
        log("  " + e.name + " @ " + e.address);
    });

    // Try to hook il2cpp_string_new_utf16
    var stringNew = exports.find(function(e) {
        return e.name === "il2cpp_string_new_utf16";
    });

    if (stringNew) {
        log("Hooking il2cpp_string_new_utf16 at " + stringNew.address);
        Interceptor.attach(stringNew.address, {
            onLeave: function(retval) {
                if (!retval.isNull()) {
                    var text = readIl2CppString(retval);
                    if (text && isChatMessage(text)) {
                        emitChat(text, { source: "string_new_utf16" });
                    }
                }
            }
        });
    }

    // Also try il2cpp_string_new
    var stringNewAscii = exports.find(function(e) {
        return e.name === "il2cpp_string_new";
    });

    if (stringNewAscii) {
        log("Hooking il2cpp_string_new at " + stringNewAscii.address);
        Interceptor.attach(stringNewAscii.address, {
            onEnter: function(args) {
                this.input = args[0].readCString();
            },
            onLeave: function(retval) {
                if (this.input && isChatMessage(this.input)) {
                    emitChat(this.input, { source: "string_new" });
                }
            }
        });
    }
}

// Main
log("===========================================");
log("M&M Chat Intercept - Real-time Capture");
log("===========================================");

try {
    hookGameAssembly();
    log("Hooks installed. Waiting for chat...");
} catch (e) {
    log("Error: " + e);
}
