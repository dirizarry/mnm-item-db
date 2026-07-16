#!/usr/bin/env python3
"""Test network decryption approach for real-time chat."""

import sys
import time
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_decrypt_chat.js"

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
        print("ERROR: mnm.exe not found. Start the game first.")
        return 1

    print("Attaching...")
    session = device.attach(pid)

    script_code = SCRIPT_PATH.read_text(encoding="utf-8")
    script = session.create_script(script_code)

    chat_messages = []
    log_counts = {"debug": 0, "info": 0, "warn": 0, "error": 0}

    def on_message(message, data):
        nonlocal chat_messages, log_counts

        if message["type"] == "send":
            payload = message["payload"]
            msg_type = payload.get("type")

            if msg_type == "chat":
                data = payload.get("data", {})
                text = data.get("text", "")
                channel = data.get("channel", "")
                source = data.get("source", "")
                print(f"\n[{channel.upper():8s}] {text}")
                print(f"            (source: {source})")
                chat_messages.append(data)

            elif msg_type == "log":
                level = payload.get("level", "info")
                msg = payload.get("message", "")
                log_counts[level] = log_counts.get(level, 0) + 1

                # Only print non-debug logs by default
                if level != "debug":
                    print(f"[{level.upper()}] {msg}")

        elif message["type"] == "error":
            print(f"[ERROR] {message}")

    script.on("message", on_message)
    print("Loading decryption hooks...")
    script.load()

    print("\n" + "="*70)
    print("Hooks active! Now testing for 60 seconds...")
    print()
    print("ACTION REQUIRED:")
    print("  1. Go in-game and move around to trigger network traffic")
    print("  2. Send some chat messages (say, shout, tell)")
    print("  3. Fight some mobs (combat messages)")
    print("  4. Check auction/guild chat if available")
    print()
    print("The script is watching for:")
    print("  - Raw network packets (recv/recvfrom)")
    print("  - Zlib decompression (Flush)")
    print("  - Memory allocations for chat buffers")
    print("="*70 + "\n")

    try:
        # Monitor for 60 seconds
        for remaining in range(60, 0, -10):
            time.sleep(10)
            print(f"\n[{remaining}s remaining] Messages captured so far: {len(chat_messages)}")

            # Optionally enable obfuscated hooks halfway through if nothing found
            if remaining == 30 and len(chat_messages) == 0:
                print("\n[INFO] No messages yet. Trying obfuscated export hooks...")
                print("[WARN] This may generate a lot of noise...")
                try:
                    script.exports_sync.enable_obfuscated_hooks()
                except Exception as e:
                    print(f"[WARN] Could not enable obfuscated hooks: {e}")

    except KeyboardInterrupt:
        print("\n\nInterrupted by user")

    print("\n" + "="*70)
    print("=== Final Results ===")
    print("="*70)

    try:
        msg_count = script.exports_sync.get_message_count()
        print(f"\nTotal messages captured: {msg_count}")
        print(f"Unique messages: {len(chat_messages)}")
    except Exception as e:
        print(f"Could not get stats: {e}")

    # Show log counts
    print(f"\nLog events:")
    for level, count in sorted(log_counts.items()):
        if count > 0:
            print(f"  {level}: {count}")

    # Show message breakdown
    if chat_messages:
        from collections import Counter
        by_channel = Counter(m["channel"] for m in chat_messages)
        by_source = Counter(m["source"] for m in chat_messages)

        print(f"\nMessages by channel:")
        for channel, count in by_channel.most_common():
            print(f"  {channel}: {count}")

        print(f"\nMessages by source (where we found them):")
        for source, count in by_source.most_common():
            print(f"  {source}: {count}")

        # Show sample messages
        print(f"\nSample messages:")
        for msg in chat_messages[:5]:
            text = msg["text"][:70] + "..." if len(msg["text"]) > 70 else msg["text"]
            print(f"  [{msg['channel']}] {text}")
            print(f"    (from: {msg['source']})")
    else:
        print("\n⚠ No chat messages found!")
        print("\nPossible reasons:")
        print("  1. No chat was sent during the test")
        print("  2. Chat data is encrypted in a way we're not catching")
        print("  3. Chat processing happens in obfuscated functions")
        print("\nNext steps:")
        print("  - Try again with more in-game chat activity")
        print("  - Enable obfuscated hooks: script.exports.enableObfuscatedHooks()")
        print("  - Compare with memory scanning (chat_capture.py) to verify chat exists")

    session.detach()
    return 0

if __name__ == "__main__":
    sys.exit(main())
