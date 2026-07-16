#!/usr/bin/env python3
"""Compile the per-item overlay shown inside the in-game item description box.

Output: data/client/item_overlay.json  — { norm_name: {type, base, market} }
  base   : pre-rendered TMP rich-text block (drops / drop-rate / tradeskill /
           quest / flags / provenance). ADDITIVE — the game already renders
           rarity/slot/stats/resists/flavor/weight/class/race, so we never repeat
           those. No emoji (TMP has no sprite sheet); color tags only.
  market : STRUCTURED market aggregate (median/range/recency) or null. Rendered
           in the hook so recency is computed live and so it can be gated behind
           the premium entitlement. See frida_item_inject.js.
  type   : weapon|armor|jewelry|container|consumable|tradeskill|quest|misc

Vendor price is NOT here — it isn't in the catalog; the hook reads it live from
the item object (Client.get_Value).

Sources: data/items.json, data/ledger-drop-rates.json, data/client/market_listings.json
Run: python client_re/build_item_overlay.py
"""
from __future__ import annotations
import json, re, statistics
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent.parent
ITEMS = ROOT / "data" / "items.json"
DROPRATES = ROOT / "data" / "ledger-drop-rates.json"
MARKET = ROOT / "data" / "client" / "market_listings.json"
OUT = ROOT / "data" / "client" / "item_overlay.json"

# coin normalization to copper (EQ-style 10x ladder; adjust if MnM differs)
COIN = {"copper": 1, "silver": 10, "gold": 100, "plat": 1000}
SEP = '<color=#555555>──────────</color>'
LBL = "#9BE39B"   # field label green
DIM = "#888888"   # dim/flags
ACC = "#C8A24B"   # accent (rates)


def norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", (s or "").lower())
    return re.sub(r"\s+", " ", s).strip()


def classify(cats: str) -> str:
    c = (cats or "").lower()
    if "weapon" in c: return "weapon"
    if "armor" in c: return "armor"
    if "jewelry" in c: return "jewelry"
    if "bags & containers" in c or "container" in c: return "container"
    if "food" in c or "drink" in c: return "consumable"
    if "tradeskill" in c: return "tradeskill"
    if "quest" in c: return "quest"
    return "misc"


