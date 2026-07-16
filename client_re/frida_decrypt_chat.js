/**
 * Multi-stage approach to decrypt network chat:
 * 1. Hook recv/recvfrom to capture encrypted data
 * 2. Hook zlib functions (CreateZStream, Flush) to catch decompressed data
 * 3. Track data flow from network to chat strings
 * 4. Hook obfuscated exports that might process chat
 */

"use strict";

const CONFIG = {
    logNetwork: true,
    logZlib: true,
    logObfuscated: false,  // Enable to spam-test all obfuscated exports
    maxBufferDump: 200,    // Max bytes to dump per buffer
};

let seenMessages = new Set();
let messageCount = 0;
let networkBuffers = new Map();  // Track recv buffers
let zlibStreams = new Map();      // Track zlib stream handles

function log(msg, level = "info") {
    send({ type: "log", level: level, message: msg });
    console.log(`[${level.toUpperCase()}] ${msg}`);
}

function emitChat(text, channel, source) {
    const key = text.substring(0, 100);
    if (seenMessages.has(key)) return;
    seenMessages.add(key);

    messageCount++;
    send({
        type: "chat",
        data: {
            text: text,
            channel: channel,
            source: source,
            timestamp: new Date().toISOString()
        }
    });

    console.log(`[${channel.toUpperCase()}] ${text.substring(0, 60)} (from ${source})`);
}

/**
 * Dump buffer as hex + ASCII for debugging.
 */
function dumpBuffer(buf, size, maxBytes = CONFIG.maxBufferDump) {
    if (size <= 0 || size > 100000) return "";

    const actualSize = Math.min(size, maxBytes);
    const data = buf.readByteArray(actualSize);
    const bytes = new Uint8Array(data);

    let hex = "";
    let ascii = "";

    for (let i = 0; i < bytes.length; i++) {
        const b = bytes[i];
        hex += b.toString(16).padStart(2, '0') + " ";
        ascii += (b >= 0x20 && b < 0x7F) ? String.fromCharCode(b) : ".";

        if ((i + 1) % 16 === 0 && i < bytes.length - 1) {
            hex += "\n";
            ascii += "\n";
        }
    }

    return `Hex:\n${hex}\n\nASCII:\n${ascii}`;
}

/**
 * Try to extract chat-like strings from buffer.
 */
function extractChatStrings(buf, size, source) {
    if (size <= 0 || size > 100000) return;

    try {
        const data = new Uint8Array(buf.readByteArray(size));

        // Look for ASCII strings (plaintext chat)
        let ascii = "";
        let asciiStart = -1;

        for (let i = 0; i < data.length; i++) {
            const b = data[i];

            if (b >= 0x20 && b < 0x7F) {
                if (asciiStart === -1) asciiStart = i;
                ascii += String.fromCharCode(b);
            } else {
                if (ascii.length >= 10) {
                    const channel = classifyChannel(ascii);
                    if (channel !== "unknown") {
                        emitChat(ascii, channel, source);
                    }
                }
                ascii = "";
                asciiStart = -1;
            }
        }

        // Look for UTF-16 LE strings
        if (data.length >= 20 && data.length % 2 === 0) {
            try {
                const text = String.fromCharCode(...new Uint16Array(data.buffer));
                const cleaned = text.replace(/[\x00-\x1f\x7f-\x9f]/g, " ").trim();

                if (cleaned.length >= 10) {
                    const channel = classifyChannel(cleaned);
                    if (channel !== "unknown") {
                        emitChat(cleaned, channel, source + " (UTF-16)");
                    }
                }
            } catch (e) {}
        }
    } catch (e) {
        log(`extractChatStrings error: ${e}`, "warn");
    }
}

/**
 * Classify message channel.
 */
function classifyChannel(text) {
    const lower = text.toLowerCase();

    if (/says? out of character,/i.test(text)) return "ooc";
    if (/tells? you,/i.test(text)) return "tell";
    if (/shouts?,/i.test(text)) return "shout";
    if (/auctions?,/i.test(text) || /\b(WTS|WTB)\b/i.test(text)) return "auction";
    if (/points? of .*damage|hits? .*for \d+|have slain/i.test(text)) return "combat";
    if (/You have entered|You receive|You gain/i.test(text)) return "system";
    if (/says?,/i.test(text)) return "say";

    return "unknown";
}

