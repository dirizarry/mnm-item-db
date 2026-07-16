#!/usr/bin/env python3
"""Capture OUTBOUND M&M network traffic -- what the client SENDS to the servers.

Hooks (via frida, no decryption) the two outbound transports:
  * websocket lobby  -> endel.nativewebsocket.SendText  (Phoenix Channels JSON)
  * game/zone server -> LiteNetLib NetPeer.SendInternal  (raw wire bytes) AND
                        Client.Send  (labeled packet objects)  AND
                        a few structured Client.SendXxx senders (readable args)

Writes every outbound message to data/client/outbound_log.jsonl and prints
distinct outbound message types live as they first appear.

Usage:  python capture_outbound.py            # attach to mnm.exe
        python capture_outbound.py --pid 1234
        python capture_outbound.py --seconds 30
"""
from __future__ import annotations
import argparse, binascii, json, sys, time
from collections import Counter
from datetime import datetime
from pathlib import Path

import frida

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager  # noqa: E402

AGENT = ROOT / "client_re" / "frida_outbound_capture.js"
OUTLOG = ROOT / "data" / "client" / "outbound_log.jsonl"
PROCESS = "mnm.exe"

tally = Counter()
seen = set()
count = 0


def parse_phoenix(text):
    """Phoenix frame: [join_ref, ref, topic, event, payload]. Be lenient."""
    try:
        arr = json.loads(text)
        if isinstance(arr, list) and len(arr) >= 5:
            return {"topic": arr[2], "event": arr[3]}
    except Exception:
        pass
    return None


def decode_payload(data):
    """Raw bytes -> UTF-8/JSON if it parses cleanly, else hex (truncated)."""
    if not data:
        return None, None
    try:
        text = data.decode("utf-8")
        if all(c == "\t" or c == "\n" or c == "\r" or c >= " " for c in text):
            return "utf8", text
    except Exception:
        pass
    h = binascii.hexlify(data).decode("ascii")
    if len(h) > 512:
        h = h[:512] + "..."
    return "hex", h


def write_rec(rec):
    with OUTLOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def on_message(pid, message, data):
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
    if t != "out":
        return

    layer = p.get("layer")
    rec = {"ts": datetime.now().isoformat(), "layer": layer}
    count += 1

    if layer == "ws":
        text = p.get("text", "")
        rec["raw"] = text
        frame = parse_phoenix(text)
        if frame:
            rec.update(frame)
            key = ("ws", frame["topic"], frame["event"])
            label = f"ws  {frame['topic']} / {frame['event']}"
        else:
            key = ("ws", "?", "(non-phoenix)")
            label = "ws  (non-phoenix)"
    elif layer == "wire":
        enc, payload = decode_payload(data)
        rec.update({"src": p.get("src"), "channel": p.get("channel"),
                    "delivery": p.get("delivery"), "len": p.get("len"),
                    "enc": enc, "data": payload})
        key = ("wire", p.get("channel"), p.get("delivery"))
        label = f"wire ch={p.get('channel')} {p.get('delivery')}"
    elif layer == "game":
        rec.update({k: v for k, v in p.items() if k not in ("type", "layer")})
        if data:
            rec["fields_hex"] = binascii.hexlify(data).decode("ascii")
        key = ("game", p.get("src"), p.get("pkt"))
        label = f"game {p.get('pkt') or p.get('src')}  ({p.get('delivery', '')})".rstrip()
    else:
        key = ("?", "?", "?")
        label = "?"

    tally[key] += 1
    write_rec(rec)
    if key not in seen:
        seen.add(key)
        print(f"  >> NEW  {label}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pid", type=int, help="OPTIONAL hard filter to one mnm.exe pid "
                    "(default: auto-detect + auto-reconnect across restarts)")
    ap.add_argument("--seconds", type=int, default=0, help="auto-stop after N seconds (0=until Ctrl+C)")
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
        print(f"Outbound capture active on pid(s) {pids}. Distinct outbound message types print as they appear.\n")
    else:
        print("No mnm.exe found yet; waiting for the game (auto-attaches).\n")
    try:
        t0 = time.time()
        while True:
            time.sleep(0.5)
            if args.seconds and time.time() - t0 >= args.seconds:
                break
    except KeyboardInterrupt:
        pass
    finally:
        print(f"\n=== captured {count} outbound messages; {len(seen)} distinct types ===")
        for (layer, a, bb), n in tally.most_common():
            print(f"  {n:6}  [{layer}] {a}  /  {bb}")
        mgr.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
