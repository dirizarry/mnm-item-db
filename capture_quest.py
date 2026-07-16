#!/usr/bin/env python3
"""Capture all interactions of a single quest from M&M into one timeline.

Hooks the quest-relevant decoded handlers (chat sink, NPC conversation, item
hand-in/reward, experience, quest-log, journal) via frida and writes every event
-- timestamped, in order -- to data/client/quest_log.jsonl. Run it, do the quest,
then turn the log into a journal entry with:  python build_quest_journal.py

While it runs you can type a label + Enter to drop a MARKER into the log (e.g.
type the quest name before you hand in the note). An empty Enter drops a generic
"--- mark ---". Markers let build_quest_journal.py segment one run cleanly even if
you capture several quests back to back.

Usage:
    python capture_quest.py                 # auto-detect + auto-reconnect
    python capture_quest.py --pid 1234      # pin one mnm.exe
"""
from __future__ import annotations
import argparse, json, sys, threading, time
from collections import Counter
from datetime import datetime
from pathlib import Path

import frida

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager  # noqa: E402

# Reuse the live-validated Channel name map from the chat tool (channel int ->
# name). NOTE: the raw int is always logged too -- the metadata enum and the
# live-ordinal map disagree on some values, so the quest run is the tie-breaker.
try:
    from frida_chat_capture import CHANNEL_NAMES  # noqa: E402
except Exception:
    CHANNEL_NAMES = {}

AGENT = ROOT / "client_re" / "frida_quest_capture.js"
OUTLOG = ROOT / "data" / "client" / "quest_log.jsonl"
PROCESS = "mnm.exe"

methods = Counter()
channels = Counter()
count = 0
_writelock = threading.Lock()


def _emit(rec: dict):
    """Stamp, persist, and tally one timeline record."""
    global count
    rec.setdefault("ts", datetime.now().isoformat())
    with _writelock:
        with OUTLOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    count += 1


def on_message(pid, message, data):
    if message.get("type") != "send":
        if message.get("type") == "error":
            print("[AGENT ERROR]", message.get("description"))
        return
    p = message["payload"]
    if p.get("type") == "log":
        print(f"[{p.get('level')}] {p.get('message')}")
        return
    if p.get("type") != "quest":
        return
    kind = p.get("kind")
    rec = dict(p); rec.pop("type", None)

    if kind == "chat":
        ch = p.get("channel")
        name = CHANNEL_NAMES.get(ch, f"channel_{ch}") if ch is not None else "?"
        rec["channel_name"] = name
        channels[name] += 1
        _emit(rec)
        print(f"  [{datetime.now():%H:%M:%S}] CHAT  [{name}] {p.get('text','')[:90]}")
    elif kind == "target":
        _emit(rec)
        if p.get("cleared"):
            print(f"  [{datetime.now():%H:%M:%S}] TARGET cleared")
        else:
            print(f"  [{datetime.now():%H:%M:%S}] TARGET {p.get('npc_name')!r} (id={p.get('npc_id')})")
    elif kind == "probe":
        method = p.get("method")
        methods[method] += 1
        _emit(rec)
        # Surface any readable strings the probe pulled out of the packet.
        found = []
        for a in p.get("args", []):
            if a.get("str"):
                found.append(a["str"])
            for s in (a.get("strings") or []):
                found.append(s.get("val"))
        tail = ("  <- " + " | ".join(dict.fromkeys(found))) if found else ""
        print(f"  [{datetime.now():%H:%M:%S}] {method}{tail[:120]}")


def _marker_thread():
    """Read stdin; each line becomes a marker record in the log."""
    try:
        for line in sys.stdin:
            label = line.strip() or "--- mark ---"
            _emit({"kind": "marker", "label": label})
            print(f"  [{datetime.now():%H:%M:%S}] MARKER {label!r}")
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, help="OPTIONAL hard filter to one mnm.exe pid "
                    "(default: auto-detect + auto-reconnect across restarts)")
    args = ap.parse_args()
    OUTLOG.parent.mkdir(parents=True, exist_ok=True)

    # Session banner in the log so build_quest_journal.py can find this run's start.
    _emit({"kind": "session", "event": "start"})
    print(f"Logging -> {OUTLOG}")

    def on_connect(pid, session, script):
        print(f"[connect] mnm.exe pid {pid} attached")

    def on_disconnect(pid):
        print(f"[disconnect] mnm.exe pid {pid} gone (will reattach on restart)")

    mgr = ClientManager(
        agent_source=AGENT.read_text(encoding="utf-8"),
        on_message=on_message,
        on_connect=on_connect,
        on_disconnect=on_disconnect,
        pin_pid=args.pid,
    )
    mgr.start()
    threading.Thread(target=_marker_thread, name="quest-markers", daemon=True).start()

    pids = sorted(mgr.monitored_pids)
    if pids:
        print(f"Quest capture active on pid(s) {pids}.")
    else:
        print("No mnm.exe found yet; waiting for the game (auto-attaches).")
    print("Do the quest now. Type a label + Enter to drop a marker (e.g. the quest "
          "name before you hand in). Ctrl+C to stop.\n")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        _emit({"kind": "session", "event": "stop"})
        print(f"\n=== {count} events captured -> {OUTLOG} ===")
        if methods:
            print("Handlers fired:")
            for m, n in methods.most_common():
                print(f"  {n:4}  {m}")
        if channels:
            print("Chat channels:")
            for c, n in channels.most_common():
                print(f"  {n:4}  {c}")
        print("\nNext: python build_quest_journal.py   (turn this run into a journal entry)")
        mgr.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