/**
 * Hook recv/recvfrom from ws2_32.dll.
 */
function hookNetworkRecv() {
    if (!CONFIG.logNetwork) return;

    const ws2 = Process.findModuleByName("ws2_32.dll");
    if (!ws2) {
        log("ws2_32.dll not found", "warn");
        return;
    }

    // Hook recv
    const recv = ws2.findExportByName("recv");
    if (recv) {
        Interceptor.attach(recv, {
            onEnter: function(args) {
                this.buf = args[1];
                this.len = args[2].toInt32();
            },
            onLeave: function(retval) {
                const size = retval.toInt32();
                if (size > 0 && size <= 65536) {
                    const bufferId = this.buf.toString();
                    networkBuffers.set(bufferId, {
                        ptr: this.buf,
                        size: size,
                        timestamp: Date.now()
                    });

                    log(`recv: ${size} bytes`, "debug");

                    // Try to extract chat directly
                    extractChatStrings(this.buf, size, "network/recv");

                    // Uncomment to dump raw network data:
                    // log(dumpBuffer(this.buf, size, 100), "debug");
                }
            }
        });
        log("Hooked recv", "info");
    }

    // Hook recvfrom
    const recvfrom = ws2.findExportByName("recvfrom");
    if (recvfrom) {
        Interceptor.attach(recvfrom, {
            onEnter: function(args) {
                this.buf = args[1];
            },
            onLeave: function(retval) {
                const size = retval.toInt32();
                if (size > 0 && size <= 65536) {
                    log(`recvfrom: ${size} bytes`, "debug");
                    extractChatStrings(this.buf, size, "network/recvfrom");
                }
            }
        });
        log("Hooked recvfrom", "info");
    }
}

/**
 * Hook zlib decompression functions from GameAssembly.dll.
 */
function hookZlib() {
    if (!CONFIG.logZlib) return;

    const ga = Process.findModuleByName("GameAssembly.dll");
    if (!ga) {
        log("GameAssembly.dll not found", "warn");
        return;
    }

    // Hook CreateZStream
    const createZ = ga.findExportByName("CreateZStream");
    if (createZ) {
        Interceptor.attach(createZ, {
            onEnter: function(args) {
                log(`CreateZStream called`, "debug");
            },
            onLeave: function(retval) {
                const handle = retval.toString();
                zlibStreams.set(handle, { created: Date.now() });
                log(`CreateZStream -> handle ${handle}`, "debug");
            }
        });
        log("Hooked CreateZStream", "info");
    }

    // Hook Flush - this might output decompressed data
    const flush = ga.findExportByName("Flush");
    if (flush) {
        Interceptor.attach(flush, {
            onEnter: function(args) {
                // Flush typically takes (stream, output_buffer, output_size)
                // Try different argument positions
                this.arg0 = args[0];
                this.arg1 = args[1];
                this.arg2 = args[2];

                log(`Flush called (arg0=${args[0]}, arg1=${args[1]}, arg2=${args[2]})`, "debug");
            },
            onLeave: function(retval) {
                // Try to read from potential output buffers
                if (this.arg1 && !this.arg1.isNull()) {
                    // arg1 might be output buffer
                    const size = this.arg2 ? this.arg2.toInt32() : 1024;
                    if (size > 0 && size < 100000) {
                        log(`Flush: checking arg1 as output (size ${size})`, "debug");
                        extractChatStrings(this.arg1, size, "zlib/flush");
                    }
                }

                log(`Flush -> ${retval}`, "debug");
            }
        });
        log("Hooked Flush", "info");
    }

    // Hook CloseZStream
    const closeZ = ga.findExportByName("CloseZStream");
    if (closeZ) {
        Interceptor.attach(closeZ, {
            onEnter: function(args) {
                const handle = args[0].toString();
                if (zlibStreams.has(handle)) {
                    zlibStreams.delete(handle);
                }
                log(`CloseZStream(${handle})`, "debug");
            }
        });
        log("Hooked CloseZStream", "info");
    }
}

/**
 * Hook memory allocation to catch when chat strings are created.
 */
