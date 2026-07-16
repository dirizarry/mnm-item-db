#!/usr/bin/env python3
"""Merge the IL2CPP `Channel` enum (member NAMES, in definition order) with live
capture observations into one corrected, byte-accurate channel inventory.

Key finding: the Channel enum is contiguous, so a member's TRUE value == its ordinal
position in definition order (0..105). The metadata agent's `dataIndex-min` values were
wrong above the low prefix; position-based values match every live observation
(Say=6, Party=9, Auction=12, Emote=15, CombatMissMine=24, Loot=88, Skill=92,
ConsiderWHITE/YELLOW/RED=99/100/101). This script reassigns value=position and folds in
the live example text + counts, flagging which values are empirically confirmed.

Output: data/client/channel_inventory.json  (+ printed table)
"""
from __future__ import annotations
import json, re, collections
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENUM = ROOT / "client_re/dumps/il2cpp/channel_enum.json"
SNAP = ROOT / "data/client/chat_snapshot.json"
OUT = ROOT / "data/client/channel_inventory.json"

# label -> int for the named (non "channel_N") classifications used by the chat capture
NAMED = {"say": 6, "tell": 7, "shout": 10, "ooc": 11, "auction": 12, "use_item": 90}


def load_enum_names_in_order():
    d = json.loads(ENUM.read_text(encoding="utf-8"))
    items = d.get("members") or d.get("values") or d
    if isinstance(items, dict):
        pairs = sorted(items.items(), key=lambda kv: kv[1])          # by agent value = def order
    else:
        pairs = sorted([(m["name"], m["value"]) for m in items], key=lambda x: x[1])
    return [name for name, _ in pairs]                               # position == true value


def label_to_int(label):
    if not label:
        return None
    m = re.match(r"channel_(\d+)$", label)
    if m:
        return int(m.group(1))
    return NAMED.get(label)


def load_live():
    if not SNAP.exists():
        return {}
    d = json.loads(SNAP.read_text(encoding="utf-8"))
    obs = collections.defaultdict(lambda: {"count": 0, "examples": []})
    for msg in d.get("messages", []):
        if msg.get("source") not in ("frida", "ReceiveChatMessage"):
            continue
        ch = label_to_int(msg.get("channel"))
        if ch is None:
            continue
        o = obs[ch]
        o["count"] += 1
        if len(o["examples"]) < 2:
            txt = (msg.get("text") or "").strip()
            if txt:
                o["examples"].append(txt[:80])
    return obs


def main():
    names = load_enum_names_in_order()
    live = load_live()
    inv = []
    confirmed = 0
    for value, name in enumerate(names):
        o = live.get(value)
        rec = {"value": value, "name": name, "observed": bool(o),
               "count": o["count"] if o else 0,
               "examples": o["examples"] if o else []}
        if o:
            confirmed += 1
        inv.append(rec)
    OUT.write_text(json.dumps({"enum": "Channel", "members": len(inv),
                               "note": "value == ordinal position (contiguous enum); confirmed = seen in live capture",
                               "inventory": inv}, indent=2, ensure_ascii=False), encoding="utf-8")

    print("CHANNEL inventory (%d members, %d confirmed live)" % (len(inv), confirmed))
    print("val  name                              live  example")
    for r in inv:
        mark = "  ✓ " if r["observed"] else "    "
        ex = r["examples"][0] if r["examples"] else ""
        print("%3d  %-32s%s%-3d %s" % (r["value"], r["name"], mark, r["count"], ex))
    print("\nwrote", OUT)


if __name__ == "__main__":
    main()
