#!/usr/bin/env python3
"""Real-time chat monitor using optimized memory scanning.

This is the ONLY approach that works since:
- IL2CPP exports are stripped (can't use frida-il2cpp-bridge)
- Network data is encrypted (can't hook recv)
- GameAssembly functions are obfuscated and crash when hooked
- Windows/Unity text rendering APIs aren't used
"""

import sys
import time
import json
from pathlib import Path
from datetime import datetime
from collections import deque

# Import from existing chat_capture module
from client_re.chat_capture import capture_chat, ChatMessage
from client_re.process_io import find_process

def main():
    print("="*70)
    print("M&M Live Chat Monitor (Memory Scanning)")
    print("="*70)
    print()

    # Check if game is running
    try:
        pid = find_process()
        print(f"Found mnm.exe (PID {pid})")
    except RuntimeError as e:
        print(f"[!] ERROR: {e}")
        print("Please start the game and try again.")
        return 1

    print()
    print("Starting real-time chat monitoring...")
    print("Press Ctrl+C to stop")
    print()
    print("="*70)
    print()

    seen_messages = set()  # Track by raw text to deduplicate
    message_buffer = deque(maxlen=100)  # Keep last 100 messages
    scan_count = 0
    last_message_time = time.time()

    # Output file for continuous logging
    output_file = Path("data/client/live_chat_log.jsonl")
    output_file.parent.mkdir(parents=True, exist_ok=True)

    try:
        with output_file.open("a", encoding="utf-8") as log_file:
            while True:
                scan_count += 1
                start_time = time.time()

                # Scan for new messages
                # Use max_messages to limit per scan (faster)
                try:
                    messages = capture_chat(pid=pid, max_messages=500)
                except Exception as e:
                    print(f"\n[ERROR] Scan failed: {e}")
                    print("Game may have closed. Waiting 5s...")
                    time.sleep(5)
                    try:
                        pid = find_process()
                        print(f"Reconnected to PID {pid}")
                        continue
                    except:
                        print("Game not running. Exiting.")
                        break

                # Filter to only new messages
                new_messages = []
                for msg in messages:
                    if msg.raw not in seen_messages:
                        seen_messages.add(msg.raw)
                        new_messages.append(msg)
                        message_buffer.append(msg)

                # Display new messages
                for msg in new_messages:
                    timestamp = msg.timestamp.strftime("%H:%M:%S")
                    print(f"[{timestamp}] [{msg.channel.upper():8s}] {msg.text}")

                    # Log to file
                    log_entry = {
                        "timestamp": msg.timestamp.isoformat(),
                        "channel": msg.channel,
                        "text": msg.text,
                        "address": hex(msg.address)
                    }
                    log_file.write(json.dumps(log_entry) + "\n")
                    log_file.flush()

                    last_message_time = time.time()

                scan_time = time.time() - start_time

                # Status update every 10 scans if no new messages
                if scan_count % 10 == 0:
                    elapsed = time.time() - last_message_time
                    total_msgs = len(seen_messages)
                    print(f"[Scan #{scan_count}] {total_msgs} total messages | "
                          f"Last new message: {elapsed:.0f}s ago | "
                          f"Scan time: {scan_time:.2f}s")

                # Adaptive sleep based on scan time
                # If scan is fast (<0.5s), we can scan more frequently
                if scan_time < 0.5:
                    time.sleep(1.0)  # Scan every 1s
                elif scan_time < 1.0:
                    time.sleep(1.5)  # Scan every 1.5s
                else:
                    time.sleep(2.0)  # Scan every 2s

    except KeyboardInterrupt:
        print("\n\nStopping...")

    # Final summary
    print("\n" + "="*70)
    print("=== Session Summary ===")
    print("="*70)
    print(f"\nTotal scans: {scan_count}")
    print(f"Total unique messages: {len(seen_messages)}")
    print(f"Messages saved to: {output_file}")

    # Show channel breakdown
    if message_buffer:
        from collections import Counter
        by_channel = Counter(msg.channel for msg in message_buffer)

        print(f"\nLast {len(message_buffer)} messages by channel:")
        for channel, count in by_channel.most_common():
            print(f"  {channel}: {count}")

        print(f"\nRecent messages:")
        for msg in list(message_buffer)[-5:]:
            text = msg.text[:60] + "..." if len(msg.text) > 60 else msg.text
            print(f"  [{msg.channel}] {text}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
