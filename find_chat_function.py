#!/usr/bin/env python3
"""Systematically test GameAssembly exports to find chat processing function."""

import sys
import time
import json
from pathlib import Path
from datetime import datetime

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

# This script will be generated per-export
HOOK_TEMPLATE = """
"use strict";

const TARGET_EXPORT = "{export_name}";
const TARGET_ADDRESS = ptr("{export_address}");

let callCount = 0;
let chatFound = false;

function isChatLike(text) {{
    if (!text || text.length < 10 || text.length > 500) return false;

    // Must have letters
    if (!/[a-zA-Z]{{3,}}/.test(text)) return false;

    // Chat patterns
    if (/says?,|tells? you|auction|WTS|WTB|hits? |damage|You have|shouts?/.test(text)) {{
        return true;
    }}

    return false;
}}

function checkBuffer(buf, maxLen = 500) {{
    if (!buf || buf.isNull()) return null;

    try {{
        // Try reading as C string
        const str = buf.readCString(maxLen);
        if (str && isChatLike(str)) {{
            return {{ type: "ascii", text: str }};
        }}
    }} catch (e) {{}}

    try {{
        // Try reading as UTF-16
        const str = buf.readUtf16String(maxLen / 2);
        if (str && isChatLike(str)) {{
            return {{ type: "utf16", text: str }};
        }}
    }} catch (e) {{}}

    return null;
}}

// Hook the target function
Interceptor.attach(TARGET_ADDRESS, {{
    onEnter: function(args) {{
        callCount++;
        this.args = [];

        // Check first 8 arguments for chat strings
        for (let i = 0; i < 8; i++) {{
            const result = checkBuffer(args[i]);
            if (result) {{
                chatFound = true;
                send({{
                    type: "chat_found",
                    export: TARGET_EXPORT,
                    location: "arg" + i,
                    encoding: result.type,
                    text: result.text,
                    callCount: callCount
                }});
            }}
            this.args.push(args[i]);
        }}
    }},
    onLeave: function(retval) {{
        // Check return value
        const result = checkBuffer(retval);
        if (result) {{
            chatFound = true;
            send({{
                type: "chat_found",
                export: TARGET_EXPORT,
                location: "return",
                encoding: result.type,
                text: result.text,
                callCount: callCount
            }});
        }}
    }}
}});

rpc.exports = {{
    getStats: () => ({{ calls: callCount, chatFound: chatFound }})
}};

send({{ type: "ready", export: TARGET_EXPORT }});
console.log("Hooked " + TARGET_EXPORT + " at " + TARGET_ADDRESS);
"""

def test_export(session, export_name, export_address, duration=10):
    """Test a single export for chat processing."""

    # Generate script for this export
    script_code = HOOK_TEMPLATE.format(
        export_name=export_name,
        export_address=export_address
    )

    script = session.create_script(script_code)

    results = {
        "export": export_name,
        "address": export_address,
        "chat_found": False,
        "messages": [],
        "calls": 0,
        "error": None
    }

    def on_message(message, data):
        if message["type"] == "send":
            payload = message["payload"]
            msg_type = payload.get("type")

            if msg_type == "chat_found":
                results["chat_found"] = True
                results["messages"].append({
                    "text": payload["text"],
                    "location": payload["location"],
                    "encoding": payload["encoding"],
                    "call": payload["callCount"]
                })
                print(f"  [+] CHAT FOUND in {payload['location']} ({payload['encoding']}): {payload['text'][:60]}")

            elif msg_type == "ready":
                print(f"  Testing {export_name}... (waiting {duration}s for calls)")

        elif message["type"] == "error":
            results["error"] = str(message)
            print(f"  [-] Error: {message}")

    script.on("message", on_message)

    try:
        script.load()
        time.sleep(duration)

        # Get final stats
        try:
            stats = script.exports_sync.get_stats()
            results["calls"] = stats["calls"]
            if stats["chatFound"]:
                results["chat_found"] = True
        except:
            pass

        script.unload()

    except Exception as e:
        results["error"] = str(e)
        print(f"  [-] Failed to test: {e}")

    return results

