#!/usr/bin/env python3
"""Test pattern scanning approach (MacroQuest-style) for finding chat functions."""

import sys
import time
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_pattern_scan.js"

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
                print(f"            (from {source})")
                chat_messages.append(data)

            elif msg_type == "log":
                msg = payload.get("message", "")
                print(msg)

        elif message["type"] == "error":
            print(f"[ERROR] {message}")

    script.on("message", on_message)
    print("Loading pattern scanner...")
    script.load()

    print("\n" + "="*70)
    print("Pattern scanning complete!")
    print()
    print("ACTION: Send chat messages in-game to test the hooks:")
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
        func_count = script.exports_sync.get_function_count()
        print(f"\nFunctions found via pattern scanning: {func_count}")
        print(f"Chat messages captured: {msg_count}")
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

        print(f"\nMessages by source (which function):")
        for source, count in by_source.most_common():
            print(f"  {source}: {count}")

        # Save successful pattern
        if chat_messages:
            output_file = Path("data/client/pattern_scan_success.txt")
            output_file.parent.mkdir(parents=True, exist_ok=True)

            with output_file.open("w") as f:
                f.write("Pattern scanning found chat functions!\n\n")
                f.write(f"Functions hooked: {func_count}\n")
                f.write(f"Messages captured: {len(chat_messages)}\n\n")

                f.write("Message sources (function addresses):\n")
                for source in set(m["source"] for m in chat_messages):
                    f.write(f"  {source}\n")

            print(f"\nSuccess! Results saved to: {output_file}")

        # Show samples
        print(f"\nSample messages:")
        for msg in chat_messages[:5]:
            text = msg["text"][:70] + "..." if len(msg["text"]) > 70 else msg["text"]
            print(f"  [{msg['channel']}] {text}")

    else:
        print("\n[!] No chat messages captured!")
        print("\nThis could mean:")
        print("  1. No chat activity during the test")
        print("  2. Pattern scanning found wrong functions")
        print("  3. Need more sophisticated patterns")

    session.detach()
    return 0 if chat_messages else 1

if __name__ == "__main__":
    sys.exit(main())
