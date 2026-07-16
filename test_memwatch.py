#!/usr/bin/env python3
"""Test memory watching for real-time chat capture."""

import sys
import time
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_chat_memwatch.js"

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

    chat_messages = []

    def on_message(message, data):
        if message["type"] == "send":
            payload = message["payload"]
            msg_type = payload.get("type")

            if msg_type == "chat":
                data = payload.get("data", {})
                text = data.get("text", "")
                channel = data.get("channel", "")
                addr = data.get("address", "")
                print(f"[{channel.upper():8s}] {text}")
                chat_messages.append(data)

            elif msg_type == "log":
                msg = payload.get("message", "")
                print(f"[INFO] {msg}")

        elif message["type"] == "error":
            print(f"[ERROR] {message}")

    script.on("message", on_message)
    print("Loading script...")
    script.load()

    print("\n" + "="*60)
    print("Memory watch active!")
    print("Send some chat messages in-game to test real-time capture.")
    print("Monitoring for 60 seconds...")
    print("="*60 + "\n")

    try:
        time.sleep(60)
    except KeyboardInterrupt:
        print("\nInterrupted")

    print("\n" + "="*60)
    print("=== Final Stats ===")
    try:
        msg_count = script.exports_sync.get_message_count()
        seen_count = script.exports_sync.get_seen_count()
        print(f"Total messages captured: {msg_count}")
        print(f"Unique messages: {seen_count}")
        print(f"Messages in this session: {len(chat_messages)}")
    except Exception as e:
        print(f"Could not get stats: {e}")

    # Show message breakdown by channel
    if chat_messages:
        from collections import Counter
        by_channel = Counter(m["channel"] for m in chat_messages)
        print("\nMessages by channel:")
        for channel, count in by_channel.most_common():
            print(f"  {channel}: {count}")

    session.detach()
    return 0

if __name__ == "__main__":
    sys.exit(main())
