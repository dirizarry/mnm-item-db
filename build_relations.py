#!/usr/bin/env python3
"""Build relational drop graph + unified SQLite from items.json and monsters.json.

Outputs:
  data/game.db       — items, monsters, drops, zones tables
  data/drops.json    — edge list for the static site
  data/zones.json    — zone index summary
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from mnm_provenance import client_hid_matches_mob, score_edge
from mnm_zones import (
    load_mob_canon,
    mob_zone_entries,
    normalize_item_drops,
    normalize_mob_record,
    normalize_zone_name,
    write_zone_audit,
)

ROOT = Path(__file__).parent
DATA = ROOT / "data"
ITEMS_PATH = DATA / "items.json"
MOBS_PATH = DATA / "monsters.json"
LEDGER_DROPS_PATH = DATA / "ledger-drops.json"
CROWD_DROPS_PATH = DATA / "crowd-drops.json"
# Empirical drops mined from captured in-game chat loot lines (Frida hook).
# Same schema as crowd-drops.json; merged through the via_crowd channel.
# Optional: load_json() returns [] when the file is absent, so this is a no-op
# for setups that have not run client_re/mine_chat_items.py.
CHAT_DROPS_PATH = DATA / "client" / "chat-drops.json"
# Vendor/merchant tables captured from the live client (client_re/vendor_capture.py).
# Optional: load_json() returns [] when absent. Feeds the vendors / vendor_items
# tables, which a later wiki-migration step reviews before pushing.
VENDOR_TABLES_PATH = DATA / "client" / "vendor_tables.json"
# Crafting recipes captured from the live client (client_re/craft_capture.py).
# Optional; feeds recipes / recipe_ingredients tables for wiki-migration review.
RECIPE_TABLES_PATH = DATA / "client" / "recipe_tables.json"
GAME_DB = DATA / "game.db"

# Coin ladder (EQ-style base-10). MnM phrases use platinum/gold/silver/copper;
# we keep the raw components too, so price_copper can be recomputed if this is wrong.
COIN_VALUE = {"platinum": 1000, "gold": 100, "silver": 10, "copper": 1}


def price_to_copper(coins: dict) -> int:
    return sum(COIN_VALUE.get(k, 0) * int(v) for k, v in (coins or {}).items())


def norm_key(title: str) -> str:
    return title.strip().casefold()


def load_json(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def load_and_normalize(items_path: Path, mobs_path: Path) -> tuple[list[dict], list[dict]]:
    items = load_json(items_path)
    mobs = load_json(mobs_path)
    mob_canon = load_mob_canon(mobs_path)
    for m in mobs:
        m["_zone_raw"] = m.get("zone")
        normalize_mob_record(m)
    for it in items:
        normalize_item_drops(it, mob_canon)
    return items, mobs


def canonical_titles(items: list[dict], mobs: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    item_canon: dict[str, str] = {}
    mob_canon: dict[str, str] = {}
    for it in items:
        t = it.get("title") or it.get("name") or ""
        if t:
            item_canon[norm_key(t)] = t
        if it.get("name"):
            item_canon.setdefault(norm_key(it["name"]), t or it["name"])
    for m in mobs:
        t = m.get("title") or m.get("name") or ""
        if t:
            mob_canon[norm_key(t)] = t
    return item_canon, mob_canon


def resolve_item(name: str, item_canon: dict[str, str]) -> str | None:
    return item_canon.get(norm_key(name))


def resolve_mob(name: str, mob_canon: dict[str, str]) -> str | None:
    return mob_canon.get(norm_key(name))


def build_drops(
    items: list[dict],
    mobs: list[dict],
    ledger_drops: list[dict] | None = None,
    crowd_drops: list[dict] | None = None,
) -> list[dict]:
    item_canon, mob_canon = canonical_titles(items, mobs)
    edges: dict[tuple, dict] = {}

    def add(
        item_title: str | None,
        mob_title: str | None,
        zone: str | None,
        loot_kind: str,
        via: str,
        *,
        item_hid: str | None = None,
        mob_name: str | None = None,
        observations: int = 0,
        contributors: int = 0,
    ) -> None:
        if not item_title or not mob_title:
            return
        key = (item_title, mob_title, zone or "")
        e = edges.get(key) or {
            "item_title": item_title,
            "mob_title": mob_title,
            "zone": zone,
            "loot_kind": loot_kind,
            "via_mob": False,
            "via_item": False,
            "via_client": False,
            "via_ledger": False,
            "via_crowd": False,
            "observations": 0,
            "contributors": 0,
        }
        if via == "mob":
            e["via_mob"] = True
        elif via == "ledger":
            e["via_ledger"] = True
            e["observations"] += observations
            e["contributors"] = max(e["contributors"], contributors)
        elif via == "crowd":
            e["via_crowd"] = True
            e["observations"] += observations
            e["contributors"] += contributors
        else:
            e["via_item"] = True
        # Client-derived structural confirmation: the item's internal id encodes the mob.
        if item_hid and client_hid_matches_mob(item_hid, mob_name or mob_title):
            e["via_client"] = True
        # prefer finer loot_kind
        rank = {"unique": 4, "known": 3, "common": 2, "drop": 1, "ledger": 1, "crowd": 1}
        if rank.get(loot_kind, 0) > rank.get(e["loot_kind"], 0):
            e["loot_kind"] = loot_kind
        if zone and not e.get("zone"):
            e["zone"] = zone
        edges[key] = e

    for m in mobs:
        mt = m.get("title")
        zone = m.get("zone")
        for it in m.get("unique_loot") or []:
            add(resolve_item(it, item_canon), mt, zone, "unique", "mob")
        for it in m.get("known_loot") or []:
            add(resolve_item(it, item_canon), mt, zone, "known", "mob")
        for it in m.get("common_loot") or []:
            add(resolve_item(it, item_canon), mt, zone, "common", "mob")

    for it in items:
        item_t = it.get("title")
        zones = [z for z in (normalize_zone_name(z) for z in it.get("drops_zones") or []) if z]
        zone = zones[0] if len(zones) == 1 else None
        for mob_name in it.get("drops_mobs") or []:
            mt = resolve_mob(mob_name, mob_canon)
            z = zone
            if not z and len(zones) == 1:
                z = zones[0]
            add(item_t, mt, z, "drop", "item")

    for row in ledger_drops or []:
        item_t = resolve_item(row.get("item_name", ""), item_canon) or row.get("item_name")
        mob_t = resolve_mob(row.get("mob_name", ""), mob_canon) or row.get("mob_name")
        zone = normalize_zone_name(row.get("zone"))
        add(
            item_t,
            mob_t,
            zone,
            "ledger",
            "ledger",
            item_hid=row.get("item_hid"),
            mob_name=row.get("mob_name"),
            observations=int(row.get("count") or 0),
            contributors=len(row.get("sources") or []) or 1,
        )

    for row in crowd_drops or []:
        item_t = (
            resolve_item(row.get("item_name", "") or row.get("item_title", ""), item_canon)
            or row.get("item_name")
            or row.get("item_title")
        )
        mob_t = (
            resolve_mob(row.get("mob_name", "") or row.get("mob_title", ""), mob_canon)
            or row.get("mob_name")
            or row.get("mob_title")
        )
        zone = normalize_zone_name(row.get("zone"))
        add(
            item_t,
            mob_t,
            zone,
            "crowd",
            "crowd",
            item_hid=row.get("item_hid"),
            mob_name=row.get("mob_name"),
            observations=int(row.get("observations") or 0),
            contributors=int(row.get("contributors") or 0),
        )

    for e in edges.values():
        e.update(score_edge(e))

    return sorted(edges.values(), key=lambda e: (e["item_title"], e["mob_title"]))


def build_zones(mobs: list[dict], drops: list[dict]) -> list[dict]:
    zones: dict[str, dict] = defaultdict(lambda: {"mob_count": 0, "drop_count": 0, "mobs": set()})
    for m in mobs:
        for z in mob_zone_entries(m):
            zones[z]["mob_count"] += 1
            zones[z]["mobs"].add(m["title"])
    for d in drops:
        z = normalize_zone_name(d.get("zone"))
        if z:
            zones[z]["drop_count"] += 1
    out = []
    for name, data in sorted(zones.items()):
        out.append(
            {
                "name": name,
                "mob_count": data["mob_count"],
                "drop_count": data["drop_count"],
            }
        )
    return out


def build_vendors(
    vendor_tables: dict, item_canon: dict[str, str]
) -> tuple[list[dict], list[dict], dict]:
    """Flatten captured vendor_tables.json into vendor + vendor_item records,
    resolving each item name to a catalog title. Returns (vendors, items, stats)."""
    vendors: list[dict] = []
    vendor_items: list[dict] = []
    matched = unmatched = 0
    unmatched_names: set[str] = set()

    for key, v in (vendor_tables or {}).items():
        items_map = v.get("items") or {}
        vendors.append({
            "vendor_key": str(key),
            "name": v.get("name"),
            "entity_id": v.get("entityId"),
            "merchant_id": v.get("merchantId"),
            "greeting": v.get("greeting"),
            "item_count": len(items_map),
        })
        for slug, it in items_map.items():
            disp = it.get("name")
            title = resolve_item(disp, item_canon) if disp else None
            if title:
                matched += 1
            else:
                unmatched += 1
                if disp:
                    unmatched_names.add(disp)
            coins = it.get("price") or {}
            vendor_items.append({
                "vendor_key": str(key),
                "vendor_name": v.get("name"),
                "item_slug": slug,
                "item_name": disp,
                "item_title": title,
                "qty": it.get("qty"),
                "side": it.get("side") or "sell",
                "platinum": int(coins.get("platinum", 0)),
                "gold": int(coins.get("gold", 0)),
                "silver": int(coins.get("silver", 0)),
                "copper": int(coins.get("copper", 0)),
                "price_copper": price_to_copper(coins),
                "price_raw": it.get("price_raw"),
                "matched": 1 if title else 0,
            })
    stats = {
        "vendors": len(vendors),
        "items": len(vendor_items),
        "matched": matched,
        "unmatched": unmatched,
        "unmatched_names": sorted(unmatched_names),
    }
    return vendors, vendor_items, stats


# Tradeskill code -> proper name. The captured tradeskill_name is the bench/station
# label (e.g. "Loom", "Stove") and is absent until that bench is opened post-fix;
# this fallback fills gaps with the canonical skill name.
TRADESKILL_FALLBACK = {
    "ltr": "Leatherworking", "tai": "Tailoring", "jwl": "Jewelcrafting",
    "cok": "Cooking", "smt": "Smithing", "alc": "Alchemy", "fle": "Fletching",
    "bre": "Brewing", "tnk": "Tinkering", "pot": "Pottery", "car": "Carpentry",
}


def build_recipes(
    recipe_tables: dict, item_canon: dict[str, str]
) -> tuple[list[dict], list[dict], dict]:
    """Flatten captured recipe_tables.json into recipe + recipe_ingredient records,
    resolving result/ingredient names to catalog titles. Returns (recipes, ings, stats)."""
    recipes: list[dict] = []
    ingredients: list[dict] = []
    stations = (recipe_tables or {}).get("stations") or {}
    matched = unmatched = 0
    unmatched_names: set[str] = set()

    for key, r in ((recipe_tables or {}).get("recipes") or {}).items():
        result = r.get("result") or {}
        rname = result.get("name")
        rtitle = resolve_item(rname, item_canon) if rname else None
        recipes.append({
            "recipe_key": str(key),
            "tradeskill": r.get("tradeskill"),
            "tradeskill_name": (r.get("tradeskill_name") or stations.get(r.get("tradeskill"))
                                or TRADESKILL_FALLBACK.get(r.get("tradeskill"))),
            "skill_req": r.get("skill_req"),
            "result_slug": result.get("slug"),
            "result_name": rname,
            "result_title": rtitle,
        })
        for ing in r.get("ingredients") or []:
            iname = ing.get("name")
            ititle = resolve_item(iname, item_canon) if iname else None
            if ititle:
                matched += 1
            else:
                unmatched += 1
                if iname:
                    unmatched_names.add(iname)
            ingredients.append({
                "recipe_key": str(key),
                "result_slug": result.get("slug"),
                "ingredient_slug": ing.get("slug"),
                "ingredient_name": iname,
                "ingredient_title": ititle,
                "qty": ing.get("qty"),
            })
    stats = {
        "recipes": len(recipes),
        "ingredients": len(ingredients),
        "matched": matched,
        "unmatched": unmatched,
        "unmatched_names": sorted(unmatched_names),
    }
    return recipes, ingredients, stats


def write_game_db(
    items: list[dict],
    mobs: list[dict],
    drops: list[dict],
    vendors: list[dict] | None = None,
    vendor_items: list[dict] | None = None,
    recipes: list[dict] | None = None,
    recipe_ingredients: list[dict] | None = None,
) -> None:
    if GAME_DB.exists():
        GAME_DB.unlink()
    conn = sqlite3.connect(GAME_DB)
    conn.execute("""
        CREATE TABLE items (
            title TEXT PRIMARY KEY,
            name TEXT,
            slot TEXT,
            dmg REAL,
            delay REAL,
            ac REAL,
            classes TEXT,
            level_acq INTEGER
        )
    """)
    conn.execute("""
        CREATE TABLE monsters (
            title TEXT PRIMARY KEY,
            name TEXT,
            race TEXT,
            class TEXT,
            level_min INTEGER,
            level_max INTEGER,
            zone TEXT,
            location TEXT,
            damage_per_hit REAL
        )
    """)
    conn.execute("""
        CREATE TABLE drops (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_title TEXT NOT NULL,
            mob_title TEXT NOT NULL,
            zone TEXT,
            loot_kind TEXT,
            via_mob INTEGER,
            via_item INTEGER,
            via_client INTEGER,
            via_ledger INTEGER,
            via_crowd INTEGER,
            observations INTEGER,
            contributors INTEGER,
            confidence REAL,
            status TEXT,
            conflict INTEGER,
            UNIQUE(item_title, mob_title, zone)
        )
    """)
    conn.execute("""
        CREATE TABLE zones (
            name TEXT PRIMARY KEY,
            mob_count INTEGER,
            drop_count INTEGER
        )
    """)

    for it in items:
        conn.execute(
            "INSERT OR IGNORE INTO items (title, name, slot, dmg, delay, ac, classes) VALUES (?,?,?,?,?,?,?)",
            (
                it.get("title"),
                it.get("name"),
                it.get("slot"),
                it.get("dmg"),
                it.get("delay"),
                it.get("ac"),
                it.get("classes"),
            ),
        )
    for m in mobs:
        conn.execute(
            """INSERT OR IGNORE INTO monsters
               (title, name, race, class, level_min, level_max, zone, location, damage_per_hit)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                m.get("title"),
                m.get("name"),
                m.get("race"),
                m.get("class"),
                m.get("level_min"),
                m.get("level_max"),
                m.get("zone"),
                m.get("location"),
                m.get("damage_per_hit"),
            ),
        )
    for d in drops:
        conn.execute(
            """INSERT OR IGNORE INTO drops
               (item_title, mob_title, zone, loot_kind, via_mob, via_item, via_client,
                via_ledger, via_crowd, observations, contributors, confidence, status, conflict)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                d["item_title"],
                d["mob_title"],
                d.get("zone"),
                d["loot_kind"],
                int(d["via_mob"]),
                int(d["via_item"]),
                int(d.get("via_client", False)),
                int(d.get("via_ledger", False)),
                int(d.get("via_crowd", False)),
                int(d.get("observations", 0)),
                int(d.get("contributors", 0)),
                float(d.get("confidence", 0.0)),
                d.get("status"),
                int(d.get("conflict", False)),
            ),
        )
    zones = build_zones(mobs, drops)
    for z in zones:
        conn.execute(
            "INSERT OR IGNORE INTO zones (name, mob_count, drop_count) VALUES (?,?,?)",
            (z["name"], z["mob_count"], z["drop_count"]),
        )

    # Vendor tables (captured from the live client). Prices kept as both raw coin
    # components and a normalized price_copper; item_title is the resolved catalog
    # title (NULL when the vendor's display name has no catalog match yet).
    conn.execute("""
        CREATE TABLE vendors (
            vendor_key TEXT PRIMARY KEY,
            name TEXT,
            entity_id INTEGER,
            merchant_id INTEGER,
            greeting TEXT,
            item_count INTEGER
        )
    """)
    conn.execute("""
        CREATE TABLE vendor_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            vendor_key TEXT NOT NULL,
            vendor_name TEXT,
            item_slug TEXT NOT NULL,
            item_name TEXT,
            item_title TEXT,
            qty INTEGER,
            side TEXT,
            platinum INTEGER,
            gold INTEGER,
            silver INTEGER,
            copper INTEGER,
            price_copper INTEGER,
            price_raw TEXT,
            matched INTEGER,
            UNIQUE(vendor_key, item_slug, side)
        )
    """)
    for v in (vendors or []):
        conn.execute(
            "INSERT OR IGNORE INTO vendors (vendor_key, name, entity_id, merchant_id, greeting, item_count) VALUES (?,?,?,?,?,?)",
            (v["vendor_key"], v.get("name"), v.get("entity_id"), v.get("merchant_id"),
             v.get("greeting"), v.get("item_count")),
        )
    for vi in (vendor_items or []):
        conn.execute(
            """INSERT OR IGNORE INTO vendor_items
               (vendor_key, vendor_name, item_slug, item_name, item_title, qty, side,
                platinum, gold, silver, copper, price_copper, price_raw, matched)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (vi["vendor_key"], vi.get("vendor_name"), vi["item_slug"], vi.get("item_name"),
             vi.get("item_title"), vi.get("qty"), vi.get("side"), vi["platinum"], vi["gold"],
             vi["silver"], vi["copper"], vi["price_copper"], vi.get("price_raw"), vi["matched"]),
        )

    # Crafting recipes (captured). result_title/ingredient_title resolve to catalog
    # titles (NULL when no match yet -> wiki-migration candidates). qty may be NULL.
    conn.execute("""
        CREATE TABLE recipes (
            recipe_key TEXT PRIMARY KEY,
            tradeskill TEXT,
            tradeskill_name TEXT,
            skill_req INTEGER,
            result_slug TEXT,
            result_name TEXT,
            result_title TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE recipe_ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recipe_key TEXT NOT NULL,
            result_slug TEXT,
            ingredient_slug TEXT,
            ingredient_name TEXT,
            ingredient_title TEXT,
            qty INTEGER,
            UNIQUE(recipe_key, ingredient_slug)
        )
    """)
    for r in (recipes or []):
        conn.execute(
            "INSERT OR IGNORE INTO recipes (recipe_key, tradeskill, tradeskill_name, skill_req, result_slug, result_name, result_title) VALUES (?,?,?,?,?,?,?)",
            (r["recipe_key"], r.get("tradeskill"), r.get("tradeskill_name"), r.get("skill_req"),
             r.get("result_slug"), r.get("result_name"), r.get("result_title")),
        )
    for ri in (recipe_ingredients or []):
        conn.execute(
            """INSERT OR IGNORE INTO recipe_ingredients
               (recipe_key, result_slug, ingredient_slug, ingredient_name, ingredient_title, qty)
               VALUES (?,?,?,?,?,?)""",
            (ri["recipe_key"], ri.get("result_slug"), ri.get("ingredient_slug"),
             ri.get("ingredient_name"), ri.get("ingredient_title"), ri.get("qty")),
        )
    conn.commit()
    conn.close()


