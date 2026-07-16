#!/usr/bin/env python3
"""Capture the full M&M WebSocket stream (Phoenix Channels JSON), in + out.

Hooks Client.OnWebSocketMessage / SendWebSocketMessage via frida (no decryption).
Writes every frame to data/client/stream_log.jsonl and prints a live topic/event tally.

Usage:  python capture_stream.py            # attach to mnm.exe
        python capture_stream.py --pid 1234
"""
from __future__ import annotations
import argparse, json, sys, time
from collections import Counter
from datetime import datetime
from pathlib import Path

import frida

ROOT = Path(__file__).parent
AGENT = ROOT / "client_re" / "frida_stream_capture.js"
OUTLOG = ROOT / "data" / "client" / "stream_log.jsonl"
PROCESS = "mnm.exe"

tally = Counter()
seen_events = set()
count = 0


def find_pid():
    dev = frida.get_local_device()
    for p in dev.enumerate_processes():
        if p.name.lower() == PROCESS:
            return p.pid
    return None


def parse_frame(text):
    """Phoenix frame: [join_ref, ref, topic, event, payload]. Be lenient."""
    try:
        arr = json.loads(text)
        if isinstance(arr, list) and len(arr) >= 5:
            return {"join_ref": arr[0], "ref": arr[1], "topic": arr[2], "event": arr[3], "payload": arr[4]}
    except Exception:
        pass
    return None


def on_message(message, data):
    global count
    if message.get("type") != "send":
        if message.get("type") == "error":
            print("[AGENT ERROR]", message.get("description"))
        return
    p = message["payload"]
    t = p.get("type")
    if t == "log":
        print(f"[{p.get('level')}] {p.get('message')}")
        return
    if t != "ws":
        return
    direction = p.get("dir")
    if direction == "in":
        text = (data or b"").decode("utf-8", "replace")
    else:
        text = p.get("text", "")
    frame = parse_frame(text)
    rec = {"ts": datetime.now().isoformat(), "dir": direction, "raw": text}
    if frame:
        rec.update({"topic": frame["topic"], "event": frame["event"]})
        key = (direction, frame["topic"], frame["event"])
    else:
        key = (direction, "?", "?")
    tally[key] += 1
    count += 1
    with OUTLOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if key not in seen_events:
        seen_events.add(key)
        arrow = "<<" if direction == "in" else ">>"
        topic = frame["topic"] if frame else "?"
        event = frame["event"] if frame else "(non-phoenix)"
        print(f"  {arrow} NEW  topic={topic!r:40} event={event!r}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int)
    ap.add_argument("--seconds", type=int, default=0, help="auto-stop after N seconds (0=run until Ctrl+C)")
    args = ap.parse_args()

    pid = args.pid or find_pid()
    if not pid:
        print(f"{PROCESS} not found"); return 1
    OUTLOG.parent.mkdir(parents=True, exist_ok=True)
    print(f"Attaching to pid {pid}; logging -> {OUTLOG}")
    sess = frida.get_local_device().attach(pid)
    sc = sess.create_script(AGENT.read_text(encoding="utf-8"))
    sc.on("message", on_message)
    sc.load()
    print("Stream capture active. Distinct (dir,topic,event) combos print as they appear.\n")
    try:
        t0 = time.time()
        while True:
            time.sleep(0.5)
            if args.seconds and time.time() - t0 >= args.seconds:
                break
    except KeyboardInterrupt:
        pass
    finally:
        print(f"\n=== captured {count} frames; {len(seen_events)} distinct combos ===")
        for (d, topic, event), n in tally.most_common():
            arrow = "<<" if d == "in" else ">>"
            print(f"  {arrow} {n:6}  {topic}  /  {event}")
        try: sc.unload(); sess.detach()
        except Exception: pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
