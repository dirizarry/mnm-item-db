#!/usr/bin/env python3
"""Fast live chat capture using targeted memory regions."""

import json
import time
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
DATA_CLIENT = ROOT / "data" / "client"
SNAPSHOT_PATH = DATA_CLIENT / "chat_snapshot.json"
BUFFER_MAP_PATH = DATA_CLIENT / "chat_buffer_map.json"


def load_target_regions():
    """Load known chat regions from buffer map."""
    if not BUFFER_MAP_PATH.exists():
        return None

    try:
        data = json.loads(BUFFER_MAP_PATH.read_text(encoding="utf-8"))
        regions = data.get("top_regions", [])
        # Get base addresses of top regions (skip fake guild data region)
        targets = []
        for r in regions[:20]:  # Top 20 regions
            base = r.get("base")
            # Skip regions that only have fake sample data
            samples = r.get("sample_texts", [])
            if samples and all("AerithWind" in s or "GrimReaver" in s for s in samples[:3]):
                continue
            if base:
                targets.append(base)
        return targets if targets else None
    except Exception as e:
        print(f"Warning: Could not load buffer map: {e}")
        return None


def load_state():
    """Load existing messages and seen set."""
    messages = []
    seen = set()

    if SNAPSHOT_PATH.exists():
        try:
            data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
            messages = data.get("messages", [])
            for m in messages:
                seen.add(m.get("raw", m.get("text", "")))
        except Exception as e:
            print(f"Warning: Could not load existing snapshot: {e}")

    return messages, seen


def save_state(messages):
    """Save messages to snapshot."""
    data = {
        "captured_at": datetime.now().isoformat(),
        "message_count": len(messages),
        "messages": messages,
    }
    SNAPSHOT_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Live chat capture from MnM")
    parser.add_argument("interval", nargs="?", type=int, default=3, help="Scan interval in seconds")
    parser.add_argument("--fresh", action="store_true", help="Clear old messages and start fresh")
    args = parser.parse_args()

    interval = args.interval

    print(f"Live chat capture (every {interval}s). Press Ctrl+C to stop.")
    print("Open http://localhost:5000/log to view.\n")

    try:
        from client_re.chat_capture import capture_chat
    except ImportError:
        print("ERROR: client_re.chat_capture not available")
        return 1

    # Full scan mode - no targeted regions, capture everything
    print("Using full memory scan for complete coverage")

    # Load or clear state
    if args.fresh:
        print("Starting fresh - clearing old messages")
        if SNAPSHOT_PATH.exists():
            SNAPSHOT_PATH.unlink()
        messages, seen = [], set()
    else:
        messages, seen = load_state()
        print(f"Loaded {len(messages)} existing messages")

    while True:
        start = time.time()
        try:
            # Full scan - no target_regions, higher max_messages
            captured = capture_chat(max_messages=500)
            scan_time = time.time() - start

            # Find new messages
            new_msgs = []
            for m in captured:
                key = m.raw
                if key not in seen:
                    seen.add(key)
                    msg_dict = m.to_dict()
                    messages.append(msg_dict)
                    new_msgs.append(msg_dict)

            # Keep only last 2000
            if len(messages) > 2000:
                removed = messages[:-2000]
                messages = messages[-2000:]
                for m in removed:
                    seen.discard(m.get("raw", ""))

            # Save and report
            if new_msgs:
                save_state(messages)
                by_ch = {}
                for m in new_msgs:
                    ch = m.get("channel", "?")
                    by_ch[ch] = by_ch.get(ch, 0) + 1
                summary = ", ".join(f"{k}:{v}" for k, v in sorted(by_ch.items(), key=lambda x: -x[1]))
                print(f"[{datetime.now().strftime('%H:%M:%S')}] +{len(new_msgs)} ({scan_time:.1f}s) | {summary}")
                # Show the actual new messages
                for m in new_msgs[:5]:
                    text = m.get("text", "")[:60]
                    print(f"    [{m.get('channel', '?')}] {text}")
            else:
                print(f"[{datetime.now().strftime('%H:%M:%S')}] -- ({scan_time:.1f}s) | total: {len(messages)}")

        except RuntimeError as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Error: {e}")
        except Exception as e:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Unexpected: {e}")

        time.sleep(interval)


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        print("\nStopped.")
