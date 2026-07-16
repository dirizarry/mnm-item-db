"""Read the game's own on-disk quest journal into structured quest records.

Discovery (2026-06-28): the M&M client writes a per-NPC quest journal to
``<LocalLow>/<server>/<character>/journal/<NPC Name>`` -- plain UTF-8 text,
newest line first, one file per quest-giver NPC::

    2026-06-28 00:18:42: Jamee Langris smiles pleasantly and gives a small, yet dramatic bow.
    2026-06-28 00:18:44: Jamee Langris says Ahem... Welcome to Glimmermoon Hall!

This is the authoritative, clean (correct UTF-8) record of quest dialogue and
survives restarts -- so it is the SPINE of the log-first quest pipeline. It does
NOT carry item/XP rewards (those are in ``Ledger/*_Character_*.json``) nor a
numeric quest id (quests are keyed by NPC / zone / class, matching the wiki).

This module turns those files into structured records keyed by
``(server, character, npc)``, split into visits on large time gaps, with each
line classified as ``say`` vs ``emote``.

CLI:
    python mnm_quest_journal.py                 # summary of all characters
    python mnm_quest_journal.py --character Whiss
    python mnm_quest_journal.py --json data/client/quest_journal_disk.json
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from pathlib import Path

from mnm_local import default_locallow

# "YYYY-MM-DD HH:MM:SS: <text>"
LINE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}):\s?(.*)$")
# Gap larger than this starts a new "visit" to the same NPC.
VISIT_GAP = timedelta(minutes=20)


@dataclass
class JournalLine:
    ts: str
    kind: str   # "say" | "emote"
    text: str


@dataclass
class Visit:
    started: str
    ended: str
    lines: list[JournalLine] = field(default_factory=list)


@dataclass
class NpcJournal:
    server: str
    character: str
    npc: str
    path: str
    visits: list[Visit] = field(default_factory=list)

    @property
    def line_count(self) -> int:
        return sum(len(v.lines) for v in self.visits)


def classify(npc: str, text: str) -> str:
    """Speech vs. action/emote. The game renders speech as '<NPC> says ...'."""
    head = text[: len(npc) + 8].lower()
    if f"{npc.lower()} says" in head:
        return "say"
    return "emote"


def parse_journal_file(path: Path, server: str, character: str) -> NpcJournal | None:
    npc = path.name
    raw = path.read_text(encoding="utf-8", errors="replace")
    parsed: list[JournalLine] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        ts, text = m.group(1), m.group(2).strip()
        parsed.append(JournalLine(ts=ts, kind=classify(npc, text), text=text))
    if not parsed:
        return None
    # File is newest-first -> sort ascending so a visit reads top-to-bottom.
    parsed.sort(key=lambda l: l.ts)
    visits: list[Visit] = []
    cur: Visit | None = None
    last: datetime | None = None
    for ln in parsed:
        t = datetime.fromisoformat(ln.ts)
        if cur is None or (last is not None and t - last > VISIT_GAP):
            cur = Visit(started=ln.ts, ended=ln.ts, lines=[])
            visits.append(cur)
        cur.lines.append(ln)
        cur.ended = ln.ts
        last = t
    return NpcJournal(server=server, character=character, npc=npc,
                      path=str(path), visits=visits)


def scan(locallow: Path | None = None, *, character: str | None = None) -> list[NpcJournal]:
    """Read every ``<server>/<char>/journal/<NPC>`` file into NpcJournal records."""
    base = locallow or default_locallow()
    out: list[NpcJournal] = []
    if not base.is_dir():
        return out
    for jdir in base.glob("*/*/journal"):
        char = jdir.parent.name
        server = jdir.parent.parent.name
        if character and char.lower() != character.lower():
            continue
        for f in jdir.iterdir():
            if not f.is_file():
                continue
            rec = parse_journal_file(f, server, char)
            if rec:
                out.append(rec)
    # newest interaction first
    out.sort(key=lambda r: r.visits[-1].ended if r.visits else "", reverse=True)
    return out


def to_dict(rec: NpcJournal) -> dict:
    d = asdict(rec)
    d["line_count"] = rec.line_count
    return d


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--character", help="Only this character")
    ap.add_argument("--json", help="Write structured records to this path")
    ap.add_argument("--locallow", help="Override LocalLow path")
    args = ap.parse_args()

    recs = scan(Path(args.locallow) if args.locallow else None, character=args.character)
    if not recs:
        print("No journal files found.")
        return 1

    by_char: dict[str, list[NpcJournal]] = {}
    for r in recs:
        by_char.setdefault(f"{r.server}/{r.character}", []).append(r)

    for who, rs in by_char.items():
        print(f"\n=== {who} — {len(rs)} quest-NPC journal(s) ===")
        for r in sorted(rs, key=lambda x: x.visits[0].started if x.visits else ""):
            spans = ", ".join(f"{v.started} ({len(v.lines)} ln)" for v in r.visits)
            says = sum(1 for v in r.visits for l in v.lines if l.kind == "say")
            print(f"  {r.npc:24} {r.line_count:3} lines ({says} say) | visits: {spans}")

    if args.json:
        Path(args.json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json).write_text(
            json.dumps([to_dict(r) for r in recs], indent=2, ensure_ascii=False),
            encoding="utf-8")
        print(f"\nWrote {len(recs)} records -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
