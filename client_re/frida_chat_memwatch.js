/**
 * Real-time chat capture by watching memory regions where chat is stored.
 *
 * This avoids needing to hook specific functions (which are obfuscated).
 * Instead, we monitor the memory regions where chat_capture.py finds messages.
 */

"use strict";

const CONFIG = {
    // Chat message indicators (UTF-16 LE)
    indicators: [
        "20 00 73 00 61 00 79 00 73 00 2c 00",  // " says,"
        "20 00 68 00 69 00 74 00 73 00 20 00",  // " hits "
        "61 00 75 00 63 00 74 00 69 00 6f 00 6e 00 73 00 2c 00",  // "auctions,"
        "57 00 54 00 53 00",  // "WTS"
        "57 00 54 00 42 00",  // "WTB"
        "74 00 65 00 6c 00 6c 00 73 00 20 00 79 00 6f 00 75 00 2c 00",  // "tells you,"
        "70 00 6f 00 69 00 6e 00 74 00 73 00 20 00 6f 00 66 00 20 00 64 00 61 00 6d 00 61 00 67 00 65 00",  // "points of damage"
    ],
    scanInterval: 500,  // ms between scans
    maxRegionSize: 100_000_000,  // 100MB
    minRegionSize: 4096,
};

let seenMessages = new Set();
let messageCount = 0;
let activeRegions = [];

function log(msg) {
    send({ type: "log", message: msg });
    console.log(msg);
}

function emitChat(text, channel, address) {
    if (!text || text.length < 10) return;

    // Deduplicate
    const key = text.substring(0, 100);
    if (seenMessages.has(key)) return;
    seenMessages.add(key);

    messageCount++;
    send({
        type: "chat",
        data: {
            text: text,
            channel: channel,
            address: address.toString(),
            timestamp: new Date().toISOString()
        }
    });

    console.log(`[${channel.toUpperCase()}] ${text.substring(0, 70)}`);
}

/**
 * Extract UTF-16 LE string from memory at position.
 */
function extractUtf16String(data, offset, maxLen = 400) {
    const start = Math.max(0, offset - maxLen);
    const end = Math.min(data.byteLength, offset + maxLen);

    // Look for string boundaries (null-null terminator)
    let strStart = offset;
    while (strStart > start) {
        if (data[strStart - 2] === 0 && data[strStart - 1] === 0) break;
        strStart -= 2;
    }

    let strEnd = offset;
    while (strEnd < end - 1) {
        if (data[strEnd] === 0 && data[strEnd + 1] === 0) break;
        strEnd += 2;
    }

    if (strEnd - strStart < 20) return null;

    try {
        // Read UTF-16 LE string
        const bytes = data.slice(strStart, strEnd);
        const text = String.fromCharCode(...new Uint16Array(bytes.buffer, bytes.byteOffset, bytes.length / 2));

        // Clean up
        const cleaned = text.replace(/[\x00-\x1f\x7f-\x9f]/g, " ").trim();
        return cleaned.length > 10 ? cleaned : null;
    } catch (e) {
        return null;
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
    if (/points? of .*damage|hits? .*for \d+|have slain|begin casting/i.test(text)) return "combat";
    if (/You have entered|You receive|You gain|Experience!/i.test(text)) return "system";
    if (/leveled to \d+|joined the guild|left the guild/i.test(text)) return "guild";
    if (/says?,/i.test(text)) return "say";

    return "unknown";
}

/**
 * Scan a memory region for chat indicators.
 */
function scanRegion(base, size) {
    try {
        const data = new Uint8Array(Memory.readByteArray(base, Math.min(size, CONFIG.maxRegionSize)));

        // Search for each indicator pattern
        for (const pattern of CONFIG.indicators) {
            const patternBytes = pattern.split(" ").map(b => parseInt(b, 16));
            const patternArray = new Uint8Array(patternBytes);

            // Simple pattern search
            for (let i = 0; i <= data.length - patternArray.length; i++) {
                let match = true;
                for (let j = 0; j < patternArray.length; j++) {
                    if (data[i + j] !== patternArray[j]) {
                        match = false;
                        break;
                    }
                }

                if (match) {
                    const text = extractUtf16String(data, i);
                    if (text) {
                        const channel = classifyChannel(text);
                        const address = base.add(i);
                        emitChat(text, channel, address);
                    }
                }
            }
        }
    } catch (e) {
        // Region might not be readable, skip
    }
}

/**
 * Find private memory regions that might contain chat.
 */
function findChatRegions() {
    const regions = [];

    Process.enumerateRanges({
        protection: 'rw-',  // Read-write private memory
        coalesce: false
    }).forEach(range => {
        if (range.size >= CONFIG.minRegionSize && range.size <= CONFIG.maxRegionSize) {
            regions.push({
                base: range.base,
                size: range.size
            });
        }
    });

    log(`Found ${regions.length} candidate memory regions`);
    return regions;
}

/**
 * Periodic scan of memory regions.
 */
function startPeriodicScan() {
    // Find regions once at start
    activeRegions = findChatRegions();

    log(`Starting periodic scan (every ${CONFIG.scanInterval}ms)...`);
    log("Send some chat messages in game to test...");

    setInterval(() => {
        // Scan all active regions
        for (const region of activeRegions) {
            scanRegion(region.base, region.size);
        }
    }, CONFIG.scanInterval);
}

/**
 * Alternative: Use MemoryAccessMonitor to watch for writes.
 * This is more efficient but only works on supported platforms.
 */
function startMemoryMonitoring() {
    if (typeof MemoryAccessMonitor === "undefined") {
        log("MemoryAccessMonitor not available on this platform");
        return false;
    }

    try {
        activeRegions = findChatRegions();

        // Monitor a subset of regions (monitoring all might be too heavy)
        const monitoredRegions = activeRegions.slice(0, 50);

        log(`Monitoring ${monitoredRegions.length} regions for writes...`);

        const ranges = monitoredRegions.map(r => ({
            base: r.base,
            size: Math.min(r.size, 10_000_000)  // Limit to 10MB per region
        }));

        MemoryAccessMonitor.enable(ranges, {
            onAccess(details) {
                if (details.operation === 'write') {
                    // Scan the written region
                    scanRegion(details.address, 1024);
                }
            }
        });

        log("Memory write monitoring enabled");
        return true;
    } catch (e) {
        log(`Memory monitoring failed: ${e}`);
        return false;
    }
}

// RPC exports
rpc.exports = {
    getMessageCount: () => messageCount,
    getSeenCount: () => seenMessages.size,
    rescan: () => {
        activeRegions = findChatRegions();
        return activeRegions.length;
    }
};

// Main
log("========================================");
log("M&M Real-time Chat Capture (Memory Watch)");
log("========================================");

// Try memory monitoring first (more efficient)
const useMonitoring = false;  // Disabled for now - often causes issues

if (useMonitoring && startMemoryMonitoring()) {
    log("Using memory write monitoring mode");
} else {
    // Fall back to periodic scanning
    log("Using periodic scan mode");
    startPeriodicScan();
}

log("Ready. Monitoring for chat messages...");
