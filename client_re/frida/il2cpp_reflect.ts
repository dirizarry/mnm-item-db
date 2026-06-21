/**
 * Frida script using frida-il2cpp-bridge for runtime IL2CPP reflection.
 * Extracts ChatMessageEntry field offsets without needing decrypted metadata.
 *
 * Prerequisites:
 *   npm install frida-il2cpp-bridge
 *
 * Usage:
 *   frida -n mnm.exe -l _agent.js --no-pause
 *
 * This script uses runtime reflection to:
 * 1. Find ChatMessageEntry and related types
 * 2. Extract field offsets
 * 3. Output JSON for combat_struct.json integration
 */

import "frida-il2cpp-bridge";

const OUTPUT_PATH = "/tmp/mnm_il2cpp_offsets.json";

interface FieldInfo {
    name: string;
    offset: number;
    typeName: string;
    isStatic: boolean;
}

interface TypeInfo {
    name: string;
    namespace: string;
    fullName: string;
    fields: FieldInfo[];
    methods: string[];
    baseType: string | null;
}

function extractTypeInfo(klass: Il2Cpp.Class): TypeInfo {
    const fields: FieldInfo[] = [];
    const methods: string[] = [];

    // Extract fields
    klass.fields.forEach((field) => {
        fields.push({
            name: field.name,
            offset: field.offset,
            typeName: field.type.name,
            isStatic: field.isStatic
        });
    });

    // Extract method names
    klass.methods.forEach((method) => {
        methods.push(method.name);
    });

    return {
        name: klass.name,
        namespace: klass.namespace,
        fullName: `${klass.namespace}.${klass.name}`,
        fields: fields,
        methods: methods,
        baseType: klass.parent?.name || null
    };
}

function findChatTypes(): Map<string, TypeInfo> {
    const results = new Map<string, TypeInfo>();
    const targetTypes = [
        "ChatMessageEntry",
        "ChatMessageData",
        "ChatLibrary",
        "ChatMessageMudView",
        "PersistedMessageData",
        "MudChatHandler"
    ];

    console.log("[*] Searching for chat-related types...");

    Il2Cpp.domain.assemblies.forEach((assembly) => {
        assembly.image.classes.forEach((klass) => {
            // Check if this is a target type
            for (const target of targetTypes) {
                if (klass.name === target || klass.name.includes("Chat") || klass.name.includes("Message")) {
                    if (!results.has(klass.name)) {
                        try {
                            const info = extractTypeInfo(klass);
                            results.set(klass.name, info);
                            console.log(`[+] Found: ${info.fullName}`);
                        } catch (e) {
                            console.log(`[-] Error extracting ${klass.name}: ${e}`);
                        }
                    }
                }
            }
        });
    });

    return results;
}

function generateCombatStructConfig(types: Map<string, TypeInfo>): object {
    const config: any = {
        version: 2,
        generated: new Date().toISOString(),
        source: "frida-il2cpp-bridge",
        types: {}
    };

    // Extract specific offsets for combat_struct.json
    const entryType = types.get("ChatMessageEntry");
    if (entryType) {
        config.entry = {
            size: null,  // Would need sizeof() which isn't directly available
            fields: {}
        };

        for (const field of entryType.fields) {
            if (!field.isStatic) {
                config.entry.fields[field.name] = {
                    offset: field.offset,
                    type: field.typeName
                };

                // Map common field names to combat_struct.json keys
                if (field.name.toLowerCase().includes("text") || field.name.toLowerCase().includes("message")) {
                    config.entry.text_offset = field.offset;
                }
                if (field.name.toLowerCase().includes("channel")) {
                    config.entry.channel_offset = field.offset;
                    config.entry.channel_is_string = field.typeName.includes("String");
                }
                if (field.name.toLowerCase().includes("time") || field.name.toLowerCase().includes("stamp")) {
                    config.entry.timestamp_offset = field.offset;
                }
            }
        }
    }

    // Include all found types for reference
    types.forEach((info, name) => {
        config.types[name] = info;
    });

    return config;
}

function writeOutput(data: object, path: string): void {
    const json = JSON.stringify(data, null, 2);
    const file = new File(path, 'w');
    file.write(json);
    file.close();
    console.log(`[+] Wrote output to ${path}`);
}

function main(): void {
    console.log("=== IL2CPP Runtime Reflection ===");
    console.log(`[*] Process: ${Process.id}`);

    Il2Cpp.perform(() => {
        console.log(`[*] IL2CPP initialized, Unity version: ${Il2Cpp.unityVersion}`);

        // Find all chat-related types
        const chatTypes = findChatTypes();
        console.log(`\n[*] Found ${chatTypes.size} chat-related types`);

        // Generate config
        const config = generateCombatStructConfig(chatTypes);

        // Output results
        console.log("\n=== Extracted Offsets ===");
        console.log(JSON.stringify(config, null, 2));

        // Write to file
        writeOutput(config, OUTPUT_PATH);

        console.log("\n=== Reflection complete ===");
        console.log(`[*] Copy offsets from ${OUTPUT_PATH} to combat_struct.json`);
    });
}

// Run on script load
main();
