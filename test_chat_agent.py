#!/usr/bin/env python3
"""Test frida_chat_agent.js to discover chat classes."""

import sys
import time
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed. Run: pip install frida frida-tools")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_chat_agent.js"

def main():
    device = frida.get_local_device()

    # Find mnm.exe (prefer main game over launcher)
    pid = None
    for proc in device.enumerate_processes():
        if proc.name.lower() == "mnm.exe":
            pid = proc.pid
            print(f"Found {proc.name} (PID {pid})")
            break

    if not pid:
        print("ERROR: mnm.exe not found")
        return 1

    print("Attaching...")
    session = device.attach(pid)

    # Load the agent script
    script_code = SCRIPT_PATH.read_text(encoding="utf-8")

    # Need to load frida-il2cpp-bridge first
    node_modules = Path(__file__).parent / "client_re" / "node_modules"
    bridge_path = node_modules / "frida-il2cpp-bridge" / "dist" / "index.js"

    if bridge_path.exists():
        print(f"Loading frida-il2cpp-bridge from {bridge_path}")
        bridge_code = bridge_path.read_text(encoding="utf-8")
        full_script = bridge_code + "\n\n" + script_code
    else:
        print(f"WARNING: frida-il2cpp-bridge not found at {bridge_path}")
        print("Run: cd client_re && npm install")
        full_script = script_code

    script = session.create_script(full_script)

    def on_message(message, data):
        if message["type"] == "send":
            payload = message["payload"]
            msg_type = payload.get("type")

            if msg_type == "log":
                level = payload.get("level", "info")
                msg = payload.get("message", "")
                print(f"[{level.upper()}] {msg}")

            elif msg_type == "discovery":
                types = payload.get("types", [])
                hooks = payload.get("hooks", [])
                print("\n=== DISCOVERY RESULTS ===")
                print(f"Found {len(types)} chat-related types:")
                for t in types:
                    print(f"  - {t['name']} (in {t['assembly']})")
                print(f"\nHooked {len(hooks)} methods:")
                for h in hooks:
                    print(f"  - {h}")

            elif msg_type == "chat":
                data = payload.get("data", {})
                text = data.get("text", "")
                sender = data.get("sender", "")
                channel = data.get("channel", "")
                print(f"\n[CHAT] {text}")
                if sender:
                    print(f"  Sender: {sender}")
                if channel:
                    print(f"  Channel: {channel}")

        elif message["type"] == "error":
            print(f"ERROR: {message}")

    script.on("message", on_message)
    print("Loading script...")
    script.load()

    print("\n" + "="*60)
    print("Agent loaded. Monitoring for 60 seconds...")
    print("Try sending some chat messages in the game.")
    print("="*60 + "\n")

    # Wait and monitor
    try:
        time.sleep(60)
    except KeyboardInterrupt:
        print("\nInterrupted by user")

    # Get final stats
    print("\n=== Final Stats ===")
    try:
        is_ready = script.exports_sync.is_ready()
        message_count = script.exports_sync.get_message_count()
        hooked = script.exports_sync.get_hooked_methods()

        print(f"Agent ready: {is_ready}")
        print(f"Messages captured: {message_count}")
        print(f"Hooked methods: {len(hooked)}")
    except Exception as e:
        print(f"Could not get stats: {e}")

    session.detach()
    return 0

if __name__ == "__main__":
    sys.exit(main())
