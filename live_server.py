#!/usr/bin/env python3
"""Live chat server - reads from chat_snapshot.json updated by live_capture.py."""

import json
from datetime import datetime
from pathlib import Path
from flask import Flask, Response, send_from_directory, jsonify
from flask_cors import CORS

ROOT = Path(__file__).parent
SITE = ROOT / "site"
DATA_CLIENT = ROOT / "data" / "client"
SNAPSHOT_PATH = DATA_CLIENT / "chat_snapshot.json"

app = Flask(__name__, static_folder=str(SITE))
CORS(app)

# Cache to track file changes
last_mtime = 0
cached_data = {"messages": [], "captured_at": None, "message_count": 0}


def load_snapshot():
    """Load snapshot if file changed."""
    global last_mtime, cached_data

    if not SNAPSHOT_PATH.exists():
        return cached_data

    mtime = SNAPSHOT_PATH.stat().st_mtime
    if mtime > last_mtime:
        try:
            data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
            cached_data = data
            last_mtime = mtime
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Loaded {data.get('message_count', 0)} messages", flush=True)
        except Exception as e:
            print(f"Error loading snapshot: {e}", flush=True)

    return cached_data


@app.route("/")
def index():
    return send_from_directory(SITE / "live", "index.html")


@app.route("/live/<path:path>")
def live_files(path):
    return send_from_directory(SITE / "live", path)


@app.route("/log")
def log_page():
    return send_from_directory(SITE / "live", "log.html")


@app.route("/api/messages")
def get_messages():
    """Get all captured messages from snapshot file."""
    data = load_snapshot()
    return jsonify({
        "messages": data.get("messages", []),
        "last_update": data.get("captured_at"),
        "count": data.get("message_count", 0),
    })


@app.route("/styles.css")
def styles():
    return send_from_directory(SITE, "styles.css")


def main():
    print("=" * 50)
    print("Live Chat Server")
    print("=" * 50)
    print()
    print("Choose a capture method in another terminal:")
    print()
    print("  Option A - Frida (real-time, requires pip install frida):")
    print("    python frida_chat_capture.py --simple")
    print()
    print("  Option B - Memory scan (periodic, no extra deps):")
    print("    python live_capture.py 3")
    print()
    print("Then open: http://localhost:5000/log")
    print()
    print("=" * 50)
    print()

    # Run Flask
    app.run(host="0.0.0.0", port=5000, threaded=True)


if __name__ == "__main__":
    main()