def main():
    # Check if game is running
    device = frida.get_local_device()

    pid = None
    for proc in device.enumerate_processes():
        if proc.name.lower() == "mnm.exe":
            pid = proc.pid
            print(f"Found {proc.name} (PID {pid})")
            break

    if not pid:
        print("\n[!] ERROR: mnm.exe not found!")
        print("Please start the game and try again.")
        return 1

    print("Attaching to game...")
    session = device.attach(pid)

    # Get list of GameAssembly exports
    print("Enumerating GameAssembly.dll exports...")

    list_script = session.create_script("""
        const ga = Process.findModuleByName("GameAssembly.dll");
        const exports = ga.enumerateExports();

        // Filter out standard Windows exports
        const interesting = exports.filter(e => {
            return !e.name.startsWith("Dll") &&
                   e.name !== "CloseNLSocket" &&
                   e.name !== "CreateNLSocket" &&
                   e.name !== "CloseZStream" &&
                   e.name !== "CreateZStream" &&
                   e.name !== "Flush";
        });

        send({ type: "exports", data: interesting.map(e => ({
            name: e.name,
            address: e.address.toString()
        }))});
    """)

    exports = []

    def on_list_message(message, data):
        if message["type"] == "send" and message["payload"]["type"] == "exports":
            exports.extend(message["payload"]["data"])

    list_script.on("message", on_list_message)
    list_script.load()
    time.sleep(1)
    list_script.unload()

    print(f"Found {len(exports)} interesting exports to test\n")

    # Test each export
    print("="*70)
    print("Starting systematic export testing...")
    print("ACTION: In game, send chat messages every few seconds")
    print("        (say, shout, tell, auction, combat, etc.)")
    print("="*70)
    print()

    results_file = Path("data/client/export_test_results.json")
    results_file.parent.mkdir(parents=True, exist_ok=True)

    all_results = []
    chat_functions = []

    for i, export in enumerate(exports, 1):
        print(f"\n[{i}/{len(exports)}] Testing: {export['name']}")

        result = test_export(session, export["name"], export["address"], duration=8)
        all_results.append(result)

        if result["chat_found"]:
            chat_functions.append(result)
            print(f"  [***] FOUND CHAT FUNCTION! ({len(result['messages'])} messages, {result['calls']} calls)")
        elif result["calls"] > 0:
            print(f"  Called {result['calls']} times (no chat detected)")
        else:
            print(f"  Not called during test")

        # Save intermediate results
        with results_file.open("w") as f:
            json.dump({
                "timestamp": datetime.now().isoformat(),
                "tested": i,
                "total": len(exports),
                "chat_functions_found": len(chat_functions),
                "all_results": all_results
            }, f, indent=2)

        # Stop early if we find promising functions
        if len(chat_functions) >= 3:
            print(f"\n[+] Found {len(chat_functions)} chat functions. Stopping early.")
            break

    session.detach()

    # Final summary
    print("\n" + "="*70)
    print("=== FINAL RESULTS ===")
    print("="*70)

    if chat_functions:
        print(f"\n[+] Found {len(chat_functions)} function(s) that process chat:\n")

        for func in chat_functions:
            print(f"  * {func['export']} @ {func['address']}")
            print(f"    - Called {func['calls']} times")
            print(f"    - Captured {len(func['messages'])} chat messages")

            # Show sample messages
            for msg in func['messages'][:3]:
                text = msg['text'][:60] + "..." if len(msg['text']) > 60 else msg['text']
                print(f"      [{msg['location']}] {text}")

            print()

        print("\nNext steps:")
        print("  1. Create a focused hook for these functions")
        print("  2. Build real-time chat capture using these hooks")
        print(f"  3. Check {results_file} for detailed results")

    else:
        print("\n[!] No chat functions found!")
        print("\nPossible reasons:")
        print("  1. Not enough chat activity during testing")
        print("  2. Chat is processed in a different module")
        print("  3. Need longer test duration per function")
        print("\nTry:")
        print("  - Run again with more active chatting")
        print("  - Check if UnityPlayer.dll processes chat")
        print(f"  - Review partial results in {results_file}")

    print(f"\nFull results saved to: {results_file}")

    return 0 if chat_functions else 1

if __name__ == "__main__":
    sys.exit(main())