def main() -> int:
    if not ITEMS_PATH.is_file():
        raise SystemExit(f"Missing {ITEMS_PATH}")
    if not MOBS_PATH.is_file():
        raise SystemExit(f"Missing {MOBS_PATH}. Run: python mnm_mob_db.py --all")

    items, mobs = load_and_normalize(ITEMS_PATH, MOBS_PATH)
    if not items:
        raise SystemExit(f"No items in {ITEMS_PATH}")
    if not mobs:
        raise SystemExit(f"No monsters in {MOBS_PATH}")

    ledger_drops = load_json(LEDGER_DROPS_PATH)
    crowd_drops = load_json(CROWD_DROPS_PATH)
    # Chat-mined drops share the crowd schema; fold them into the crowd channel.
    chat_drops = load_json(CHAT_DROPS_PATH)
    if chat_drops:
        crowd_drops = (crowd_drops or []) + chat_drops
    drops = build_drops(items, mobs, ledger_drops, crowd_drops)
    zones = build_zones(mobs, drops)

    # Vendor tables (captured) -> vendors / vendor_items, joined to catalog by name.
    vendor_tables = {}
    if VENDOR_TABLES_PATH.is_file():
        vendor_tables = json.loads(VENDOR_TABLES_PATH.read_text(encoding="utf-8"))
    item_canon, _ = canonical_titles(items, mobs)
    vendors, vendor_items, vendor_stats = build_vendors(vendor_tables, item_canon)

    # Crafting recipes (captured) -> recipes / recipe_ingredients, joined by name.
    recipe_tables = {}
    if RECIPE_TABLES_PATH.is_file():
        recipe_tables = json.loads(RECIPE_TABLES_PATH.read_text(encoding="utf-8"))
    recipes, recipe_ingredients, recipe_stats = build_recipes(recipe_tables, item_canon)

    write_game_db(items, mobs, drops, vendors, vendor_items, recipes, recipe_ingredients)

    (DATA / "drops.json").write_text(
        json.dumps(drops, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (DATA / "zones.json").write_text(
        json.dumps(zones, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    audit = write_zone_audit(mobs, items, DATA / "zones-audit.txt")

    linked_items = len({d["item_title"] for d in drops})
    linked_mobs = len({d["mob_title"] for d in drops})
    both = sum(1 for d in drops if d["via_mob"] and d["via_item"])
    ledger_only = sum(
        1 for d in drops if d.get("via_ledger") and not d["via_mob"] and not d["via_item"]
    )
    ledger_confirmed = sum(
        1 for d in drops if d.get("via_ledger") and (d["via_mob"] or d["via_item"])
    )
    confirmed = sum(1 for d in drops if d.get("status") == "confirmed")
    crowd_cand = sum(1 for d in drops if d.get("status") == "crowd_candidate")
    conflicts = sum(1 for d in drops if d.get("conflict"))
    via_client = sum(1 for d in drops if d.get("via_client"))
    avg_conf = (sum(d.get("confidence", 0.0) for d in drops) / len(drops)) if drops else 0.0
    print(
        f"Relations: {len(drops)} drop links ({linked_items} items, {linked_mobs} mobs, {both} confirmed both sides)"
    )
    if ledger_drops:
        print(
            f"  Ledger: {len(ledger_drops)} raw links -> {ledger_confirmed} confirmed wiki, {ledger_only} ledger-only"
        )
    if crowd_drops:
        print(f"  Crowd: {len(crowd_drops)} aggregated links merged")
    print(
        f"  Provenance: {confirmed} confirmed, {via_client} client-encoded, "
        f"{crowd_cand} crowd-candidates (wiki gaps), {conflicts} conflicts to review; "
        f"avg confidence {avg_conf:.2f}"
    )
    print(
        f"Zones indexed: {len(zones)} (canonical: {audit['canonical']}, with mobs: {audit['zones_with_mobs']})"
    )
    if vendor_stats["vendors"]:
        print(
            f"Vendors: {vendor_stats['vendors']} vendors, {vendor_stats['items']} item listings "
            f"({vendor_stats['matched']} matched to catalog, {vendor_stats['unmatched']} unmatched)"
        )
        if vendor_stats["unmatched_names"]:
            sample = ", ".join(vendor_stats["unmatched_names"][:8])
            print(f"  unmatched names (catalog gaps): {len(vendor_stats['unmatched_names'])} — e.g. {sample}")
    if recipe_stats["recipes"]:
        print(
            f"Recipes: {recipe_stats['recipes']} recipes, {recipe_stats['ingredients']} ingredient links "
            f"({recipe_stats['matched']} matched to catalog, {recipe_stats['unmatched']} unmatched)"
        )
        if recipe_stats["unmatched_names"]:
            sample = ", ".join(recipe_stats["unmatched_names"][:8])
            print(f"  unmatched ingredient names (catalog gaps): {len(recipe_stats['unmatched_names'])} — e.g. {sample}")
    print(f"  {GAME_DB.name}")
    print("  drops.json")
    print("  zones-audit.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