def coin_str(copper: float) -> str:
    """Format a copper amount back to plat/gold/silver/copper, top 2 denominations."""
    c = int(round(copper)); parts = []
    for name, val in (("plat", 1000), ("gold", 100), ("silver", 10), ("copper", 1)):
        if c >= val:
            parts.append("%d%s" % (c // val, name[0]))
            c %= val
    return " ".join(parts[:2]) if parts else "0c"


def to_copper(price: dict):
    if not price or price.get("amount") is None:
        return None
    return float(price["amount"]) * COIN.get(price.get("unit", "copper"), 1)


def invert_droprates():
    """item_norm -> list of {mob, zone, rate, kills} sorted by rate desc."""
    out: dict[str, list] = {}
    try:
        data = json.loads(DROPRATES.read_text(encoding="utf-8"))
    except Exception:
        return out
    for rec in data:
        mob, zone, kills = rec.get("mob_name"), rec.get("zone"), rec.get("kills", 0)
        for it in rec.get("items", []):
            n = norm(it.get("item_name"))
            if not n:
                continue
            out.setdefault(n, []).append({
                "mob": mob, "zone": zone, "kills": kills,
                "rate": it.get("drop_rate"), "pct": it.get("pct"),
            })
    for n in out:
        out[n].sort(key=lambda r: (r.get("rate") or 0), reverse=True)
    return out


def aggregate_market():
    """item_norm -> {wts:{med,lo,hi,n}, wtb:{med,n}, last_ts}."""
    out: dict[str, dict] = {}
    try:
        listings = json.loads(MARKET.read_text(encoding="utf-8"))
    except Exception:
        return out
    buckets: dict[str, dict] = {}
    for L in listings:
        n = norm(L.get("item"))
        if not n:
            continue
        b = buckets.setdefault(n, {"WTS": [], "WTB": [], "ts": []})
        cp = to_copper(L.get("price"))
        typ = (L.get("type") or "").upper()
        if cp is not None and typ in ("WTS", "WTB"):
            b[typ].append(cp)
        if L.get("ts"):
            b["ts"].append(L["ts"])
    for n, b in buckets.items():
        agg = {}
        for side in ("WTS", "WTB"):
            vals = b[side]
            if vals:
                agg[side.lower()] = {
                    "med": round(statistics.median(vals)),
                    "lo": round(min(vals)), "hi": round(max(vals)), "n": len(vals),
                    "med_str": coin_str(statistics.median(vals)),
                    "lo_str": coin_str(min(vals)), "hi_str": coin_str(max(vals)),
                }
        if not agg:
            continue
        if b["ts"]:
            latest = max(b["ts"])
            try:
                agg["last_epoch"] = datetime.fromisoformat(latest).timestamp()
            except Exception:
                agg["last_epoch"] = None
        out[n] = agg
    return out


def render_base(it: dict, typ: str, dr: list) -> str:
    lines = []

    # Drops: prefer observed ledger rate; fall back to catalog drops_mobs/zones.
    if dr:
        # mob list by sample size (most-killed first = most reliable / familiar)
        by_kills = sorted(dr, key=lambda r: (r.get("kills") or 0), reverse=True)
        mobs = ", ".join(dict.fromkeys(r["mob"] for r in by_kills[:3] if r.get("mob")))
        zones = ", ".join(dict.fromkeys(r["zone"] for r in by_kills[:3] if r.get("zone")))
        # headline drop chance: per-kill rate from the best-sampled mob (n>=10)
        head = by_kills[0]
        rate = ""
        if (head.get("kills") or 0) >= 10 and head.get("rate") is not None:
            rate = " <color=%s>(%.0f%% drop, n=%d)</color>" % (ACC, head["rate"] * 100, head["kills"])
        line = "<color=%s>Drops:</color> %s" % (LBL, mobs or zones)
        if zones and mobs:
            line += "  ·  %s" % zones
        line += rate
        lines.append(line)
    elif it.get("drops_mobs") or it.get("drops_zones"):
        mobs = ", ".join((it.get("drops_mobs") or [])[:3])
        zones = ", ".join((it.get("drops_zones") or [])[:2])
        seg = mobs or zones
        if mobs and zones:
            seg += "  ·  " + zones
        if seg:
            lines.append("<color=%s>Drops:</color> %s" % (LBL, seg))

    # Per-type extras
    if typ == "weapon" and it.get("dmg") and it.get("delay"):
        try:
            ratio = float(it["dmg"]) / float(it["delay"])
            lines.append("<color=%s>Ratio:</color> %.2f dmg/delay" % (LBL, ratio))
        except Exception:
            pass
    if typ == "tradeskill":
        ts = it.get("tradeskills") or []
        if ts:
            lines.append("<color=%s>Used in:</color> %s" % (LBL, ", ".join(ts[:3])))
    if it.get("quests"):
        lines.append("<color=%s>Quest:</color> %s" % (LBL, ", ".join(it["quests"][:2])))

    # Flags the game may not surface
    flags = [f for f, on in (("NO DROP", it.get("nodrop")), ("LORE", it.get("lore")),
                             ("UNIQUE", it.get("unique")), ("NO RENT", it.get("norent"))) if on]
    if flags:
        lines.append("<color=%s>%s</color>" % (DIM, " · ".join(flags)))

    # Just the data lines (no separator/footer) — the hook assembles the final
    # block so it can insert the live vendor price and gate the market section.
    return "\n".join(lines)


def main():
    items = json.loads(ITEMS.read_text(encoding="utf-8"))
    droprates = invert_droprates()
    market = aggregate_market()

    overlay = {}
    for it in items:
        typ = classify(it.get("categories") or "")
        keys = {norm(it.get("title")), norm(it.get("name"))} - {""}
        dr = None
        for k in keys:
            if k in droprates:
                dr = droprates[k]; break
        base = render_base(it, typ, dr or [])
        mkt = None
        for k in keys:
            if k in market:
                mkt = market[k]; break
        if not base and not mkt:
            continue
        entry = {"type": typ, "base": base, "market": mkt}
        for k in keys:
            overlay[k] = entry

    OUT.write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
    n_market = sum(1 for v in overlay.values() if v.get("market"))
    print("wrote %s : %d item keys (%d with market)" % (OUT, len(overlay), n_market))
    # quick samples
    for probe in ("trainee s sickle", "raw bat meat", "wood", "cinder beetle blood"):
        e = overlay.get(probe)
        if e:
            print("\n--- %s [%s] ---" % (probe, e["type"]))
            print(e["base"] or "(no base)")
            if e["market"]:
                print("market:", json.dumps(e["market"]))


if __name__ == "__main__":
    main()
