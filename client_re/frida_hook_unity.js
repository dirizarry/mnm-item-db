/**
 * Hook UnityPlayer.dll string functions to capture chat.
 * UnityPlayer is more stable to hook than obfuscated GameAssembly.
 */

"use strict";

let seenMessages = new Set();
let messageCount = 0;

function log(msg) {
    send({ type: "log", message: msg });
    console.log(msg);
}

function emitChat(text, source) {
    if (!text || text.length < 10 || text.length > 500) return;

    // Deduplicate
    const key = text.substring(0, 100);
    if (seenMessages.has(key)) return;
    seenMessages.add(key);

    // Check if it looks like chat
    if (!isChatLike(text)) return;

    messageCount++;
    const channel = classifyChannel(text);

    send({
        type: "chat",
        data: {
            text: text,
            channel: channel,
            source: source,
            timestamp: new Date().toISOString()
        }
    });

    console.log(`[${channel.toUpperCase()}] ${text.substring(0, 60)}`);
}

function isChatLike(text) {
    // Must have letters
    if (!/[a-zA-Z]{3,}/.test(text)) return false;

    // Skip paths and UI labels
    if (text.indexOf("\\") >= 0) return false;
    if (text.indexOf("://") >= 0) return false;
    if (/^(Assets|Resources|Prefabs|Sprites|Materials|Shaders)/.test(text)) return false;
    if (/\.png|\.jpg|\.mat|\.shader|\.prefab/.test(text)) return false;

    // Chat patterns
    if (/says?,|tells? you|auction|WTS|WTB|hits? |damage|You have|shouts?|slain|casting/i.test(text)) {
        return true;
    }

    return false;
}

function classifyChannel(text) {
    const lower = text.toLowerCase();

    if (/out of character/i.test(text)) return "ooc";
    if (/tells? you/i.test(text)) return "tell";
    if (/shouts?/i.test(text)) return "shout";
    if (/auctions?|WTS|WTB/i.test(text)) return "auction";
    if (/damage|hits? |have slain|casting/i.test(text)) return "combat";
    if (/You have entered|You receive/i.test(text)) return "system";
    if (/says?,/i.test(text)) return "say";

    return "unknown";
}

/**
 * Hook UnityPlayer.dll
 */
function hookUnityPlayer() {
    const unity = Process.findModuleByName("UnityPlayer.dll");
    if (!unity) {
        log("[-] UnityPlayer.dll not found");
        return;
    }

    log(`[+] Found UnityPlayer.dll at ${unity.base} (size: ${unity.size})`);

    // List some exports to see what's available
    const exports = unity.enumerateExports();
    log(`[+] UnityPlayer has ${exports.length} exports`);

    // Look for string-related exports
    const stringExports = exports.filter(e => {
        const n = e.name.toLowerCase();
        return n.indexOf("string") >= 0 || n.indexOf("text") >= 0 || n.indexOf("utf") >= 0;
    });

    if (stringExports.length > 0) {
        log(`[+] Found ${stringExports.length} string-related exports:`);
        stringExports.slice(0, 10).forEach(e => {
            log(`    - ${e.name}`);
        });
    }

    // Hook common string conversion functions if they exist
    const candidates = [
        "CreateStringFromUtf8",
        "CreateStringFromWide",
        "StringStorageToUtf8",
        "UnityStringToUTF8",
        "ConvertUTF16ToUTF8"
    ];

    let hooked = 0;
    for (const name of candidates) {
        const func = unity.findExportByName(name);
        if (func) {
            try {
                Interceptor.attach(func, {
                    onEnter: function(args) {
                        // Try to read string from various argument positions
                        for (let i = 0; i < 3; i++) {
                            if (!args[i] || args[i].isNull()) continue;

                            try {
                                const str = args[i].readUtf8String(500);
                                if (str && str.length >= 10) {
                                    emitChat(str, `${name}[arg${i}]`);
                                }
                            } catch (e) {}

                            try {
                                const str = args[i].readUtf16String(250);
                                if (str && str.length >= 10) {
                                    emitChat(str, `${name}[arg${i}]`);
                                }
                            } catch (e) {}
                        }
                    },
                    onLeave: function(retval) {
                        if (!retval || retval.isNull()) return;

                        try {
                            const str = retval.readUtf8String(500);
                            if (str && str.length >= 10) {
                                emitChat(str, `${name}[return]`);
                            }
                        } catch (e) {}
                    }
                });
                log(`[+] Hooked ${name}`);
                hooked++;
            } catch (e) {
                log(`[-] Failed to hook ${name}: ${e}`);
            }
        }
    }

    if (hooked === 0) {
        log("[-] No UnityPlayer string functions found to hook");
        log("[*] Trying generic approach: scanning exports for UTF-related functions");

        // Try hooking any UTF-related export
        const utfExports = exports.filter(e => /utf|string|text/i.test(e.name));

        for (const exp of utfExports.slice(0, 20)) {
            try {
                Interceptor.attach(exp.address, {
                    onEnter: function(args) {
                        for (let i = 0; i < 4; i++) {
                            if (!args[i] || args[i].isNull()) continue;

                            try {
                                const str = args[i].readUtf8String(200);
                                if (str && isChatLike(str)) {
                                    emitChat(str, `${exp.name}[arg${i}]`);
                                }
                            } catch (e) {}
                        }
                    }
                });
                hooked++;
            } catch (e) {}
        }

        if (hooked > 0) {
            log(`[+] Hooked ${hooked} generic UTF/string exports`);
        }
    }

    return hooked > 0;
}

// RPC exports
rpc.exports = {
    getMessageCount: () => messageCount,
    getSeenCount: () => seenMessages.size
};

// Main
log("========================================");
log("M&M Chat Capture - UnityPlayer Hook");
log("========================================");

const success = hookUnityPlayer();

if (success) {
    log("========================================");
    log("Hooks installed. Send chat messages in game.");
    log("========================================");
} else {
    log("========================================");
    log("[!] No suitable hooks found in UnityPlayer.dll");
    log("The game may use custom text rendering.");
    log("========================================");
}
