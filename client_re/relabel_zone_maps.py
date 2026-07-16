"""Wiki-validated zone relabeling for the position-cloud mapper.

The live world capture's `zone` events report the *player entity* name (a bug in
the capture hook), so zone_mapper.py buckets everything under the character name
or "_unknown". This driver fixes that offline, without re-capturing:

  1. Segment world_log.jsonl on every `zone` event (a real zone transition,
     even though its recorded name is wrong).
  2. Identify each segment by voting its spawned mob names against the wiki
     (data/monsters.json), counting only zone-EXCLUSIVE mobs (mobs the wiki
     places in exactly one zone) to avoid generic-fauna dilution.
  3. Merge segments that resolve to the same zone (zones revisited across a
     session) and render one correctly-labeled map per zone via zone_mapper.

Usage:
  python client_re/relabel_zone_maps.py
  python client_re/relabel_zone_maps.py --min-exclusive 3 --min-cluster 2
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Reuse the renderer/clustering from the sibling mapper module.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from zone_mapper import (  # noqa: E402
    Point,
    ZoneData,
    cluster_landmarks,
    export_json,
    render_png,
    render_svg,
    iter_events,
    _safe_pos,
    _safe_filename,
    _HAVE_PIL,
)

REPO = Path(__file__).resolve().parent.parent
MONSTERS = REPO / "data" / "monsters.json"
DEFAULT_LOG = REPO / "data" / "client" / "world_log.jsonl"
DEFAULT_OUT = REPO / "data" / "client" / "maps"


def _norm(s: str) -> str:
    return re.sub(r"^(a|an|the)\s+", "", (s or "").strip().lower())


def load_exclusive_mob_index(path: Path) -> dict[str, str]:
    """Return {normalized mob name -> zone} for mobs the wiki ties to one zone."""
    mons = json.loads(path.read_text(encoding="utf-8"))
    name2zones: dict[str, set] = defaultdict(set)
    for m in mons:
        zones = [z for z in (m.get("zones") or [m.get("zone")]) if z]
        for nm in {m.get("name"), m.get("title")}:
            if nm:
                name2zones[_norm(nm)].update(zones)
    return {nm: next(iter(zs)) for nm, zs in name2zones.items() if len(zs) == 1}


def segment_log(log_path: Path):
    """Yield (segment_index, list[Point]) buckets split on `zone` events."""
    seg = 0
    seen: dict[tuple[int, str], Point] = {}
    buckets: list[dict] = [seen]
    for obj in iter_events(log_path):
        kind = obj.get("kind")
        if kind == "zone":
            seg += 1
            seen = {}
            buckets.append(seen)
            continue
        if kind != "spawn":
            continue
        coords = _safe_pos(obj)
        if coords is None:
            continue
        x, y, z = coords
        name = (obj.get("name") or "").strip()
        seen[(int(obj.get("id", -1)), name)] = Point(
            x=x, z=z, y=y, etype=int(obj.get("etype", -1)), name=name
        )
    return [list(b.values()) for b in buckets]


def vote_zone(points, excl: dict[str, str], min_exclusive: int, margin: float):
    """Return (zone_name_or_None, vote_counter) for a segment's points."""
    votes: Counter = Counter()
    for nm in {_norm(p.name) for p in points if p.name}:
        z = excl.get(nm)
        if z:
            votes[z] += 1
    if not votes:
        return None, votes
    top = votes.most_common(2)
    best, best_n = top[0]
    second_n = top[1][1] if len(top) > 1 else 0
    if best_n >= min_exclusive and best_n >= margin * max(second_n, 1):
        return best, votes
    return None, votes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--monsters", type=Path, default=MONSTERS)
    ap.add_argument("--min-exclusive", type=int, default=3,
                    help="min distinct zone-exclusive mobs to ID a segment (default 3)")
    ap.add_argument("--margin", type=float, default=1.5,
                    help="winning zone must beat runner-up by this factor (default 1.5)")
    ap.add_argument("--min-cluster", type=int, default=2,
                    help="drop landmarks seen fewer than N times (default 2)")
    ap.add_argument("--cluster-radius", type=float, default=60.0)
    ap.add_argument("--dry-run", action="store_true", help="report ID only, write nothing")
    args = ap.parse_args(argv)

    if not args.log.exists():
        print(f"ERROR: log not found: {args.log}")
        return 1

    excl = load_exclusive_mob_index(args.monsters)
    segments = segment_log(args.log)

    # Identify each segment, merge points by resolved zone.
    merged: dict[str, dict] = {}
    transit = []
    print(f"{'seg':>3}  {'spawns':>7}  {'mobs':>5}  zone (top exclusive votes)")
    print("-" * 70)
    for i, pts in enumerate(segments):
        if not pts:
            continue
        zone, votes = vote_zone(pts, excl, args.min_exclusive, args.margin)
        distinct = len({_norm(p.name) for p in pts if p.name})
        top_str = ", ".join(f"{z}:{n}" for z, n in votes.most_common(3)) or "(none)"
        tag = zone or "— transit/ambiguous"
        print(f"{i:>3}  {len(pts):>7}  {distinct:>5}  {tag}   [{top_str}]")
        if zone is None:
            transit.append(i)
            continue
        bucket = merged.setdefault(zone, {})
        for p in pts:
            bucket[(round(p.x, 1), round(p.z, 1), p.name)] = p

    print("\n" + "=" * 70)
    print(f"{len(merged)} zones identified, {len(transit)} transit/ambiguous segments skipped")

    if args.dry_run:
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    for zone, bucket in sorted(merged.items()):
        zd = ZoneData(name=zone, points=list(bucket.values()))
        zd.landmarks = cluster_landmarks(
            zd.points, min_cluster=args.min_cluster, radius=args.cluster_radius
        )
        fname = _safe_filename(zone)
        export_json(zd, args.out / f"{fname}.json")
        if _HAVE_PIL:
            render_png(zd, args.out / f"{fname}.png")
            target = f"{fname}.png"
        else:
            render_svg(zd, args.out / f"{fname}.svg")
            target = f"{fname}.svg"
        print(f"  wrote {target:32s} {len(zd.points):6d} pts  {len(zd.landmarks):4d} landmarks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
