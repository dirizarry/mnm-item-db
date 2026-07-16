#!/usr/bin/env python3
"""Turn a captured quest run (data/client/quest_log.jsonl) into a journal entry.

Reads the timeline written by capture_quest.py, correlates the events of ONE
quest (NPC targeted, dialogue, item hand-in/reward, XP, faction, journal), and
appends a structured entry to a per-character project journal at
data/client/quest_journal.json.

By default it processes the LAST capture session (the events after the final
`session start` banner). Use --all to fold the whole log, or --since "<label>"
to start at a marker you dropped during capture.

Usage:
    python build_quest_journal.py                          # last session -> journal
    python build_quest_journal.py --name "Wizard's Note" --character Dan
    python build_quest_journal.py --since "handed note"    # from a marker onward
    python build_quest_journal.py --dry-run                # print, don't write
"""
from __future__ import annotations
import argparse, json, re, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
DATA_CLIENT = ROOT / "data" / "client"
QUEST_LOG = DATA_CLIENT / "quest_log.jsonl"
WORLD_LOG = DATA_CLIENT / "world_log.jsonl"
JOURNAL = DATA_CLIENT / "quest_journal.json"

# Channel-name buckets (names from frida_chat_capture.CHANNEL_NAMES). Combat noise
# is dropped; the rest split into NPC speech vs. reward/system notices.
_COMBAT_RE = re.compile(r"Combat|Ability|Buff|Death|Consider|LOS|DamageShield", re.I)
REWARD_CHANNELS = {"Experience", "Loot", "Coin", "Faction", "Skill"}
SYSTEM_CHANNELS = {"System", "Information", "Warning", "Error", "Action", "Status",
                   "MudError", "Help"}
# Zone/social chatter that is NOT part of the quest conversation -> kept aside.
AMBIENT_CHANNELS = {"Auction", "OOC", "Tell", "TellSent", "Shout", "Who", "Guild",
                    "GuildOfficer", "Party", "Roll"}
# Probe handlers whose args are [npc_name, dialogue_line] -- the cleanest quest
# narrative source (verified live on the Olvin Viscus turn-in).
QUESTLOG_METHODS = {"HandleQuestLog", "AddQuestLog"}
NPC_NAME_METHODS = QUESTLOG_METHODS | {"HandleConversationStart", "HandleConversationStarted"}

RECEIVE_RE = re.compile(r"you (?:receive|are given|have been given)\b", re.I)
GIVE_RE = re.compile(r"you (?:give|hand|turn in|offer)\b", re.I)
XP_RE = re.compile(r"([\d,]+)\s+(?:experience|exp|xp)\b", re.I)
FACTION_RE = re.compile(r"\bfaction\b|standing with|\breputation\b", re.I)
# In-game item link: [item|<guid>|<numeric id>|<display name>]
ITEM_LINK_RE = re.compile(r"\[item\|([0-9a-f]+)\|(\d+)\|([^\]]+)\]", re.I)


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def select_segment(events: list[dict], *, all_: bool, since: str | None) -> list[dict]:
    """Slice the events of interest out of the full log."""
    if all_:
        return events
    if since:
        for i in range(len(events) - 1, -1, -1):
            e = events[i]
            if e.get("kind") == "marker" and since.lower() in (e.get("label", "").lower()):
                return events[i:]
        print(f"[warn] marker matching {since!r} not found; using last session")
    # default: from the last `session start` to end (or next session stop)
    start = 0
    for i, e in enumerate(events):
        if e.get("kind") == "session" and e.get("event") == "start":
            start = i
    seg = events[start:]
    # trim at a trailing session stop if a later start didn't reset it
    return seg


def detect_character() -> str | None:
    """Latest local-player name seen by capture_world.py (best effort)."""
    for e in reversed(read_jsonl(WORLD_LOG)):
        if e.get("kind") == "zone" and e.get("playerName"):
            return e["playerName"]
    return None


def detect_zone(seg_first_ts: str | None) -> str | None:
    """Most recent resolved zone name at/just before the quest (best effort)."""
    zone = None
    for e in read_jsonl(WORLD_LOG):
        if e.get("kind") == "zonename" and e.get("name"):
            if seg_first_ts and e.get("ts", "") > seg_first_ts:
                break
            zone = e["name"]
    return zone


def _probe_strings(ev: dict) -> list[str]:
    vals = []
    for a in ev.get("args", []):
        if a.get("str"):
            vals.append(a["str"])
        for s in (a.get("strings") or []):
            if s.get("val"):
                vals.append(s["val"])
    return list(dict.fromkeys(vals))  # de-dup, keep order


