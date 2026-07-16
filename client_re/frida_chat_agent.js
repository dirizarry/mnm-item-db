/**
 * Frida agent for real-time chat capture from M&M Unity/IL2CPP.
 *
 * Uses frida-il2cpp-bridge for runtime reflection without needing
 * decrypted global-metadata.dat.
 *
 * Usage from Python:
 *   frida -n mnm.exe -l frida_chat_agent.js
 */

"use strict";

// Configuration
const CONFIG = {
    // Known chat-related type name patterns to search for
    chatTypePatterns: [
        "ChatMessageEntry",
        "ChatMessageData",
        "ChatLibrary",
        "MudChatHandler",
        "ChatManager",
        "ChatSystem"
    ],
    // Method name patterns that likely handle incoming chat
    receiveMethodPatterns: [
        "AddMessage",
        "OnMessage",
        "HandleMessage",
        "ReceiveMessage",
        "ProcessMessage",
        "OnChatMessage",
        "DisplayMessage"
    ],
    // Field name patterns for extracting message content
    textFieldPatterns: ["text", "message", "content", "msg"],
    channelFieldPatterns: ["channel", "type", "kind"],
    senderFieldPatterns: ["sender", "from", "author", "name"],
    timestampFieldPatterns: ["time", "timestamp", "ts"],
    maxDiscoveryTime: 30000  // 30 seconds timeout for discovery
};

// Global state
let il2cppReady = false;
let discoveredTypes = [];
let hookedMethods = [];
let messageCount = 0;

/**
 * Send a chat message back to Python controller.
 */
function emitMessage(msg) {
    send({
        type: "chat",
        timestamp: new Date().toISOString(),
        data: msg
    });
}

/**
 * Send status/log message to Python.
 */
function log(level, msg) {
    send({
        type: "log",
        level: level,
        message: msg
    });
    console.log(`[${level}] ${msg}`);
}

/**
 * Try to extract string value from IL2CPP object field.
 */
function tryReadString(obj, fieldNames) {
    if (!obj) return null;

    for (const name of fieldNames) {
        try {
            const field = obj.class.field(name);
            if (field) {
                const value = obj.field(name).value;
                if (value && value.content) {
                    return value.content;
                } else if (typeof value === "string") {
                    return value;
                }
            }
        } catch (e) {
            // Field doesn't exist, try next
        }
    }
    return null;
}

/**
 * Try to extract int/enum value from IL2CPP object field.
 */
function tryReadInt(obj, fieldNames) {
    if (!obj) return null;

    for (const name of fieldNames) {
        try {
            const field = obj.class.field(name);
            if (field) {
                const value = obj.field(name).value;
                if (typeof value === "number") {
                    return value;
                }
            }
        } catch (e) {
            // Field doesn't exist, try next
        }
    }
    return null;
}

/**
 * Extract chat message fields from an IL2CPP object.
 */
function extractMessageData(obj) {
    const text = tryReadString(obj, CONFIG.textFieldPatterns);
    const channel = tryReadInt(obj, CONFIG.channelFieldPatterns);
    const sender = tryReadString(obj, CONFIG.senderFieldPatterns);

    return {
        text: text,
        channel: channel,
        sender: sender,
        className: obj.class.name,
        raw: text || "[unreadable]"
    };
}

/**
 * Hook a method to intercept chat messages.
 */
function hookChatMethod(method, typeName) {
    try {
        const originalImpl = method.implementation;
        method.implementation = function(...args) {
            try {
                // Log the method call
                messageCount++;

                // Try to extract message data from arguments
                for (const arg of args) {
                    if (arg && arg.class) {
                        // This is an IL2CPP object
                        const msgData = extractMessageData(arg);
                        if (msgData.text) {
                            emitMessage(msgData);
                        }
                    }
                }

                // Also try to get return value for getter methods
                const result = originalImpl.call(this, ...args);

                if (result && result.class) {
                    const msgData = extractMessageData(result);
                    if (msgData.text) {
                        emitMessage(msgData);
                    }
                }

                return result;
            } catch (e) {
                log("error", `Hook error in ${typeName}.${method.name}: ${e}`);
                return originalImpl.call(this, ...args);
            }
        };

        hookedMethods.push(`${typeName}.${method.name}`);
        log("info", `Hooked: ${typeName}.${method.name}`);
        return true;
    } catch (e) {
        log("warn", `Failed to hook ${typeName}.${method.name}: ${e}`);
        return false;
    }
}

