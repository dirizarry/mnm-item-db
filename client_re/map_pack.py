#!/usr/bin/env python3
"""map_pack.py -- bundle / share Monsters-and-Memories zone maps.

The map overlay (map_overlay.py) saves per-zone traced maps as
``data/client/maps/trace_<zone>*.json`` (schema ``mnm-walk-trace/v2`` -- see
``data/client/maps/MAP_FORMAT.md``). This tool bundles those files into a single
shareable pack and unpacks a pack back into the maps directory, so players can ship
a maps pack others import.

USAGE
-----
  # bundle every trace_*.json in the maps dir into one pack:
  python client_re/map_pack.py --export mymaps.json

  # import a pack into the maps dir (merge; skip files that already exist):
  python client_re/map_pack.py --import mymaps.json

  # import, overwriting any existing files of the same name:
  python client_re/map_pack.py --import mymaps.json --overwrite

  # use a non-default maps directory:
  python client_re/map_pack.py --export out.json --maps-dir /path/to/maps

PACK FORMAT (mnm-mappack/v1)
----------------------------
  {
    "type": "mnm-mappack/v1",
    "map_count": <int>,
    "maps": {
        "<filename>.json": { ...the trace file's JSON payload... },
        ...
    }
  }
Keyed by the original filename so import restores files 1:1. The pack is plain
JSON -- hand-editable, diffable, and round-trip-stable.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PACK_TYPE = "mnm-mappack/v1"
DEFAULT_MAPS_DIR = Path(__file__).resolve().parent.parent / "data" / "client" / "maps"
TRACE_GLOB = "trace_*.json"


def export_pack(maps_dir: Path, out_path: Path) -> int:
    """Gather every trace_*.json in maps_dir into one pack. Returns map count."""
    maps = {}
    if maps_dir.is_dir():
        for fp in sorted(maps_dir.glob(TRACE_GLOB)):
            try:
                maps[fp.name] = json.loads(fp.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as ex:
                print(f"  skip {fp.name}: {ex}", file=sys.stderr)
    pack = {"type": PACK_TYPE, "map_count": len(maps), "maps": maps}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(pack, indent=1), encoding="utf-8")
    return len(maps)


def import_pack(pack_path: Path, maps_dir: Path, overwrite: bool = False) -> tuple:
    """Unpack a pack into maps_dir. Non-destructive by default (skip existing).
    Returns (written, skipped)."""
    try:
        pack = json.loads(pack_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as ex:
        raise SystemExit(f"cannot read pack {pack_path}: {ex}")
    if not isinstance(pack, dict) or pack.get("type") != PACK_TYPE:
        raise SystemExit(f"not a {PACK_TYPE} pack: {pack_path}")
    maps = pack.get("maps") or {}
    if not isinstance(maps, dict):
        raise SystemExit("pack 'maps' is not an object")
    maps_dir.mkdir(parents=True, exist_ok=True)
    written = skipped = 0
    for name, payload in maps.items():
        # sanitize the filename (no path traversal): basename only, must be a json.
        safe = Path(str(name)).name
        if not safe.endswith(".json"):
            safe += ".json"
        dest = maps_dir / safe
        if dest.exists() and not overwrite:
            print(f"  skip (exists) {safe}")
            skipped += 1
            continue
        dest.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        written += 1
    return written, skipped


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Bundle / share MnM zone maps")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--export", metavar="OUT.json", help="bundle all trace_*.json into a pack")
    g.add_argument("--import", dest="imp", metavar="PACK.json", help="unpack a pack into the maps dir")
    ap.add_argument("--maps-dir", default=str(DEFAULT_MAPS_DIR),
                    help="maps directory (default: data/client/maps)")
    ap.add_argument("--overwrite", action="store_true",
                    help="on import, overwrite existing files (default: skip them)")
    args = ap.parse_args(argv)

    maps_dir = Path(args.maps_dir)
    if args.export:
        n = export_pack(maps_dir, Path(args.export))
        print(f"exported {n} map file(s) -> {args.export}")
    else:
        written, skipped = import_pack(Path(args.imp), maps_dir, overwrite=args.overwrite)
        print(f"imported {written} file(s), skipped {skipped} -> {maps_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
