"""Produce engine-readable copies of the M&M Addressable bundles.

The client prefixes every Addressable bundle with a custom 8-byte ``\\x00MnM\\x01``
header before the ``UnityFS`` magic, so tools like AssetRipper / AssetStudio and the
Unity Editor reject them. This copies the whole ``aa/StandaloneWindows64`` folder into
a target dir with that header stripped (and passes catalog.bin/.hash/settings.json
through verbatim), ready to feed into AssetRipper for full-scene reconstruction.

AssetRipper needs each scene bundle PLUS its dependency bundles (globals, shaders, the
shared ``duplicateassetisolation`` bundle, etc.) to resolve everything, so by default
this strips the entire folder. Use ``--only`` to limit scope for a quick test (it always
keeps the small shared/global/shader bundles since scenes depend on them).

Usage:
    python client_re/strip_bundles.py --out D:/mnm_stripped
    python client_re/strip_bundles.py --out D:/mnm_stripped --only zone_sea
    python client_re/strip_bundles.py --out D:/mnm_stripped --dry-run
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from client_re.mnm_bundle import strip_mnm_header  # noqa: E402
from client_re.paths import bundles_dir  # noqa: E402

# Bundles every scene depends on -- always included regardless of --only filter.
ALWAYS = (
    "global", "shaders", "duplicateassetisolation", "defaultlocalgroup",
    "modelparts", "unitybuiltinassets", "monoscripts", "capsules", "contentupdate",
)
PASSTHROUGH = {".bin", ".hash", ".json"}  # catalog.bin, catalog.hash, settings.json


def _wanted(name: str, only: list[str]) -> bool:
    low = name.lower()
    if not only:
        return True
    if any(k in low for k in ALWAYS):
        return True
    return any(o.lower() in low for o in only)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True, help="target dir for stripped bundles")
    ap.add_argument("--src", type=Path, default=None, help="override aa/StandaloneWindows64 path")
    ap.add_argument("--only", nargs="+", default=[],
                    help="limit to bundles matching these keywords (shared deps always kept)")
    ap.add_argument("--dry-run", action="store_true", help="list what would be written")
    args = ap.parse_args(argv)

    src = args.src or bundles_dir()
    if not src.is_dir():
        print(f"ERROR: bundles dir not found: {src} (set MNM_INSTALL)")
        return 1
    args.out.mkdir(parents=True, exist_ok=True)

    files = sorted(p for p in src.iterdir() if p.is_file())
    total_in = total_out = stripped = copied = skipped = 0
    for p in files:
        if not _wanted(p.name, args.only):
            skipped += 1
            continue
        dst = args.out / p.name
        if p.suffix.lower() in PASSTHROUGH:
            print(f"  copy   {p.name}")
            if not args.dry_run:
                shutil.copy2(p, dst)
            copied += 1
            continue
        raw = p.read_bytes()
        try:
            payload, meta = strip_mnm_header(raw)
        except ValueError:
            print(f"  skip   {p.name} (no UnityFS)")
            skipped += 1
            continue
        off = meta.get("mnm_offset", 0)
        total_in += len(raw)
        total_out += len(payload)
        print(f"  strip  {p.name}  (-{off}B header, {len(payload)/1e6:.0f} MB)")
        if not args.dry_run:
            dst.write_bytes(payload)
        stripped += 1

    print(f"\n{'DRY-RUN: ' if args.dry_run else ''}{stripped} stripped, {copied} copied, "
          f"{skipped} skipped -> {args.out}")
    if stripped:
        print(f"Bundle payload: {total_out/1e9:.2f} GB")
    print("\nNext: point AssetRipper at this folder (Unity 6000.0.59f2), export the project,")
    print("open it in the Unity 6 Editor, and the full zone scenes reconstruct natively.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