/**
 * Discover and hook chat-related classes.
 */
function discoverAndHook() {
    log("info", "Starting IL2CPP chat class discovery...");

    try {
        const domain = Il2Cpp.domain;
        const assemblies = domain.assemblies;

        log("info", `Found ${assemblies.length} assemblies`);

        for (const assembly of assemblies) {
            const image = assembly.image;
            const classes = image.classes;

            for (const klass of classes) {
                const className = klass.name;

                // Check if this is a chat-related class
                const isChat = CONFIG.chatTypePatterns.some(pattern =>
                    className.toLowerCase().includes(pattern.toLowerCase())
                );

                if (isChat) {
                    log("info", `Found chat class: ${className}`);
                    discoveredTypes.push({
                        name: className,
                        assembly: assembly.name,
                        methods: []
                    });

                    // Look for message handling methods
                    try {
                        const methods = klass.methods;
                        for (const method of methods) {
                            const methodName = method.name;

                            // Check if this looks like a message handler
                            const isHandler = CONFIG.receiveMethodPatterns.some(pattern =>
                                methodName.toLowerCase().includes(pattern.toLowerCase())
                            );

                            if (isHandler) {
                                hookChatMethod(method, className);
                            }
                        }
                    } catch (e) {
                        log("warn", `Could not enumerate methods for ${className}: ${e}`);
                    }
                }
            }
        }

        log("info", `Discovery complete. Found ${discoveredTypes.length} chat types, hooked ${hookedMethods.length} methods`);

        // Send discovery results back to Python
        send({
            type: "discovery",
            types: discoveredTypes,
            hooks: hookedMethods
        });

    } catch (e) {
        log("error", `Discovery failed: ${e}`);
    }
}

/**
 * Alternative: Hook memory allocation for ChatMessageEntry.
 * Uses IL2CPP memory snapshot to find existing objects.
 */
function snapshotChatObjects() {
    log("info", "Capturing memory snapshot for chat objects...");

    try {
        const snapshot = Il2Cpp.memorySnapshot;
        let found = 0;

        for (const obj of snapshot.objects) {
            const className = obj.class.name;

            if (CONFIG.chatTypePatterns.some(p => className.includes(p))) {
                const msgData = extractMessageData(obj);
                if (msgData.text) {
                    emitMessage(msgData);
                    found++;
                }
            }
        }

        snapshot.free();
        log("info", `Snapshot captured ${found} chat messages`);

    } catch (e) {
        log("error", `Snapshot failed: ${e}`);
    }
}

/**
 * Main entry point - wait for IL2CPP to be ready.
 */
function main() {
    log("info", "Frida chat agent starting...");

    // Check if Il2Cpp is available (from frida-il2cpp-bridge)
    if (typeof Il2Cpp === "undefined") {
        log("error", "Il2Cpp not available - make sure frida-il2cpp-bridge is loaded");
        return;
    }

    Il2Cpp.perform(() => {
        il2cppReady = true;
        log("info", "IL2CPP runtime initialized");

        // Start discovery
        discoverAndHook();

        // Set up periodic snapshot for fallback capture
        setInterval(() => {
            if (hookedMethods.length === 0) {
                log("info", "No hooks active, using snapshot mode");
                snapshotChatObjects();
            }
        }, 5000);
    });
}

// RPC exports for Python control
rpc.exports = {
    // Check if agent is ready
    isReady: function() {
        return il2cppReady;
    },

    // Get discovered types
    getDiscoveredTypes: function() {
        return discoveredTypes;
    },

    // Get hooked methods
    getHookedMethods: function() {
        return hookedMethods;
    },

    // Get message count
    getMessageCount: function() {
        return messageCount;
    },

    // Force a snapshot capture
    captureSnapshot: function() {
        snapshotChatObjects();
        return messageCount;
    },

    // List all classes (for debugging)
    listClasses: function(filter) {
        const results = [];
        try {
            for (const assembly of Il2Cpp.domain.assemblies) {
                for (const klass of assembly.image.classes) {
                    if (!filter || klass.name.toLowerCase().includes(filter.toLowerCase())) {
                        results.push({
                            name: klass.name,
                            namespace: klass.namespace,
                            assembly: assembly.name
                        });
                    }
                }
            }
        } catch (e) {
            log("error", `listClasses failed: ${e}`);
        }
        return results;
    }
};

// Start the agent
main();
