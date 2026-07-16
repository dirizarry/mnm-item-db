"""Zone geometry extractor for Monsters & Memories.

Unlike the position-cloud mapper (``zone_mapper.py``), which infers walkable area
from where entities were *observed*, this pulls the **actual zone geometry** out of
the client's Addressable scene bundles -- the ground truth.

The client never bakes a runtime A* navmesh (movement is server-authoritative, see
``data/client/navmesh_Freed.json``), but the zone scenes themselves -- terrain
heightmaps and MeshColliders -- ship inside:

    mnm_Data/StreamingAssets/aa/StandaloneWindows64/zone_<region>_scenes_all_*.bundle

Each *region* bundle packs ~20 zone scenes flattened into one serialized file, all
authored in **one shared world coordinate space** (verified: terrains sit at distinct
world XZ). So we extract the whole region's walkable surface once, then slice it
per-zone by the bounding boxes the position-cloud mapper already discovered.

Walkable surface = TerrainCollider ground (heightmap) + MeshColliders (floors, ramps,
bridges, platforms). Collider meshes that live in sibling ``_assets_all`` / ``global*``
bundles do not resolve here and are skipped (mostly props/obstacles, not floor); load
those bundles into the same env later to include them.

Outputs (per zone, and a whole-region overview):
    data/client/geometry/<zone>.obj       world-space combined walkable mesh
    data/client/geometry/<zone>.png        top-down height-shaded relief map
    data/client/geometry/<zone>.json       bounds + tri/vert counts + provenance

Usage:
    python client_re/zone_geometry.py --region sea
    python client_re/zone_geometry.py --all-regions
    python client_re/zone_geometry.py --region calafrey --no-obj --margin 50
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

import numpy as np

# Allow running as a script (python client_re/zone_geometry.py) or as a module.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from client_re.mnm_bundle import strip_mnm_header  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageFont

    _HAVE_PIL = True
except ImportError:  # pragma: no cover
    _HAVE_PIL = False


REPO = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO / "data" / "client" / "geometry"

# Sibling bundles holding collider meshes referenced (but not stored) by scenes.
# Loading them into the same UnityPy env lets cross-bundle PPtrs resolve.
#   "globals" tier (~44 MB): structures/props/modelparts/items -- cheap, ~3x lift.
#   "full" tier adds the heavy shared-asset bundles for maximum collider coverage.
RESOLVE_TIERS: dict[str, list[str]] = {
    "none": [],
    "globals": ["globalstructures", "globalprops", "modelparts", "globalitems"],
    "full": [
        "globalstructures", "globalprops", "modelparts", "globalitems",
        "defaultlocalgroup", "duplicateassetisolation",
    ],
}


def _rel(p: Path) -> str:
    """Repo-relative path string when possible, else absolute."""
    rp = p.resolve()
    try:
        return str(rp.relative_to(REPO))
    except ValueError:
        return str(rp)


def bundles_dir() -> Path:
    base = Path(os.environ.get("MNM_INSTALL", "")) if os.environ.get("MNM_INSTALL") else (
        Path(os.environ.get("LOCALAPPDATA", "")) / "Monsters & Memories" / "mnm"
    )
    return base / "mnm_Data" / "StreamingAssets" / "aa" / "StandaloneWindows64"


# --------------------------------------------------------------------------- #
# Transform math (local TRS -> world 4x4), memoized per Transform path_id
# --------------------------------------------------------------------------- #


def _vec3(v, default=(0.0, 0.0, 0.0)) -> np.ndarray:
    if v is None:
        return np.array(default, dtype=np.float64)
    return np.array(
        [getattr(v, "x", default[0]), getattr(v, "y", default[1]), getattr(v, "z", default[2])],
        dtype=np.float64,
    )


def _quat(q) -> np.ndarray:
    if q is None:
        return np.array([0.0, 0.0, 0.0, 1.0])
    return np.array(
        [getattr(q, "x", 0.0), getattr(q, "y", 0.0), getattr(q, "z", 0.0), getattr(q, "w", 1.0)],
        dtype=np.float64,
    )


def _trs_matrix(pos: np.ndarray, quat: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """4x4 local Translation*Rotation*Scale matrix (Unity left-handed convention)."""
    x, y, z, w = quat
    n = x * x + y * y + z * z + w * w
    s = 2.0 / n if n > 1e-12 else 0.0
    xs, ys, zs = x * s, y * s, z * s
    wx, wy, wz = w * xs, w * ys, w * zs
    xx, xy, xz = x * xs, x * ys, x * zs
    yy, yz, zz = y * ys, y * zs, z * zs
    rot = np.array(
        [
            [1.0 - (yy + zz), xy - wz, xz + wy],
            [xy + wz, 1.0 - (xx + zz), yz - wx],
            [xz - wy, yz + wx, 1.0 - (xx + yy)],
        ]
    )
    m = np.eye(4)
    m[:3, :3] = rot * scale  # column-scale: R @ diag(scale)
    m[:3, 3] = pos
    return m


class TransformIndex:
    """Indexes all Transforms in an env and computes memoized world matrices."""

    def __init__(self, env):
        self.by_pid: dict[int, object] = {}        # transform path_id -> read transform
        self.by_gameobject: dict[int, object] = {}  # GameObject path_id -> read transform
        self._world: dict[int, np.ndarray] = {}
        self._build(env)

    def _build(self, env) -> None:
        for obj in env.objects:
            if obj.type.name not in ("Transform", "RectTransform"):
                continue
            try:
                tr = obj.read()
            except Exception:
                continue
            self.by_pid[obj.path_id] = tr
            go = getattr(tr, "m_GameObject", None)
            gpid = getattr(go, "path_id", None)
            if gpid:
                self.by_gameobject[gpid] = tr

    def _pid_of(self, tr) -> Optional[int]:
        # Transform doesn't carry its own path_id after read; match via GameObject.
        go = getattr(tr, "m_GameObject", None)
        return getattr(go, "path_id", None)

    def world_matrix_for_go(self, go_path_id: int) -> Optional[np.ndarray]:
        tr = self.by_gameobject.get(go_path_id)
        if tr is None:
            return None
        return self._world_for_transform(tr, go_path_id, depth=0)

    def _world_for_transform(self, tr, key: Optional[int], depth: int) -> np.ndarray:
        if key is not None and key in self._world:
            return self._world[key]
        local = _trs_matrix(
            _vec3(getattr(tr, "m_LocalPosition", None)),
            _quat(getattr(tr, "m_LocalRotation", None)),
            _vec3(getattr(tr, "m_LocalScale", None), default=(1.0, 1.0, 1.0)),
        )
        father = getattr(tr, "m_Father", None)
        fpid = getattr(father, "path_id", None)
        if not fpid or depth > 64:
            world = local
        else:
            parent_tr = self.by_pid.get(fpid)
            if parent_tr is None:
                try:
                    parent_tr = father.read()
                except Exception:
                    parent_tr = None
            if parent_tr is None:
                world = local
            else:
                pkey = self._pid_of(parent_tr)
                world = self._world_for_transform(parent_tr, pkey, depth + 1) @ local
        if key is not None:
            self._world[key] = world
        return world


# --------------------------------------------------------------------------- #
# Mesh extraction (cached per mesh path_id)
# --------------------------------------------------------------------------- #


def _mesh_arrays(mesh_obj, cache: dict) -> Optional[tuple[np.ndarray, np.ndarray]]:
    """Return (verts Nx3, tris Mx3) for a Mesh, cached by path_id."""
    from UnityPy.helpers.MeshHelper import MeshHandler

    key = getattr(mesh_obj, "path_id", None) or id(mesh_obj)
    if key in cache:
        return cache[key]
    try:
        h = MeshHandler(mesh_obj)
        h.process()
        verts = np.asarray(h.m_Vertices, dtype=np.float64).reshape(-1, 3)
        tris = np.asarray(h.get_triangles(), dtype=np.int64).reshape(-1, 3)
        if verts.size == 0 or tris.size == 0:
            cache[key] = None
            return None
        cache[key] = (verts, tris)
    except Exception:
        cache[key] = None
        return None
    return cache[key]


# --------------------------------------------------------------------------- #
# Geometry collection
# --------------------------------------------------------------------------- #


class WorldMesh:
    """Accumulates world-space triangles (vertices + triangle index list)."""

    def __init__(self):
        self._vert_chunks: list[np.ndarray] = []
        self._tri_chunks: list[np.ndarray] = []
        self._n = 0

    def add(self, verts_world: np.ndarray, tris: np.ndarray) -> None:
        self._vert_chunks.append(verts_world)
        self._tri_chunks.append(tris + self._n)
        self._n += verts_world.shape[0]

    @property
    def empty(self) -> bool:
        return self._n == 0

    def finalize(self) -> tuple[np.ndarray, np.ndarray]:
        if not self._vert_chunks:
            return np.zeros((0, 3)), np.zeros((0, 3), dtype=np.int64)
        return np.vstack(self._vert_chunks), np.vstack(self._tri_chunks)


def _cab_id(name: str) -> str:
    """Bare CAB id for a serialized-file name: 'CAB-ab12.sharedAssets' -> 'cab-ab12'.
    Collapses .sharedAssets/.ress variants so a scene maps to one bucket."""
    return (name or "?").lower().split(".")[0]


def collect_region_geometry(
    env, tindex: "TransformIndex", main_cabs: Optional[set[str]] = None, *, log=print
) -> dict[str, WorldMesh]:
    """Walk a region env, return {scene CAB -> walkable world mesh}.

    Each scene in the region bundle is its own serialized file (CAB); geometry is
    grouped by ``obj.assets_file.name`` so every scene becomes one zone mesh.
    ``main_cabs`` restricts output to the scene bundle's CABs, so colliders that
    merely *live* in sibling resolve-bundles (props, items) aren't emitted as zones
    -- their meshes still resolve for the real scene colliders that reference them.
    """
    meshes: dict[str, WorldMesh] = {}
    mesh_cache: dict = {}
    n_mc = n_mc_ok = n_mc_ext = n_terr = 0
    t0 = time.time()

    def bucket(cab: str) -> Optional[WorldMesh]:
        if main_cabs is not None and cab not in main_cabs:
            return None  # collider lives in a sibling resolve-bundle, not a scene
        return meshes.setdefault(cab, WorldMesh())

    for obj in env.objects:
        tn = obj.type.name
        if tn == "MeshCollider":
            wm = bucket(_cab_id(getattr(obj.assets_file, "name", "?")))
            if wm is None:  # sibling resolve-bundle collider -- not a scene
                continue
            n_mc += 1
            if n_mc % 4000 == 0:
                log(f"    mesh colliders: {n_mc} ({n_mc_ok} placed, {n_mc_ext} external) "
                    f"{time.time()-t0:.0f}s")
            try:
                mc = obj.read()
            except Exception:
                continue
            mref = getattr(mc, "m_Mesh", None)
            if mref is None or getattr(mref, "path_id", 0) == 0:
                continue
            try:
                mesh = mref.read()
            except Exception:
                n_mc_ext += 1
                continue
            arrs = _mesh_arrays(mesh, mesh_cache)
            if arrs is None:
                continue
            verts, tris = arrs
            go_pid = getattr(getattr(mc, "m_GameObject", None), "path_id", None)
            mat = tindex.world_matrix_for_go(go_pid) if go_pid else None
            if mat is None:
                continue
            vw = (verts @ mat[:3, :3].T) + mat[:3, 3]
            wm.add(vw, tris)
            n_mc_ok += 1
        elif tn == "Terrain":
            wm = bucket(_cab_id(getattr(obj.assets_file, "name", "?")))
            if wm is None:
                continue
            try:
                terr = obj.read()
                td_ref = getattr(terr, "m_TerrainData", None)
                td = td_ref.read() if td_ref is not None else None
            except Exception:
                continue
            if td is None:
                continue
            grid = _terrain_mesh(td)
            if grid is None:
                continue
            verts, tris = grid
            go_pid = getattr(getattr(terr, "m_GameObject", None), "path_id", None)
            mat = tindex.world_matrix_for_go(go_pid) if go_pid else None
            if mat is None:
                mat = np.eye(4)
            vw = (verts @ mat[:3, :3].T) + mat[:3, 3]
            wm.add(vw, tris)
            n_terr += 1

    log(f"  collected: {n_mc_ok}/{n_mc} mesh colliders placed "
        f"({n_mc_ext} external/unresolved), {n_terr} terrains across "
        f"{len(meshes)} scene(s), {time.time()-t0:.0f}s")
    return meshes


def region_scene_names(env) -> list[str]:
    """Real scene names from the Addressables container (e.g. OrcIsland). Only
    ``.unity`` entries -- skips sibling resolve-bundles (prefab/asset containers)."""
    names: list[str] = []
    for obj in env.objects:
        if obj.type.name != "AssetBundle":
            continue
        try:
            ab = obj.read()
            for entry in ab.m_Container:
                cpath = str(entry[0] if isinstance(entry, (list, tuple)) else entry)
                if cpath.endswith(".unity"):
                    names.append(cpath.split("/")[-1][: -len(".unity")])
        except Exception:
            pass
    return names


# Distinctive root-object name hints help map an anonymous CAB to a scene name.
_HINT_STOP = {
    "gameobject", "directional light", "point light", "staticlightingsky",
    "lights", "props", "plane", "cube", "sphere", "volume",
}


def cab_root_hints(env, tindex: "TransformIndex", top: int = 6) -> dict[str, list[str]]:
    """Per-CAB sample of distinctive root GameObject names (zone-name hints)."""
    from collections import Counter, defaultdict

    roots: dict[str, Counter] = defaultdict(Counter)
    for obj in env.objects:
        if obj.type.name != "GameObject":
            continue
        tr = tindex.by_gameobject.get(obj.path_id)
        if tr is None:
            continue
        fa = getattr(tr, "m_Father", None)
        if fa is not None and getattr(fa, "path_id", 0) != 0:
            continue
        try:
            nm = getattr(obj.read(), "m_Name", "") or ""
        except Exception:
            continue
        base = re_sub_index(nm)
        if not base or base.lower() in _HINT_STOP:
            continue
        roots[_cab_id(getattr(obj.assets_file, "name", "?"))][base] += 1
    return {cab: [n for n, _ in c.most_common(top)] for cab, c in roots.items()}


def re_sub_index(name: str) -> str:
    """Strip a trailing ' (123)' instance suffix Unity appends to duplicates."""
    import re

    return re.sub(r"\s*\(\d+\)\s*$", "", name or "").strip()


def _terrain_mesh(td) -> Optional[tuple[np.ndarray, np.ndarray]]:
    """Build a grid mesh (local terrain space) from a TerrainData heightmap."""
    hm = getattr(td, "m_Heightmap", None)
    if hm is None:
        return None
    res = getattr(hm, "m_Resolution", None)
    scale = _vec3(getattr(hm, "m_Scale", None), default=(1.0, 1.0, 1.0))
    heights = getattr(hm, "m_Heights", None)
    if not res or heights is None or len(heights) < res * res:
        return None
    h = np.asarray(heights[: res * res], dtype=np.float64).reshape(res, res)
    # Unity stores normalized 0..1 heights; world Y = h * scale.y. Some versions
    # store 16-bit ints -- normalize if values clearly exceed 1.
    if h.max() > 1.5:
        h = h / 65535.0
    # local coords: x = col*scale.x, z = row*scale.z, y = h*scale.y
    cols = np.arange(res) * scale[0]
    rows = np.arange(res) * scale[2]
    cx, rz = np.meshgrid(cols, rows)
    verts = np.column_stack([cx.ravel(), (h * scale[1]).ravel(), rz.ravel()])
    # triangle indices over the grid
    idx = np.arange(res * res).reshape(res, res)
    a = idx[:-1, :-1].ravel()
    b = idx[:-1, 1:].ravel()
    c = idx[1:, :-1].ravel()
    d = idx[1:, 1:].ravel()
    tris = np.vstack([np.column_stack([a, c, b]), np.column_stack([b, c, d])])
    return verts, tris


# --------------------------------------------------------------------------- #
# Output: OBJ + relief PNG + JSON
# --------------------------------------------------------------------------- #


def reject_offmap(
    verts: np.ndarray, tris: np.ndarray, k: float = 4.0
) -> tuple[np.ndarray, np.ndarray, int]:
    """Drop triangles whose XZ centroid falls outside a generous Tukey fence.

    Unity scenes park disabled prefab variants / A* node-link templates at extreme
    coordinates (+/-1e6); these aren't playable geometry but explode bounds. A wide
    fence (k=4 IQR) keeps the whole real zone and trims only the off-map tail.
    Returns (verts, tris, n_tris_dropped).
    """
    if tris.shape[0] < 50:
        return verts, tris, 0
    cent = verts[tris].mean(axis=1)
    keep = np.ones(tris.shape[0], dtype=bool)
    for axis in (0, 2):  # X, Z
        q1, q3 = np.percentile(cent[:, axis], [25, 75])
        iqr = max(q3 - q1, 1.0)
        keep &= (cent[:, axis] >= q1 - k * iqr) & (cent[:, axis] <= q3 + k * iqr)
    dropped = int((~keep).sum())
    if dropped == 0:
        return verts, tris, 0
    sub = tris[keep]
    used = np.unique(sub)
    remap = np.full(verts.shape[0], -1, dtype=np.int64)
    remap[used] = np.arange(used.shape[0])
    return verts[used], remap[sub], dropped


def write_obj(verts: np.ndarray, tris: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="ascii") as fh:
        fh.write(f"# M&M zone geometry: {verts.shape[0]} verts, {tris.shape[0]} tris\n")
        np.savetxt(fh, verts, fmt="v %.3f %.3f %.3f")
        np.savetxt(fh, tris + 1, fmt="f %d %d %d")


# Compact binary mesh for the web viewer. Layout (little-endian):
#   magic 'MNMZ' | u32 version=1 | u32 vertCount | u32 triCount
#   float32[vertCount*3] positions (world X,Y,Z) | uint32[triCount*3] indices
def write_mesh_bin(verts: np.ndarray, tris: np.ndarray, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = np.array([1, verts.shape[0], tris.shape[0]], dtype="<u4")
    with path.open("wb") as fh:
        fh.write(b"MNMZ")
        fh.write(header.tobytes())
        fh.write(verts.astype("<f4").tobytes())
        fh.write(tris.astype("<u4").tobytes())


def _splat_relief(verts: np.ndarray, size: int, margin: int, clip: float = 0.5) -> Optional[dict]:
    """Rasterize vertex heights into a top-down grid via numpy (fast, no fill).

    Bounds use the ``clip``..``100-clip`` percentile of X/Z so a few off-map
    outliers (A* node-link templates parked at +/-1e6) don't blow up the view; the
    dense zone core fills the frame and stray verts clamp to the border.
    """
    if verts.shape[0] == 0:
        return None
    x, y, z = verts[:, 0], verts[:, 1], verts[:, 2]
    if verts.shape[0] >= 100 and clip > 0:
        min_x, max_x = np.percentile(x, [clip, 100 - clip])
        min_z, max_z = np.percentile(z, [clip, 100 - clip])
    else:
        min_x, max_x = float(x.min()), float(x.max())
        min_z, max_z = float(z.min()), float(z.max())
    span_x = max(max_x - min_x, 1.0)
    span_z = max(max_z - min_z, 1.0)
    scale = size / max(span_x, span_z)
    w = max(int(span_x * scale), 1)
    h = max(int(span_z * scale), 1)
    # pixel coords: X -> right, Z -> up (north-up => flip rows)
    px = np.clip(((x - min_x) * scale).astype(np.int32), 0, w - 1)
    pz = np.clip(((max_z - z) * scale).astype(np.int32), 0, h - 1)
    flat = pz.astype(np.int64) * w + px.astype(np.int64)
    hgrid = np.full(w * h, np.nan)
    # max-height per cell (top surface wins)
    order = np.argsort(y)  # ascending; later writes (higher y) overwrite
    np.put(hgrid, flat[order], y[order])
    hgrid = hgrid.reshape(h, w)
    return {
        "h": hgrid,
        "bounds": (min_x, min_z, max_x, max_z),
        "px_per_unit": scale,
        "w": w,
        "ph": h,
    }


def render_relief_png(verts: np.ndarray, path: Path, zone: str, *, size=2000, margin=80) -> bool:
    if not _HAVE_PIL:
        return False
    relief = _splat_relief(verts, size, margin)
    if relief is None:
        return False
    hgrid = relief["h"]
    w, h = relief["w"], relief["ph"]
    mask = ~np.isnan(hgrid)
    if not mask.any():
        return False
    hv = hgrid[mask]
    lo, hi = np.percentile(hv, 2), np.percentile(hv, 98)
    norm = np.nan_to_num(np.clip((hgrid - lo) / max(hi - lo, 1e-6), 0, 1))
    # terrain-ish colormap: low=deep blue/green, mid=green/brown, high=tan/white
    stops = np.array(
        [
            [30, 50, 90],
            [40, 110, 90],
            [90, 150, 80],
            [150, 150, 90],
            [170, 130, 90],
            [220, 220, 210],
        ],
        dtype=np.float64,
    )
    t = norm * (len(stops) - 1)
    i0 = np.clip(np.floor(t).astype(int), 0, len(stops) - 1)
    i1 = np.clip(i0 + 1, 0, len(stops) - 1)
    frac = (t - i0)[..., None]
    rgb = (stops[i0] * (1 - frac) + stops[i1] * frac).astype(np.uint8)
    img_arr = np.zeros((h, w, 3), dtype=np.uint8)
    img_arr[:] = (18, 18, 24)
    img_arr[mask] = rgb[mask]

    canvas = Image.new("RGB", (w + 2 * margin, h + 2 * margin), (18, 18, 24))
    canvas.paste(Image.fromarray(img_arr), (margin, margin))
    draw = ImageDraw.Draw(canvas)
    min_x, min_z, max_x, max_z = relief["bounds"]
    try:
        font = ImageFont.truetype("arial.ttf", 22)
        font_s = ImageFont.truetype("arial.ttf", 13)
    except OSError:
        font = font_s = ImageFont.load_default()
    draw.rectangle([margin, margin, margin + w, margin + h], outline=(120, 120, 140))
    draw.text((margin, 24), f"Zone geometry: {zone}", fill=(255, 255, 255), font=font)
    draw.text(
        (margin, 54),
        f"{int(mask.sum())} surface cells   X[{min_x:.0f}..{max_x:.0f}] "
        f"Z[{min_z:.0f}..{max_z:.0f}]   (north-up, height-shaded)",
        fill=(180, 180, 190),
        font=font_s,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path, "PNG")
    return True


def write_zone_outputs(
    verts: np.ndarray,
    tris: np.ndarray,
    zone: str,
    out_dir: Path,
    *,
    want_obj: bool,
    want_png: bool,
    web_dir: Optional[Path] = None,
) -> dict:
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in zone).strip("_") or "zone"
    verts, tris, dropped = reject_offmap(verts, tris)
    summary = {
        "zone": zone,
        "vertices": int(verts.shape[0]),
        "triangles": int(tris.shape[0]),
        "offmap_tris_dropped": dropped,
    }
    if verts.shape[0]:
        x, y, z = verts[:, 0], verts[:, 1], verts[:, 2]
        summary["bbox"] = {
            "min_x": float(x.min()), "max_x": float(x.max()),
            "min_y": float(y.min()), "max_y": float(y.max()),
            "min_z": float(z.min()), "max_z": float(z.max()),
        }
    outputs = {}
    if want_obj and verts.shape[0]:
        op = out_dir / f"{safe}.obj"
        write_obj(verts, tris, op)
        outputs["obj"] = _rel(op)
    if want_png and verts.shape[0]:
        pp = out_dir / f"{safe}.png"
        if render_relief_png(verts, pp, zone):
            outputs["png"] = _rel(pp)
    if web_dir is not None and verts.shape[0]:
        mp = web_dir / f"{safe}.mesh"
        write_mesh_bin(verts, tris, mp)
        outputs["mesh"] = mp.name
        summary["mesh_file"] = mp.name
    jp = out_dir / f"{safe}.json"
    summary["provenance"] = "client scene bundle: TerrainCollider + MeshCollider, world-space"
    jp.parent.mkdir(parents=True, exist_ok=True)
    jp.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    outputs["json"] = _rel(jp)
    summary["outputs"] = outputs
    return summary


# --------------------------------------------------------------------------- #
# Driver
# --------------------------------------------------------------------------- #


def find_region_bundles(keyword: Optional[str]) -> list[Path]:
    bdir = bundles_dir()
    if not bdir.is_dir():
        raise FileNotFoundError(f"bundles dir not found: {bdir} (set MNM_INSTALL)")
    bundles = sorted(bdir.glob("zone_*scenes_all*.bundle"))
    if keyword:
        bundles = [b for b in bundles if keyword.lower() in b.name.lower()]
    return bundles


def load_region_env(bundle: Path, resolve: str, *, log=print):
    """Load the scene bundle plus sibling bundles (per ``resolve`` tier) into one
    UnityPy env so collider mesh PPtrs into shared bundles resolve.

    Returns ``(env, main_cabs)`` where ``main_cabs`` is the set of bare CAB ids that
    belong to the scene bundle itself -- used to keep sibling-bundle colliders out
    of the per-scene output.
    """
    import UnityPy

    env = UnityPy.Environment()
    data, _ = strip_mnm_header(bundle.read_bytes())
    env.load_file(io.BytesIO(data))
    main_cabs = {_cab_id(k) for k in env.cabs.keys()}

    for kw in RESOLVE_TIERS.get(resolve, []):
        matches = sorted(bundle.parent.glob(f"*{kw}*.bundle"))
        if not matches:
            continue
        p = matches[0]
        try:
            sd, _ = strip_mnm_header(p.read_bytes())
            env.load_file(io.BytesIO(sd))
            log(f"  + sibling {kw} ({p.stat().st_size/1e6:.0f} MB)")
        except Exception as exc:  # noqa: BLE001 - resolution is best-effort
            log(f"  ! failed to load sibling {kw}: {exc}")
    return env, main_cabs


def _label_for_cab(cab: str, hints: list[str], scene_names: list[str]) -> str:
    """Best-effort scene label: exact root-name match to a real scene name, else
    the most distinctive root hint, else the short CAB id."""
    norm = {s.lower(): s for s in scene_names}
    for h in hints:
        if h.lower() in norm:
            return norm[h.lower()]
    if hints:
        return hints[0]
    return f"cab_{cab.replace('CAB-', '')[:8]}"


def process_region(
    bundle: Path,
    out_dir: Path,
    *,
    resolve: str,
    want_obj: bool,
    want_png: bool,
    web_dir: Optional[Path] = None,
    log=print,
) -> list[dict]:
    region = bundle.name.split("_")[1]
    log(f"\n=== region '{region}' :: {bundle.name} ({bundle.stat().st_size/1e6:.0f} MB) ===")
    env, main_cabs = load_region_env(bundle, resolve, log=log)
    log("  indexing transforms ...")
    tindex = TransformIndex(env)
    log(f"    {len(tindex.by_gameobject)} transforms indexed")

    scene_names = region_scene_names(env)
    log(f"  client scene names in region: {', '.join(scene_names) or '(none)'}")
    meshes = collect_region_geometry(env, tindex, main_cabs, log=log)
    if not meshes:
        log("  no walkable geometry collected")
        return []
    hints = cab_root_hints(env, tindex)

    results: list[dict] = []
    # order scenes largest-first for stable, meaningful numbering
    ordered = sorted(meshes.items(), key=lambda kv: -kv[1]._n)
    for i, (cab, wm) in enumerate(ordered):
        if wm.empty:
            continue
        verts, tris = wm.finalize()
        label = _label_for_cab(cab, hints.get(cab, []), scene_names)
        zone = f"{region}__{i:02d}_{label}"
        res = write_zone_outputs(
            verts, tris, zone, out_dir,
            want_obj=want_obj, want_png=want_png, web_dir=web_dir,
        )
        res["region"] = region
        res["cab"] = cab
        res["label"] = label
        res["root_hints"] = hints.get(cab, [])
        results.append(res)
        log(f"  scene {i:02d} [{label}]: {verts.shape[0]:,} verts / {tris.shape[0]:,} tris -> "
            f"{res['outputs'].get('png', res['outputs']['json'])}")

    # region manifest: scene-name candidates + per-scene stats, for naming
    manifest = out_dir / f"_region_{region}.manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "region": region,
                "bundle": bundle.name,
                "client_scene_names": scene_names,
                "scenes": [
                    {k: r[k] for k in ("zone", "label", "cab", "vertices", "triangles",
                                       "root_hints", "bbox") if k in r}
                    for r in results
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    log(f"  manifest -> {_rel(manifest)}")
    return results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--region", type=str, help="process region bundle(s) matching keyword")
    g.add_argument("--all-regions", action="store_true", help="process every zone region bundle")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument(
        "--resolve", choices=list(RESOLVE_TIERS), default="globals",
        help="sibling bundles to load so collider meshes resolve: "
             "none (scenes only), globals (~44MB, ~3x lift, default), "
             "full (adds 1.5GB shared-asset bundle, max coverage, slow)",
    )
    ap.add_argument("--no-obj", action="store_true", help="skip OBJ export")
    ap.add_argument("--no-png", action="store_true", help="skip relief PNG render")
    ap.add_argument(
        "--web", nargs="?", const=str(REPO / "site" / "maps" / "geometry"), default=None,
        help="also emit compact .mesh + manifest for the web viewer "
             "(default dir: site/maps/geometry)",
    )
    args = ap.parse_args(argv)

    if not args.region and not args.all_regions:
        ap.print_help()
        return 1

    bundles = find_region_bundles(None if args.all_regions else args.region)
    if not bundles:
        print("No matching zone scene bundles found.")
        return 1

    web_dir = Path(args.web) if args.web else None
    if web_dir:
        web_dir.mkdir(parents=True, exist_ok=True)

    args.out.mkdir(parents=True, exist_ok=True)
    all_results: list[dict] = []
    for b in bundles:
        all_results.extend(
            process_region(
                b, args.out,
                resolve=args.resolve,
                want_obj=not args.no_obj,
                want_png=not args.no_png,
                web_dir=web_dir,
            )
        )

    index = args.out / "geometry-index.json"
    index.write_text(json.dumps({"results": all_results}, indent=2), encoding="utf-8")
    print(f"\n{len(all_results)} scene output set(s) written to {args.out}")
    print(f"Index: {index}")

    if web_dir:
        web_manifest = {
            "type": "mnm-zone-geometry/v1",
            "zones": [
                {
                    "zone": r["zone"],
                    "label": r.get("label", r["zone"]),
                    "region": r.get("region"),
                    "mesh": r["outputs"]["mesh"],
                    "vertices": r["vertices"],
                    "triangles": r["triangles"],
                    "bbox": r.get("bbox"),
                }
                for r in all_results
                if r.get("outputs", {}).get("mesh")
            ],
        }
        (web_dir / "manifest.json").write_text(json.dumps(web_manifest, indent=2), encoding="utf-8")
        print(f"Web assets: {web_dir}  ({len(web_manifest['zones'])} zones)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
