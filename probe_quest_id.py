#!/usr/bin/env python3
"""Phase-0 SPIKE: discover the game's real quest id + step structure.

Drives client_re/frida_quest_id_probe.js, which hooks EncodeQuestIdentifier /
SerializeQuestData / RefreshQuestDescription / HandleQuestLog / AddQuestLog /
CreateJournalEntry with deep arg + RETURN-value readout. Run it, trigger a quest
(start / advance / turn-in), and read the output: we're looking for a stable
integer quest id and a step index appearing in the same place across events.

Writes data/client/quest_id_probe.jsonl (raw) and prints a readable digest.

Usage:  python probe_quest_id.py            # auto-detect + auto-reconnect
"""
from __future__ import annotations
import argparse, io, json, sys, time
from collections import Counter
from datetime import datetime
from pathlib import Path

# Windows consoles are cp1252; quest text has em-dashes etc -> never crash on print.
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace",
                              line_buffering=True, write_through=True)

import frida  # noqa: E402

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager  # noqa: E402

AGENT = ROOT / "client_re" / "frida_quest_id_probe.js"
OUTLOG = ROOT / "data" / "client" / "quest_id_probe.jsonl"

methods = Counter()
count = 0


def _fmt_view(v: dict, label: str) -> list[str]:
    """One arg/return view -> readable lines (only what's informative)."""
    out = []
    if v is None:
        return out
    s = v.get("str")
    if s is not None:
        out.append(f"      {label}: str={s!r}")
    # scalar int (small) is a strong quest-id candidate
    iv = v.get("int")
    if s is None and iv is not None and -0x40000000 < iv < 0x40000000 and v.get("obj") is None:
        out.append(f"      {label}: int={iv} (0x{iv & 0xffffffff:x})")
    obj = v.get("obj")
    if obj:
        ints = obj.get("ints") or []
        strs = obj.get("strs") or []
        if strs:
            out.append(f"      {label}.obj strings: " +
                       ", ".join(f"+0x{x['off']:x}={x['val']!r}" for x in strs[:6]))
        if ints:
            # show small ints with offsets -- a quest id / step index lives here
            shown = ", ".join(f"+0x{x['off']:x}={x['val']}" for x in ints[:14])
            out.append(f"      {label}.obj ints: {shown}")
        arr = obj.get("arr")
        if arr:
            out.append(f"      {label}.obj array len={arr['len']}")
    return out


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
    if p.get("type") != "qid":
        return
    count += 1
    method = p.get("method")
    methods[method] += 1
    rec = dict(p); rec["ts"] = datetime.now().isoformat(); rec.pop("type", None)
    with OUTLOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    print(f"\n[{datetime.now():%H:%M:%S}] {method}")
    for i, a in enumerate(p.get("args", [])):
        for ln in _fmt_view(a, f"arg{i}"):
            print(ln)
    if p.get("ret") is not None:
        for ln in _fmt_view(p["ret"], "RET"):
            print(ln)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int)
    args = ap.parse_args()
    OUTLOG.parent.mkdir(parents=True, exist_ok=True)
    print(f"Logging -> {OUTLOG}")

    mgr = ClientManager(
        agent_source=AGENT.read_text(encoding="utf-8"),
        on_message=on_message,
        on_connect=lambda pid, s, sc: print(f"[connect] mnm.exe pid {pid}"),
        on_disconnect=lambda pid: print(f"[disconnect] pid {pid}"),
        pin_pid=args.pid,
    )
    mgr.start()
    pids = sorted(mgr.monitored_pids)
    print(f"Quest-id spike on pid(s) {pids}." if pids else "Waiting for mnm.exe...")
    print("Trigger a quest now (start / advance / turn-in). Ctrl+C to stop.\n")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        print(f"\n=== {count} quest-id events; methods: {dict(methods)} ===")
        print(f"Raw -> {OUTLOG}")
        mgr.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
