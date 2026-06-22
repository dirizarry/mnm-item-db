#!/usr/bin/env python3
"""Build the live dashboard with fresh chat data from game memory."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
SITE_LIVE = ROOT / "site" / "live"
DATA_CLIENT = ROOT / "data" / "client"


def capture_fresh_data(channels: list[str] | None = None, max_messages: int = 5000) -> dict:
    """Capture fresh chat data from game memory."""
    try:
        from client_re.chat_capture import capture_chat
    except ImportError:
        print("ERROR: client_re.chat_capture not available")
        return None

    try:
        messages = capture_chat(channels=channels, max_messages=max_messages)
        return {
            "captured_at": datetime.now().isoformat(),
            "message_count": len(messages),
            "messages": [m.to_dict() for m in messages],
        }
    except RuntimeError as e:
        print(f"ERROR: {e}")
        return None


def load_existing_data() -> dict | None:
    """Load existing chat snapshot if available."""
    snapshot_path = DATA_CLIENT / "chat_snapshot.json"
    if snapshot_path.exists():
        try:
            return json.loads(snapshot_path.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"Warning: Could not load existing snapshot: {e}")
    return None


def build_live_data_js(data: dict) -> str:
    """Generate the live-data.js file content."""
    json_str = json.dumps(data, ensure_ascii=False, indent=None)
    return f"var LIVE_DATA = {json_str};"


def main():
    parser = argparse.ArgumentParser(description="Build live dashboard with chat data")
    parser.add_argument("--refresh", action="store_true", help="Capture fresh data from game")
    parser.add_argument("--channels", nargs="+", help="Filter to specific channels")
    parser.add_argument("--max", type=int, default=5000, help="Max messages to capture")
    args = parser.parse_args()

    print("=== Building Live Dashboard ===")

    # Get data
    data = None
    if args.refresh:
        print("Capturing fresh chat data from game...")
        data = capture_fresh_data(channels=args.channels, max_messages=args.max)
        if data:
            # Save snapshot
            snapshot_path = DATA_CLIENT / "chat_snapshot.json"
            snapshot_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"Saved snapshot to {snapshot_path}")

    if not data:
        print("Loading existing chat snapshot...")
        data = load_existing_data()

    if not data:
        print("No chat data available. Using empty placeholder.")
        data = {
            "captured_at": None,
            "message_count": 0,
            "messages": [],
        }

    # Generate live-data.js
    live_data_path = SITE_LIVE / "live-data.js"
    live_data_js = build_live_data_js(data)
    live_data_path.write_text(live_data_js, encoding="utf-8")
    print(f"Generated {live_data_path}")

    # Summary
    msg_count = data.get("message_count", 0)
    if msg_count > 0:
        # Count by channel
        by_channel = {}
        for msg in data.get("messages", []):
            ch = msg.get("channel", "unknown")
            by_channel[ch] = by_channel.get(ch, 0) + 1

        print(f"\nBundled {msg_count} messages:")
        for ch, count in sorted(by_channel.items(), key=lambda x: -x[1]):
            print(f"  {ch}: {count}")
    else:
        print("\nNo messages bundled. Dashboard will attempt to load from data/client/chat_snapshot.json")

    print(f"\nDashboard ready: site/live/index.html")
    return 0


if __name__ == "__main__":
    sys.exit(main())