function hookMemoryAllocation() {
    // Hook malloc/calloc/realloc to track allocations
    const msvcrt = Process.findModuleByName("msvcrt.dll") ||
                   Process.findModuleByName("ucrtbase.dll");

    if (!msvcrt) {
        log("C runtime not found", "warn");
        return;
    }

    const malloc = msvcrt.findExportByName("malloc");
    if (malloc) {
        // Only log large allocations that might be chat buffers
        Interceptor.attach(malloc, {
            onEnter: function(args) {
                const size = args[0].toInt32();
                if (size >= 100 && size <= 10000) {
                    this.size = size;
                    this.track = true;
                }
            },
            onLeave: function(retval) {
                if (this.track && !retval.isNull()) {
                    // Log allocation, but don't spam
                    // log(`malloc(${this.size}) -> ${retval}`, "debug");
                }
            }
        });
        log("Hooked malloc (tracking 100-10000 byte allocations)", "info");
    }
}

/**
 * Hook a selection of obfuscated exports to find chat handlers.
 */
function hookObfuscatedExports() {
    if (!CONFIG.logObfuscated) return;

    const ga = Process.findModuleByName("GameAssembly.dll");
    if (!ga) return;

    const exports = ga.enumerateExports();

    // Hook UI-related exports (most likely to process chat)
    const uiExports = exports.filter(e => {
        const n = e.name.toLowerCase();
        return n.indexOf("ui") >= 0 || n.indexOf("text") >= 0;
    });

    log(`Found ${uiExports.length} UI-related exports, hooking...`, "info");

    for (const exp of uiExports) {
        try {
            Interceptor.attach(exp.address, {
                onEnter: function(args) {
                    // Check each argument for potential strings
                    for (let i = 0; i < 4; i++) {
                        if (!args[i] || args[i].isNull()) continue;

                        try {
                            // Try reading as C string
                            const str = args[i].readCString(100);
                            if (str && str.length >= 10) {
                                const channel = classifyChannel(str);
                                if (channel !== "unknown") {
                                    log(`${exp.name}[arg${i}]: found chat string!`, "info");
                                    emitChat(str, channel, `obfuscated/${exp.name}`);
                                }
                            }
                        } catch (e) {}

                        try {
                            // Try reading as UTF-16
                            const str = args[i].readUtf16String(50);
                            if (str && str.length >= 10) {
                                const channel = classifyChannel(str);
                                if (channel !== "unknown") {
                                    log(`${exp.name}[arg${i}]: found UTF-16 chat string!`, "info");
                                    emitChat(str, channel, `obfuscated/${exp.name}`);
                                }
                            }
                        } catch (e) {}
                    }
                }
            });
        } catch (e) {
            // Skip if hook fails
        }
    }
}

/**
 * Hook memory writes to regions where chat is stored.
 */
function watchChatMemoryWrites() {
    // This is advanced - only enable if MemoryAccessMonitor is available
    if (typeof MemoryAccessMonitor === "undefined") {
        log("MemoryAccessMonitor not available", "warn");
        return;
    }

    // We'd need to know the specific regions from chat_capture.py
    // For now, skip this approach
    log("Memory write monitoring skipped (needs region list)", "info");
}

// RPC exports
rpc.exports = {
    getMessageCount: () => messageCount,
    enableObfuscatedHooks: () => {
        CONFIG.logObfuscated = true;
        hookObfuscatedExports();
        return "Enabled obfuscated export hooks";
    },
    disableObfuscatedHooks: () => {
        CONFIG.logObfuscated = false;
        return "Disabled obfuscated export hooks";
    },
    setLogLevel: (level) => {
        CONFIG.logNetwork = level.includes("network");
        CONFIG.logZlib = level.includes("zlib");
        CONFIG.logObfuscated = level.includes("obfuscated");
        return `Log levels set: ${level}`;
    }
};

// Main
log("========================================");
log("M&M Network Decryption & Chat Capture");
log("========================================");

hookNetworkRecv();
hookZlib();
hookMemoryAllocation();

// Uncomment to enable obfuscated export hooking (warning: spam)
// hookObfuscatedExports();

log("========================================");
log("Hooks installed. Send chat messages in game to test.");
log("Use script.exports to enable/disable different hook sets.");
log("========================================");
