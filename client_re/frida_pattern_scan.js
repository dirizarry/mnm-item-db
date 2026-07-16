/**
 * Pattern scanning approach (MacroQuest-style) to find chat functions.
 *
 * Instead of hooking exports, we search for assembly patterns that indicate
 * chat message processing (string comparisons, formatting, etc.)
 */

"use strict";

let seenMessages = new Set();
let messageCount = 0;
let foundFunctions = [];

function log(msg) {
    send({ type: "log", message: msg });
    console.log(msg);
}

function emitChat(text, source) {
    if (!text || text.length < 10 || text.length > 500) return;

    const key = text.substring(0, 100);
    if (seenMessages.has(key)) return;
    seenMessages.add(key);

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
    if (!/[a-zA-Z]{3,}/.test(text)) return false;
    if (text.indexOf("\\") >= 0) return false;
    if (/says?,|tells? you|auction|WTS|WTB|hits? |damage|shouts?/i.test(text)) return true;
    return false;
}

function classifyChannel(text) {
    const lower = text.toLowerCase();
    if (/out of character/i.test(text)) return "ooc";
    if (/tells? you/i.test(text)) return "tell";
    if (/shouts?/i.test(text)) return "shout";
    if (/auctions?|WTS|WTB/i.test(text)) return "auction";
    if (/damage|hits? |slain/i.test(text)) return "combat";
    if (/You have entered|You receive/i.test(text)) return "system";
    if (/says?,/i.test(text)) return "say";
    return "unknown";
}

/**
 * Scan GameAssembly for patterns that indicate chat message processing.
 *
 * Common patterns:
 * - String comparison (call to strcmp/wcsicmp)
 * - String formatting (sprintf patterns)
 * - Console/log output functions
 * - Functions that take 2+ string pointers as args
 */
function scanForChatPatterns() {
    const ga = Process.findModuleByName("GameAssembly.dll");
    if (!ga) {
        log("[-] GameAssembly.dll not found");
        return;
    }

    log(`[+] Scanning GameAssembly.dll at ${ga.base} (${ga.size} bytes)`);

    // Pattern 1: Look for references to chat-related strings in the binary
    // These strings might be embedded for debugging or error messages
    const chatStrings = [
        "says", "says,",
        "tells you",
        "shout", "shouts",
        "auction",
        "chat", "Chat", "CHAT",
        "message", "Message",
        "channel", "Channel"
    ];

    log("[*] Searching for embedded chat strings...");

    let stringRefs = [];
    for (const searchStr of chatStrings) {
        const pattern = Array.from(searchStr).map(c =>
            c.charCodeAt(0).toString(16).padStart(2, '0')
        ).join(' ') + ' 00';  // Null-terminated

        try {
            const results = Memory.scanSync(ga.base, ga.size, pattern);
            if (results.length > 0) {
                log(`[+] Found "${searchStr}" at ${results.length} location(s)`);
                stringRefs.push(...results.map(r => ({ str: searchStr, addr: r.address })));
            }
        } catch (e) {
            // Pattern not found or error
        }
    }

    // Pattern 2: Find functions that reference these strings
    // Look for LEA or MOV instructions that load these string addresses
    log("[*] Finding functions that reference these strings...");

    for (const ref of stringRefs.slice(0, 20)) {  // Limit to first 20 to avoid spam
        try {
            // Scan backwards from string ref to find function start
            // Function prologue: 48 89 5C 24 ?? (mov [rsp+??], rbx) or similar
            const searchStart = ref.addr.sub(0x1000);  // Search up to 4KB back

            // Look for common x64 function prologues
            const prologuePatterns = [
                "48 89 5C 24",  // mov [rsp+??], rbx
                "48 89 74 24",  // mov [rsp+??], rsi
                "55",           // push rbp
                "48 8B C4",     // mov rax, rsp
            ];

            for (const pattern of prologuePatterns) {
                try {
                    const prologues = Memory.scanSync(searchStart, 0x1000, pattern);
                    if (prologues.length > 0) {
                        const funcAddr = prologues[prologues.length - 1].address;  // Closest one

                        if (!foundFunctions.find(f => f.address.equals(funcAddr))) {
                            log(`[+] Potential chat function at ${funcAddr} (refs "${ref.str}")`);
                            foundFunctions.push({ address: funcAddr, refString: ref.str });
                        }
                    }
                } catch (e) {}
            }
        } catch (e) {}
    }

    // Pattern 3: Find UTF-16 "says," pattern and scan around it
    log("[*] Searching for UTF-16 chat patterns in memory...");

    const utf16Patterns = [
        "20 00 73 00 61 00 79 00 73 00 2c 00",  // " says," in UTF-16
        "74 00 65 00 6c 00 6c 00 73 00 20 00",  // "tells " in UTF-16
        "73 00 68 00 6f 00 75 00 74 00 73 00",  // "shouts" in UTF-16
    ];

    for (const pattern of utf16Patterns) {
        try {
            const results = Memory.scanSync(ga.base, Math.min(ga.size, 50000000), pattern);
            log(`[+] Found ${results.length} instances of UTF-16 pattern`);

            // These might be in the data section or string pool
            // Find code that accesses this memory
            if (results.length > 0 && results.length < 100) {
                for (const result of results.slice(0, 5)) {
                    log(`    UTF-16 string at ${result.address}`);
                }
            }
        } catch (e) {
            // Pattern not found
        }
    }

    return foundFunctions.length;
}

/**
 * Hook the functions we found via pattern scanning.
 */
function hookFoundFunctions() {
    if (foundFunctions.length === 0) {
        log("[!] No functions found to hook");
        return;
    }

    log(`[*] Hooking ${foundFunctions.length} potential chat functions...`);

    for (const func of foundFunctions) {
        try {
            Interceptor.attach(func.address, {
                onEnter: function(args) {
                    // Check first 8 arguments for strings
                    for (let i = 0; i < 8; i++) {
                        if (!args[i] || args[i].isNull()) continue;

                        // Try ASCII
                        try {
                            const str = args[i].readCString(500);
                            if (str && str.length >= 10) {
                                emitChat(str, `pattern_func_${func.address}[arg${i}]`);
                            }
                        } catch (e) {}

                        // Try UTF-16
                        try {
                            const str = args[i].readUtf16String(250);
                            if (str && str.length >= 10) {
                                emitChat(str, `pattern_func_${func.address}[arg${i}]`);
                            }
                        } catch (e) {}
                    }
                }
            });
            log(`[+] Hooked function at ${func.address} (refs "${func.refString}")`);
        } catch (e) {
            log(`[-] Failed to hook ${func.address}: ${e}`);
        }
    }
}

// RPC exports
rpc.exports = {
    getMessageCount: () => messageCount,
    getFunctionCount: () => foundFunctions.length,
    rescan: () => {
        foundFunctions = [];
        const count = scanForChatPatterns();
        hookFoundFunctions();
        return count;
    }
};

// Main
log("========================================");
log("M&M Chat Capture - Pattern Scanning (MacroQuest-style)");
log("========================================");

const funcCount = scanForChatPatterns();

if (funcCount > 0) {
    hookFoundFunctions();
    log("========================================");
    log(`[+] Hooked ${funcCount} potential chat functions`);
    log("[+] Send chat messages in-game to test");
    log("========================================");
} else {
    log("========================================");
    log("[!] No chat functions found via pattern scanning");
    log("[*] The game may use different string storage");
    log("========================================");
}
