#!/usr/bin/env python3
"""Test Windows text rendering hooks for chat capture (safer approach)."""

import sys
import time
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_hook_text_render.js"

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
        print("\n[!] ERROR: mnm.exe not found!")
        print("Please start the game and try again.")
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
                source = data.get("source", "")
                print(f"\n[{channel.upper():8s}] {text}")
                print(f"            (via {source})")
                chat_messages.append(data)

            elif msg_type == "log":
                msg = payload.get("message", "")
                print(msg)

        elif message["type"] == "error":
            print(f"[ERROR] {message}")

    script.on("message", on_message)
    print("Loading hooks...")
    script.load()

    print("\n" + "="*70)
    print("Windows text rendering hooks active!")
    print()
    print("This hooks GDI32 and User32 text functions (safer than GameAssembly).")
    print()
    print("ACTION REQUIRED: Send chat messages in-game:")
    print("  - /say test message")
    print("  - /shout testing")
    print("  - Fight mobs for combat messages")
    print()
    print("Monitoring for 60 seconds...")
    print("="*70 + "\n")

    try:
        time.sleep(60)
    except KeyboardInterrupt:
        print("\n\nInterrupted by user")

    print("\n" + "="*70)
    print("=== Results ===")
    print("="*70)

    try:
        msg_count = script.exports_sync.get_message_count()
        seen_count = script.exports_sync.get_seen_count()
        print(f"\nTotal messages captured: {msg_count}")
        print(f"Unique messages: {seen_count}")
        print(f"Messages in this session: {len(chat_messages)}")
    except Exception as e:
        print(f"Could not get stats: {e}")

    # Show message breakdown
    if chat_messages:
        from collections import Counter
        by_channel = Counter(m["channel"] for m in chat_messages)
        by_source = Counter(m["source"] for m in chat_messages)

        print(f"\nMessages by channel:")
        for channel, count in by_channel.most_common():
            print(f"  {channel}: {count}")

        print(f"\nMessages by source (Windows API):")
        for source, count in by_source.most_common():
            print(f"  {source}: {count}")

        # Show samples
        print(f"\nSample messages:")
        for msg in chat_messages[:5]:
            text = msg["text"][:70] + "..." if len(msg["text"]) > 70 else msg["text"]
            print(f"  [{msg['channel']}] {text}")
    else:
        print("\n[!] No chat messages found!")
        print("\nThis could mean:")
        print("  1. The game uses a different rendering method (DirectX, OpenGL)")
        print("  2. Unity's text rendering bypasses standard Windows APIs")
        print("  3. Need to hook Unity-specific text rendering")

    session.detach()
    return 0

if __name__ == "__main__":
    sys.exit(main())
