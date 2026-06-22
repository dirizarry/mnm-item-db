#!/usr/bin/env python3
"""Continuously capture chat data for live dashboard updates."""

import json
import time
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
DATA_CLIENT = ROOT / "data" / "client"


def main():
    interval = int(sys.argv[1]) if len(sys.argv) > 1 else 30

    print(f"Live capture running (every {interval}s). Press Ctrl+C to stop.")
    print("Open site/live/index.html and enable auto-refresh.\n")

    try:
        from client_re.chat_capture import capture_chat
    except ImportError:
        print("ERROR: client_re.chat_capture not available")
        return 1

    while True:
        try:
            messages = capture_chat(max_messages=1000)
            data = {
                "captured_at": datetime.now().isoformat(),
                "message_count": len(messages),
                "messages": [m.to_dict() for m in messages],
            }

            snapshot_path = DATA_CLIENT / "chat_snapshot.json"
            snapshot_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

            # Count by channel
            by_ch = {}
            for m in messages:
                by_ch[m.channel] = by_ch.get(m.channel, 0) + 1

            summary = ", ".join(f"{k}:{v}" for k, v in sorted(by_ch.items(), key=lambda x: -x[1]))
            print(f"[{datetime.now().strftime('%H:%M:%S')}] {len(messages)} msgs | {summary}")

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
