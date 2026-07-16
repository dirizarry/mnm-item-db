/**
 * Simple Frida agent for M&M chat capture.
 *
 * Strategy: Hook lower-level Unity/IL2CPP string functions to catch
 * chat messages as they're processed, without needing full IL2CPP symbols.
 *
 * Usage:
 *   frida -n mnm.exe -l frida_chat_simple.js
 */

"use strict";

// Configuration
const PATTERNS = {
    // Combat message patterns (UTF-16 in memory)
    combat: [
        / hits /i,
        / misses /i,
        / damage/i,
        / heals /i,
        / slain /i,
        / died/i,
        /You have been /i
    ],
    // Auction patterns
    auction: [
        /^WTS /i,
        /^WTB /i,
        /selling/i,
        /buying/i,
        /for sale/i
    ],
    // OOC patterns
    ooc: [
        /^\[OOC\]/i,
        /^OOC:/i
    ]
};

// Global state
let messageCount = 0;
let seenMessages = new Set();
let gameAssembly = null;

/**
 * Send chat message to Python.
 */
function emitChat(text, channel) {
    if (!text || text.length < 2) return;
    if (seenMessages.has(text)) return;
    seenMessages.add(text);

    // Prevent memory leak
    if (seenMessages.size > 5000) {
        seenMessages.clear();
    }

    messageCount++;
    send({
        type: "chat",
        data: {
            text: text,
            channel: channel,
            timestamp: Date.now()
        }
    });
}

/**
 * Classify message channel from text content.
 */
function classifyChannel(text) {
    for (const p of PATTERNS.combat) {
        if (p.test(text)) return "combat";
    }
    for (const p of PATTERNS.auction) {
        if (p.test(text)) return "auction";
    }
    for (const p of PATTERNS.ooc) {
        if (p.test(text)) return "ooc";
    }
    if (text.startsWith("[Shout]")) return "shout";
    if (text.startsWith("[Say]")) return "say";
    if (text.startsWith("[Tell]")) return "tell";
    if (text.startsWith("[Guild]")) return "guild";
    return "unknown";
}

/**
 * Read UTF-16 string from memory address.
 */
function readUtf16(addr, maxLen) {
    if (addr.isNull()) return null;
    try {
        const str = addr.readUtf16String(maxLen || 500);
        return str;
    } catch (e) {
        return null;
    }
}

/**
 * Hook strategy 1: Hook GameAssembly.dll string functions.
 * Look for functions that handle chat strings.
 */
function hookStringFunctions() {
    const ga = Process.getModuleByName("GameAssembly.dll");
    if (!ga) {
        console.log("[!] GameAssembly.dll not found");
        return;
    }
    gameAssembly = ga;
    console.log(`[+] GameAssembly.dll at ${ga.base}`);

    // Scan for IL2CPP string creation patterns
    // il2cpp_string_new_utf16 typically creates strings from UTF-16 data
    const exports = ga.enumerateExports();
    console.log(`[+] Found ${exports.length} exports`);

    // Look for string-related exports
    for (const exp of exports) {
        const name = exp.name.toLowerCase();
        if (name.includes("string") ||
            name.includes("chat") ||
            name.includes("message")) {
            console.log(`[+] Interesting export: ${exp.name} @ ${exp.address}`);
        }
    }
}

/**
 * Hook strategy 2: Hook Unity text rendering.
 * UnityPlayer.dll functions that display text.
 */
function hookUnityText() {
    const unity = Process.getModuleByName("UnityPlayer.dll");
    if (!unity) {
        console.log("[!] UnityPlayer.dll not found");
        return;
    }
    console.log(`[+] UnityPlayer.dll at ${unity.base}`);
}

/**
 * Hook strategy 3: Memory polling for new strings.
 * Periodically scan known chat buffer regions.
 */
function setupMemoryPolling() {
    console.log("[+] Setting up memory polling...");

    // Polling interval (ms)
    const INTERVAL = 500;

    // Look for chat strings by scanning process memory
    setInterval(function() {
        try {
            scanForChatStrings();
        } catch (e) {
            // Ignore scan errors
        }
    }, INTERVAL);
}

