/**
 * Hook Windows text rendering APIs to capture chat as it's displayed.
 * This is safer than hooking GameAssembly functions.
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

    // Skip UI labels and file paths
    if (text.indexOf("\\") >= 0) return false;
    if (text.indexOf("://") >= 0) return false;
    if (/^\d+$/.test(text)) return false;

    // Chat patterns
    if (/says?,|tells? you|auction|WTS|WTB|hits? |damage|You have|shouts?/i.test(text)) {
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
    if (/damage|hits? |have slain/i.test(text)) return "combat";
    if (/You have entered|You receive/i.test(text)) return "system";
    if (/says?,/i.test(text)) return "say";

    return "unknown";
}

/**
 * Hook GDI32 text rendering functions.
 */
function hookGDI32() {
    const gdi32 = Process.findModuleByName("gdi32.dll");
    if (!gdi32) {
        log("[-] gdi32.dll not found");
        return;
    }

    log(`[+] Found gdi32.dll at ${gdi32.base}`);

    // Hook TextOutW (Unicode)
    const textOutW = gdi32.findExportByName("TextOutW");
    if (textOutW) {
        Interceptor.attach(textOutW, {
            onEnter: function(args) {
                // TextOutW(hdc, x, y, lpString, c)
                const lpString = args[3];
                const length = args[4].toInt32();

                if (lpString && !lpString.isNull() && length > 0 && length < 1000) {
                    try {
                        const text = lpString.readUtf16String(length);
                        if (text) {
                            emitChat(text, "TextOutW");
                        }
                    } catch (e) {}
                }
            }
        });
        log("[+] Hooked TextOutW");
    }

    // Hook TextOutA (ASCII)
    const textOutA = gdi32.findExportByName("TextOutA");
    if (textOutA) {
        Interceptor.attach(textOutA, {
            onEnter: function(args) {
                const lpString = args[3];
                const length = args[4].toInt32();

                if (lpString && !lpString.isNull() && length > 0 && length < 1000) {
                    try {
                        const text = lpString.readCString(length);
                        if (text) {
                            emitChat(text, "TextOutA");
                        }
                    } catch (e) {}
                }
            }
        });
        log("[+] Hooked TextOutA");
    }

    // Hook ExtTextOutW
    const extTextOutW = gdi32.findExportByName("ExtTextOutW");
    if (extTextOutW) {
        Interceptor.attach(extTextOutW, {
            onEnter: function(args) {
                // ExtTextOutW(hdc, x, y, options, lprect, lpString, c, lpDx)
                const lpString = args[5];
                const length = args[6].toInt32();

                if (lpString && !lpString.isNull() && length > 0 && length < 1000) {
                    try {
                        const text = lpString.readUtf16String(length);
                        if (text) {
                            emitChat(text, "ExtTextOutW");
                        }
                    } catch (e) {}
                }
            }
        });
        log("[+] Hooked ExtTextOutW");
    }
}

/**
 * Hook User32 text rendering functions.
 */
function hookUser32() {
    const user32 = Process.findModuleByName("user32.dll");
    if (!user32) {
        log("[-] user32.dll not found");
        return;
    }

    log(`[+] Found user32.dll at ${user32.base}`);

    // Hook DrawTextW
    const drawTextW = user32.findExportByName("DrawTextW");
    if (drawTextW) {
        Interceptor.attach(drawTextW, {
            onEnter: function(args) {
                // DrawTextW(hdc, lpchText, cchText, lpRect, format)
                const lpchText = args[1];
                const cchText = args[2].toInt32();

                if (lpchText && !lpchText.isNull()) {
                    try {
                        const text = cchText > 0 && cchText < 1000
                            ? lpchText.readUtf16String(cchText)
                            : lpchText.readUtf16String();

                        if (text) {
                            emitChat(text, "DrawTextW");
                        }
                    } catch (e) {}
                }
            }
        });
        log("[+] Hooked DrawTextW");
    }

    // Hook DrawTextExW
    const drawTextExW = user32.findExportByName("DrawTextExW");
    if (drawTextExW) {
        Interceptor.attach(drawTextExW, {
            onEnter: function(args) {
                const lpchText = args[1];
                const cchText = args[2].toInt32();

                if (lpchText && !lpchText.isNull()) {
                    try {
                        const text = cchText > 0 && cchText < 1000
                            ? lpchText.readUtf16String(cchText)
                            : lpchText.readUtf16String();

                        if (text) {
                            emitChat(text, "DrawTextExW");
                        }
                    } catch (e) {}
                }
            }
        });
        log("[+] Hooked DrawTextExW");
    }
}

// RPC exports
rpc.exports = {
    getMessageCount: () => messageCount,
    getSeenCount: () => seenMessages.size
};

// Main
log("========================================");
log("M&M Chat Capture - Windows Text Rendering Hook");
log("========================================");

hookGDI32();
hookUser32();

log("========================================");
log("Hooks installed. Send chat messages in game.");
log("========================================");
