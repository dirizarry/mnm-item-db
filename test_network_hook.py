#!/usr/bin/env python3
"""Test network hooking for chat capture."""

import sys
import time
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_chat_network.js"

def main():
    device = frida.get_local_device()

    # Find mnm.exe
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

    script_code = SCRIPT_PATH.read_text(encoding="utf-8")
    script = session.create_script(script_code)

    def on_message(message, data):
        if message["type"] == "send":
            payload = message["payload"]
            msg_type = payload.get("type")

            if msg_type == "chat":
                data = payload.get("data", {})
                text = data.get("text", "")
                channel = data.get("channel", "")
                print(f"[{channel.upper()}] {text}")
            else:
                print(payload)

        elif message["type"] == "error":
            print(f"ERROR: {message}")

    script.on("message", on_message)
    print("Loading script...")
    script.load()

    print("\n" + "="*60)
    print("Network hooks active. Monitoring for 60 seconds...")
    print("Try sending chat messages in game or moving to trigger network traffic.")
    print("="*60 + "\n")

    try:
        time.sleep(60)
    except KeyboardInterrupt:
        print("\nInterrupted")

    print("\n=== Stats ===")
    try:
        count = script.exports_sync.get_message_count()
        print(f"Messages captured: {count}")
    except Exception as e:
        print(f"Could not get stats: {e}")

    session.detach()
    return 0

if __name__ == "__main__":
    sys.exit(main())
