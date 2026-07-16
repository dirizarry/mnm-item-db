/**
 * Frida agent that hooks network receive functions to capture chat
 * messages as they arrive from the server.
 */

"use strict";

// Track seen messages
var seenMessages = {};
var messageCount = 0;

/**
 * Send chat message to Python controller.
 */
function emitChat(text, channel) {
    if (!text || text.length < 3) return;

    var key = text.substring(0, 80);
    if (seenMessages[key]) return;
    seenMessages[key] = true;

    messageCount++;
    send({
        type: "chat",
        data: {
            text: text,
            channel: channel || "network",
            timestamp: Date.now()
        }
    });

    console.log("[CHAT] [" + channel + "] " + text.substring(0, 60));
}

/**
 * Classify channel from text.
 */
function classifyChannel(text) {
    var lower = text.toLowerCase();
    if (lower.indexOf(" hits ") >= 0 || lower.indexOf(" misses ") >= 0 ||
        lower.indexOf(" damage") >= 0 || lower.indexOf(" slain") >= 0) {
        return "combat";
    }
    if (lower.indexOf("wts ") === 0 || lower.indexOf("wtb ") === 0) {
        return "auction";
    }
    if (lower.indexOf("[ooc]") >= 0) return "ooc";
    if (lower.indexOf("[shout]") >= 0) return "shout";
    if (lower.indexOf("[say]") >= 0) return "say";
    if (lower.indexOf("[tell]") >= 0) return "tell";
    if (lower.indexOf("[guild]") >= 0) return "guild";
    return "unknown";
}

/**
 * Extract ASCII strings from buffer.
 */
function extractAsciiStrings(buf, size) {
    var strings = [];
    var start = -1;

    for (var i = 0; i < size; i++) {
        var b = buf.add(i).readU8();

        // Printable ASCII
        if (b >= 0x20 && b < 0x7F) {
            if (start === -1) start = i;
        } else {
            // End of string
            if (start !== -1 && (i - start) >= 5) {
                try {
                    var str = buf.add(start).readUtf8String(i - start);
                    if (str && str.length >= 5) {
                        strings.push(str);
                    }
                } catch (e) {}
            }
            start = -1;
        }
    }

    return strings;
}

/**
 * Process received data.
 */
function processData(buf, size) {
    if (size < 5 || size > 65536) return;

    try {
        var strings = extractAsciiStrings(buf, size);

        for (var i = 0; i < strings.length; i++) {
            var text = strings[i];

            // Skip non-chat data
            if (text.match(/^[0-9a-f\-]+$/i)) continue;
            if (text.indexOf("://") >= 0) continue;

            var channel = classifyChannel(text);

            // Emit if looks like chat
            if (channel !== "unknown" ||
                (text.indexOf(":") >= 0 && text.length > 10) ||
                text.match(/^[A-Z][a-z]+ /)) {
                emitChat(text, channel);
            }
        }
    } catch (e) {
        // Ignore errors
    }
}

/**
 * Hook recv.
 */
function hookRecv() {
    // Debug: list loaded modules
    console.log("[DEBUG] Looking for ws2_32.dll...");
    var ws2 = Process.findModuleByName("ws2_32.dll");
    if (!ws2) {
        ws2 = Process.findModuleByName("WS2_32.dll");
    }
    if (!ws2) {
        ws2 = Process.findModuleByName("WS2_32.DLL");
    }

    if (ws2) {
        console.log("[DEBUG] Found ws2_32 at: " + ws2.base);
    } else {
        console.log("[DEBUG] ws2_32.dll not found, listing modules:");
        Process.enumerateModules().slice(0, 20).forEach(function(m) {
            if (m.name.toLowerCase().indexOf("ws2") >= 0 ||
                m.name.toLowerCase().indexOf("sock") >= 0 ||
                m.name.toLowerCase().indexOf("net") >= 0) {
                console.log("  " + m.name + " @ " + m.base);
            }
        });
        return;
    }

    console.log("[DEBUG] Module.findExportByName type: " + typeof Module.findExportByName);
    console.log("[DEBUG] Module.getExportByName type: " + typeof Module.getExportByName);

    var recv = null;
    if (typeof Module.findExportByName === "function") {
        recv = Module.findExportByName("ws2_32.dll", "recv");
    } else if (typeof Module.getExportByName === "function") {
        recv = Module.getExportByName("ws2_32.dll", "recv");
    } else {
        // Try getting it from the module directly
        console.log("[DEBUG] Trying ws2.findExportByName...");
        if (typeof ws2.findExportByName === "function") {
            recv = ws2.findExportByName("recv");
        } else if (typeof ws2.getExportByName === "function") {
            recv = ws2.getExportByName("recv");
        } else {
            console.log("[DEBUG] Available on ws2: " + Object.keys(ws2).join(", "));
        }
    }
    console.log("[DEBUG] recv export: " + recv);

    if (recv) {
        Interceptor.attach(recv, {
            onEnter: function(args) {
                this.buf = args[1];
            },
            onLeave: function(retval) {
                var size = retval.toInt32();
                if (size > 0) {
                    processData(this.buf, size);
                }
            }
        });
        console.log("[+] Hooked recv at " + recv);
    } else {
        console.log("[-] recv export not found");
    }
}

/**
 * Hook recvfrom.
 */
function hookRecvfrom() {
    var ws2 = Process.findModuleByName("ws2_32.dll");
    if (!ws2) {
        console.log("[-] ws2_32.dll not found for recvfrom");
        return;
    }

    var recvfrom = ws2.findExportByName("recvfrom");
    console.log("[DEBUG] recvfrom export: " + recvfrom);

    if (recvfrom) {
        Interceptor.attach(recvfrom, {
            onEnter: function(args) {
                this.buf = args[1];
            },
            onLeave: function(retval) {
                var size = retval.toInt32();
                if (size > 0) {
                    processData(this.buf, size);
                }
            }
        });
        console.log("[+] Hooked recvfrom at " + recvfrom);
    } else {
        console.log("[-] recvfrom export not found");
    }
}

// RPC exports
rpc.exports = {
    getMessageCount: function() {
        return messageCount;
    }
};

// Main
console.log("==========================================");
console.log("M&M Network Chat Capture");
console.log("==========================================");

try {
    hookRecv();
} catch (e) {
    console.log("Error hooking recv: " + e);
}

try {
    hookRecvfrom();
} catch (e) {
    console.log("Error hooking recvfrom: " + e);
}

console.log("[+] Ready. Waiting for network traffic...");
