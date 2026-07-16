"""Market/auction miner with item-name resolution + human review queue.

Players rarely type canonical item names in /auction, so we resolve in stages:
  1. bracketed links  [Wolf Heart]      -> exact canonical name (from the link)
  2. exact name match (normalized)
  3. alias table       data/item_aliases.json   ("ssw" -> "Steel Short Sword")
  4. fuzzy suggestion  -> unmatched review queue for a human to confirm

Confident matches (1-3) become market listings. Everything else goes to a
review bundle the web UI (site/market-review/) renders with click-to-confirm
suggestions; confirming appends to data/item_aliases.json via market_review_server.

Input : data/client/guild_auction.json  (chat capture; channels auction/trade)
Output: data/client/market_listings.json        resolved {item, price, type, seller, ts}
        site/market-review/review-data.js        unmatched queue + fuzzy suggestions

Usage:
  python client_re/mine_market.py
  python client_re/mine_market.py --channels auction,trade --fuzzy-cutoff 0.6
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ITEMS = ROOT / "data" / "items.json"
ALIASES = ROOT / "data" / "item_aliases.json"
DEFAULT_IN = ROOT / "data" / "client" / "guild_auction.json"
SKIPS = ROOT / "data" / "client" / "market_skips.json"
LISTINGS_OUT = ROOT / "data" / "client" / "market_listings.json"
REVIEW_OUT = ROOT / "site" / "market-review" / "review-data.js"

TRADE_CHANNELS = {"auction", "trade"}
# "Seller auctions, \"...body...\""  /  "Seller trades, \"...\""
SPEAKER_RE = re.compile(r'^\s*(?P<seller>[\w\'-]+)\s+(?:auctions|trades|says),\s*"(?P<body>.*)"\s*$', re.S)
BRACKET_RE = re.compile(r"\[([^\]\|]+?)\]")          # [Item Name]  (link markup stripped)
LINK_RE = re.compile(r'<link="item\|[0-9a-f]+\|[^"]*">([^<]+)</?', re.I)
PRICE_RE = re.compile(r"(?P<amt>\d+(?:\.\d+)?)\s*(?P<unit>gold|silver|plat(?:inum)?|copper|[gspc])\b", re.I)
TRADE_KW_RE = re.compile(r"\b(wts|wtb|wtt|wtf|pst|selling|buying|each|stack|stacks|of|for|cheap|ea|offer|offers|anyone|doing)\b", re.I)
STOPWORDS = {"per", "and", "to", "with", "some", "my", "your", "this", "that", "the",
             "a", "an", "one", "free", "if", "you", "need", "it", "or", "plus", "all",
             "any", "have", "want", "looking", "got", "still", "left", "more", "less"}
UNIT_CANON = {"g": "gold", "gold": "gold", "s": "silver", "silver": "silver",
              "p": "plat", "plat": "plat", "platinum": "plat", "c": "copper", "copper": "copper"}


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower())
    s = re.sub(r"^(a|an|the)\s+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def load_canonical() -> dict[str, str]:
    """Return {normalized name -> canonical display title} for every catalog item."""
    items = json.loads(ITEMS.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for it in items:
        title = it.get("title") or it.get("name")
        if not title:
            continue
        for variant in (it.get("title"), it.get("name")):
            if variant:
                out.setdefault(_norm(variant), title)
    return out


def load_aliases() -> dict[str, str]:
    if ALIASES.exists():
        try:
            return json.loads(ALIASES.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def load_skips() -> set[str]:
    """Normalized phrases a human marked 'not an item' — kept out of the queue."""
    if SKIPS.exists():
        try:
            return set(json.loads(SKIPS.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            return set()
    return set()


def parse_price(text: str) -> dict | None:
    m = PRICE_RE.search(text)
    if not m:
        return None
    unit = UNIT_CANON.get(m.group("unit").lower()[:1] if len(m.group("unit")) == 1 else m.group("unit").lower(),
                          m.group("unit").lower())
    per_stack = bool(re.search(r"/?\s*stack|per stack|each stack", text, re.I))
    return {"amount": float(m.group("amt")), "unit": unit, "per_stack": per_stack, "raw": m.group(0)}


def candidate_phrases(body: str) -> list[str]:
    """Freeform (non-bracketed) item phrases after stripping markup/price/keywords."""
    text = LINK_RE.sub(" ", body)
    text = BRACKET_RE.sub(" ", text)
    text = PRICE_RE.sub(" ", text)
    text = re.sub(r"<[^>]+>", " ", text)            # leftover markup tags
    phrases = []
    for chunk in re.split(r"[,.;:!?\"]+", text):
        chunk = TRADE_KW_RE.sub(" ", chunk)
        chunk = re.sub(r"[^A-Za-z' ]+", " ", chunk)
        words = [w for w in chunk.split() if w.lower() not in STOPWORDS]
        # reject single-letter-word split artifacts (e.g. "t rade")
        if any(len(w) == 1 for w in chunk.split()):
            continue
        if 1 <= len(words) <= 4 and any(len(w) >= 3 for w in words):
            phrases.append(" ".join(words))
    return phrases


def resolve(name: str, canon: dict[str, str], aliases: dict[str, str], cutoff: float):
    """Return (status, canonical_or_None, suggestions). status in matched/alias/unmatched."""
    key = _norm(name)
    if not key:
        return "skip", None, []
    if key in canon:
        return "matched", canon[key], []
    if key in aliases:
        return "alias", aliases[key], []
    sugg = [canon[k] for k in difflib.get_close_matches(key, canon.keys(), n=4, cutoff=cutoff)]
    return "unmatched", None, sugg


def mine(in_path: Path, channels: set[str], cutoff: float):
    data = json.loads(in_path.read_text(encoding="utf-8"))
    msgs = data.get("messages", data) if isinstance(data, dict) else data
    canon = load_canonical()
    aliases = load_aliases()
    skips = load_skips()

    listings: list[dict] = []
    unmatched: dict[str, dict] = {}      # phrase -> entry (deduped)
    for m in msgs:
        if (m.get("channel") or "").lower() not in channels:
            continue
        sp = SPEAKER_RE.match(m.get("text") or "")
        if not sp:
            continue
        seller, body = sp.group("seller"), sp.group("body")
        ttype = "WTB" if re.search(r"\bwtb\b", body, re.I) else ("WTT" if re.search(r"\bwtt\b", body, re.I) else "WTS")
        price = parse_price(body)
        ts = m.get("timestamp")

        names = BRACKET_RE.findall(body) + LINK_RE.findall(body)
        for nm in names:
            status, canonical, _ = resolve(nm, canon, aliases, cutoff)
            if canonical:
                listings.append({"item": canonical, "raw_name": nm.strip(), "type": ttype,
                                 "price": price, "seller": seller, "ts": ts, "via": status})

        for ph in candidate_phrases(body):
            status, canonical, sugg = resolve(ph, canon, aliases, cutoff)
            if status == "skip":
                continue
            if canonical:
                listings.append({"item": canonical, "raw_name": ph, "type": ttype,
                                 "price": price, "seller": seller, "ts": ts, "via": status})
            elif sugg and _norm(ph) not in skips:
                e = unmatched.setdefault(ph.lower(), {
                    "phrase": ph, "suggestions": sugg, "type": ttype,
                    "seen": 0, "examples": [], "sellers": set()})
                e["seen"] += 1
                e["sellers"].add(seller)
                if len(e["examples"]) < 3:
                    e["examples"].append(body[:140])
    # finalize unmatched
    queue = []
    for e in sorted(unmatched.values(), key=lambda x: -x["seen"]):
        e["sellers"] = sorted(e["sellers"])
        queue.append(e)
    return listings, queue


def write_outputs(listings, queue):
    LISTINGS_OUT.write_text(json.dumps(listings, indent=2, ensure_ascii=False), encoding="utf-8")
    REVIEW_OUT.parent.mkdir(parents=True, exist_ok=True)
    bundle = {"meta": {"count": len(queue), "listings": len(listings)}, "queue": queue}
    REVIEW_OUT.write_text(
        "window.MNM_MARKET_REVIEW = " + json.dumps(bundle, ensure_ascii=False, separators=(",", ":")) + ";\n",
        encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--in", dest="in_path", type=Path, default=DEFAULT_IN)
    ap.add_argument("--channels", default="auction,trade")
    ap.add_argument("--fuzzy-cutoff", type=float, default=0.6)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    channels = {c.strip().lower() for c in args.channels.split(",") if c.strip()}
    listings, queue = mine(args.in_path, channels, args.fuzzy_cutoff)
    print(f"resolved {len(listings)} listing(s); {len(queue)} unmatched phrase(s) queued for review")
    matched_items = sorted({l['item'] for l in listings})
    print("\nsample resolved items:", ", ".join(matched_items[:12]) or "(none)")
    print("\ntop unmatched (phrase -> suggestions):")
    for e in queue[:12]:
        print(f"  {e['seen']:2d}x  {e['phrase']!r:32s} -> {e['suggestions'][:3]}")
    if not args.dry_run:
        write_outputs(listings, queue)
        print(f"\nwrote {LISTINGS_OUT.relative_to(ROOT)} and {REVIEW_OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