def build_entry(seg: list[dict], *, name: str | None, character: str | None) -> dict:
    timeline, dialogue, ambient, system_notices = [], [], [], []
    items_received, items_given, xp_gains, faction_lines = [], [], [], []
    probes, markers, targets = [], [], []
    quest_log, npc_names = [], []  # clean narrative + NPC names from quest-log probes
    item_codes, coins = [], []     # inventory item codes added; coin loot lines
    loot_by_guid, zone_by_guid = {}, {}  # combat drops, kept separate from rewards
    loot_zone = None               # zone slug recovered from LogItemLoot

    for e in seg:
        kind = e.get("kind")
        ts = e.get("ts")
        if kind == "marker":
            markers.append({"ts": ts, "label": e.get("label")})
            timeline.append({"ts": ts, "what": f"marker: {e.get('label')}"})
        elif kind == "target" and not e.get("cleared") and e.get("npc_name"):
            targets.append(e["npc_name"])
            timeline.append({"ts": ts, "what": f"target {e['npc_name']}"})
        elif kind == "chat":
            cn = e.get("channel_name", "")
            text = e.get("text", "")
            if _COMBAT_RE.search(cn):
                continue
            timeline.append({"ts": ts, "what": f"[{cn}] {text}"})
            # Loot channel is combat drops, NOT quest rewards -> its own bucket.
            if cn == "Loot":
                for guid, iid, nm in ITEM_LINK_RE.findall(text):
                    loot_by_guid.setdefault(guid, {"name": nm.strip(),
                                                   "id": int(iid), "guid": guid, "zone": None})
                if "coin" in text.lower() and not ITEM_LINK_RE.search(text):
                    coins.append(text.strip())
                continue
            line = {"ts": ts, "channel": cn, "text": text}
            if cn in AMBIENT_CHANNELS:
                ambient.append(line)            # zone/social chatter, not the quest
            elif cn in REWARD_CHANNELS or cn in SYSTEM_CHANNELS:
                system_notices.append(line)
            else:
                dialogue.append(line)           # Say/Emote/etc -- the conversation
            if RECEIVE_RE.search(text):
                items_received.append(text)
            if GIVE_RE.search(text):
                items_given.append(text)
            if XP_RE.search(text) or cn == "Experience":
                xp_gains.append(text)
            if cn == "Faction" or FACTION_RE.search(text):
                faction_lines.append(text)
        elif kind == "probe":
            method = e.get("method")
            strings = _probe_strings(e)
            probes.append({"ts": ts, "method": method, "strings": strings,
                           "args": e.get("args")})
            timeline.append({"ts": ts, "what": f"{method}" + (f" <- {', '.join(strings)}" if strings else "")})
            # HandleAddItemToInventory arg = item CODE (quest reward OR loot drop).
            if method == "HandleAddItemToInventory":
                item_codes.extend(strings)
            # LogItemLoot args = [character, item_guid, zone_slug] -- NOT item names.
            elif method == "LogItemLoot" and len(strings) >= 3:
                guid, zone = strings[1], strings[2]
                zone_by_guid[guid] = zone
                loot_zone = loot_zone or zone
            elif method in ("HandleRemoveItemFromInventory", "LogItemTurnIn"):
                items_given.extend(strings)
            # quest-log handlers carry [npc_name, dialogue_line] -- the cleanest source
            if method in NPC_NAME_METHODS and strings:
                npc_names.append(strings[0])
            if method in QUESTLOG_METHODS and len(strings) > 1:
                # HandleQuestLog + AddQuestLog both fire per line -> keep first only
                if not quest_log or quest_log[-1]["line"] != strings[1]:
                    quest_log.append({"ts": ts, "npc": strings[0], "line": strings[1]})

    # Merge the loot guid->zone map into the parsed drops.
    loot = []
    for guid, info in loot_by_guid.items():
        info["zone"] = zone_by_guid.get(guid)
        loot.append(info)

    # NPC of the turn-in = the quest-log line NEAREST IN TIME to the hand-in.
    # The Target hook is unreliable here: it fires on change, so it can read a
    # STALE earlier NPC (verified live -- Target said "Olvin Viscus" while the
    # actual hand-in dialogue was "Rallin Wizzentrop takes your prospectus").
    # Fall back to most-named quest-log NPC, then most-targeted.
    def _ts(s):
        try: return datetime.fromisoformat(s)
        except Exception: return None
    handin_ts = [t for t in (_ts(p["ts"]) for p in probes
                             if "HandIn" in (p.get("method") or "")) if t]
    npc = None
    if handin_ts and quest_log:
        h = handin_ts[-1]
        npc = min(
            quest_log,
            key=lambda q: abs((_ts(q["ts"]) - h).total_seconds()) if _ts(q["ts"]) else 1e9,
        ).get("npc")
    if npc is None and npc_names:
        npc = max(set(npc_names), key=npc_names.count)
    if npc is None and targets:
        npc = max(set(targets), key=targets.count)

    first_ts = seg[0].get("ts") if seg else None
    last_ts = seg[-1].get("ts") if seg else None
    quest_name = name or (markers[0]["label"] if markers else None) or f"Unnamed quest @ {first_ts}"

    return {
        "name": quest_name,
        "npc": npc,
        "character": character,
        "zone": detect_zone(first_ts) or loot_zone,
        "started": first_ts,
        "ended": last_ts,
        "items_received": list(dict.fromkeys(items_received)),
        "item_codes": list(dict.fromkeys(item_codes)),
        "items_given": list(dict.fromkeys(items_given)),
        "loot": loot,
        "coins": list(dict.fromkeys(coins)),
        "xp": list(dict.fromkeys(xp_gains)),
        "faction": list(dict.fromkeys(faction_lines)),
        "quest_log": quest_log,
        "dialogue": dialogue,
        "ambient": ambient,
        "system_notices": system_notices,
        "timeline": timeline,
        # raw probes kept verbatim so handler offsets can be refined later.
        "raw_probes": probes,
        "markers": markers,
        "event_count": len(seg),
    }


