#!/usr/bin/env python3
"""
extract_navmesh.py -- Pull the live A* navmesh out of Monsters & Memories (mnm.exe)
and write it as OBJ + JSON in WORLD coordinates, tagged with the current zone.

Pipeline:
  1. Re-resolve mnm.exe pid via frida (process may have restarted).
  2. Load client_re/frida_navmesh.js, which:
       - finds the live AstarPath (AstarPath.active, else the Client static-fields cache),
       - locates the NavGraph[] (RecastGraph tiles),
       - streams each tile's WORLD-space Int3 verts + reconstructed triangles.
  3. Int3 -> world units: divide each component by 1000 (A* stores millimetres).
  4. Emit data/client/navmesh_<zone>.obj and .json, print counts + bounding box,
     and cross-check against known live positions from data/client/world_log.jsonl.

If no navmesh is loaded (M&M is server-authoritative for movement and does not scan
an A* graph on the client), the script reports exactly what was found (AstarPath
pointer, CheckNavmeshValid result, graph list) and exits without writing geometry.

Usage:
  python extract_navmesh.py [--zone Freed] [--diagnose]
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
JS = os.path.join(HERE, "client_re", "frida_navmesh.js")
OUT_DIR = os.path.join(HERE, "data", "client")
WORLD_LOG = os.path.join(OUT_DIR, "world_log.jsonl")


def get_session():
    import frida
    dev = frida.get_local_device()
    pid = None
    for p in dev.enumerate_processes():
        if p.name.lower() == "mnm.exe":
            pid = p.pid
    if pid is None:
        sys.exit("mnm.exe is not running")
    return dev.attach(pid), pid


def current_zone(default="Freed"):
    """Best-effort: most recent zone name from world_log.jsonl."""
    zone = default
    try:
        with open(WORLD_LOG, encoding="utf-8") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("kind") == "zone" and o.get("name"):
                    zone = o["name"]
    except FileNotFoundError:
        pass
    return zone


def known_positions(limit=20000):
    """Return a list of plausible live world positions for validation."""
    pts = []
    try:
        with open(WORLD_LOG, encoding="utf-8") as fh:
            for line in fh:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get("kind") == "spawn" and o.get("pos"):
                    x, y, z = o["pos"]
                    # drop clamped/garbage rows (the capture clips bad reads to +-10000)
                    if abs(x) >= 9999 or abs(z) >= 9999:
                        continue
                    pts.append((x, y, z))
                    if len(pts) >= limit:
                        break
    except FileNotFoundError:
        pass
    return pts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zone", default=None, help="zone name tag (default: from world_log)")
    ap.add_argument("--diagnose", action="store_true", help="only report what is reachable, no extraction")
    args = ap.parse_args()

    zone = args.zone or current_zone()
    sess, pid = get_session()
    print(f"[extract_navmesh] attached pid={pid} zone={zone}")

    with open(JS, encoding="utf-8") as fh:
        src = fh.read()
    script = sess.create_script(src)

    tiles = []  # collected from streamed messages

    def on_msg(message, data):
        if message["type"] == "send":
            p = message["payload"]
            if isinstance(p, dict):
                if p.get("type") == "log":
                    print(f"  [js:{p.get('level')}] {p.get('message')}")
                elif p.get("type") == "tile":
                    tiles.append(p)
        elif message["type"] == "error":
            print("  [js:error]", message.get("description"))

    script.on("message", on_msg)
    script.load()

    diag = script.exports_sync.diagnose()
    print("[diagnose]", json.dumps(diag, indent=2))

    if args.diagnose:
        sess.detach()
        return

    result = script.exports_sync.extract()
    sess.detach()
    print("[extract result]", json.dumps(result, indent=2))

    if not result.get("ok"):
        print(f"\nNO NAVMESH EXPORTED: {result.get('reason')}")
        print("AstarPath.active / CheckNavmeshValid indicate the client has no loaded A* graph "
              "for this zone (movement is server-authoritative). Nothing written.")
        return

    # ---- assemble OBJ + JSON in world coordinates (Int3 mm -> /1000) ----
    obj_lines = [f"# M&M navmesh export  zone={zone}  pid={pid}",
                 f"# graphs={result['graphs']} tiles={result['tiles']} "
                 f"verts={result['vertices']} tris={result['triangles']}",
                 "# coordinates: A* Int3 millimetres / 1000 = world units"]
    json_tiles = []
    vbase = 0
    minb = [float("inf")] * 3
    maxb = [float("-inf")] * 3

    for t in tiles:
        verts_w = []
        for (x, y, z) in t["verts"]:
            wx, wy, wz = x / 1000.0, y / 1000.0, z / 1000.0
            verts_w.append((wx, wy, wz))
            obj_lines.append(f"v {wx:.3f} {wy:.3f} {wz:.3f}")
            for i, c in enumerate((wx, wy, wz)):
                minb[i] = min(minb[i], c)
                maxb[i] = max(maxb[i], c)
        for (a, b, c) in t["tris"]:
            # OBJ is 1-indexed and global
            obj_lines.append(f"f {vbase+a+1} {vbase+b+1} {vbase+c+1}")
        json_tiles.append({"graph": t["graph"], "tile": t["tile"],
                           "verts": verts_w, "tris": t["tris"]})
        vbase += len(verts_w)

    obj_path = os.path.join(OUT_DIR, f"navmesh_{zone}.obj")
    json_path = os.path.join(OUT_DIR, f"navmesh_{zone}.json")
    with open(obj_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(obj_lines) + "\n")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump({"zone": zone, "graphs": result["graphs"],
                   "tiles": result["tiles"], "vertices": result["vertices"],
                   "triangles": result["triangles"],
                   "bbox_min": minb, "bbox_max": maxb,
                   "data": json_tiles}, fh)

    print(f"\nWrote {obj_path}")
    print(f"Wrote {json_path}")
    print(f"vertices={result['vertices']} triangles={result['triangles']}")
    print(f"bbox world min={minb} max={maxb}")

    # ---- validation against known live positions ----
    pts = known_positions()
    if pts and all(v != float("inf") for v in minb):
        inside = 0
        for (x, y, z) in pts:
            if minb[0] <= x <= maxb[0] and minb[2] <= z <= maxb[2]:
                inside += 1
        print(f"[validate] {inside}/{len(pts)} known spawn positions fall within navmesh XZ bbox")
        ex = pts[0]
        print(f"[validate] sample known pos {ex} vs bbox x[{minb[0]:.1f},{maxb[0]:.1f}] "
              f"z[{minb[2]:.1f},{maxb[2]:.1f}]")


if __name__ == "__main__":
    main()
