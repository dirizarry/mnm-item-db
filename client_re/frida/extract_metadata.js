/**
 * Frida script to extract decrypted IL2CPP metadata from game memory.
 *
 * Usage: frida -n mnm.exe -l extract_metadata.js --no-pause
 *
 * Searches for the decrypted global-metadata.dat header (magic 0xAF1BB1FA)
 * in process memory and dumps it to a file.
 */

'use strict';

const METADATA_MAGIC = 0xFAB11BAF;
const METADATA_MAGIC_BYTES = [0xAF, 0x1B, 0xB1, 0xFA];  // little-endian
const MIN_METADATA_SIZE = 1024 * 1024;  // 1MB minimum
const MAX_METADATA_SIZE = 50 * 1024 * 1024;  // 50MB maximum

function findDecryptedMetadata() {
    console.log("[*] Scanning process memory for decrypted metadata...");

    const results = [];
    const ranges = Process.enumerateRanges('r--');

    for (const range of ranges) {
        if (range.size < 384) continue;  // Too small for metadata header
        if (range.size > MAX_METADATA_SIZE * 2) continue;  // Too large, skip

        try {
            // Search for the magic bytes in this range
            const pattern = METADATA_MAGIC_BYTES.map(b => b.toString(16).padStart(2, '0')).join(' ');
            const matches = Memory.scanSync(range.base, range.size, pattern);

            for (const match of matches) {
                // Validate this looks like a real metadata header
                const headerPtr = match.address;

                // Read version (should be 29-39 for modern Unity)
                const version = headerPtr.add(4).readS32();
                if (version < 20 || version > 110) continue;

                // Read first few section offsets to validate structure
                const stringLiteralOffset = headerPtr.add(8).readS32();
                const stringLiteralSize = headerPtr.add(12).readS32();

                // Basic sanity: offsets should be positive and reasonable
                if (stringLiteralOffset < 384 || stringLiteralOffset > MAX_METADATA_SIZE) continue;
                if (stringLiteralSize < 0 || stringLiteralSize > MAX_METADATA_SIZE) continue;

                console.log(`[+] Found potential metadata at ${headerPtr}`);
                console.log(`    Version: ${version}`);
                console.log(`    StringLiteral offset: ${stringLiteralOffset}, size: ${stringLiteralSize}`);

                results.push({
                    address: headerPtr,
                    version: version,
                    stringLiteralOffset: stringLiteralOffset,
                    stringLiteralSize: stringLiteralSize,
                    rangeBase: range.base,
                    rangeSize: range.size
                });
            }
        } catch (e) {
            // Memory read error, skip this range
        }
    }

    return results;
}

function estimateMetadataSize(headerPtr) {
    // Read all section offsets to find the furthest extent
    let maxExtent = 384;  // Minimum header size

    // IL2CPP v29+ has 31 sections, each with (offset, size, count) = 12 bytes per section
    // Header: magic(4) + version(4) + sections(31*12) = 380 bytes
    for (let i = 0; i < 31; i++) {
        const baseOff = 8 + (i * 12);
        try {
            const offset = headerPtr.add(baseOff).readS32();
            const size = headerPtr.add(baseOff + 4).readS32();

            if (offset > 0 && size > 0 && offset + size > maxExtent) {
                maxExtent = offset + size;
            }
        } catch (e) {
            break;
        }
    }

    return maxExtent;
}

function dumpMetadata(headerPtr, size, outputPath) {
    console.log(`[*] Dumping ${size} bytes from ${headerPtr} to ${outputPath}...`);

    const data = headerPtr.readByteArray(size);
    if (!data) {
        console.log("[-] Failed to read metadata");
        return false;
    }

    const file = new File(outputPath, 'wb');
    file.write(data);
    file.close();

    console.log(`[+] Wrote ${size} bytes to ${outputPath}`);
    return true;
}

function main() {
    console.log("=== IL2CPP Metadata Extractor ===");
    console.log(`[*] Process: ${Process.id}`);
    console.log(`[*] Architecture: ${Process.arch}`);

    const candidates = findDecryptedMetadata();

    if (candidates.length === 0) {
        console.log("[-] No decrypted metadata found in memory.");
        console.log("    This may mean:");
        console.log("    1. Metadata is not yet loaded (game not fully started?)");
        console.log("    2. Metadata remains encrypted in memory (per-field decryption)");
        console.log("    3. Custom obfuscation prevents detection");

        // Try alternative: scan for type name strings that indicate loaded metadata
        console.log("\n[*] Trying alternative: scanning for type name strings...");
        scanForTypeNames();
        return;
    }

    console.log(`\n[+] Found ${candidates.length} potential metadata location(s)`);

    for (let i = 0; i < candidates.length; i++) {
        const cand = candidates[i];
        const size = estimateMetadataSize(cand.address);
        const outputPath = `/tmp/mnm_metadata_v${cand.version}_${i}.dat`;

        console.log(`\n[*] Candidate ${i + 1}:`);
        console.log(`    Address: ${cand.address}`);
        console.log(`    Estimated size: ${size} bytes`);

        if (size > MIN_METADATA_SIZE) {
            dumpMetadata(cand.address, size, outputPath);
        } else {
            console.log(`    Skipping: size too small (${size} < ${MIN_METADATA_SIZE})`);
        }
    }

    console.log("\n=== Extraction complete ===");
}

function scanForTypeNames() {
    // Search for known type names that would be in decrypted metadata
    const typeNames = [
        "ChatMessageEntry",
        "ChatMessageData",
        "ChatLibrary",
        "System.String"
    ];

    const ranges = Process.enumerateRanges('r--');
    const found = {};

    for (const typeName of typeNames) {
        const pattern = stringToPattern(typeName);
        let foundCount = 0;

        for (const range of ranges) {
            if (range.size > 100 * 1024 * 1024) continue;  // Skip huge ranges

            try {
                const matches = Memory.scanSync(range.base, range.size, pattern);
                foundCount += matches.length;

                if (matches.length > 0 && !found[typeName]) {
                    found[typeName] = {
                        firstAddress: matches[0].address,
                        count: matches.length
                    };
                }
            } catch (e) {}
        }

        if (foundCount > 0) {
            console.log(`[+] Found "${typeName}" ${foundCount} time(s), first at ${found[typeName].firstAddress}`);
        }
    }

    if (Object.keys(found).length > 0) {
        console.log("\n[*] Type name strings found - metadata is loaded (possibly field-by-field decrypted)");
        console.log("[*] Use frida-il2cpp-bridge for runtime reflection instead of memory dump");
    }
}

function stringToPattern(str) {
    return str.split('').map(c => c.charCodeAt(0).toString(16).padStart(2, '0')).join(' ');
}

// Export for external invocation
rpc.exports = {
    findMetadata: findDecryptedMetadata,
    dumpMetadata: function(addressHex, size, outputPath) {
        const addr = ptr(addressHex);
        return dumpMetadata(addr, size, outputPath);
    },
    scanTypeNames: scanForTypeNames
};

// Auto-run on load
main();