def load_journal() -> dict:
    if JOURNAL.is_file():
        try:
            return json.loads(JOURNAL.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"version": 1, "characters": {}}


def print_summary(entry: dict):
    print("\n" + "=" * 64)
    print(f"QUEST  {entry['name']}")
    print(f"  npc:        {entry['npc']}")
    print(f"  character:  {entry['character']}")
    print(f"  zone:       {entry['zone']}")
    print(f"  when:       {entry['started']} -> {entry['ended']}")
    print(f"  received:   {entry['items_received'] or '-'}")
    print(f"  item codes: {entry.get('item_codes') or '-'}")
    if entry.get("loot"):
        names = [f"{l['name']}" + (f" (id {l['id']})" if l.get('id') else "") for l in entry["loot"]]
        print(f"  loot:       {names}")
    print(f"  xp:         {entry['xp'] or '-'}")
    print(f"  faction:    {entry['faction'] or '-'}")
    if entry.get("quest_log"):
        print(f"  narrative:  {len(entry['quest_log'])} quest-log line(s)")
        for q in entry["quest_log"]:
            print(f"     {q['npc']}: {q['line'][:88]}")
    print(f"  dialogue:   {len(entry['dialogue'])} line(s) ({len(entry.get('ambient', []))} ambient set aside)")
    for d in entry["dialogue"][:12]:
        print(f"     [{d['channel']}] {d['text'][:80]}")
    if entry["raw_probes"]:
        print(f"  handlers:   {len(entry['raw_probes'])} probe event(s)")
        seen = {}
        for p in entry["raw_probes"]:
            seen[p["method"]] = seen.get(p["method"], 0) + 1
        for m, n in seen.items():
            print(f"     {n:3}  {m}")
    print("=" * 64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", help="Quest name (else nearest marker, else timestamped)")
    ap.add_argument("--character", help="Character name (else auto-detect from world_log)")
    ap.add_argument("--all", action="store_true", help="Fold the entire log, not just the last session")
    ap.add_argument("--since", help="Start at the marker whose label contains this text")
    ap.add_argument("--dry-run", action="store_true", help="Print the entry; do not write the journal")
    args = ap.parse_args()

    events = read_jsonl(QUEST_LOG)
    if not events:
        print(f"No events in {QUEST_LOG}. Run: python capture_quest.py  (then do the quest).")
        return 1

    seg = select_segment(events, all_=args.all, since=args.since)
    seg = [e for e in seg if e.get("kind") not in ("session",)]
    if not seg:
        print("Selected segment is empty.")
        return 1

    character = args.character or detect_character()
    entry = build_entry(seg, name=args.name, character=character)
    print_summary(entry)

    if args.dry_run:
        print("\n[dry-run] not written.")
        return 0

    journal = load_journal()
    chars = journal.setdefault("characters", {})
    cobj = chars.setdefault(character or "unknown", {"quests": []})
    quests = cobj.setdefault("quests", [])
    # replace an existing entry with the same start ts (re-running the analyzer)
    quests = [q for q in quests if q.get("started") != entry["started"]]
    quests.append(entry)
    cobj["quests"] = quests
    JOURNAL.write_text(json.dumps(journal, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nAppended to {JOURNAL}  (character {character or 'unknown'!r}, "
          f"{len(quests)} quest(s) total).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
