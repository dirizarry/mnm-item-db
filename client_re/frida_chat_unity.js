/**
 * Frida agent that hooks Unity/IL2CPP string functions to capture
 * chat text after decryption, as it's being processed for display.
 */

"use strict";

var seenMessages = {};
var messageCount = 0;

function emitChat(text, channel) {
    if (!text || text.length < 5) return;

    // Clean up the text
    text = text.trim();
    if (text.length < 5) return;

    var key = text.substring(0, 100);
    if (seenMessages[key]) return;
    seenMessages[key] = true;

    messageCount++;
    send({
        type: "chat",
        data: {
            text: text,
            channel: channel || classifyChannel(text),
            timestamp: Date.now()
        }
    });

    console.log("[CHAT] " + text.substring(0, 70));
}

function classifyChannel(text) {
    var lower = text.toLowerCase();
    if (lower.indexOf(" hits ") >= 0 || lower.indexOf(" misses ") >= 0 ||
        lower.indexOf(" damage") >= 0 || lower.indexOf(" slain") >= 0 ||
        lower.indexOf(" bites ") >= 0 || lower.indexOf(" slashes ") >= 0) {
        return "combat";
    }
    if (lower.indexOf("wts ") === 0 || lower.indexOf("wtb ") === 0) {
        return "auction";
    }
    if (lower.indexOf(" says,") >= 0 || lower.indexOf(" say,") >= 0) {
        return "say";
    }
    if (lower.indexOf(" shouts,") >= 0) return "shout";
    if (lower.indexOf(" tells ") >= 0) return "tell";
    if (lower.indexOf("[ooc]") >= 0) return "ooc";
    return "unknown";
}

/**
 * Check if text looks like a chat message.
 */
function isChatLike(text) {
    if (!text || text.length < 5 || text.length > 500) return false;

    // Must have letters
    if (!/[a-zA-Z]{3,}/.test(text)) return false;

    // Skip paths, URLs, code
    if (text.indexOf("\\") >= 0) return false;
    if (text.indexOf("://") >= 0) return false;
    if (text.indexOf("{") >= 0) return false;
    if (text.indexOf("<") >= 0 && text.indexOf(">") >= 0) return false;

    // Skip hex strings
    if (/^[0-9a-fA-F\-]+$/.test(text)) return false;

    // Chat patterns
    if (text.indexOf(" says,") >= 0) return true;
    if (text.indexOf(" hits ") >= 0) return true;
    if (text.indexOf(" misses ") >= 0) return true;
    if (text.indexOf(" damage") >= 0) return true;
    if (text.indexOf(" for ") >= 0 && text.indexOf(" points") >= 0) return true;
    if (text.indexOf(" slashes ") >= 0) return true;
    if (text.indexOf(" bites ") >= 0) return true;
    if (/^[A-Z][a-z]+ /.test(text)) return true;  // Starts with name

    return false;
}

/**
 * Hook GameAssembly.dll string creation functions.
 */
function hookGameAssembly() {
    var ga = Process.findModuleByName("GameAssembly.dll");
    if (!ga) {
        console.log("[-] GameAssembly.dll not found");
        return;
    }
    console.log("[+] GameAssembly.dll at " + ga.base + " size " + ga.size);

    // Scan for IL2CPP string patterns in memory
    // When a string is created, we can intercept it

    // Try to find il2cpp_string_new or similar
    var exports = ga.enumerateExports();
    console.log("[DEBUG] GameAssembly has " + exports.length + " exports");

    // List some exports for debugging
    exports.slice(0, 10).forEach(function(exp) {
        console.log("  Export: " + exp.name);
    });
}

/**
 * Hook UnityPlayer.dll for text rendering.
 */
function hookUnityPlayer() {
    var unity = Process.findModuleByName("UnityPlayer.dll");
    if (!unity) {
        console.log("[-] UnityPlayer.dll not found");
        return;
    }
    console.log("[+] UnityPlayer.dll at " + unity.base);
}

/**
 * Monitor memory writes to chat buffer regions.
 * We know chat is stored around certain memory regions from our scanning.
 */
function monitorChatBuffers() {
    console.log("[+] Setting up periodic chat buffer check...");

    var ga = Process.findModuleByName("GameAssembly.dll");
    if (!ga) return;

    // We'll scan for UTF-16 strings that look like chat
    var lastStrings = {};

    setInterval(function() {
        try {
            // Scan readable memory for new chat strings
            var found = 0;
            Process.enumerateRanges("r--").forEach(function(range) {
                if (range.size > 50000000) return; // Skip huge regions
                if (range.size < 1000) return;

                // Only scan private memory (heap)
                if (range.protection.indexOf("w") < 0) return;

                try {
                    // Look for chat patterns
                    var patterns = [
                        "20 00 73 00 61 00 79 00 73 00 2c 00", // " says," UTF-16
                        "20 00 68 00 69 00 74 00 73 00 20 00", // " hits " UTF-16
                        "20 00 66 00 6f 00 72 00 20 00",       // " for " UTF-16
                        "64 00 61 00 6d 00 61 00 67 00 65 00", // "damage" UTF-16
                    ];

                    patterns.forEach(function(pattern) {
                        if (found > 5) return; // Limit per scan

                        Memory.scan(range.base, range.size, pattern, {
                            onMatch: function(address, size) {
                                if (found > 5) return;

                                // Read surrounding text
                                try {
                                    // Go back to find string start
                                    var start = address.sub(100);
                                    var text = start.readUtf16String(200);
                                    if (text && isChatLike(text)) {
                                        var key = address.toString();
                                        if (!lastStrings[key]) {
                                            lastStrings[key] = Date.now();
                                            emitChat(text, classifyChannel(text));
                                            found++;
                                        }
                                    }
                                } catch (e) {}
                            },
                            onComplete: function() {}
                        });
                    });
                } catch (e) {}
            });
        } catch (e) {
            console.log("[!] Scan error: " + e);
        }
    }, 1000); // Check every second
}

// RPC exports
rpc.exports = {
    getMessageCount: function() {
        return messageCount;
    }
};

// Main
console.log("==========================================");
console.log("M&M Unity Chat Capture");
console.log("==========================================");

hookGameAssembly();
hookUnityPlayer();
monitorChatBuffers();

console.log("[+] Monitoring for chat messages...");
