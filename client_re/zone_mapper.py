"""Position-Cloud Zone Mapper (PCZM) for Monsters and Memories.

OFFLINE data processing. The MnM client has no extractable navmesh (movement is
server-authoritative), so we reconstruct top-down zone maps from accumulated live
position data the way P99 / EQ atlas maps were built: by plotting clouds of
observed entity positions plus distinct named landmarks.

Input: data/client/world_log.jsonl -- JSON lines from the world capture.
  {"kind":"spawn",     id, etype, name, pos:[x,y,z], rot, scale, vitals, ts}
  {"kind":"despawn",   id, ts}
  {"kind":"zone",      playerId, playerName, pos:[x,y,z], rot, ts} <- self zone-in (boundary)
  {"kind":"zonename",  key, name, ts}            <- resolved zone name (sets the label)

Horizontal plane = (X, Z) = pos[0], pos[2].  Y = pos[1] = height.

etype legend (observed):
  0  player           1  NPC / mob          2  (unnamed, e.g. projectile)
  3  corpse           4  harvestable        5  (unnamed)
  6  furniture/object 99 zone marker

Output per zone:
  data/client/maps/<zone>.png   rendered top-down map (Pillow)
  data/client/maps/<zone>.json  structured landmark list + bounds

The tool is idempotent and incremental-friendly: just re-read the (growing) log.

Usage:
  python client_re/zone_mapper.py
  python client_re/zone_mapper.py --zone Freed --min-cluster 3
  python client_re/zone_mapper.py --log data/client/world_log.jsonl --out data/client/maps
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Optional

try:
    from PIL import Image, ImageDraw, ImageFont

    _HAVE_PIL = True
except ImportError:  # pragma: no cover - fallback path
    _HAVE_PIL = False

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

DEFAULT_LOG = Path("data/client/world_log.jsonl")
DEFAULT_OUT = Path("data/client/maps")

# Coordinates this large are sentinel/garbage from the client (entities not yet
# positioned). Drop them so auto-fit bounds stay sane.
SENTINEL_ABS = 9999.0

# etype -> (label, RGB) for the landmark layer.
ETYPE_STYLE: dict[int, tuple[str, tuple[int, int, int]]] = {
    0: ("player", (90, 160, 255)),
    1: ("npc", (235, 80, 80)),
    2: ("misc", (150, 150, 150)),
    3: ("corpse", (140, 90, 200)),
    4: ("harvest", (90, 200, 110)),
    5: ("misc", (150, 150, 150)),
    6: ("object", (230, 170, 50)),
    99: ("zone", (255, 255, 0)),
}

# etypes that carry meaningful named landmarks worth labelling.
LANDMARK_ETYPES = {0, 1, 3, 4, 6}

PNG_SIZE = 2200  # px (square canvas, before margins)
MARGIN = 90      # px margin for axes/labels

# Fraction of each axis trimmed from both tails when auto-fitting the view, so a
# handful of stray/outlier positions don't squash the real cloud into a corner.
# Points outside the clipped window are dropped from the render (not the JSON).
CLIP_FRAC = 0.012


# --------------------------------------------------------------------------- #
# Data model
# --------------------------------------------------------------------------- #


@dataclass
class Point:
    """A single observed (X, Z) position with metadata."""

    x: float
    z: float
    y: float
    etype: int
    name: str


@dataclass
class Landmark:
    """A clustered group of repeated spawns of the same named entity."""

    name: str
    etype: int
    count: int
    cx: float       # cluster centroid X
    cz: float       # cluster centroid Z
    cy: float       # mean height
    members: int    # number of distinct positions merged

    def label(self) -> str:
        return f"{self.name} (x{self.count})" if self.count > 1 else self.name


@dataclass
class ZoneData:
    """All parsed data belonging to one zone segment of the log."""

    name: str
    points: list[Point] = field(default_factory=list)
    landmarks: list[Landmark] = field(default_factory=list)

    def bbox(self) -> Optional[tuple[float, float, float, float]]:
        if not self.points:
            return None
        xs = [p.x for p in self.points]
        zs = [p.z for p in self.points]
        return (min(xs), min(zs), max(xs), max(zs))


# --------------------------------------------------------------------------- #
# Parsing & segmentation
# --------------------------------------------------------------------------- #


def _safe_pos(obj: dict) -> Optional[tuple[float, float, float]]:
    pos = obj.get("pos")
    if not isinstance(pos, (list, tuple)) or len(pos) != 3:
        return None
    try:
        x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    except (TypeError, ValueError):
        return None
    if abs(x) >= SENTINEL_ABS or abs(z) >= SENTINEL_ABS:
        return None
    return (x, y, z)


def iter_events(log_path: Path) -> Iterator[dict]:
    """Yield parsed JSON objects from the log, skipping malformed lines."""
    with log_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def segment_zones(log_path: Path) -> dict[str, ZoneData]:
    """Walk the log timeline and bucket each spawn into the active zone.

    Everything between zone entry N and N+1 belongs to zone N. Spawns seen
    before the first zone event are tagged "_unknown" (current/unsegmented zone).
    Spawns of the same id keep their last reported position only once per zone.
    """
    zones: dict[str, ZoneData] = {}
    current = "_unknown"
    # de-dup observations per zone: (id, name) keyed to latest position
    seen: dict[str, dict[tuple[int, str], Point]] = defaultdict(dict)

    def zone(name: str) -> ZoneData:
        if name not in zones:
            zones[name] = ZoneData(name=name)
        return zones[name]

    for obj in iter_events(log_path):
        kind = obj.get("kind")
        if kind == "zonename":
            # Real resolved zone name from Client__GetZoneName -- the preferred label.
            current = (obj.get("name") or "_unknown").strip() or "_unknown"
            zone(current)
            continue
        if kind == "zone":
            # Self-spawn zone-in packet: a transition boundary only. Its name field
            # is the local player (not the zone), so it does NOT set the label --
            # that comes from the zonename event. Older logs without zonename events
            # therefore bucket under "_unknown"; use relabel_zone_maps.py for those.
            zone(current)
            continue
        if kind != "spawn":
            continue
        coords = _safe_pos(obj)
        if coords is None:
            continue
        x, y, z = coords
        etype = int(obj.get("etype", -1))
        name = (obj.get("name") or "").strip()
        pt = Point(x=x, z=z, y=y, etype=etype, name=name)
        key = (int(obj.get("id", -1)), name)
        seen[current][key] = pt

    for zname, mapping in seen.items():
        zone(zname).points = list(mapping.values())

    return zones


# --------------------------------------------------------------------------- #
# Clustering landmarks
# --------------------------------------------------------------------------- #


def cluster_landmarks(
    points: Iterable[Point], min_cluster: int = 1, radius: float = 60.0
) -> list[Landmark]:
    """Group repeated spawns of the same named entity into labelled landmarks.

    Greedy spatial clustering per (name, etype): points within ``radius`` world
    units merge into one landmark. ``min_cluster`` drops landmarks observed fewer
    times than the threshold (filters one-off noise / wandering mobs).
    """
    by_name: dict[tuple[str, int], list[Point]] = defaultdict(list)
    for p in points:
        if p.etype not in LANDMARK_ETYPES:
            continue
        if not p.name:
            continue
        by_name[(p.name, p.etype)].append(p)

    landmarks: list[Landmark] = []
    for (name, etype), pts in by_name.items():
        clusters: list[list[Point]] = []
        for p in pts:
            placed = False
            for cl in clusters:
                # compare against current centroid
                cx = sum(q.x for q in cl) / len(cl)
                cz = sum(q.z for q in cl) / len(cl)
                if math.hypot(p.x - cx, p.z - cz) <= radius:
                    cl.append(p)
                    placed = True
                    break
            if not placed:
                clusters.append([p])
        for cl in clusters:
            if len(cl) < min_cluster:
                continue
            cx = sum(q.x for q in cl) / len(cl)
            cz = sum(q.z for q in cl) / len(cl)
            cy = sum(q.y for q in cl) / len(cl)
            landmarks.append(
                Landmark(
                    name=name,
                    etype=etype,
                    count=len(cl),
                    cx=cx,
                    cz=cz,
                    cy=cy,
                    members=len(cl),
                )
            )

    landmarks.sort(key=lambda lm: (-lm.count, lm.name))
    return landmarks


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def _percentile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolated percentile of an already-sorted list (q in [0,1])."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * q
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def _fit_bounds(
    points: list["Point"], clip_frac: float = CLIP_FRAC
) -> Optional[tuple[float, float, float, float]]:
    """Auto-fit (min_x, min_z, max_x, max_z) trimming clip_frac off each tail.

    Falls back to the full extent when there are too few points to clip
    meaningfully. Keeps the densely-populated core filling the frame.
    """
    if not points:
        return None
    xs = sorted(p.x for p in points)
    zs = sorted(p.z for p in points)
    if len(points) < 50 or clip_frac <= 0:
        return (xs[0], zs[0], xs[-1], zs[-1])
    lo, hi = clip_frac, 1.0 - clip_frac
    return (_percentile(xs, lo), _percentile(zs, lo), _percentile(xs, hi), _percentile(zs, hi))


def _nice_step(span: float, target_ticks: int = 10) -> float:
    """Pick a human-friendly grid step (1/2/5 * 10^n) covering ``span``."""
    if span <= 0:
        return 1.0
    raw = span / target_ticks
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 5, 10):
        if mag * mult >= raw:
            return mag * mult
    return mag * 10


def _load_font(size: int):
    if not _HAVE_PIL:
        return None
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_png(zone: ZoneData, out_path: Path, pad_frac: float = 0.05) -> bool:
    """Render a top-down map of one zone to a PNG. Returns False if no PIL/data."""
    if not _HAVE_PIL:
        return False
    bbox = _fit_bounds(zone.points)
    if bbox is None:
        return False
    min_x, min_z, max_x, max_z = bbox
    span_x = max(max_x - min_x, 1.0)
    span_z = max(max_z - min_z, 1.0)
    pad_x = span_x * pad_frac
    pad_z = span_z * pad_frac
    min_x -= pad_x
    max_x += pad_x
    min_z -= pad_z
    max_z += pad_z
    span_x = max_x - min_x
    span_z = max_z - min_z

    # Preserve aspect ratio: fit the larger span to PNG_SIZE.
    scale = PNG_SIZE / max(span_x, span_z)
    plot_w = int(span_x * scale)
    plot_h = int(span_z * scale)
    img_w = plot_w + 2 * MARGIN
    img_h = plot_h + 2 * MARGIN

    img = Image.new("RGB", (img_w, img_h), (18, 18, 24))
    draw = ImageDraw.Draw(img, "RGBA")
    font = _load_font(13)
    font_small = _load_font(11)
    font_title = _load_font(22)

    def to_px(x: float, z: float) -> tuple[int, int]:
        # X -> left/right; Z -> up/down. Flip Z so +Z renders upward (north-up).
        px = MARGIN + (x - min_x) * scale
        py = MARGIN + (max_z - z) * scale
        return (int(px), int(py))

    # ---- grid ----
    step_x = _nice_step(span_x)
    step_z = _nice_step(span_z)
    grid_col = (60, 60, 80, 255)
    tick_col = (170, 170, 190)

    gx = math.ceil(min_x / step_x) * step_x
    while gx <= max_x:
        px, _ = to_px(gx, 0)
        draw.line([(px, MARGIN), (px, MARGIN + plot_h)], fill=grid_col, width=1)
        if font:
            draw.text((px - 14, MARGIN + plot_h + 6), f"{gx:.0f}", fill=tick_col, font=font_small)
        gx += step_x

    gz = math.ceil(min_z / step_z) * step_z
    while gz <= max_z:
        _, py = to_px(0, gz)
        draw.line([(MARGIN, py), (MARGIN + plot_w, py)], fill=grid_col, width=1)
        if font:
            draw.text((6, py - 7), f"{gz:.0f}", fill=tick_col, font=font_small)
        gz += step_z

    # plot border
    draw.rectangle(
        [MARGIN, MARGIN, MARGIN + plot_w, MARGIN + plot_h],
        outline=(120, 120, 140),
        width=1,
    )

    # ---- point cloud (occupied/walkable density) ----
    # Faint translucent dots; overlap builds up density visually.
    for p in zone.points:
        if not (min_x <= p.x <= max_x and min_z <= p.z <= max_z):
            continue
        px, py = to_px(p.x, p.z)
        col = ETYPE_STYLE.get(p.etype, ("?", (200, 200, 200)))[1]
        draw.ellipse([px - 2, py - 2, px + 2, py + 2], fill=(col[0], col[1], col[2], 55))

    # ---- landmark layer ----
    for lm in zone.landmarks:
        if not (min_x <= lm.cx <= max_x and min_z <= lm.cz <= max_z):
            continue
        px, py = to_px(lm.cx, lm.cz)
        col = ETYPE_STYLE.get(lm.etype, ("?", (255, 255, 255)))[1]
        r = 4
        draw.ellipse(
            [px - r, py - r, px + r, py + r],
            fill=(col[0], col[1], col[2], 230),
            outline=(10, 10, 10, 255),
        )
        if font:
            draw.text((px + r + 2, py - 6), lm.label(), fill=(235, 235, 235), font=font)

    # ---- scale reference ----
    # Bar = step_x world units.
    bar_world = step_x
    bar_px = int(bar_world * scale)
    bx0 = MARGIN + 10
    by0 = MARGIN + plot_h - 22
    draw.line([(bx0, by0), (bx0 + bar_px, by0)], fill=(240, 240, 240), width=3)
    draw.line([(bx0, by0 - 5), (bx0, by0 + 5)], fill=(240, 240, 240), width=2)
    draw.line([(bx0 + bar_px, by0 - 5), (bx0 + bar_px, by0 + 5)], fill=(240, 240, 240), width=2)
    if font:
        draw.text((bx0, by0 - 22), f"{bar_world:.0f} units", fill=(240, 240, 240), font=font_small)

    # ---- title + legend ----
    if font_title:
        draw.text((MARGIN, 24), f"Zone: {zone.name}", fill=(255, 255, 255), font=font_title)
    if font:
        draw.text(
            (MARGIN, 56),
            f"{len(zone.points)} points  /  {len(zone.landmarks)} landmarks   (X horizontal, Z vertical, north-up)",
            fill=(180, 180, 190),
            font=font_small,
        )
        # legend swatches, top-right
        used = sorted({lm.etype for lm in zone.landmarks} | {p.etype for p in zone.points})
        ly = 24
        for et in used:
            lbl, col = ETYPE_STYLE.get(et, (f"etype {et}", (200, 200, 200)))
            lx = img_w - MARGIN - 120
            draw.rectangle([lx, ly, lx + 12, ly + 12], fill=col)
            draw.text((lx + 18, ly - 1), f"{lbl} ({et})", fill=(210, 210, 210), font=font_small)
            ly += 18

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return True


def render_svg(zone: ZoneData, out_path: Path, pad_frac: float = 0.05) -> bool:
    """Plain-text SVG fallback when Pillow is unavailable. Returns False if no data."""
    bbox = _fit_bounds(zone.points)
    if bbox is None:
        return False
    min_x, min_z, max_x, max_z = bbox
    span_x = max(max_x - min_x, 1.0)
    span_z = max(max_z - min_z, 1.0)
    min_x -= span_x * pad_frac
    max_x += span_x * pad_frac
    min_z -= span_z * pad_frac
    max_z += span_z * pad_frac
    span_x = max_x - min_x
    span_z = max_z - min_z
    scale = PNG_SIZE / max(span_x, span_z)
    w = span_x * scale + 2 * MARGIN
    h = span_z * scale + 2 * MARGIN

    def to_px(x: float, z: float) -> tuple[float, float]:
        return (MARGIN + (x - min_x) * scale, MARGIN + (max_z - z) * scale)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" '
        f'viewBox="0 0 {w:.0f} {h:.0f}">',
        f'<rect width="100%" height="100%" fill="#121218"/>',
        f'<text x="{MARGIN}" y="40" fill="#fff" font-size="22">Zone: {zone.name}</text>',
    ]
    for p in zone.points:
        px, py = to_px(p.x, p.z)
        c = ETYPE_STYLE.get(p.etype, ("?", (200, 200, 200)))[1]
        parts.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="2" fill="rgb({c[0]},{c[1]},{c[2]})" opacity="0.25"/>'
        )
    for lm in zone.landmarks:
        px, py = to_px(lm.cx, lm.cz)
        c = ETYPE_STYLE.get(lm.etype, ("?", (255, 255, 255)))[1]
        parts.append(
            f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4" fill="rgb({c[0]},{c[1]},{c[2]})"/>'
        )
        parts.append(
            f'<text x="{px + 6:.1f}" y="{py:.1f}" fill="#eee" font-size="12">{_xml_escape(lm.label())}</text>'
        )
    parts.append("</svg>")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(parts), encoding="utf-8")
    return True


def _xml_escape(s: str) -> str:
    return (
        s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    )


# --------------------------------------------------------------------------- #
# JSON export
# --------------------------------------------------------------------------- #


def export_json(zone: ZoneData, out_path: Path) -> None:
    bbox = zone.bbox()
    payload = {
        "zone": zone.name,
        "point_count": len(zone.points),
        "landmark_count": len(zone.landmarks),
        "bbox": (
            {"min_x": bbox[0], "min_z": bbox[1], "max_x": bbox[2], "max_z": bbox[3]}
            if bbox
            else None
        ),
        "landmarks": [
            {
                "name": lm.name,
                "label": lm.label(),
                "etype": lm.etype,
                "etype_label": ETYPE_STYLE.get(lm.etype, ("?", ()))[0],
                "count": lm.count,
                "x": round(lm.cx, 2),
                "z": round(lm.cz, 2),
                "y": round(lm.cy, 2),
            }
            for lm in zone.landmarks
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #


def _safe_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("_")
    return cleaned or "zone"


def build_maps(
    log_path: Path,
    out_dir: Path,
    zone_filter: Optional[str] = None,
    min_cluster: int = 1,
    cluster_radius: float = 60.0,
) -> list[dict]:
    """Parse the log, build maps for each zone, write PNG/SVG + JSON. Returns summary rows."""
    zones = segment_zones(log_path)
    summary: list[dict] = []

    for zname, zdata in sorted(zones.items()):
        if zone_filter and zone_filter.lower() not in zname.lower():
            continue
        if not zdata.points:
            continue
        zdata.landmarks = cluster_landmarks(
            zdata.points, min_cluster=min_cluster, radius=cluster_radius
        )

        fname = _safe_filename(zname)
        png_path = out_dir / f"{fname}.png"
        svg_path = out_dir / f"{fname}.svg"
        json_path = out_dir / f"{fname}.json"

        if _HAVE_PIL:
            rendered = render_png(zdata, png_path)
            render_target = str(png_path)
        else:
            rendered = render_svg(zdata, svg_path)
            render_target = str(svg_path)

        export_json(zdata, json_path)

        bbox = zdata.bbox()
        etype_breakdown = Counter(p.etype for p in zdata.points)
        summary.append(
            {
                "zone": zname,
                "points": len(zdata.points),
                "landmarks": len(zdata.landmarks),
                "bbox": bbox,
                "render": render_target if rendered else "(no data/PIL)",
                "etypes": dict(etype_breakdown),
            }
        )

    return summary


def _print_summary(summary: list[dict], backend: str) -> None:
    print(f"\nPosition-Cloud Zone Mapper  (render backend: {backend})")
    print("=" * 72)
    if not summary:
        print("No zones with valid position data found.")
        return
    for row in summary:
        bbox = row["bbox"]
        print(f"\nZone: {row['zone']}")
        print(f"  points         : {row['points']}")
        print(f"  landmarks      : {row['landmarks']}")
        if bbox:
            print(
                f"  bbox (X,Z)     : X[{bbox[0]:.1f} .. {bbox[2]:.1f}]  "
                f"Z[{bbox[1]:.1f} .. {bbox[3]:.1f}]  "
                f"(span {bbox[2]-bbox[0]:.0f} x {bbox[3]-bbox[1]:.0f} units)"
            )
        et = row["etypes"]
        et_str = ", ".join(
            f"{ETYPE_STYLE.get(e, (str(e),()))[0]}={c}" for e, c in sorted(et.items())
        )
        print(f"  etype breakdown: {et_str}")
        print(f"  output         : {row['render']}")
    print("\n" + "=" * 72)
    print(f"{len(summary)} zone(s) mapped.")


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Build top-down zone maps from accumulated live position data."
    )
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG, help="world_log.jsonl path")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="output dir for maps")
    ap.add_argument("--zone", type=str, default=None, help="only map zones matching this substring")
    ap.add_argument(
        "--min-cluster",
        type=int,
        default=1,
        help="drop landmarks observed fewer than N times (default 1)",
    )
    ap.add_argument(
        "--cluster-radius",
        type=float,
        default=60.0,
        help="merge same-named spawns within N world units (default 60)",
    )
    args = ap.parse_args(argv)

    if not args.log.exists():
        print(f"ERROR: log not found: {args.log}")
        return 1

    summary = build_maps(
        log_path=args.log,
        out_dir=args.out,
        zone_filter=args.zone,
        min_cluster=args.min_cluster,
        cluster_radius=args.cluster_radius,
    )
    backend = "Pillow/PNG" if _HAVE_PIL else "SVG (Pillow not installed)"
    _print_summary(summary, backend)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
