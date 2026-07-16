# MnM map file format (`mnm-walk-trace/v2`)

Per-zone maps traced in the live overlay (`map_overlay.py`) are saved here as
`trace_<zone>_<n>.json` (manual SAVE) or `trace_<zone>_auto.json` (auto-save).
The format is plain JSON and **safe to hand-edit** — the loader is tolerant of
missing optional keys, extra keys, whitespace, and partial data.

## Coordinates

- **Every point is `[x, y, z]`** (three plain floats).
- **Horizontal map plane is `(x, z)`** — `x` = east/west, `z` = north/south.
- **`y` is HEIGHT** (up). The radar plots `(x, z)`; `y` only drives the height
  filter (showing/hiding other floors). `"plane": "xz"` records this.
- **Units are game world units** (same as `/loc`-style coords). No scaling.
- A 2-element point `[x, z]` is also accepted on load (y defaults to 0).

## File schema

```json
{
  "type": "mnm-walk-trace/v2",
  "zone_id":   "gnm-catacombs",        // stable zone KEY (from the game). May be null.
  "zone_name": "Catacombs of Dhom",    // pretty display name. May be null.
  "plane": "xz",                       // horizontal = (x,z); y = height
  "segment_count": 2,
  "point_count": 9,

  "segments": [                        // WALLS / strokes: each is a polyline.
    [[10,5,10],[10,5,90],[90,5,90]],   //   - LINE-tool runs = straight edges
    [[20,5,20],[21.3,5,40.0]]          //   - TRACE runs = followed path
  ],

  "rooms": [                           // CLOSED loops -> filled floor polygons.
    [[0,5,0],[100,5,0],[100,5,100],[0,5,100]]
  ],

  "tags": [                            // labeled point markers.
    {"label": "north door", "x": 50, "y": 5, "z": 0}
  ],

  "points_xz":  [[10,10],[10,90], ...],   // flat concat of all segment points
  "points_xyz": [[10,5,10],[10,5,90], ...]//   (back-compat / quick feed)
}
```

### Field reference

| Key | Required | Meaning |
|-----|----------|---------|
| `type` | recommended | `"mnm-walk-trace/v2"`. v1 / older files (flat `points_*`) also load. |
| `zone_id` | optional | Stable zone **key** used to match files to the current zone. |
| `zone_name` | optional | Human-readable zone name (also used for matching + the filename). |
| `plane` | optional | Always `"xz"` for this game (informational). |
| `segments` | optional | List of polylines (walls / strokes). Each is `[[x,y,z],...]`, ≥2 points. |
| `rooms` | optional | List of **closed** vertex loops, drawn as filled floor polygons. ≥3 points each. |
| `tags` | optional | List of `{label, x, y, z}` markers. `y` may be omitted (→0). |
| `points_xz` / `points_xyz` | optional | Flat concatenation of all segment points; how v1 files stored a single path. |

## Hand-editing tips

- **Move a wall:** edit the `[x,y,z]` numbers inside the relevant `segments` entry.
- **Add a straight wall:** append a new `[[x1,y1,z1],[x2,y2,z2]]` to `segments`.
- **Mark a room floor:** add a closed loop (first ≈ last vertex) to `rooms`.
- **Drop a label:** add `{"label":"...", "x":..,"y":..,"z":..}` to `tags`.
- You can delete `points_xz`/`points_xyz` (the overlay regenerates them on save).
- Unknown extra keys are ignored. A malformed point/segment is skipped, not fatal.

## Matching / loading

The overlay auto-loads a zone's map by matching files on the zone **name-slug**,
the zone **key-slug**, OR the `zone_id`/`zone_name` stored *inside* the file — so a
file keeps loading even if the pretty name resolves later. All matching files for a
zone are **merged** (segments/rooms appended, tags concatenated).

## Sharing maps

Use `client_re/map_pack.py` to bundle all `trace_*.json` into one shareable
`mnm-mappack/v1` pack and to import a pack back:

```sh
python client_re/map_pack.py --export mymaps.json          # bundle this maps dir
python client_re/map_pack.py --import mymaps.json           # merge (skip existing)
python client_re/map_pack.py --import mymaps.json --overwrite
```
