#!/usr/bin/env python3
"""Capture structured world data (spawns, zone entries, despawns) from M&M.

Hooks decoded packet parsers via frida (Option B). Writes data/client/world_log.jsonl
and prints spawns/zone changes live.

Usage:  python capture_world.py [--pid 1234]
"""
from __future__ import annotations
import argparse, json, sys, time
from collections import Counter
from datetime import datetime
from pathlib import Path

import frida

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager  # noqa: E402

AGENT = ROOT / "client_re" / "frida_world_capture.js"
OUTLOG = ROOT / "data" / "client" / "world_log.jsonl"
PROCESS = "mnm.exe"

spawns = Counter()
kinds = Counter()
seen_names = set()
count = 0


def on_message(pid, message, data):
    global count
    if message.get("type") != "send":
        if message.get("type") == "error":
            print("[AGENT ERROR]", message.get("description"))
        return
    p = message["payload"]
    if p.get("type") == "log":
        print(f"[{p.get('level')}] {p.get('message')}")
        return
    if p.get("type") != "world":
        return
    count += 1
    kind = p.get("kind")
    kinds[kind] += 1
    rec = dict(p); rec["ts"] = datetime.now().isoformat(); rec.pop("type", None)
    with OUTLOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    if kind == "zone":
        print(f"  ZONE  id={p.get('id')} name={p.get('name')!r} pos={p.get('pos')}")
    elif kind == "spawn":
        name = p.get("name")
        spawns[name] += 1
        if name not in seen_names:
            seen_names.add(name)
            print(f"  SPAWN id={p.get('id'):>6} type={p.get('etype')} {name!r:28} pos={p.get('pos')} scale={p.get('scale')}")
    elif kind == "despawn":
        print(f"  despawn id={p.get('id')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, help="OPTIONAL hard filter to one mnm.exe pid "
                    "(default: auto-detect + auto-reconnect across restarts)")
    args = ap.parse_args()
    OUTLOG.parent.mkdir(parents=True, exist_ok=True)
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
    pids = sorted(mgr.monitored_pids)
    if pids:
        print(f"World capture active on pid(s) {pids}. New spawn names + zone changes print live.\n")
    else:
        print("No mnm.exe found yet; waiting for the game (auto-attaches).\n")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        print(f"\n=== {count} world events: {dict(kinds)} ; {len(seen_names)} distinct spawn names ===")
        for name, n in spawns.most_common(25):
            print(f"  {n:5}  {name}")
        mgr.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
