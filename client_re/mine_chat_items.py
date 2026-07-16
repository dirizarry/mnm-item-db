#!/usr/bin/env python3
"""Mine item links and loot drops from captured in-game chat.

The Frida chat hook (see ``client_re/chat_capture.py``) records chat/combat
messages to ``data/client/chat_snapshot.json`` (and optionally
``data/client/live_chat_log.jsonl``). Two kinds of item evidence live in there:

  1. Loot lines      ``--You loot [item|<id>|<inst>|<Name>] from a desert bat's corpse.--``
                     These tie a *mob* to an *item* — a real drop observation.

  2. Item mentions   ``WTS [item|<id>|<inst>|<Name>]`` in auction/OOC/trade chat.
                     The item exists, but there is no drop source — a catalog hit only.

Item tokens come in two on-the-wire shapes:

  * canonical    ``[item|<24-hex id>|<instance>|<Display Name>]``
  * UI link      ``<link="item|<24-hex id>|<instance>"><...>[Display Name]</u>...``
                 (older captures store this richer form only in the ``raw`` field)

This script normalizes both, builds a catalog of unique items keyed by the stable
24-hex item id, records mob->item drop observations, and writes:

  data/client/chat_items.json   — catalog + drops + mentions (human/debug view)
  data/client/chat-drops.json   — drop observations shaped for build_relations.py
                                  (same schema as data/crowd-drops.json)

``build_relations.py`` picks up ``data/crowd-drops.json`` automatically; this
miner writes a *separate* ``chat-drops.json`` so it never clobbers the server
aggregate. To fold these into the graph, merge or point build_relations at it
(it loads the file optionally and falls back to [] when absent — backward safe).

Run:
    python client_re/mine_chat_items.py
    python client_re/mine_chat_items.py --snapshot data/client/chat_snapshot.json
    python client_re/mine_chat_items.py --min-confidence 0  # (no-op; all kept)
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_CLIENT = ROOT / "data" / "client"
DEFAULT_SNAPSHOT = DATA_CLIENT / "chat_snapshot.json"
DEFAULT_JSONL = DATA_CLIENT / "live_chat_log.jsonl"
CATALOG_OUT = DATA_CLIENT / "chat_items.json"
DROPS_OUT = DATA_CLIENT / "chat-drops.json"

# Canonical token:  [item|<24-hex id>|<instance>|<Display Name>]
# The display name may contain spaces, apostrophes, colons, etc. but never a
# literal '|' or ']' (those are the field/token terminators).
ITEM_TOKEN_RE = re.compile(
    r"\[item\|([0-9a-f]{24})\|(\d+)\|([^\]|]+)\]"
)

# UI link form (no name in the link itself; name follows in [..] after markup):
#   <link="item|<id>|<inst>"> ... [Display Name]</u>
# Captured "raw" fields sometimes only carry this shape. We pair each link with
# the next bracketed display name that follows it.
ITEM_LINK_RE = re.compile(
    r'<link="item\|([0-9a-f]{24})\|(\d+)"\s*>.*?\[([^\]]+)\]',
    re.DOTALL,
)

# Loot line:  --You loot [item|...] from a desert bat's corpse.--
# Source mob text sits between "from " and "'s corpse". The leading article
# ("a"/"an"/"the") is part of the mob's display name in this game's loot lines.
LOOT_LINE_RE = re.compile(
    r"You\s+loot\s+\[item\|([0-9a-f]{24})\|(\d+)\|([^\]|]+)\]\s+from\s+(.+?)'s\s+corpse",
    re.IGNORECASE,
)


@dataclass
class ItemRecord:
    """A unique item identified by its stable 24-hex id."""

    item_id: str
    name: str
    first_seen: str | None = None
    last_seen: str | None = None
    mention_count: int = 0
    loot_count: int = 0
    sources: set[str] = field(default_factory=set)  # mob names from loot lines

    def to_dict(self) -> dict:
        return {
            "itemId": self.item_id,
            "name": self.name,
            "firstSeen": self.first_seen,
            "lastSeen": self.last_seen,
            "mentions": self.mention_count,
            "looted": self.loot_count,
            "sources": sorted(self.sources),
        }


@dataclass
class DropObservation:
    """A single mob->item drop tied by a loot line."""

    item_id: str
    item_name: str
    mob_name: str
    observations: int = 0
    first_seen: str | None = None
    last_seen: str | None = None

    def key(self) -> tuple[str, str]:
        return (self.item_id, self.mob_name)


def iter_messages(snapshot: Path | None, jsonl: Path | None) -> list[dict]:
    """Load chat messages from snapshot JSON and/or a JSON-lines log."""
    messages: list[dict] = []
    if snapshot and snapshot.is_file():
        try:
            doc = json.loads(snapshot.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            doc = {}
        if isinstance(doc, dict):
            messages.extend(doc.get("messages") or [])
        elif isinstance(doc, list):
            messages.extend(doc)
    if jsonl and jsonl.is_file():
        for line in jsonl.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                messages.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return messages


def parse_item_tokens(text: str) -> list[tuple[str, str, str]]:
    """Return (item_id, instance, name) tuples from a message string.

    Handles both the canonical ``[item|id|inst|Name]`` form and the UI
    ``<link="item|id|inst">...[Name]`` form, de-duplicated within the string.
    """
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for m in ITEM_TOKEN_RE.finditer(text):
        item_id, inst, name = m.group(1), m.group(2), m.group(3).strip()
        if (item_id, name) not in seen:
            seen.add((item_id, name))
            out.append((item_id, inst, name))
    for m in ITEM_LINK_RE.finditer(text):
        item_id, inst, name = m.group(1), m.group(2), m.group(3).strip()
        if (item_id, name) not in seen:
            seen.add((item_id, name))
            out.append((item_id, inst, name))
    return out


def parse_loot_line(text: str) -> tuple[str, str, str] | None:
    """Return (item_id, item_name, mob_name) if `text` is a loot line, else None."""
    m = LOOT_LINE_RE.search(text)
    if not m:
        return None
    item_id, _inst, name, mob = m.group(1), m.group(2), m.group(3).strip(), m.group(4).strip()
    return item_id, name, mob


def _best_text(msg: dict) -> str:
    """Prefer the richest field for token extraction.

    The `raw` field keeps the full ``<link=...>`` markup and untruncated content;
    `text` is the cleaned/sometimes-truncated display string. We scan both and the
    caller de-dups, so passing the concatenation is safe and maximizes recall.
    """
    raw = msg.get("raw") or ""
    text = msg.get("text") or ""
    if raw and text and raw != text:
        return raw + "\n" + text
    return raw or text


def mine(messages: list[dict]) -> tuple[dict[str, ItemRecord], dict[tuple[str, str], DropObservation]]:
    """Build the item catalog and drop-observation map from messages."""
    catalog: dict[str, ItemRecord] = {}
    drops: dict[tuple[str, str], DropObservation] = {}

    def touch(rec: ItemRecord, ts: str | None) -> None:
        if ts:
            if rec.first_seen is None or ts < rec.first_seen:
                rec.first_seen = ts
            if rec.last_seen is None or ts > rec.last_seen:
                rec.last_seen = ts

    for msg in messages:
        ts = msg.get("timestamp")
        scan = _best_text(msg)
        if not scan:
            continue

        # 1) Loot lines: mob -> item drop observation.
        loot = parse_loot_line(scan)
        if loot:
            item_id, item_name, mob_name = loot
            rec = catalog.get(item_id) or ItemRecord(item_id=item_id, name=item_name)
            if not rec.name:
                rec.name = item_name
            rec.loot_count += 1
            rec.sources.add(mob_name)
            touch(rec, ts)
            catalog[item_id] = rec

            dkey = (item_id, mob_name)
            obs = drops.get(dkey) or DropObservation(
                item_id=item_id, item_name=item_name, mob_name=mob_name
            )
            obs.observations += 1
            if ts:
                if obs.first_seen is None or ts < obs.first_seen:
                    obs.first_seen = ts
                if obs.last_seen is None or ts > obs.last_seen:
                    obs.last_seen = ts
            drops[dkey] = obs
            # A loot line also counts as a catalog appearance; do NOT also treat
            # its embedded token as a mere "mention" below.
            continue

        # 2) Item-link mentions (auction/OOC/trade): item exists, no drop source.
        for item_id, _inst, name in parse_item_tokens(scan):
            rec = catalog.get(item_id) or ItemRecord(item_id=item_id, name=name)
            if not rec.name:
                rec.name = name
            rec.mention_count += 1
            touch(rec, ts)
            catalog[item_id] = rec

    return catalog, drops


def to_crowd_drops(drops: dict[tuple[str, str], DropObservation]) -> list[dict]:
    """Shape drop observations like data/crowd-drops.json for build_relations.

    These are empirical client observations (Frida chat hook), so they feed the
    `via_crowd` channel — observed-in-play, single-contributor evidence. The
    schema mirrors crowd-drops.json: item_name/mob_name/observations/contributors.
    """
    out: list[dict] = []
    for obs in drops.values():
        out.append(
            {
                "item_name": obs.item_name,
                "mob_name": obs.mob_name,
                "zone": None,  # loot lines do not carry a zone
                "observations": obs.observations,
                "contributors": 1,
                "source": "frida_chat",
            }
        )
    out.sort(key=lambda d: (-d["observations"], d["item_name"]))
    return out


def write_outputs(
    catalog: dict[str, ItemRecord],
    drops: dict[tuple[str, str], DropObservation],
    catalog_path: Path,
    drops_path: Path,
) -> None:
    items_sorted = sorted(catalog.values(), key=lambda r: r.name.lower())
    catalog_doc = {
        "schema": "mnm-chat-items/v1",
        "item_count": len(catalog),
        "drop_observation_count": len(drops),
        "items": [r.to_dict() for r in items_sorted],
        "drops": [
            {
                "itemId": obs.item_id,
                "item_name": obs.item_name,
                "mob_name": obs.mob_name,
                "observations": obs.observations,
                "firstSeen": obs.first_seen,
                "lastSeen": obs.last_seen,
            }
            for obs in sorted(drops.values(), key=lambda o: (-o.observations, o.item_name))
        ],
    }
    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    catalog_path.write_text(
        json.dumps(catalog_doc, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    drops_path.write_text(
        json.dumps(to_crowd_drops(drops), indent=2, ensure_ascii=False), encoding="utf-8"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT, help="chat_snapshot.json path")
    ap.add_argument("--jsonl", type=Path, default=DEFAULT_JSONL, help="live_chat_log.jsonl path (optional)")
    ap.add_argument("--catalog-out", type=Path, default=CATALOG_OUT, help="item catalog output JSON")
    ap.add_argument("--drops-out", type=Path, default=DROPS_OUT, help="crowd-drop output JSON")
    ap.add_argument("--dry-run", action="store_true", help="report only; do not write files")
    args = ap.parse_args(argv)

    messages = iter_messages(args.snapshot, args.jsonl)
    if not messages:
        print(f"No messages found in {args.snapshot} / {args.jsonl}")
        return 1

    catalog, drops = mine(messages)

    looted = {iid for iid, r in catalog.items() if r.loot_count > 0}
    mention_only = {iid for iid, r in catalog.items() if r.loot_count == 0}
    mobs = {obs.mob_name for obs in drops.values()}

    print(f"Scanned {len(messages)} messages")
    print(
        f"Items: {len(catalog)} unique "
        f"({len(looted)} seen as loot, {len(mention_only)} mention-only)"
    )
    print(f"Drop observations: {len(drops)} (mob->item) across {len(mobs)} mobs")
    if drops:
        print("Top drops:")
        for obs in sorted(drops.values(), key=lambda o: -o.observations)[:10]:
            print(f"  {obs.mob_name:<28} -> {obs.item_name:<22} x{obs.observations}")

    if args.dry_run:
        print("(dry-run; no files written)")
        return 0

    write_outputs(catalog, drops, args.catalog_out, args.drops_out)
    print(f"Wrote {args.catalog_out.relative_to(ROOT)}")
    print(f"Wrote {args.drops_out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