/**
 * Scan memory for new chat message strings.
 * Uses pattern matching on UTF-16 encoded chat text.
 */
function scanForChatStrings() {
    if (!gameAssembly) return;

    // Chat indicator patterns to search for (UTF-16 bytes)
    const indicators = [
        // "[OOC]" prefix
        { pattern: "5b 00 4f 00 4f 00 43 00 5d 00", channel: "ooc" },
        // "[Shout]" prefix
        { pattern: "5b 00 53 00 68 00 6f 00 75 00 74 00 5d 00", channel: "shout" },
        // " hits " combat
        { pattern: "20 00 68 00 69 00 74 00 73 00 20 00", channel: "combat" },
        // " misses " combat
        { pattern: "20 00 6d 00 69 00 73 00 73 00 65 00 73 00 20 00", channel: "combat" }
    ];

    // Only scan specific ranges to avoid slowdown
    const ranges = Process.enumerateRanges({
        protection: "rw-",
        coalesce: true
    }).filter(r => r.size < 50000000);  // Skip huge regions

    for (const range of ranges.slice(0, 50)) {  // Limit to first 50 regions
        try {
            for (const ind of indicators) {
                const matches = Memory.scanSync(range.base, range.size, ind.pattern);
                for (const match of matches.slice(0, 5)) {  // Max 5 per indicator
                    // Read surrounding text
                    const textAddr = match.address.sub(100);
                    const chunk = Memory.readByteArray(textAddr, 300);
                    if (chunk) {
                        // Find string boundaries and extract
                        const text = extractUtf16String(chunk);
                        if (text && text.length > 5) {
                            emitChat(text, ind.channel);
                        }
                    }
                }
            }
        } catch (e) {
            // Ignore inaccessible regions
        }
    }
}

/**
 * Extract UTF-16 string from byte array.
 */
function extractUtf16String(bytes) {
    const arr = new Uint8Array(bytes);
    let start = 0;
    let end = arr.length;

    // Find start (look for non-zero word after null)
    for (let i = 0; i < arr.length - 2; i += 2) {
        if (arr[i] === 0 && arr[i + 1] === 0) {
            if (i + 2 < arr.length && (arr[i + 2] !== 0 || arr[i + 3] !== 0)) {
                start = i + 2;
                break;
            }
        }
    }

    // Find end (null terminator)
    for (let i = start; i < arr.length - 1; i += 2) {
        if (arr[i] === 0 && arr[i + 1] === 0) {
            end = i;
            break;
        }
    }

    if (end <= start) return null;

    try {
        const slice = bytes.slice(start, end);
        const decoder = new TextDecoder("utf-16le");
        return decoder.decode(slice);
    } catch (e) {
        return null;
    }
}

/**
 * Hook IL2CPP internal functions by pattern.
 * These are obfuscated but follow known patterns.
 */
function hookByPattern() {
    if (!gameAssembly) return;

    console.log("[+] Searching for IL2CPP patterns...");

    // Pattern: function that takes string pointer and processes it
    // MOV RCX, [something]; CALL [func]; typical for string operations
    const patternResults = Memory.scanSync(
        gameAssembly.base,
        Math.min(gameAssembly.size, 0x5000000),  // Limit scan size
        "48 8B ?? ?? ?? 00 00 48 8B ?? E8"  // Common x64 pattern
    );

    console.log(`[+] Found ${patternResults.length} pattern matches`);
}

// RPC exports
rpc.exports = {
    getMessageCount: function() {
        return messageCount;
    },

    getSeenCount: function() {
        return seenMessages.size;
    },

    clearSeen: function() {
        seenMessages.clear();
        return true;
    }
};

// Main initialization
console.log("======================================");
console.log("M&M Chat Capture Agent (Simple Mode)");
console.log("======================================");

hookStringFunctions();
hookUnityText();
hookByPattern();
setupMemoryPolling();

console.log("[+] Agent initialized. Listening for chat...");
