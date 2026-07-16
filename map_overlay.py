#!/usr/bin/env python3
"""Real-time map overlay (radar) + /track-style list for Monsters and Memories.

Attaches to the running mnm.exe via frida (agent: client_re/frida_map.js), maintains
an entity table from spawn/despawn/position-update packets, and renders an
always-on-top tkinter radar over the game window:

  * top-down radar centred on the local player (player dot + heading arrow),
  * mob/object/player dots colour-coded by entity type and CONSIDER colour,
  * range rings + cardinal labels,
  * an EQ /track-style list of entities sorted by distance, with compass direction.

----------------------------------------------------------------------------------
TOGGLE + INTERACTION (refinement)
----------------------------------------------------------------------------------
The overlay starts HIDDEN. Press **M** (while the game window is focused) to show /
hide it. The M key is captured with a global low-level keyboard hook so it works
while the GAME has focus. The toggle is GATED:
  * only fires when mnm.exe is the foreground window, AND
  * is suppressed (and the keystroke passes through to the game) while the in-game
    chat input box is focused -- so 'M' types normally when chatting. Chat focus is
    read from the game via the frida rpc chatInputFocused() (Client.get_CurrentInputChatView).

While VISIBLE the overlay is topmost ONLY while the game (a monitored mnm.exe) is
the foreground window; when any other window is focused it drops out of the topmost
band so it no longer floats over the desktop/browser, and pops back when the game
regains focus. It is NOT click-through:
  * LEFT-DRAG on the radar moves the window,
  * drag the bottom-right grip to RESIZE,
  * MOUSE WHEEL over the radar zooms (changes the plotted range),
  * press R (overlay focused) to toggle north-up <-> heading-up.

The map is NORTH-UP by default (fixed map; the centre player TRIANGLE rotates to the
player's live facing, like a standard minimap). Heading-up (rotate the world to the
facing instead) is available via R or --heading-up. Live facing comes from the
rendered Transform eulerAngles.y (yaw, deg), polled with the position.

Extra overlays:
  * a line + ring from the player to the entity currently TARGETED in-game
    (Client.Target 0x495740 -> entity+0x90 id; cleared on despawn / zone / untarget),
  * dot colours by identity tier: group/guild players GREEN, other players MAGENTA,
    self cyan, mobs by CONSIDER colour, corpses grey (roster.py IdentityTracker),
  * TRACK-LIST CONTROLS: the list is grouped FRIENDLY / PLAYERS / NPCs / OBJECTS --
    FRIENDLY splits known friends (group/guild/pet, via the identity tier) out from
    random other players. Each group header has a [+/-] to collapse the LIST and an
    EYE icon to hide that category from the RADAR (both persisted). A fuzzy SEARCH
    box across the top of the list filters by name (substring or in-order
    subsequence, so 'grdog' finds 'guard dog') and filters the radar dots too, not
    just the list. Type wrapping keeps the toolbar buttons on screen as the window
    narrows (they wrap to extra rows rather than running off the right edge).
  * IMPORTABLE BACKGROUND MAP: the IMG toolbar button opens a calibration panel to
    load a wiki/hand-drawn map image and lay it UNDER the radar so its features can
    be eyeballed against the live dots + walk-trace. The image is anchored in WORLD
    space (centre x/z, world-units-per-source-pixel scale, rotation offset) and flows
    through the SAME world->screen transform as everything else -- so it pans, wheel-
    zooms and rotates (heading-up) in lockstep with the dots, clipped to the radar
    disc. While the panel is open: DRAG inside the disc moves the image, WHEEL scales
    it, and the panel buttons rotate (±1/±5°), scale, fade, CENTER-on-player, SAVE.
    CALIBRATE… (panel button) opens a DEDICATED, normal (interactive, non-transparent)
    window for georeferencing instead of hand-aligning: the FULL source image is shown
    in a zoomable (wheel) / pannable (drag) canvas so features can be picked precisely.
    Flow: click "Capture position" (or press G) to grab the player's live world (X,Z),
    then CLICK that feature on the image -> one ground-control point (a numbered,
    draggable, right-click-deletable marker). Collect 3-5 and a least-squares 2D
    similarity (scale+rotation+translation WITH the expected Y-flip) auto-solves and
    REPLACES the manual anchor; a table lists index/world/pixel/residual with the worst
    row RED, RMS is shown, and the ON-RADAR image updates live. SAVE persists the GCPs
    additively in the same file. Calibration persists per-zone to
    data/client/maps/mapimg_<zone>.json and auto-loads on zone entry (like the walk-
    trace map). Needs Pillow (ships with the client deps); else a "needs Pillow" note.
  * WALK-TRACE + TAGS + HEIGHT FILTER: bottom toolbar TRACE / TAG / CLEAR / SAVE /
    H. Everything below is anchored RIGIDLY in zone (X,Z) world space via ONE
    world->screen transform that uses the RAW self position (not the eased radar
    centre) and the SAME live scale/rotation as the entity dots -- so parallel world
    walls stay parallel and everything scales with wheel-zoom and rotates with R.
      - TRACE = pen up/down. Each TRACE-ON starts a NEW disconnected SEGMENT; the
        trace is a LIST OF SEGMENTS (no line ever connects one segment to the next).
        Points are absolute world (x,y,z), decimated (>=~1.5 units apart).
      - TAG drops a labeled marker at the player's CURRENT position; the label is
        typed in a NON-BLOCKING inline Tk Entry (NOT simpledialog -- modal dialogs
        block the Tk mainloop and freeze the overlay). Enter commits, Escape cancels,
        blank -> auto "Tag N". The tag anchors where you stood when you clicked TAG.
      - H cycles a HEIGHT (Y) filter: None(all) -> +/-10 -> +/-25 -> +/-60. When set,
        entities AND trace segments off the player's floor are dimmed (height_hide
        toggles dim vs hide). NOTE the user calls height the "Z axis"; in OUR coords
        height is the Y component (the horizontal radar plane is X,Z).
      - CLEAR wipes all segments AND tags. SAVE writes data/client/maps/
        trace_<zone>_<n>.json (schema mnm-walk-trace/v2: segments + tags + flat
        points). A zone change auto-saves trace_<zone>_auto.json then clears so
        zones never mix in one trace.

  ELEVATION-VIEW (future, NOT built): the data model already carries Y on every
  entity, trace point, and tag, so a side/elevation view is a pure rendering add:
  introduce a view-mode that plots (signedHorizontalDistance, Y) instead of (X, Z)
  -- i.e. project each world point onto a vertical plane (e.g. horizontal distance
  from the player along the current facing or a chosen azimuth as the screen-X, and
  Y as screen-Y). The same world_to_screen plumbing (raw-self anchor, scale, dim
  filter) applies; only the per-point (sx,sy) mapping changes. A V toggle alongside
  R would switch top-down <-> elevation. No new data capture is required.

----------------------------------------------------------------------------------
COORDINATE PLANE
----------------------------------------------------------------------------------
Positions are 3 floats. Unity convention is X=east, Z=north, Y=up; M&M follows it.
The horizontal floor plane is HARDCODED to (X, Z) = components (0, 2); height is Y
(component 1). This is FIXED -- there is NO motion-based auto-detection. (An earlier
variance detector mislocked to X,Y when the player was stationary at startup -- idle
Y bob won by noise -- which turned the radar into a side/elevation view and made the
field look "squished". Proven X,Z floor: trace bboxes vary in X/Z with near-constant
Y, and the zone maps are defined in x,z.) Only an explicit --plane xy / yz overrides.

Heading is the Unity Y-euler (yaw) in DEGREES (verified from DoInterpolationMovement
0x578680 / SendPositionUpdatePacket 0x5D9DE0: FromEulerRad on the +0x14 field with
the Deg2Rad constant): yaw 0 faces +Z (north), 90 faces +X (east). The player arrow
draws (sin h, -cos h) and the track-list compass uses atan2(east, north) -- both
match that convention. The track list flags height with ^ / v when an entity is
clearly above / below the player. Dots ease toward their latest server position so
motion glides at the ~6 Hz update rate (disable with --no-smooth). The +/-10000
"unpositioned" spawn sentinel is rejected so it never plots.

----------------------------------------------------------------------------------
USAGE
----------------------------------------------------------------------------------
  python map_overlay.py                 # auto-find mnm.exe; starts hidden, press M
  python map_overlay.py --pid 39588     # explicit pid
  python map_overlay.py --range 300     # initial radar range in world units
  python map_overlay.py --show          # start visible instead of hidden
  python map_overlay.py --windowed      # plain debug window (no hotkey / topmost)
  python map_overlay.py --plane xz      # force horizontal axes (default auto->xz)
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import threading
import time
from pathlib import Path

import tkinter as tk
from tkinter import filedialog

# Pillow is used ONLY for the importable background-map layer (scale/rotate a wiki
# map image and lay it under the radar to eyeball alignment). It ships with the
# client deps (UnityPy pulls it in). Degrade gracefully if it is ever missing: the
# IMG button just reports it needs Pillow and the rest of the overlay is unaffected.
try:
    from PIL import Image, ImageTk, ImageChops, ImageDraw
    _HAVE_PIL = True
except Exception:  # pragma: no cover
    _HAVE_PIL = False

try:
    import frida
except Exception as e:  # pragma: no cover
    print("frida is required:  pip install frida-tools", file=sys.stderr)
    raise

# Shared auto-detect / auto-reconnect / multi-client connection layer.
sys.path.insert(0, str(Path(__file__).parent / "client_re"))
from mnm_connect import ClientManager, foreground_pid as _mgr_foreground_pid  # noqa: E402
# Reuse the game-data-sourced identity classifier (group/guild/self/player/enemy)
# rather than reinventing it -- read-only, owned by the DPS effort.
from roster import IdentityTracker, ETYPE_PLAYER  # noqa: E402

# Sentinel etype for entities surfaced by the collection-enumeration / target
# upsert path, for which we have NO reliable spawn etype (it isn't in a recoverable
# entity field). Rendered as a neutral dot until a real spawn or party/guild
# classification arrives. Distinct from the real spawn etypes (0,1,3,4,6).
ETYPE_UNKNOWN = -1

ROOT = Path(__file__).parent
AGENT = ROOT / "client_re" / "frida_map.js"
PROCESS = "mnm.exe"
STALE_SECONDS = 20.0          # drop entities not heard from in this long
TICK_MS = 100                 # ~10 Hz redraw

# World-coordinate sanity bound (mirrors plausible() in frida_map.js). The server
# uses the +/-10000 corners as an "unpositioned" sentinel for freshly-spawned but
# not-yet-placed entities; reject those so they neither plot nor appear in the
# track list. Real zones observed within ~[-2600, 4800].
COORD_LIMIT = 9999.0


def _coords_ok(x, y, z):
    return (x is not None and y is not None and z is not None and
            -COORD_LIMIT < x < COORD_LIMIT and
            -COORD_LIMIT < z < COORD_LIMIT)

IS_WIN = sys.platform.startswith("win")
if IS_WIN:
    import ctypes
    from ctypes import wintypes
    # Pointer-sized unsigned type for hook lParam (default wintypes.LPARAM is signed
    # c_long and overflows on 64-bit when it carries a struct pointer).
    LPARAM_PTR = ctypes.c_size_t


# --------------------------------------------------------------------------- #
#  Consider colours                                                           #
# --------------------------------------------------------------------------- #
# Consider Channel id -> con colour name. CORRECTED to the IL2CPP Channel enum:
# ConsiderGREY..ConsiderRED = 124,126,128,130,132,134,136,138 (channel_enum.json;
# a live consider line in chat_snapshot.json resolved to the name "ConsiderBLUE").
# The old 94..101 values were the BuffFadeDetriment* channels -- con never matched.
# Must stay in sync with CON_CHANNELS in client_re/frida_map.js.
CON_CHANNEL_NAME = {
    124: "grey", 126: "lightgreen", 128: "green", 130: "lightblue",
    132: "blue", 134: "white", 136: "yellow", 138: "red",
}
CON_PALETTE = {
    "grey":       "#9a9a9a",
    "lightgreen": "#88ff88",
    "green":      "#22cc22",
    "lightblue":  "#88ccff",
    "blue":       "#3a7bff",
    "white":      "#ffffff",
    "yellow":     "#ffe23f",
    "red":        "#ff4040",
}


# --------------------------------------------------------------------------- #
#  Entity state                                                               #
# --------------------------------------------------------------------------- #
class Entity:
    __slots__ = ("id", "name", "etype", "x", "y", "z", "heading", "last_seen",
                 "con", "tier", "a4", "race", "gm")

    def __init__(self, eid):
        self.id = eid
        self.name = None
        self.etype = None
        self.x = self.y = self.z = 0.0
        self.heading = 0.0
        self.last_seen = time.time()
        self.con = None          # con colour name once considered
        self.tier = None         # identity tier (self/pet/group/guild/player/enemy)
        # type-classifier fields (from spawn/enum). a4 = player race/class id
        # (players 111..117, else 0); race = 3-char model code; gm = GM flag.
        self.a4 = None
        self.race = None
        self.gm = False


class WorldState:
    """Thread-safe entity table fed by the frida message callback."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entities: dict[int, Entity] = {}
        self.self_id = None
        self.self_pos = None          # (x, y, z)
        self.self_src = None          # frida source that last set self_pos (debug)
        self.target_id = None         # entity id the player currently has targeted
        self._self_history = []        # for empirical horizontal-axis detection
        self.plane_axes = None         # (h0, h1) horizontal component indices once known
        # creature-name (lowercased) -> con colour name, from consider lines.
        self.con_by_name: dict[str, str] = {}
        # game-sourced friend/foe classifier (self/pet/group/guild/player/enemy).
        self.identity = IdentityTracker()
        # current zone (for trace export / auto-save on zone change).
        self.zone_id = None
        self.zone_name = None
        # walk-trace: a LIST OF SEGMENTS (pen up/down). Each TRACE ON starts a new
        # segment; points append to the last segment; TRACE OFF ends it. Segments
        # never connect to each other. Each segment is a list[tuple(x,y,z)].
        self.tracing = False
        self.trace_segments = []      # list[list[tuple(x,y,z)]]
        # map tags / annotations: labeled markers anchored in world coords.
        self.tags = []                # list[dict{label, x, y, z}]
        # LOADED background map layer (saved traces/tags for this zone), kept
        # SEPARATE from the live trace buffer so SAVE/CLEAR don't touch it.
        self.loaded_segments = []     # list[list[tuple(x,y,z)]]
        self.loaded_tags = []         # list[dict{label, x, y, z}]
        self.loaded_rooms = []        # list[list[tuple(x,y,z)]] closed floor loops
        self.loaded_from = None       # filename(s) the background layer came from
        # LINE tool: in-progress vertex list (the current straight-segment being
        # built by dropping points). Committed into trace_segments on finish.
        self.line_active = False
        self.line_vertices = []       # list[tuple(x,y,z)] for the current line run
        # CLOSED ROOMS: vertex loops to fill as floor polygons.
        self.rooms = []               # list[list[tuple(x,y,z)]]
        # ALERTS: pluggable alert sink (set by the overlay) + de-dup of GM ids that
        # have already fired this "appearance" (cleared on despawn/zone so a GM that
        # leaves and returns re-alerts).
        self.alerts = None            # AlertSystem or None
        self._gm_alerted = set()      # entity ids we've already GM-alerted
        self.watchlist = None         # Watchlist or None (shared via WorldManager)

    def _check_gm_alert(self, e):
        """Fire a GM alert ONCE when a validated GM entity first appears (or
        re-appears). Caller holds self.lock."""
        if self.alerts is None:
            return
        if is_gm(e):
            if e.id not in self._gm_alerted:
                self._gm_alerted.add(e.id)
                self.alerts.fire("gm", e.name or f"#{e.id}", entity_id=e.id)
        else:
            self._gm_alerted.discard(e.id)   # no longer a GM -> allow re-alert later

    # -- ingest -------------------------------------------------------------
    def on_spawn(self, p):
        eid = p.get("id")
        if eid is None:
            return
        with self.lock:
            e = self.entities.get(eid) or Entity(eid)
            e.name = p.get("name") or e.name
            e.etype = p.get("etype")
            pos = p.get("pos") or [None, None, None]
            if _coords_ok(*pos):
                e.x, e.y, e.z = pos
            else:
                # unpositioned/sentinel spawn -> keep the entity record (so the
                # matching despawn is handled) but leave its last good position.
                pos = [None, None, None]
            if p.get("heading") is not None:
                e.heading = p["heading"]
            e.last_seen = time.time()
            # apply any already-known con colour for this name
            if e.name:
                e.con = self.con_by_name.get(e.name.lower(), e.con)
            self.entities[eid] = e
            # feed the identity classifier the spawn etype (player vs NPC backstop).
            if e.name and e.etype is not None:
                self.identity.handle_identity_message(
                    {"kind": "etype", "name": e.name, "etype": e.etype, "id": eid})
            # If this is the local player's entity (id already confirmed via
            # get_IsMine), its spawn position is our position -- centre the radar
            # without waiting for movement / UpdateMyPosition. Crucial post-zone.
            if eid == self.self_id and all(v is not None for v in pos):
                self.self_pos = (e.x, e.y, e.z)
                if e.name is None:
                    e.name = "(you)"
                self._track_axes((e.x, e.y, e.z))
            sp_name = e.name
        # watchlist spawn (its own lock; de-dups per id so re-enum doesn't re-fire).
        if self.watchlist is not None and sp_name:
            self.watchlist.on_spawn(sp_name, eid)

    def on_pos(self, p):
        eid = p.get("id")
        pos = p.get("pos")
        if eid is None or not pos or not _coords_ok(*pos):
            return
        with self.lock:
            e = self.entities.get(eid)
            if e is None:
                e = Entity(eid)
                self.entities[eid] = e
            e.x, e.y, e.z = pos
            if p.get("heading") is not None:
                e.heading = p["heading"]
            e.last_seen = time.time()
            # self entity's per-entity position update is also our position
            if eid == self.self_id:
                self.self_pos = (e.x, e.y, e.z)
                self._track_axes((e.x, e.y, e.z))

    def on_enum(self, p):
        """Upsert an entity discovered by walking the client's entity collection
        (or via the target hook). Surfaces entities that existed BEFORE we attached
        / that we never saw spawn. We get id, name, guild, pos -- but NOT a reliable
        spawn-etype (it is not in a recoverable entity field), so we DON'T overwrite
        a known etype; an enum-only entity gets etype=ETYPE_UNKNOWN and renders as a
        neutral dot until it (re)spawns with a real etype or is classified by name/
        party/guild. Names fill in the "numbered" entities; pos makes them plottable.
        """
        eid = p.get("id")
        if eid is None:
            return
        name = p.get("name")
        guild = p.get("guild")
        pos = p.get("pos")
        with self.lock:
            e = self.entities.get(eid)
            new = e is None
            if new:
                e = Entity(eid)
                self.entities[eid] = e
            if name:                              # don't clobber a known name with ""
                e.name = name
            if e.etype is None:                   # only set if we have no spawn etype
                e.etype = ETYPE_UNKNOWN
            # type-classifier fields (a4/race/gm) -- always refresh from the enum.
            if p.get("a4") is not None:
                e.a4 = p["a4"]
            if p.get("race"):
                e.race = p["race"]
            e.gm = bool(p.get("gm"))
            if pos and _coords_ok(*pos):
                e.x, e.y, e.z = pos
            e.last_seen = time.time()
            if e.name:
                e.con = self.con_by_name.get(e.name.lower(), e.con)
            # feed identity (name + guild) so guildmates can colour green; etype is
            # unknown here so the player-vs-NPC backstop isn't asserted.
            if e.name and guild is not None:
                self.identity.handle_identity_message(
                    {"kind": "guild", "name": e.name, "guild": guild})
            if eid == self.self_id and pos and _coords_ok(*pos):
                self.self_pos = (e.x, e.y, e.z)
            self._check_gm_alert(e)
            en_name = e.name
            en_type = classify_type(e) if e.name else None
        # watchlist spawn (de-dups per id; updates the name's type tag).
        if self.watchlist is not None and en_name:
            if self.watchlist.is_watched(en_name):
                self.watchlist.add(en_name, en_type or "unknown")   # refresh type tag
            self.watchlist.on_spawn(en_name, eid)

    def on_self(self, p):
        pos = p.get("pos")
        if not pos:
            return
        with self.lock:
            self.self_id = p.get("id", self.self_id)
            self.self_pos = tuple(pos)
            self.self_src = p.get("src")          # which frida source last set it
            # keep the local player in the entity table too (for the dot/list)
            if self.self_id is not None:
                e = self.entities.get(self.self_id) or Entity(self.self_id)
                e.x, e.y, e.z = pos
                if p.get("heading") is not None:
                    e.heading = p["heading"]
                if e.name is None:
                    e.name = "(you)"
                e.last_seen = time.time()
                self.entities[self.self_id] = e
            self._track_axes(pos)
            self._record_trace(pos)

    # -- LINE tool: point-to-point straight wall segments -------------------
    # Distinct from the continuous follow-TRACE: the user stands at a corner and
    # DROPS a vertex (hotkey at the player's current position); consecutive
    # vertices form straight edges. A line run is committed into the SAME
    # trace_segments buffer on finish (so it saves/loads/anchors/zooms identically).
    _ROOM_CLOSE2 = 6.0 * 6.0       # last vertex within this of the first -> closed room

    def line_start(self):
        """Enter line mode and begin a fresh vertex run."""
        with self.lock:
            self.line_active = True
            self.line_vertices = []

    def line_drop(self):
        """Drop a vertex at the player's CURRENT position. Returns the new count, or
        None if no position / not in line mode."""
        with self.lock:
            if not self.line_active or self.self_pos is None:
                return None
            self.line_vertices.append(tuple(self.self_pos))
            return len(self.line_vertices)

    def line_undo(self):
        """Remove the last dropped vertex. Returns the new count (or None)."""
        with self.lock:
            if not self.line_active or not self.line_vertices:
                return None
            self.line_vertices.pop()
            return len(self.line_vertices)

    def line_finish(self, close_room=False):
        """Commit the current line run as a trace segment and exit line mode. If the
        run is a closed loop (last vertex near the first) OR close_room is forced,
        also store it as a filled-floor room. Returns (segment_committed, room_added)."""
        with self.lock:
            verts = list(self.line_vertices)
            self.line_vertices = []
            self.line_active = False
            seg_committed = False
            room_added = False
            if len(verts) >= 2:
                self.trace_segments.append([tuple(v) for v in verts])
                seg_committed = True
            if len(verts) >= 3:
                fx, _, fz = verts[0]
                lx, _, lz = verts[-1]
                closed = ((lx - fx) ** 2 + (lz - fz) ** 2) <= self._ROOM_CLOSE2
                if closed or close_room:
                    self.rooms.append([tuple(v) for v in verts])
                    room_added = True
            return seg_committed, room_added

    def line_state(self):
        """(active, vertex_count) snapshot for the UI/rubber-band."""
        with self.lock:
            return self.line_active, len(self.line_vertices)

    def line_vertices_copy(self):
        with self.lock:
            return list(self.line_vertices)

    def rooms_copy(self):
        with self.lock:
            return [list(r) for r in self.rooms]

    # -- walk trace (multi-segment / pen up-down) ---------------------------
    _TRACE_MIN_STEP2 = 1.5 * 1.5    # only add a point after moving >= ~1.5 units
    _TRACE_MAX_POINTS = 20000       # hard cap on TOTAL points across all segments

    def _trace_total_points(self):
        return sum(len(s) for s in self.trace_segments)

    def _record_trace(self, pos):
        """Append a world point to the CURRENT segment if recording and the player
        moved far enough (decimation). Caller holds self.lock."""
        if not self.tracing or pos is None or not self.trace_segments:
            return
        seg = self.trace_segments[-1]
        if seg:
            lx, _, lz = seg[-1]
            if (pos[0] - lx) ** 2 + (pos[2] - lz) ** 2 < self._TRACE_MIN_STEP2:
                return
        if self._trace_total_points() < self._TRACE_MAX_POINTS:
            seg.append(tuple(pos))

    def set_tracing(self, on: bool):
        """Pen up/down. Turning ON starts a NEW segment so it never connects to the
        previous one; turning OFF just stops appending."""
        with self.lock:
            on = bool(on)
            if on and not self.tracing:
                self.trace_segments.append([])      # new disconnected segment
            self.tracing = on

    def clear_trace(self):
        """Wipe ALL segments, rooms, tags, and any in-progress line (CLEAR)."""
        with self.lock:
            self.trace_segments = []
            self.tags = []
            self.rooms = []
            self.line_vertices = []
            if self.tracing:                        # keep pen down -> fresh segment
                self.trace_segments.append([])

    def trace_segments_copy(self):
        with self.lock:
            return [list(s) for s in self.trace_segments]

    def trace_state(self):
        """(tracing_on, total_point_count, segment_count, tag_count, zone_label).
        zone_label = pretty name if known, else the raw key, else None."""
        with self.lock:
            return (self.tracing, self._trace_total_points(),
                    len(self.trace_segments), len(self.tags),
                    self.zone_name or self.zone_id)

    # -- map tags / annotations ---------------------------------------------
    def current_pos(self):
        with self.lock:
            return tuple(self.self_pos) if self.self_pos is not None else None

    def add_tag(self, label):
        """Drop a labeled marker at the player's CURRENT world position."""
        with self.lock:
            if self.self_pos is None:
                return False
            x, y, z = self.self_pos
            self.tags.append({"label": str(label), "x": float(x),
                              "y": float(y), "z": float(z)})
            return True

    def add_tag_at(self, label, pos):
        """Drop a labeled marker at an explicit world (x,y,z) -- used so the tag is
        anchored where the player stood when TAG was clicked, not where they are
        when they finish typing the label (the inline entry is non-blocking)."""
        if pos is None:
            return False
        with self.lock:
            x, y, z = pos
            self.tags.append({"label": str(label), "x": float(x),
                              "y": float(y), "z": float(z)})
            return True

    def tags_copy(self):
        with self.lock:
            return [dict(t) for t in self.tags]

    # -- loaded background map layer ----------------------------------------
    def load_map(self, segments, tags, rooms, sources):
        """Install a loaded background map (kept separate from the live trace)."""
        with self.lock:
            self.loaded_segments = [list(s) for s in segments]
            self.loaded_tags = [dict(t) for t in tags]
            self.loaded_rooms = [list(r) for r in rooms]
            self.loaded_from = sources

    def clear_loaded(self):
        with self.lock:
            self.loaded_segments = []
            self.loaded_tags = []
            self.loaded_rooms = []
            self.loaded_from = None

    def loaded_copy(self):
        with self.lock:
            return ([list(s) for s in self.loaded_segments],
                    [dict(t) for t in self.loaded_tags],
                    [list(r) for r in self.loaded_rooms], self.loaded_from)

    def on_selfid(self, p):
        """Game-confirmed local-player entity id (from get_IsMine).

        Fires constantly (even at rest), and the id CHANGES every zone -- so this
        is how we re-acquire ``self`` after zoning, independent of UpdateMyPosition
        (which only fires on movement). When the id is known we adopt that entity's
        already-known position as ``self_pos`` so the radar centres immediately,
        without waiting for the player to move.
        """
        eid = p.get("id")
        if eid is None:
            return
        with self.lock:
            self.self_id = eid     # allowed to update to a new value (new zone)
            e = self.entities.get(eid)
            if e is not None:
                # the self entity already spawned this zone -> use its position
                pos = (e.x, e.y, e.z)
                self.self_pos = pos
                if e.name is None:
                    e.name = "(you)"
                self._track_axes(pos)

    def on_despawn(self, p):
        eid = p.get("id")
        if eid is None:
            return
        with self.lock:
            e = self.entities.pop(eid, None)
            self._gm_alerted.discard(eid)   # gone -> re-alert if it returns
            if eid == self.target_id:     # targeted entity gone -> clear the line
                self.target_id = None
            nm = e.name if e else None
        # range-cull despawn (NOT death): drop the watch id so a later re-entry
        # counts as a fresh appearance, but learn NO interval.
        if self.watchlist is not None and nm:
            self.watchlist.on_despawn(nm, eid)

    def on_death(self, p):
        """Authoritative kill (Client.OnDeath). Record the death time for watched
        names so the respawn interval can be learned."""
        eid = p.get("id")
        name = p.get("name")
        if not name:
            with self.lock:
                e = self.entities.get(eid)
                name = e.name if e else None
        if self.watchlist is not None and name and eid is not None:
            self.watchlist.on_death(name, eid)

    def on_target(self, p):
        """Current target changed: store the target entity id (None = cleared)."""
        with self.lock:
            self.target_id = p.get("id")   # may be None when the target is cleared

    def on_mine(self, p):
        with self.lock:
            self.identity.handle_identity_message({
                "kind": "mine", "name": p.get("name"),
                "value": p.get("value"), "guild": p.get("guild")})

    def on_party(self, p):
        with self.lock:
            self.identity.handle_identity_message({
                "kind": "party", "name": p.get("name"), "value": p.get("value")})

    def on_guild(self, p):
        with self.lock:
            self.identity.handle_identity_message({
                "kind": "guild", "name": p.get("name"), "guild": p.get("guild")})

    def on_zone(self, p):
        """Zone transition: old-zone entities are gone and the local-player entity
        id is about to change. Clear the entity table and drop the stale self
        id/pos so we re-acquire via get_IsMine + the new self entity's spawn. The
        radar shows "waiting for player position" only until the new self position
        arrives (typically immediately, from the self entity's spawn).

        plane_axes is kept: the horizontal plane is a property of the coordinate
        system, not the zone, and self movement can still re-confirm it.
        """
        # Auto-save the trace+tags from the OLD zone (if any) before clearing, so a
        # walk that spans zones is split per-zone. File I/O is done OUTSIDE the lock.
        # NOTE: the zone EVENT no longer carries the zone name/id (its packet fields
        # were the PLAYER's). The real zone identity comes from on_zonename (the
        # GetZoneName hook); we DON'T touch zone_id/zone_name here -- on_zonename
        # updates them when the new zone resolves. We auto-save under the OLD zone.
        saved_segs = None
        saved_tags = None
        saved_zone = (None, None)
        with self.lock:
            if self.trace_segments or self.tags:
                saved_segs = [list(s) for s in self.trace_segments if s]
                saved_tags = [dict(t) for t in self.tags]
                saved_zone = (self.zone_id, self.zone_name)
            self.entities.clear()
            self._gm_alerted.clear()                # new zone -> re-alert any GMs
            if self.watchlist is not None:
                self.watchlist.clear_live()         # all watched names now absent
            self.self_id = None
            self.self_pos = None
            self.target_id = None
            self._self_history.clear()
            self.trace_segments = []                # don't mix zones in one trace
            self.tags = []
            if self.tracing:                        # keep pen down for the new zone
                self.trace_segments.append([])
        if saved_segs or saved_tags:
            try:
                save_trace_file(saved_zone[0], saved_zone[1],
                                saved_segs or [], saved_tags or [], auto=True)
            except Exception as ex:
                print("[trace] auto-save failed:", ex)

    def on_zonename(self, p):
        """Current zone from the GetZoneName hook: key (stable id) + resolved name.
        This is the RELIABLE zone identity (fires on zone-in AND map/tooltip UI, so
        it works even when we attached mid-zone). Returns True if the zone CHANGED."""
        key = p.get("key")
        name = p.get("name")
        if not key:
            return False
        with self.lock:
            changed = (key != self.zone_id)
            self.zone_id = key            # raw key = stable per-zone slug source
            self.zone_name = name or self.zone_name
        return changed

    def save_trace(self, auto=False):
        """Export the current trace segments + tags + closed rooms to
        data/client/maps/. Path or None. auto=True overwrites the per-zone _auto
        file; auto=False bumps a numbered file (manual SAVE button)."""
        with self.lock:
            segs = [list(s) for s in self.trace_segments if s]
            tags = [dict(t) for t in self.tags]
            rooms = [list(r) for r in self.rooms]
            if not segs and not tags and not rooms:
                return None
            zid, zname = self.zone_id, self.zone_name
        return save_trace_file(zid, zname, segs, tags, auto=auto, rooms=rooms)

    def on_con(self, p):
        """Consider line -> con colour. Apply to the considered entity and make it
        STICK (until despawn/zone), overriding the neutral default. PRIMARY key is
        the entity the player currently has TARGETED (the one just /con'd); FALLBACK
        is a name match. Also remember name->colour so future spawns of the same
        creature inherit it.
        """
        name = p.get("name")
        channel = p.get("channel")
        target_id = p.get("targetId")
        col = CON_CHANNEL_NAME.get(channel)
        if not col:
            return
        with self.lock:
            # 1) PRIMARY: colour the currently-targeted entity (the one /con'd).
            applied = False
            if target_id is not None:
                te = self.entities.get(target_id)
                if te is not None:
                    te.con = col
                    applied = True
                    if te.name:                       # learn name->colour too
                        self.con_by_name[te.name.lower()] = col
            # 2) FALLBACK: name match (covers consider via hover / no target).
            if name:
                key = name.lower()
                self.con_by_name[key] = col
                for e in self.entities.values():
                    if not e.name:
                        continue
                    en = e.name.lower()
                    if en == key or en in key or key in en:
                        e.con = col
                        applied = True
            return applied

    # -- empirical horizontal-axis detection --------------------------------
    def _track_axes(self, pos):
        """DEPRECATED no-op. The horizontal plane is HARDCODED to (X, Z) with Y as
        height -- M&M is a Unity Y-up game, proven by trace bbox (X/Z vary, Y near-
        constant) and the zone maps (x,z only). The old variance-based auto-detect
        MISLOCKED to X,Y at startup when the player was stationary (idle Y bob won
        by noise), turning the radar into a side/elevation view (the "squished"
        bug). We keep a short self-history (used elsewhere) but NEVER infer the
        plane from it."""
        self._self_history.append(pos)
        if len(self._self_history) > 60:
            self._self_history.pop(0)

    # -- snapshot for rendering --------------------------------------------
    def snapshot(self):
        now = time.time()
        with self.lock:
            stale = [eid for eid, e in self.entities.items()
                     if now - e.last_seen > STALE_SECONDS and eid != self.self_id]
            for eid in stale:
                self.entities.pop(eid, None)
            snap = []
            for e in self.entities.values():
                c = Entity(e.id)
                c.name, c.etype = e.name, e.etype
                c.x, c.y, c.z = e.x, e.y, e.z
                c.heading, c.last_seen = e.heading, e.last_seen
                c.con = e.con
                c.a4, c.race, c.gm = e.a4, e.race, e.gm    # type-classifier fields
                # classify for colour (group/guild = green, other player = magenta).
                c.tier = self.identity.classify(e.name) if e.name else None
                snap.append(c)
            return snap, self.self_id, self.self_pos, self.plane_axes, self.target_id


# --------------------------------------------------------------------------- #
#  Per-pid world routing (multi-client)                                        #
# --------------------------------------------------------------------------- #
class WorldManager:
    """Holds one WorldState per attached pid and routes frida messages to it.

    Multi-boxing: each mnm.exe gets its own entity table. The overlay renders
    the WorldState of the foreground / primary client, or the pinned --client.
    """

    def __init__(self, debug_log=None):
        self.lock = threading.Lock()
        self.states: dict[int, WorldState] = {}
        self.debug_log = debug_log          # callable(str) or None
        self._last_self_dbg = None          # last (rx, rz) printed (change-detect)
        # one shared alert system + watchlist across all clients.
        self.alerts = AlertSystem(debug_log=debug_log)
        self.watchlist = Watchlist(alerts=self.alerts, debug_log=debug_log)

    def _new_state(self) -> WorldState:
        st = WorldState()
        st.alerts = self.alerts
        st.watchlist = self.watchlist
        return st

    def state_for(self, pid: int) -> WorldState:
        with self.lock:
            st = self.states.get(pid)
            if st is None:
                st = self._new_state()
                self.states[pid] = st
            return st

    def clear(self, pid: int) -> None:
        """Reset a client's entity table (stale entities from a dead session)."""
        with self.lock:
            self.states[pid] = self._new_state()

    def drop(self, pid: int) -> None:
        with self.lock:
            self.states.pop(pid, None)

    def pids(self) -> list[int]:
        with self.lock:
            return list(self.states.keys())

    # -- frida message routing ---------------------------------------------
    def on_message(self, pid, message, data):
        if message.get("type") == "error":
            print("[AGENT ERROR]", message.get("description"))
            return
        if message.get("type") != "send":
            return
        p = message["payload"]
        t = p.get("type")
        if t == "log":
            if self.debug_log:
                self.debug_log(f"[pid {pid}][{p.get('level')}] {p.get('message')}")
            else:
                print(f"[pid {pid}][{p.get('level')}] {p.get('message')}")
            return
        if t != "map":
            return
        state = self.state_for(pid)
        kind = p.get("kind")
        if kind == "spawn":
            state.on_spawn(p)
        elif kind == "pos":
            state.on_pos(p)
        elif kind == "self":
            state.on_self(p)
            # DEBUG MANDATE: print the live self x/z + source whenever it CHANGES,
            # so movement can be verified without watching the screen. Terse (only
            # logs on change, not every 200ms poll) and only under --debug. Walk in
            # a straight line: x/z must change continuously -> self is live.
            if self.debug_log:
                pos = p.get("pos")
                if pos and pos[0] is not None:
                    rx, rz = round(pos[0], 1), round(pos[2], 1)
                    hd = p.get("heading")
                    rh = round(hd) if hd is not None else None
                    if (rx, rz, rh) != self._last_self_dbg:
                        self._last_self_dbg = (rx, rz, rh)
                        self.debug_log(f"self x={rx} z={rz} selfheading={rh} "
                                       f"src={p.get('src')} id={p.get('id')}")
        elif kind == "selfid":
            state.on_selfid(p)
        elif kind == "zone":
            state.on_zone(p)
        elif kind == "despawn":
            state.on_despawn(p)
        elif kind == "death":
            state.on_death(p)
        elif kind == "con":
            state.on_con(p)
        elif kind == "target":
            state.on_target(p)
        elif kind == "enum":
            state.on_enum(p)
        elif kind == "zonename":
            state.on_zonename(p)
        elif kind == "mine":
            state.on_mine(p)
        elif kind == "party":
            state.on_party(p)
        elif kind == "guild":
            state.on_guild(p)


# --------------------------------------------------------------------------- #
#  Win32 window helpers                                                        #
# --------------------------------------------------------------------------- #
def find_game_window(pid):
    """Return (x, y, w, h) of the top-level window owned by pid, or None."""
    if not IS_WIN:
        return None
    user32 = ctypes.windll.user32
    result = {}

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _l):
        if not user32.IsWindowVisible(hwnd):
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value != pid:
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w < 200 or h < 200:        # skip tiny helper windows
            return True
        prev = result.get("area", 0)
        if w * h > prev:
            result["rect"] = (rect.left, rect.top, w, h)
            result["area"] = w * h
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return result.get("rect")


def foreground_pid():
    """pid owning the current foreground window, or None."""
    if not IS_WIN:
        return None
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    wpid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
    return wpid.value


# --------------------------------------------------------------------------- #
#  Global low-level keyboard hook (M toggle)                                   #
# --------------------------------------------------------------------------- #
# Runs on its own thread with its own message loop. Calls a Python callback on
# M keydown; the callback returns True to SWALLOW the key (block from the game),
# False to let it pass through.
class KeyboardHook:
    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    WM_SYSKEYDOWN = 0x0104
    VK_M = 0x4D

    def __init__(self, on_m, extra=None):
        # on_m: callable() -> bool (True = swallow the M key from the game).
        # extra: optional {vkCode: callable() -> bool} for additional global
        # hotkeys (LINE drop/undo). Same swallow semantics.
        self.on_m = on_m
        self.extra = dict(extra or {})
        self._hook = None
        self._thread = None
        self._thread_id = None
        self._stop = threading.Event()

    def start(self):
        if not IS_WIN:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        LRESULT = ctypes.c_ssize_t
        ULONG_PTR = ctypes.c_size_t
        HOOKPROC = ctypes.CFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, LPARAM_PTR)

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode", wintypes.DWORD),
                ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR),
            ]

        # 64-bit-safe prototypes (lParam carries a pointer; default ctypes treats
        # it as a C int and overflows).
        user32.CallNextHookEx.restype = LRESULT
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int,
                                          wintypes.WPARAM, LPARAM_PTR]
        user32.SetWindowsHookExW.restype = wintypes.HHOOK
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]

        def proc(nCode, wParam, lParam):
            if nCode == 0 and wParam in (self.WM_KEYDOWN, self.WM_SYSKEYDOWN):
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                cb = None
                if kb.vkCode == self.VK_M:
                    cb = self.on_m
                elif kb.vkCode in self.extra:
                    cb = self.extra[kb.vkCode]
                if cb is not None:
                    try:
                        swallow = bool(cb())
                    except Exception:
                        swallow = False
                    if swallow:
                        return 1   # block the key from reaching the game
            return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

        self._cproc = HOOKPROC(proc)   # keep a reference alive

        self._thread_id = kernel32.GetCurrentThreadId()
        self._hook = user32.SetWindowsHookExW(self.WH_KEYBOARD_LL, self._cproc, None, 0)
        if not self._hook:
            print("[hotkey] SetWindowsHookEx failed; M toggle unavailable", file=sys.stderr)
            return

        msg = wintypes.MSG()
        while not self._stop.is_set():
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r in (0, -1):
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def stop(self):
        self._stop.set()
        if IS_WIN and self._thread_id:
            # post a dummy message to break GetMessage
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT


def set_topmost_no_activate(hwnd):
    """Keep window topmost; used after show()."""
    if not IS_WIN or not hwnd:
        return
    user32 = ctypes.windll.user32
    HWND_TOPMOST = -1
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def set_notopmost_no_activate(hwnd):
    """Drop the window OUT of the topmost band (so it no longer floats over other
    apps) without activating it. Used when the game loses foreground."""
    if not IS_WIN or not hwnd:
        return
    user32 = ctypes.windll.user32
    HWND_NOTOPMOST = -2
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


# --------------------------------------------------------------------------- #
#  Overlay UI                                                                  #
# --------------------------------------------------------------------------- #
TYPE_COLORS = {
    "self":   "#33ddff",
    "player": "#7fd0ff",     # other players (etype 0) -- light blue, NOT a red mob
    # UNCONSIDERED mob: NEUTRAL grey, NOT red. Red implied "very dangerous", which
    # made a whole low-level zone look hostile before anything was considered. The
    # real server con colour (124-138) overrides this the instant the player cons.
    # (A level-delta default would be better but the entity level field is not yet
    # recoverable -- get_Level reads a stats sub-object we can't resolve; see report.)
    "npc":    "#b0b0b0",
    "object": "#c8a23c",     # furniture / object (etype 6)
    "harvest": "#3fae6f",    # harvestable (etype 4)
    "corpse": "#888888",     # corpse (etype 3) -- dimmed grey
    "default": "#bbbbbb",
}

# Identity-tier -> dot colour for PLAYER entities (etype 0). Group/guild members
# show green; any other player shows magenta; self keeps the self colour. Mobs
# (etype 1) are coloured by con instead, never by tier.
TIER_COLORS = {
    "self":   "#33ddff",
    "pet":    "#33ddff",
    "group":  "#33ff66",     # group member -> green
    "guild":  "#33ff66",     # guildmate    -> green
    "player": "#ff44ff",     # any other player -> magenta
}

BG = "#050805"          # near-black radar background
TARGET_LINE = "#ffd23f"      # self->target line + target ring (amber)
TRACE_COLOR = "#ff8c2b"      # walk-trace polyline (orange)
OFF_FLOOR_DIM = "#404a40"    # dots/trace on a different floor (height filter)
TAG_COLOR = "#46d0ff"        # map tag icon + label (cyan)
GM_COLOR = "#ff3df0"         # GM marker + label (bright magenta-pink, attention)
GM_BANNER_BG = "#5a0050"     # GM alert banner background
LOADED_MAP_COLOR = "#3a5f7a"     # loaded background map polyline (dim blue)
LOADED_TAG_COLOR = "#2f7f8f"     # loaded background map tags (dim teal)
LINE_COLOR = "#ffd23f"           # LINE-tool committed/in-progress edges (amber)
LINE_VERTEX = "#ffffff"          # dropped line vertices (white dots)
LINE_RUBBER = "#7a6a30"          # rubber-band from last vertex to the player
# Room floor fills use a tk STIPPLE for a see-through look (tk has no alpha hex).
ROOM_FILL = "#2bff8c"            # live closed-room floor fill (green, stippled)
LOADED_ROOM_FILL = "#2f6f8f"     # loaded-map room floor fill (blue, stippled)

# Where exported zone traces are written (compatible feed for zone_mapper.py).
TRACE_DIR = Path(__file__).parent / "data" / "client" / "maps"

# Importable background-map layer: a wiki/hand-drawn map image laid UNDER the radar
# (scaled/rotated/positioned in world space) so its features can be eyeballed against
# the live dots + walk-trace. Calibration is persisted per-zone next to the traces.
BGIMG_DEFAULT_OPACITY = 0.55
BGIMG_WORK_MAX = 1400           # downscale the working copy so transforms stay fast


def bgimg_config_path(zone_id, zone_name):
    """Per-zone calibration file: data/client/maps/mapimg_<slug>.json."""
    slug = _slug(zone_name if zone_name is not None else zone_id)
    return TRACE_DIR / f"mapimg_{slug}.json"


# --------------------------------------------------------------------------- #
#  Georeference: solve image<->world from ground-control points (GCPs)         #
# --------------------------------------------------------------------------- #
# The background image is rendered (see _draw_bg_image) anchored by a small set of
# params: cx/cz = WORLD coords of the image CENTRE, scale = WORLD units per SOURCE
# pixel, rot = extra CCW rotation (deg). A source pixel (px,py) (y DOWN) maps to
# world as (derived from the render, with the image y-flip baked in):
#     dpx = px - W/2 ;  dpy = py - H/2 ;  th = radians(rot)
#     wx = cx + scale*( cos th*dpx + sin th*dpy)
#     wz = cz + scale*( sin th*dpx - cos th*dpy)
# In RAW pixel terms this is the IMPROPER (reflected) 2D similarity
#     wx = a*px + b*py + Cx ;  wz = b*px - a*py + Cz   with a=scale*cos th, b=scale*sin th
# so the GCP fit naturally lands on the reflected parity (the expected Y flip).

def bgimg_pixel_to_world(cal, W, H, px, py):
    """Map a SOURCE-image pixel (px,py) to world (wx,wz) using a calibration dict."""
    s = float(cal["scale"]); th = math.radians(float(cal.get("rot", 0.0)))
    dpx = px - W / 2.0; dpy = py - H / 2.0
    ct, st = math.cos(th), math.sin(th)
    wx = float(cal["cx"]) + s * (ct * dpx + st * dpy)
    wz = float(cal["cz"]) + s * (st * dpx - ct * dpy)
    return wx, wz


def bgimg_world_to_pixel(cal, W, H, wx, wz):
    """Inverse of bgimg_pixel_to_world: world (wx,wz) -> source pixel (px,py)."""
    s = float(cal["scale"]); th = math.radians(float(cal.get("rot", 0.0)))
    if s <= 1e-9:
        return None
    ex = (wx - float(cal["cx"])) / s
    nz = (wz - float(cal["cz"])) / s
    ct, st = math.cos(th), math.sin(th)
    # invert [[ct, st],[st,-ct]] (its own inverse: orthogonal+reflection)
    dpx = ct * ex + st * nz
    dpy = st * ex - ct * nz
    return dpx + W / 2.0, dpy + H / 2.0


def _degenerate_pts(pts, eps=1e-6):
    """True if the points can't constrain a 2D similarity: <2 points, ALL coincident,
    or (with 3+ points) ALL collinear. Exactly 2 DISTINCT points are FINE (a
    similarity is exactly determined by two correspondences)."""
    if len(pts) < 2:
        return True
    x0, y0 = pts[0]
    base = None
    for x, y in pts[1:]:
        if (x - x0) ** 2 + (y - y0) ** 2 > eps:
            base = (x - x0, y - y0)
            break
    if base is None:
        return True                      # all coincident
    if len(pts) == 2:
        return False                     # two distinct points -> solvable
    bx, by = base
    bn = math.hypot(bx, by)
    for x, y in pts:
        cross = abs((x - x0) * by - (y - y0) * bx) / bn
        if cross > 1e-3:                 # some point off the line -> not collinear
            return False
    return True                          # 3+ points, all on one line -> degenerate


def solve_similarity_gcps(gcps, W, H):
    """Least-squares 2D SIMILARITY (uniform scale + rotation + translation, WITH
    reflection) from ground-control points -> a calibration dict + diagnostics.

    gcps: list of {"px","py","wx","wz"} (image pixel <-> world). >=2 needed.
    Returns (cal_partial, rms, residuals) where cal_partial = {cx,cz,scale,rot} and
    residuals = per-GCP world-distance error. Returns (None, None, None, reason) on
    failure (too few / collinear / degenerate). Tries BOTH parities (proper and
    reflected) via the pure-Python closed form and keeps the lower-RMS fit; the
    image Y-flip makes the reflected parity win in practice.
    """
    pts = [(g["px"], g["py"]) for g in gcps]
    if len(gcps) < 2:
        return None, None, None, "need >= 2 control points"
    if _degenerate_pts(pts):
        return None, None, None, "control points are collinear/coincident"
    n = len(gcps)
    pcx = sum(g["px"] for g in gcps) / n
    pcy = sum(g["py"] for g in gcps) / n
    wcx = sum(g["wx"] for g in gcps) / n
    wcz = sum(g["wz"] for g in gcps) / n
    pX = [g["px"] - pcx for g in gcps]
    pY = [g["py"] - pcy for g in gcps]
    wX = [g["wx"] - wcx for g in gcps]
    wZ = [g["wz"] - wcz for g in gcps]
    denom = sum(px * px + py * py for px, py in zip(pX, pY))
    if denom < 1e-12:
        return None, None, None, "control points coincide in pixel space"

    def fit(reflect):
        if not reflect:                  # proper: M=[[a,-b],[b,a]]
            a = sum(px * wx + py * wz for px, py, wx, wz in zip(pX, pY, wX, wZ)) / denom
            b = sum(px * wz - py * wx for px, py, wx, wz in zip(pX, pY, wX, wZ)) / denom
            M = ((a, -b), (b, a))
        else:                            # improper: M=[[a,b],[b,-a]] (matches render)
            a = sum(px * wx - py * wz for px, py, wx, wz in zip(pX, pY, wX, wZ)) / denom
            b = sum(px * wz + py * wx for px, py, wx, wz in zip(pX, pY, wX, wZ)) / denom
            M = ((a, b), (b, -a))
        # residuals (world distance) + RMS
        sq = 0.0; res = []
        for g in gcps:
            dpx, dpy = g["px"] - pcx, g["py"] - pcy
            mx = M[0][0] * dpx + M[0][1] * dpy + wcx
            mz = M[1][0] * dpx + M[1][1] * dpy + wcz
            d = math.hypot(mx - g["wx"], mz - g["wz"])
            res.append(d); sq += d * d
        return M, math.sqrt(sq / n), res

    Mp, rmsp, resp = fit(False)
    Mr, rmsr, resr = fit(True)
    reflect = rmsr <= rmsp
    M, rms, res = (Mr, rmsr, resr) if reflect else (Mp, rmsp, resp)
    a, b = M[0][0], M[0][1] if reflect else -M[0][1]
    # decompose into the render's (scale, rot): a=s*cos, b=s*sin (reflected form)
    if reflect:
        a, b = M[0][0], M[0][1]
    else:
        # proper form M=[[a,-b],[b,a]]; the render only supports the reflected
        # convention, so express proper as reflected by negating the image-y axis is
        # not possible here -> still report params but rendering uses reflected map.
        a, b = M[0][0], M[1][0]
    s = math.hypot(a, b)
    if s < 1e-9:
        return None, None, None, "degenerate scale"
    rot = math.degrees(math.atan2(b, a)) % 360.0
    th = math.radians(rot); ct, st = math.cos(th), math.sin(th)
    # cx = M·(W/2,H/2) + translation, using the reflected forward map
    Cx = wcx - (M[0][0] * pcx + M[0][1] * pcy)
    Cz = wcz - (M[1][0] * pcx + M[1][1] * pcy)
    cx = Cx + s * (ct * (W / 2.0) + st * (H / 2.0))
    cz = Cz + s * (st * (W / 2.0) - ct * (H / 2.0))
    cal = {"cx": cx, "cz": cz, "scale": s, "rot": rot, "reflect": reflect}
    return cal, rms, res, None


def _slug(name):
    """Filesystem-safe slug from a zone name (no Date/random in the filename)."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "unknown")).strip("_")
    return s or "unknown"


def _rndpt(p):
    return [round(float(p[0]), 3), round(float(p[1]), 3), round(float(p[2]), 3)]


def save_trace_file(zone_id, zone_name, segments, tags, auto=False, rooms=None):
    """Write a map (multi-segment walls + tags + closed-room floors) to
    data/client/maps/. Schema (mnm-walk-trace/v2):
      segments:   [[[x,y,z],...], ...]   each stroke / line run (straight edges)
      rooms:      [[[x,y,z],...], ...]   closed vertex loops -> filled floor polys
      points_xyz: [[x,y,z],...]          flat concat (back-compat / quick feed)
      tags:       [{label,x,y,z}, ...]
    Y is height; the horizontal plane is (X, Z). Compatible feed for zone_mapper.py.
    """
    segments = [s for s in (segments or []) if s]
    tags = tags or []
    rooms = [r for r in (rooms or []) if r and len(r) >= 3]
    if not segments and not tags and not rooms:
        return None
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    slug = _slug(zone_name if zone_name is not None else zone_id)
    if auto:
        path = TRACE_DIR / f"trace_{slug}_auto.json"
    else:
        n = 1
        while (TRACE_DIR / f"trace_{slug}_{n}.json").exists():
            n += 1
        path = TRACE_DIR / f"trace_{slug}_{n}.json"
    seg_out = [[_rndpt(p) for p in s] for s in segments]
    room_out = [[_rndpt(p) for p in r] for r in rooms]
    flat = [pt for s in seg_out for pt in s]
    payload = {
        "type": "mnm-walk-trace/v2",
        "zone_id": zone_id,
        "zone_name": zone_name,
        "plane": "xz",                       # horizontal plane = (X, Z); Y = height
        "segment_count": len(seg_out),
        "point_count": len(flat),
        "segments": seg_out,                 # straight-edge wall runs / strokes
        "rooms": room_out,                   # closed loops -> filled floor polygons
        "points_xz": [[p[0], p[2]] for p in flat],
        "points_xyz": flat,
        "tags": [{"label": t.get("label"),
                  "x": round(float(t["x"]), 3),
                  "y": round(float(t["y"]), 3),
                  "z": round(float(t["z"]), 3)} for t in tags],
    }
    path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    return path


def _coerce_loop(pts, minlen):
    """Coerce a list of points into [(x,y,z),...] (y=0 if only x,z given). Tolerant
    of hand-edited files: skips malformed points, keeps the loop if >= minlen valid."""
    out = []
    for p in (pts or []):
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            continue
        try:
            if len(p) > 2:
                out.append((float(p[0]), float(p[1]), float(p[2])))
            else:                                  # [x, z] -> y=0
                out.append((float(p[0]), 0.0, float(p[1])))
        except (TypeError, ValueError):
            continue
    return out if len(out) >= minlen else None


def _parse_trace_payload(d):
    """Normalize one loaded map file (v1 OR v2, hand-edit tolerant) ->
    (segments, tags, rooms). Missing/extra keys, whitespace, 2-point segments, and
    rooms/obstacles present-or-absent are all tolerated.

    v2: {"segments":[[[x,y,z],...],...], "rooms":[...], "tags":[{label,x,y,z},...]}
    v1: flat {"points_xyz":[[x,y,z],...]} or {"points_xz":[[x,z],...]} -> ONE segment.
    """
    segments, tags, rooms = [], [], []
    if not isinstance(d, dict):
        return segments, tags, rooms
    segs = d.get("segments")
    if isinstance(segs, list) and segs:
        for s in segs:
            seg = _coerce_loop(s, 2)
            if seg:
                segments.append(seg)
    else:
        seg = _coerce_loop(d.get("points_xyz"), 2) or _coerce_loop(d.get("points_xz"), 2)
        if seg:
            segments.append(seg)
    for r in (d.get("rooms") or []):
        room = _coerce_loop(r, 3)
        if room:
            rooms.append(room)
    for t in (d.get("tags") or []):
        if not isinstance(t, dict):
            continue
        try:
            tags.append({"label": t.get("label"), "x": float(t["x"]),
                         "y": float(t.get("y", 0.0)), "z": float(t["z"])})
        except (KeyError, TypeError, ValueError):
            pass
    return segments, tags, rooms


def load_trace_files(zone_id, zone_name):
    """Load + MERGE all saved map files for a zone -> (segments, tags, rooms, sources).

    Matches by BOTH the name-slug AND the key-slug (so a file saved when only the
    zone KEY was known still loads once the pretty NAME resolves, and vice-versa),
    PLUS any file whose stored zone_id/zone_name matches. Merges every match (manual
    _<n>, _auto, bare): segments/rooms appended, tags concatenated. Tolerant of
    hand-edited / malformed files. Returns ([],[],[],None) if none.
    """
    if not TRACE_DIR.exists():
        return [], [], [], None
    slugs = set()
    if zone_name is not None:
        slugs.add(_slug(zone_name))
    if zone_id is not None:
        slugs.add(_slug(zone_id))
    files = set()
    for slug in slugs:
        files.update(TRACE_DIR.glob(f"trace_{slug}*.json"))
    # also match by stored zone identity inside any trace file (robust to slug drift)
    for fp in TRACE_DIR.glob("trace_*.json"):
        if fp in files:
            continue
        try:
            head = json.loads(fp.read_text(encoding="utf-8"))
            if ((zone_id is not None and head.get("zone_id") == zone_id) or
                (zone_name is not None and head.get("zone_name") == zone_name)):
                files.add(fp)
        except Exception:
            pass
    files = sorted(files)
    if not files:
        return [], [], [], None
    all_segs, all_tags, all_rooms, used = [], [], [], []
    for fp in files:
        try:
            d = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue
        segs, tags, rooms = _parse_trace_payload(d)
        if segs or tags or rooms:
            all_segs.extend(segs)
            all_tags.extend(tags)
            all_rooms.extend(rooms)
            used.append(fp.name)
    if not used:
        return [], [], [], None
    return all_segs, all_tags, all_rooms, ", ".join(used)


# Entity-type ids from SetEntityValuesFromPacket (confirmed live in world_log.jsonl):
#   0=player  1=NPC/mob  3=corpse  4=harvestable  6=object
# (2 and 5 appear with empty names; 99 is the zone marker -- all treated as default.)
def etype_category(etype):
    """Map an entity type id to a colour/role category."""
    if etype == 0:
        return "player"
    if etype == 6:
        return "object"
    if etype == 4:
        return "harvest"
    if etype == 3:
        return "corpse"
    if etype == 1:
        return "npc"
    return "default"


def classify_type(e):
    """Bucket an entity into "player" / "npc" / "object". Works for enum-only
    entities (no spawn etype) using fields validated live against the entity dict:

      1. SPAWN ETYPE wins when known (most authoritative):
         0->player, 1/3->npc (mob/corpse), 4/6->object (harvest/furniture).
      2. enum-only entities have no etype -> classify from the entity fields:
         a) a4 (+0xa4) = player race/class id, NONZERO only for real players
            (live: 74/75/78; every NPC and world object reads 0). Decisive.
         b) else a4==0: CREATURES carry a 3-char model code in `race`
            (bbr/hum/wlf/dke/snk/gob/...); RESOURCE NODES + world objects (Tin
            Vein, Limestone Deposit, Campfire, Ethtongue) have an EMPTY race.
            So race present -> npc; race empty -> object.
    """
    et = e.etype
    if et == 0:
        return "player"
    if et in (1, 3):
        return "npc"
    if et in (4, 6):
        return "object"
    if e.a4:                      # nonzero player race/class id -> a real player
        return "player"
    if e.race:                    # a4==0 with a creature model code -> an NPC/mob
        return "npc"
    return "object"               # a4==0, no model code -> resource node / object


def is_gm(e):
    """True only for a validated GM: the +0x494 byte was 1 AND the entity is a
    player (the byte holds garbage on non-players)."""
    return bool(e.gm) and classify_type(e) == "player"


# Identity tiers (roster.py IdentityTracker) that count as KNOWN FRIENDLY: group +
# guild members and our own pet. They get their own track-list group + radar filter
# so friends read distinctly from random other players.
FRIENDLY_TIERS = ("self", "pet", "group", "guild")


def display_category(e):
    """Track-list / radar category for an entity: friendly | player | npc | object.

    IDENTITY TIER is the most authoritative friend/foe signal (fed by party/guild/
    mine), so it wins FIRST -- a known group/guild/pet member is 'friendly' even if
    its type fields are momentarily incomplete (the bug where a guildmate landed in
    NPCs). Everything else falls back to classify_type (player/npc/object)."""
    if e.tier in FRIENDLY_TIERS:
        return "friendly"
    return classify_type(e)


# --------------------------------------------------------------------------- #
#  Alert system (reusable: GM now, watchlist/spawn-timers in Pass B)           #
# --------------------------------------------------------------------------- #
ALERT_CONFIG_PATH = Path(__file__).parent / "data" / "client" / "alert_config.json"
ALERT_LOG_PATH = Path(__file__).parent / "data" / "client" / "alerts.log"
GROUP_STATE_PATH = Path(__file__).parent / "data" / "client" / "tracklist_groups.json"
CAT_VIS_PATH = Path(__file__).parent / "data" / "client" / "tracklist_hidden.json"
WATCHLIST_PATH = Path(__file__).parent / "data" / "client" / "watchlist.json"


class AlertSystem:
    """Configurable, de-duped multi-channel alerts. ``fire(kind, name, ...)`` raises
    an alert; each CHANNEL (banner / sound / log / radar) is independently toggleable
    per kind, persisted to alert_config.json. Thread-safe (the frida thread fires;
    the tk thread drains the banner). Pass B's watchlist reuses this by adding kinds.

    radar channel: ``fire`` just sets a flag the overlay reads (the distinct marker
    is drawn from the entity itself), so the radar "highlight" needs no queue.
    """
    CHANNELS = ("banner", "sound", "log", "radar")
    DEFAULTS = {                                  # per-kind channel enables
        "gm":    {"banner": True, "sound": True, "log": True, "radar": True},
        "watch": {"banner": True, "sound": True, "log": True, "radar": True},
    }
    BANNER_SECONDS = 6.0

    def __init__(self, debug_log=None):
        self._lock = threading.Lock()
        self._debug_log = debug_log              # callable(str) or None
        self._banners = []                       # [(expire_ts, text)]
        self.config = self._load_config()

    # -- config ------------------------------------------------------------
    def _load_config(self):
        cfg = {k: dict(v) for k, v in self.DEFAULTS.items()}
        try:
            disk = json.loads(ALERT_CONFIG_PATH.read_text(encoding="utf-8"))
            for kind, chans in (disk.get("kinds") or {}).items():
                cfg.setdefault(kind, {})
                for ch, on in chans.items():
                    if ch in self.CHANNELS:
                        cfg[kind][ch] = bool(on)
        except Exception:
            pass
        return cfg

    def save_config(self):
        try:
            ALERT_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            ALERT_CONFIG_PATH.write_text(
                json.dumps({"kinds": self.config}, indent=1), encoding="utf-8")
        except Exception as ex:
            self._dbg(f"alert config save failed: {ex}")

    def channel_on(self, kind, channel):
        return bool(self.config.get(kind, {}).get(channel, False))

    def toggle(self, kind, channel):
        """Flip a kind's channel on/off and persist. Returns the new state."""
        with self._lock:
            k = self.config.setdefault(kind, {c: False for c in self.CHANNELS})
            k[channel] = not k.get(channel, False)
            new = k[channel]
        self.save_config()
        return new

    # -- firing ------------------------------------------------------------
    def fire(self, kind, name, entity_id=None, channels=None, text=None):
        """Raise an alert of ``kind`` for ``name``. De-dup is the caller's job (per
        entity appearance). Each enabled channel acts independently and non-blocking.

        ``channels`` (optional) overrides the kind's channel config -- used by the
        watchlist for PER-NAME loud/quiet settings (a dict like the kind config; a
        missing channel falls back to the kind default). ``text`` overrides the
        banner/log line.
        """
        def on(ch):
            if channels is not None and ch in channels:
                return bool(channels[ch])
            return self.channel_on(kind, ch)
        msg = text or f"{kind.upper()}: {name}"
        if on("log"):
            self._log(msg)
        if on("banner"):
            with self._lock:
                self._banners.append((time.time() + self.BANNER_SECONDS, msg))
        if on("sound"):
            self._chime()
        # radar channel = the distinct marker, drawn from the entity (no action here).

    def banner_text(self):
        """Current banner line (most recent non-expired) or None. Drains expired."""
        now = time.time()
        with self._lock:
            self._banners = [(t, s) for (t, s) in self._banners if t > now]
            return self._banners[-1][1] if self._banners else None

    # -- channels ----------------------------------------------------------
    def _chime(self):
        def beep():
            try:
                if IS_WIN:
                    import winsound
                    winsound.Beep(880, 150)
                    winsound.Beep(1320, 200)
                else:
                    sys.stdout.write("\a"); sys.stdout.flush()
            except Exception:
                pass
        threading.Thread(target=beep, daemon=True).start()   # non-blocking

    def _log(self, text):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {text}"
        self._dbg(line)
        try:
            ALERT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with open(ALERT_LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except Exception:
            pass

    def _dbg(self, msg):
        if self._debug_log:
            self._debug_log(msg)


# --------------------------------------------------------------------------- #
#  Watchlist / favorites + spawn timers                                       #
# --------------------------------------------------------------------------- #
class Watchlist:
    """Favorited entity NAMES (mobs + players) with per-name alert config and
    learned respawn timing. Fires a "watch" alert (via AlertSystem) once per fresh
    spawn of a watched name; learns the respawn interval from observed death->spawn
    (preferred) or spawn->spawn cycles. Persisted to watchlist.json.

    Thread-safe: the frida thread feeds spawn/death; the tk thread reads for the UI.
    """
    _HISTORY_MAX = 40          # cap stored cycle samples per name
    _MIN_SAMPLES = 2           # need this many intervals before predicting

    def __init__(self, alerts=None, debug_log=None):
        self._lock = threading.Lock()
        self.alerts = alerts
        self._dbg = debug_log or (lambda m: None)
        # name(lower) -> entry dict:
        #   {name, display, type, channels(dict|None=use kind default),
        #    last_spawn, last_death, up(bool), intervals[list], spawns[list]}
        self.entries = {}
        self._live_ids = {}        # name(lower) -> set(entity ids currently present)
        self._load()

    # -- persistence -------------------------------------------------------
    def _load(self):
        try:
            d = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
            for e in (d.get("entries") or []):
                nm = (e.get("name") or "").strip()
                if not nm:
                    continue
                self.entries[nm.lower()] = {
                    "name": nm, "display": e.get("display", nm),
                    "type": e.get("type", "unknown"),
                    "channels": e.get("channels"),       # None -> use kind default
                    "last_spawn": e.get("last_spawn"),
                    "last_death": e.get("last_death"),
                    "up": False,                         # recomputed live
                    "intervals": list(e.get("intervals") or []),
                }
        except Exception:
            pass

    def save(self):
        try:
            WATCHLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                out = [{"name": e["name"], "display": e["display"], "type": e["type"],
                        "channels": e["channels"], "last_spawn": e["last_spawn"],
                        "last_death": e["last_death"],
                        "intervals": e["intervals"][-self._HISTORY_MAX:]}
                       for e in self.entries.values()]
            WATCHLIST_PATH.write_text(json.dumps({"entries": out}, indent=1),
                                      encoding="utf-8")
        except Exception as ex:
            self._dbg(f"watchlist save failed: {ex}")

    # -- membership --------------------------------------------------------
    def is_watched(self, name):
        return bool(name) and name.lower() in self.entries

    def add(self, name, etype_tag="unknown"):
        nm = (name or "").strip()
        if not nm:
            return False
        with self._lock:
            key = nm.lower()
            if key not in self.entries:
                self.entries[key] = {
                    "name": nm, "display": nm, "type": etype_tag, "channels": None,
                    "last_spawn": None, "last_death": None, "up": False,
                    "intervals": [], }
            elif etype_tag != "unknown":
                self.entries[key]["type"] = etype_tag
        self.save()
        return True

    def remove(self, name):
        with self._lock:
            self.entries.pop((name or "").lower(), None)
            self._live_ids.pop((name or "").lower(), None)
        self.save()

    def toggle(self, name, etype_tag="unknown"):
        if self.is_watched(name):
            self.remove(name)
            return False
        self.add(name, etype_tag)
        return True

    def toggle_channel(self, name, channel):
        """Per-name alert channel override (loud/quiet). Materialises a channel dict
        from the current effective state on first toggle. Returns new state or None."""
        with self._lock:
            e = self.entries.get((name or "").lower())
            if e is None:
                return None
            chans = e["channels"]
            if chans is None:                    # start from the watch defaults
                chans = dict(AlertSystem.DEFAULTS.get("watch", {}))
            chans[channel] = not chans.get(channel, False)
            e["channels"] = chans
            new = chans[channel]
        self.save()
        return new

    # -- spawn / death feed ------------------------------------------------
    def on_spawn(self, name, entity_id):
        """A watched-name entity appeared. Fire once per fresh entity id; record the
        spawn time + the learned interval (death->spawn preferred). Returns True if
        it fired an alert (a NEW appearance)."""
        if not self.is_watched(name):
            return False
        key = name.lower()
        fired = False
        with self._lock:
            e = self.entries[key]
            ids = self._live_ids.setdefault(key, set())
            if entity_id in ids:
                return False                     # already counted this id (no re-fire)
            was_absent = (len(ids) == 0)
            ids.add(entity_id)
            now = time.time()
            # learn interval from the LAST death (authoritative) of this name.
            if e["last_death"] is not None and now > e["last_death"]:
                iv = now - e["last_death"]
                if 5.0 < iv < 86400.0:           # ignore implausible gaps
                    e["intervals"].append(iv)
                    if len(e["intervals"]) > self._HISTORY_MAX:
                        e["intervals"] = e["intervals"][-self._HISTORY_MAX:]
            e["last_spawn"] = now
            e["up"] = True
            if was_absent:                        # absent -> present == fresh spawn
                fired = True
        if fired:
            self._fire(key)
            self.save()
        return fired

    def on_death(self, name, entity_id):
        """A watched-name entity died (authoritative). Record the death time for
        interval learning."""
        if not self.is_watched(name):
            return
        key = name.lower()
        with self._lock:
            e = self.entries[key]
            e["last_death"] = time.time()
            ids = self._live_ids.get(key)
            if ids:
                ids.discard(entity_id)
                e["up"] = len(ids) > 0
        self.save()

    def on_despawn(self, name, entity_id):
        """Range-cull despawn: just drop the id so a later re-entry counts as a fresh
        appearance. Does NOT count as a death (no interval learned)."""
        if not name:
            return
        key = name.lower()
        with self._lock:
            ids = self._live_ids.get(key)
            if ids:
                ids.discard(entity_id)
                e = self.entries.get(key)
                if e:
                    e["up"] = len(ids) > 0

    def clear_live(self):
        """Zone change: everything is absent. Keep history; reset presence so the
        next sighting re-fires."""
        with self._lock:
            self._live_ids.clear()
            for e in self.entries.values():
                e["up"] = False

    def _fire(self, key):
        if self.alerts is None:
            return
        e = self.entries[key]
        self.alerts.fire("watch", e["display"], channels=e["channels"],
                         text=f"WATCH: {e['display']} spawned")

    # -- timers / prediction ----------------------------------------------
    @staticmethod
    def _median(xs):
        s = sorted(xs)
        n = len(s)
        if n == 0:
            return None
        return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])

    def snapshot(self):
        """List of UI rows: dicts with name/type/up/up_secs/predict_secs/n_samples.
        up_secs = count-up since last (re)spawn; predict_secs = countdown to the
        predicted next spawn when DOWN and an interval is learned (else None)."""
        now = time.time()
        rows = []
        with self._lock:
            for e in self.entries.values():
                interval = self._median(e["intervals"])
                up_secs = (now - e["last_spawn"]) if (e["up"] and e["last_spawn"]) else None
                predict_secs = None
                if (not e["up"]) and interval and len(e["intervals"]) >= self._MIN_SAMPLES:
                    base = e["last_death"] or e["last_spawn"]
                    if base is not None:
                        predict_secs = (base + interval) - now
                rows.append({
                    "name": e["display"], "type": e["type"], "up": e["up"],
                    "up_secs": up_secs, "predict_secs": predict_secs,
                    "n_samples": len(e["intervals"]),
                    "channels": e["channels"],
                })
        rows.sort(key=lambda r: (not r["up"], r["name"].lower()))
        return rows


# --------------------------------------------------------------------------- #
#  Dedicated GCP calibration window (georeference an image to world coords)    #
# --------------------------------------------------------------------------- #
class CalibrationWindow:
    """A NORMAL (interactive, non-transparent) Toplevel for picking ground-control
    points precisely. Shows the FULL source image in a zoomable/pannable canvas;
    each click drops a numbered, draggable marker. The world (X,Z) for a point is
    captured live (Capture button or G) and paired with the next clicked pixel.
    A table lists index/world/pixel/residual (worst row red). SOLVE/SAVE reuse the
    Overlay's existing GCP store + solver + per-zone persistence, and after each
    solve the ON-RADAR image updates live. This window only handles UX -- it does NOT
    duplicate the solver or the radar rendering.
    """
    MARKER_HIT = 8.0           # px radius for selecting/dragging a marker (screen)

    def __init__(self, overlay):
        self.ov = overlay
        self.src = overlay._bg_src                  # working PIL.Image (RGBA)
        self.W, self.H = self.src.width, self.src.height
        # image->canvas transform: screen = img*zoom + offset.
        self.zoom = 1.0
        self.offx = 0.0
        self.offy = 0.0
        self._photo = None
        self._photo_key = None                      # (zoom rounded) of cached photo
        self._pending_world = None                  # (wx,wz) awaiting an image click
        self._selected = None                       # selected GCP index or None
        self._drag = None                           # ('marker', idx) | ('pan', x,y,ox,oy)
        self._build()
        self._fit()
        self.refresh()

    # -- lifecycle ---------------------------------------------------------
    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except Exception:
            return False

    def focus(self):
        try:
            self.win.deiconify(); self.win.lift(); self.win.focus_force()
        except Exception:
            pass

    def close(self):
        try:
            self.win.destroy()
        except Exception:
            pass
        if getattr(self.ov, "_calib_win", None) is self:
            self.ov._calib_win = None

    def _build(self):
        self.win = tk.Toplevel(self.ov.root)
        self.win.title("Calibrate map image (ground-control points)")
        self.win.geometry("980x680+120+90")
        self.win.minsize(640, 460)
        self.win.configure(bg="#14181c")
        self.win.protocol("WM_DELETE_WINDOW", self.close)

        # top bar: instructions + status
        top = tk.Frame(self.win, bg="#14181c")
        top.pack(side="top", fill="x")
        tk.Label(top, bg="#14181c", fg="#bcd",
                 font=("Consolas", 9),
                 text="Zoom = wheel · pan = drag empty space · click = drop point · "
                      "drag a point to nudge · right-click a point to delete").pack(
            side="left", padx=8, pady=4)
        self.status = tk.Label(top, bg="#14181c", fg="#7fdc7f",
                               font=("Consolas", 9, "bold"),
                               text="Capture a world position (button or G), then click it.")
        self.status.pack(side="right", padx=8)

        body = tk.Frame(self.win, bg="#14181c")
        body.pack(side="top", fill="both", expand=True)

        # image canvas (left, expands)
        self.canvas = tk.Canvas(body, bg="#0a0d10", highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_right)         # delete marker
        self.canvas.bind("<MouseWheel>", self._on_wheel)        # Win/Mac
        self.canvas.bind("<Button-4>", lambda e: self._wheel_at(e.x, e.y, 1.2))
        self.canvas.bind("<Button-5>", lambda e: self._wheel_at(e.x, e.y, 1 / 1.2))
        self.canvas.bind("<Configure>", lambda e: self.refresh())
        for k in ("g", "G"):
            self.win.bind(f"<KeyPress-{k}>", lambda e: self.ov._win_gcp())
        self.win.bind("<Delete>", lambda e: self._delete_selected())

        # right panel: table + buttons
        side = tk.Frame(body, bg="#161b20", width=300)
        side.pack(side="right", fill="y")
        side.pack_propagate(False)
        self.rms_lbl = tk.Label(side, bg="#161b20", fg="#ffd23f",
                                font=("Consolas", 10, "bold"), text="RMS: -")
        self.rms_lbl.pack(side="top", anchor="w", padx=8, pady=(8, 2))
        # GCP table (a Listbox keeps it dependency-free; one line per point)
        self.listbox = tk.Listbox(side, bg="#0e1216", fg="#dde",
                                  font=("Consolas", 9), height=16,
                                  selectbackground="#2a4a6a", activestyle="none")
        self.listbox.pack(side="top", fill="both", expand=True, padx=8, pady=4)
        self.listbox.bind("<<ListboxSelect>>", self._on_row_select)

        btns = tk.Frame(side, bg="#161b20")
        btns.pack(side="bottom", fill="x", padx=6, pady=6)
        def mkbtn(text, cmd, fg="#e0ffe0", bg="#243"):
            b = tk.Button(btns, text=text, command=cmd, fg=fg, bg=bg,
                          activebackground="#355", font=("Consolas", 9, "bold"),
                          relief="ridge", bd=1)
            b.pack(side="top", fill="x", pady=2)
            return b
        mkbtn("Capture position  (G)", self._capture_btn, bg="#1f5f5f")
        mkbtn("SOLVE", self._solve_btn, bg="#1f5f3f")
        mkbtn("DELETE selected", self._delete_selected, bg="#5f3f1f")
        mkbtn("CLEAR all", self._clear_btn, bg="#5f2020")
        mkbtn("SAVE", self._save_btn, bg="#1f3f6f")
        mkbtn("Close", self.close, bg="#333")

    # -- transforms (image-pixel <-> canvas) -------------------------------
    def _fit(self):
        """Fit the whole image into the canvas initially."""
        self.win.update_idletasks()
        cw = max(50, self.canvas.winfo_width())
        ch = max(50, self.canvas.winfo_height())
        z = min(cw / self.W, ch / self.H)
        self.zoom = z if z > 0 else 1.0
        self.offx = (cw - self.W * self.zoom) / 2.0
        self.offy = (ch - self.H * self.zoom) / 2.0

    def img_to_canvas(self, px, py):
        return px * self.zoom + self.offx, py * self.zoom + self.offy

    def canvas_to_img(self, cx, cy):
        return (cx - self.offx) / self.zoom, (cy - self.offy) / self.zoom

    def _wheel_at(self, cx, cy, factor):
        """Zoom keeping the image point under the cursor fixed."""
        ipx, ipy = self.canvas_to_img(cx, cy)
        self.zoom = max(0.05, min(40.0, self.zoom * factor))
        # re-anchor so (ipx,ipy) stays under (cx,cy)
        self.offx = cx - ipx * self.zoom
        self.offy = cy - ipy * self.zoom
        self.refresh()

    def _on_wheel(self, e):
        self._wheel_at(e.x, e.y, 1.2 if e.delta > 0 else 1 / 1.2)

    # -- world capture (from the overlay's live self-pos) ------------------
    def capture_world(self, wx, wz):
        self._pending_world = (wx, wz)
        self.set_status(f"world=({wx:.0f},{wz:.0f}) captured -- "
                        f"now CLICK the matching point on the image")

    def _capture_btn(self):
        st = self.ov._active_state()
        pos = st.current_pos() if st is not None else None
        if pos is None:
            self.set_status("no player position (are you in-game?)")
            return
        self.capture_world(float(pos[0]), float(pos[2]))

    def set_status(self, text):
        try:
            self.status.config(text=text)
        except Exception:
            pass

    # -- mouse on the image canvas -----------------------------------------
    def _hit_marker(self, cx, cy):
        for i, g in enumerate(self.ov._gcps):
            mx, my = self.img_to_canvas(g["px"], g["py"])
            if (mx - cx) ** 2 + (my - cy) ** 2 <= self.MARKER_HIT ** 2:
                return i
        return None

    def _on_press(self, e):
        hit = self._hit_marker(e.x, e.y)
        if hit is not None:                          # start dragging an existing marker
            self._selected = hit
            self._drag = ("marker", hit)
            self._refresh_table()
            return
        if self._pending_world is not None:          # complete a GCP at this pixel
            ipx, ipy = self.canvas_to_img(e.x, e.y)
            if not (0 <= ipx <= self.W and 0 <= ipy <= self.H):
                self.set_status("click INSIDE the image")
                return
            wx, wz = self._pending_world
            self.ov._gcps.append({"px": ipx, "py": ipy, "wx": wx, "wz": wz})
            self._pending_world = None
            self._selected = len(self.ov._gcps) - 1
            self.set_status(f"point #{len(self.ov._gcps)} placed -- capture the next, "
                            f"or SOLVE")
            self._auto_solve()
            self.refresh()
            return
        # otherwise pan the view
        self._drag = ("pan", e.x, e.y, self.offx, self.offy)

    def _on_drag(self, e):
        if self._drag is None:
            return
        if self._drag[0] == "marker":
            idx = self._drag[1]
            ipx, ipy = self.canvas_to_img(e.x, e.y)
            ipx = min(self.W, max(0, ipx)); ipy = min(self.H, max(0, ipy))
            self.ov._gcps[idx]["px"] = ipx
            self.ov._gcps[idx]["py"] = ipy
            self.refresh()
        elif self._drag[0] == "pan":
            _, sx, sy, ox, oy = self._drag
            self.offx = ox + (e.x - sx)
            self.offy = oy + (e.y - sy)
            self.refresh()

    def _on_release(self, e):
        if self._drag is not None and self._drag[0] == "marker":
            self._auto_solve()                       # re-fit after a nudge
        self._drag = None

    def _on_right(self, e):
        hit = self._hit_marker(e.x, e.y)
        if hit is not None:
            self.ov._gcp_delete(hit)
            self._selected = None
            self.refresh()

    # -- buttons -----------------------------------------------------------
    def _auto_solve(self):
        if len(self.ov._gcps) >= 2:
            self.ov._gcp_solve(auto=True)
        self._refresh_table()

    def _solve_btn(self):
        self.ov._gcp_solve(auto=False)
        self.set_status(self.ov._last_save_msg)
        self._refresh_table()

    def _delete_selected(self):
        if self._selected is not None:
            self.ov._gcp_delete(self._selected)
            self._selected = None
            self.refresh()

    def _clear_btn(self):
        self.ov._gcp_clear()
        self._selected = None
        self._pending_world = None
        self.refresh()

    def _save_btn(self):
        self.ov._bg_save()
        self.set_status(self.ov._last_save_msg)

    def _on_row_select(self, e):
        sel = self.listbox.curselection()
        if sel:
            self._selected = sel[0]
            # centre the view on that marker
            g = self.ov._gcps[self._selected]
            cw = self.canvas.winfo_width(); ch = self.canvas.winfo_height()
            self.offx = cw / 2 - g["px"] * self.zoom
            self.offy = ch / 2 - g["py"] * self.zoom
            self.refresh()

    # -- rendering ---------------------------------------------------------
    def _scaled_photo(self):
        key = round(self.zoom, 3)
        if key == self._photo_key and self._photo is not None:
            return self._photo
        w = max(1, int(self.W * self.zoom)); h = max(1, int(self.H * self.zoom))
        if w * h > 16_000_000:                       # guard pathological zoom
            return self._photo
        img = self.src.resize((w, h), Image.BILINEAR)
        self._photo = ImageTk.PhotoImage(img)
        self._photo_key = key
        return self._photo

    def refresh(self):
        if not self.alive():
            return
        c = self.canvas
        c.delete("all")
        photo = self._scaled_photo()
        if photo is not None:
            c.create_image(self.offx, self.offy, image=photo, anchor="nw")
        worst = max(self.ov._gcp_res) if self.ov._gcp_res else 0.0
        for i, g in enumerate(self.ov._gcps):
            mx, my = self.img_to_canvas(g["px"], g["py"])
            res = self.ov._gcp_res[i] if i < len(self.ov._gcp_res) else None
            bad = res is not None and worst > 3.0 and res >= worst - 1e-6
            col = "#ff4040" if bad else ("#33ff66" if i == self._selected else "#ffd23f")
            c.create_line(mx - 9, my, mx + 9, my, fill=col, width=2)
            c.create_line(mx, my - 9, mx, my + 9, fill=col, width=2)
            r = 6 if i == self._selected else 4
            c.create_oval(mx - r, my - r, mx + r, my + r, outline=col, width=2)
            c.create_text(mx + 10, my - 9, anchor="w", fill=col,
                          text=str(i + 1), font=("Consolas", 9, "bold"))
        self._refresh_table()

    def _refresh_table(self):
        if not self.alive():
            return
        self.listbox.delete(0, tk.END)
        worst = max(self.ov._gcp_res) if self.ov._gcp_res else 0.0
        for i, g in enumerate(self.ov._gcps):
            res = self.ov._gcp_res[i] if i < len(self.ov._gcp_res) else None
            rtxt = f"{res:5.1f}w" if res is not None else "  -  "
            line = (f"{i+1:>2} w({g['wx']:>6.0f},{g['wz']:>6.0f}) "
                    f"px({g['px']:>5.0f},{g['py']:>5.0f}) {rtxt}")
            self.listbox.insert(tk.END, line)
            bad = res is not None and worst > 3.0 and res >= worst - 1e-6
            self.listbox.itemconfig(i, foreground=("#ff6060" if bad else "#dde"))
        if self._selected is not None and 0 <= self._selected < self.listbox.size():
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(self._selected)
        rms = self.ov._gcp_rms
        self.rms_lbl.config(
            text=(f"RMS: {rms:.2f} world units   ({len(self.ov._gcps)} pts)"
                  if rms is not None else f"RMS: -   ({len(self.ov._gcps)} pts)"))


class Overlay:
    MIN_W, MIN_H = 280, 240

    # LINE-tool global hotkeys (VK codes). Easy to change here. Chosen as keys
    # unlikely to collide with movement/common in-game binds:
    #   DROP = drop a vertex at the player's current position
    #   UNDO = remove the last vertex
    # Defaults: V (drop), B (undo).  (M is the overlay toggle; reserved.)
    DROP_KEY = 0x56          # 'V'
    UNDO_KEY = 0x42          # 'B'
    DROP_KEY_NAME = "V"
    UNDO_KEY_NAME = "B"
    # GCP capture hotkey for the IMG Triangulate sub-mode: stand on a landmark, press
    # G to grab live world (X,Z); active ONLY in triangulate mode (else passes through).
    GCP_KEY = 0x47           # 'G'
    GCP_KEY_NAME = "G"

    def __init__(self, world, args, manager=None):
        # ``world`` is a WorldManager (per-pid WorldState) in live mode, or a
        # bare WorldState in --no-frida UI test mode.
        self.world = world
        self.manager = manager                 # ClientManager or None (--no-frida)
        self.args = args
        self.range = float(args.range)
        self.forced_plane = args.plane
        self.debug = bool(getattr(args, "debug", False))
        self.visible = bool(args.show) or args.windowed
        # render-time position smoothing: ease each plotted dot toward its latest
        # server position so motion glides instead of stepping at the ~6 Hz
        # update rate (measured median ~150 ms between UpdatePosition packets).
        # Purely cosmetic; --no-smooth plots raw positions.
        self.smooth = not bool(getattr(args, "no_smooth", False))
        self._smooth_xz: dict[int, tuple] = {}   # eid -> (sx, sz) eased world pos
        # NORTH-UP is the default (standard minimap: map fixed, centre arrow turns).
        # --heading-up rotates the world to the facing instead; press R to toggle.
        self.heading_up = bool(getattr(args, "heading_up", False))
        # clickable canvas buttons: name -> (x0,y0,x1,y1) bbox, rebuilt each draw.
        self._buttons: dict[str, tuple] = {}
        self._last_save_msg = None              # transient "saved -> path" note
        # height (Y) filter: show only things within +/- height_band of the player's
        # Y. None = OFF (show all). Cycles through preset bands via the H+/H- buttons.
        # height_hide: True = hide off-floor; False = dim them. (Default dim.)
        self.height_band = None
        self.height_hide = False
        # radar name labels: when True, draw the name next to EVERY visible entity
        # (not just the inner half-range). Toggled by the NAMES toolbar button.
        self.show_names = True
        self.tag_seq = 0                        # auto-increment fallback tag labels
        self._tag_entry = None                  # live inline tag-label Entry (or None)
        self._tag_pos = None                    # world pos captured when TAG clicked
        self._watch_entry = None                # live inline watch-name Entry (or None)
        # track-list group collapse state (persisted across sessions).
        self._group_collapsed = self._load_group_state()
        # per-category radar visibility: categories whose dots are HIDDEN from the
        # radar (the eye toggle on each track-list group header). Persisted.
        self._cat_hidden = self._load_cat_hidden()
        # fuzzy name filter: a persistent search box over the track list that ALSO
        # filters the radar dots. Empty = no filter.
        self._search_entry = None               # persistent tk.Entry (lazy)
        self._search_query = ""                 # lowercased current query
        self._search_place = None               # last (x,y,w) we placed it at
        self._search_ph = False                 # showing greyed placeholder text?
        # toolbar layout (wrapped rows) computed once per frame; shared by the list
        # (for max_y) and the toolbar drawer. (rows, top_y).
        self._tb_rows = None
        self._toolbar_top = None
        self._alerts_panel = False              # GM alert-config panel open?
        # per-WorldState id -> last zone we auto-loaded a map for (load once/zone).
        self._autoloaded = {}                   # id(state) -> (zone_id, zone_name)
        # topmost-only-over-game: when True (the default for the live overlay) the
        # radar floats topmost ONLY while a monitored mnm.exe is foreground, and
        # drops out of the topmost band when any other window is focused.
        self._is_topmost = True

        # -- importable background-map layer (wiki map under the radar) ---------
        # Calibration anchors the image in WORLD space so it pans/zooms/rotates with
        # the dots through the same transform. cx/cz = world coords of the image
        # CENTRE; scale = world units per SOURCE pixel; rot = extra screen rotation
        # (deg, CCW) on top of the radar's; opacity 0..1.
        self.bg_img = None            # calibration dict or None
        self._bg_src = None           # working PIL.Image (downscaled RGBA copy)
        self._bg_tkey = None          # cache key (pixel_scale, angle) of _bg_tcache
        self._bg_tcache = None        # cached transformed (scaled+rotated) PIL image
        self._bg_photo = None         # live ImageTk.PhotoImage (keep a ref or it GCs)
        self._bg_mask_cache = None    # (diameter -> circular L mask) for disc clip
        self._bg_panel = False        # calibration panel open?
        self._bg_drag = None          # (x_root, y_root, cx0, cz0) while drag-moving
        self._xform = None            # (cx,cy,scale,rcos,rsin) snapshot for inverse
        self._bgloaded = {}           # id(state) -> zone we auto-loaded a bg for
        # -- GCP georeference (control points; UI in a dedicated Toplevel) -------
        self._gcps = []               # list of {px,py,wx,wz} ground-control points
        self._gcp_res = []            # per-GCP residual (world units) after a solve
        self._gcp_rms = None          # last solve RMS (world units) or None
        self._calib_win = None        # CalibrationWindow instance (or None)

        self.root = tk.Tk()
        self.root.title("MnM Map Overlay")
        self.win_w = 620
        self.win_h = 380

        if args.windowed:
            self.root.geometry(f"{self.win_w}x{self.win_h}+80+80")
            self.root.bind("<Escape>", lambda e: self.root.destroy())
        else:
            self.root.overrideredirect(True)
            self.root.attributes("-topmost", True)
            self.root.geometry(f"{self.win_w}x{self.win_h}+60+60")

        self.canvas = tk.Canvas(self.root, bg=BG, highlightthickness=1,
                                highlightbackground="#1faf1f", bd=0)
        self.canvas.pack(fill="both", expand=True)

        # interactivity: drag to move, grip to resize, wheel to zoom
        self._drag = None       # (start_x, start_y, win_x, win_y)
        self._resize = None     # (start_x, start_y, win_w, win_h)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<MouseWheel>", self._on_wheel)          # Windows / Mac
        self.canvas.bind("<Button-4>", lambda e: self._zoom(0.9)) # X11 up
        self.canvas.bind("<Button-5>", lambda e: self._zoom(1.1)) # X11 down
        self.root.bind("<Escape>", lambda e: self._toggle())      # also hides
        # R toggles heading-up / north-up (works when the overlay has focus).
        self.root.bind("<KeyPress-r>", lambda e: self._toggle_heading_up())
        self.root.bind("<KeyPress-R>", lambda e: self._toggle_heading_up())
        # LINE drop/undo also when the overlay window itself has focus (windowed /
        # debug). The global hotkeys handle the in-game case.
        for k in (self.DROP_KEY_NAME.lower(), self.DROP_KEY_NAME.upper()):
            self.root.bind(f"<KeyPress-{k}>", lambda e: self._win_line_drop())
        for k in (self.UNDO_KEY_NAME.lower(), self.UNDO_KEY_NAME.upper()):
            self.root.bind(f"<KeyPress-{k}>", lambda e: self._win_line_undo())
        for k in (self.GCP_KEY_NAME.lower(), self.GCP_KEY_NAME.upper()):
            self.root.bind(f"<KeyPress-{k}>", lambda e: self._win_gcp())

        self.grip = 16          # px size of bottom-right resize grip

        # sanity: confirm the plane never mislocks (it is hardcoded now).
        h0, h1 = self._axes(None)
        names = "XYZ"
        print(f"plane={names[h0]},{names[h1]} height={names[3 - h0 - h1]} (fixed)")

        if not self.visible and not args.windowed:
            self.root.withdraw()

    # -- layout helpers -----------------------------------------------------
    def _radar_geom(self):
        """Return (cx, cy, radius) for the radar inside the current window."""
        w = self.canvas.winfo_width() or self.win_w
        h = self.canvas.winfo_height() or self.win_h
        radar_w = max(self.MIN_H - 40, min(w - self.list_w() - 24, h - 20))
        radius = radar_w / 2
        cx = 12 + radius
        cy = h / 2
        return cx, cy, radius

    def list_w(self):
        w = self.canvas.winfo_width() or self.win_w
        return max(180, int(w * 0.36))

    # -- window interaction -------------------------------------------------
    def _in_grip(self, x, y):
        w = self.canvas.winfo_width()
        h = self.canvas.winfo_height()
        return x >= w - self.grip and y >= h - self.grip

    def _screen_to_world(self, sx, sy):
        """Invert the live radar transform (undo pan/scale/rotation/y-flip): a screen
        point -> world (wx, wz). Needs a current _xform + self position."""
        if self._xform is None:
            return None
        st = self._active_state()
        pos = st.current_pos() if st is not None else None
        if pos is None:
            return None
        cxs, cys, scale, rcos, rsin = self._xform
        if scale <= 1e-9:
            return None
        rx = (sx - cxs) / scale
        rz = -(sy - cys) / scale
        # undo the heading rotation (plot used rx=ex*rcos - nz*rsin ; rz=ex*rsin+nz*rcos)
        ex = rx * rcos + rz * rsin
        nz = -rx * rsin + rz * rcos
        return pos[0] + ex, pos[2] + nz

    def _on_press(self, e):
        # toolbar buttons take priority and work in BOTH windowed + overlay modes.
        btn = self._hit_button(e.x, e.y)
        if btn is not None:
            self._on_button(btn)
            return
        # IMG calibration: while the panel is open, a drag inside the radar disc
        # MOVES the image (instead of the window). Close the panel to move the window.
        # (GCP picking now happens in the dedicated calibration window, not here.)
        if (self._bg_panel and self.bg_img is not None
                and self._in_radar(e.x, e.y)):
            self._bg_drag = (e.x_root, e.y_root,
                             float(self.bg_img["cx"]), float(self.bg_img["cz"]))
            return
        if self.args.windowed:
            return
        if self._in_grip(e.x, e.y):
            self._resize = (e.x_root, e.y_root, self.root.winfo_width(), self.root.winfo_height())
        else:
            self._drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y())

    def _on_drag(self, e):
        # IMG calibration drag: move the image centre in WORLD space by inverting the
        # live transform (undo scale + y-flip + rotation) on the screen delta.
        if self._bg_drag is not None and self.bg_img is not None and self._xform:
            sx0, sy0, cx0, cz0 = self._bg_drag
            _cx, _cy, scale, rcos, rsin = self._xform
            rx = (e.x_root - sx0) / scale
            rz = -(e.y_root - sy0) / scale
            self.bg_img["cx"] = cx0 + rx * rcos + rz * rsin
            self.bg_img["cz"] = cz0 - rx * rsin + rz * rcos
            return
        if self._resize:
            sx, sy, w0, h0 = self._resize
            nw = max(self.MIN_W, w0 + (e.x_root - sx))
            nh = max(self.MIN_H, h0 + (e.y_root - sy))
            self.win_w, self.win_h = nw, nh
            self.root.geometry(f"{nw}x{nh}")
        elif self._drag:
            sx, sy, x0, y0 = self._drag
            self.root.geometry(f"+{x0 + (e.x_root - sx)}+{y0 + (e.y_root - sy)}")

    def _on_release(self, e):
        self._drag = None
        self._resize = None
        self._bg_drag = None

    def _on_wheel(self, e):
        # IMG calibration: while the panel is open, the wheel SCALES the image instead
        # of zooming the radar range -- the natural "make it bigger/smaller" gesture.
        if self._bg_panel and self.bg_img is not None:
            self._bg_adjust(scale_factor=(1.0 / 0.9) if e.delta > 0 else 0.9)
            return
        # e.delta > 0 -> wheel up -> zoom in (smaller range)
        self._zoom(0.88 if e.delta > 0 else 1.13)

    def _zoom(self, factor):
        self.range = max(30.0, min(5000.0, self.range * factor))

    def _toggle(self):
        if self.args.windowed:
            return
        self.visible = not self.visible
        if self.visible:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self._is_topmost = True
            try:
                set_topmost_no_activate(self.root.winfo_id())
            except Exception:
                pass
        else:
            self.root.withdraw()

    def _toggle_heading_up(self):
        self.heading_up = not self.heading_up

    # -- topmost-only-over-game ---------------------------------------------
    def _update_topmost(self):
        """Keep the overlay topmost ONLY while a monitored mnm.exe is foreground.

        When any non-game window is focused, drop the overlay out of the topmost
        band so it stops floating over the desktop/browser; restore topmost when
        the game regains focus. No-op in --windowed or when there is no manager.
        """
        if self.args.windowed or self.manager is None or not self.visible:
            return
        if not IS_WIN:
            return
        user32 = ctypes.windll.user32
        fg_hwnd = user32.GetForegroundWindow()
        fg = foreground_pid()
        monitored = self.manager.monitored_pids or set()
        # resolve OUR top-level HWND (winfo_id on an overrideredirect window can be
        # a child; GetAncestor(GA_ROOT) gives the real top-level so we can compare).
        try:
            own = user32.GetAncestor(self.root.winfo_id(), 2)  # GA_ROOT
        except Exception:
            own = None
        # over_game: a monitored mnm.exe is foreground, OR our own overlay window
        # is foreground (so dragging/resizing the radar doesn't make it self-drop).
        over_game = (fg in monitored) or (own is not None and fg_hwnd == own)
        try:
            hwnd = own or self.root.winfo_id()
            if over_game and not self._is_topmost:
                # restore: set the Tk attribute AND SetWindowPos topmost.
                self.root.attributes("-topmost", True)
                set_topmost_no_activate(hwnd)
                self._is_topmost = True
            elif not over_game and self._is_topmost:
                # demote: Tk's -topmost attribute must be CLEARED too, else Windows
                # keeps re-applying WS_EX_TOPMOST and SetWindowPos(NOTOPMOST) loses.
                self.root.attributes("-topmost", False)
                set_notopmost_no_activate(hwnd)
                self._is_topmost = False
        except Exception:
            pass
        if self.debug:
            self._dbg(f"topmost: fg={fg} monitored={sorted(monitored)} "
                      f"over_game={over_game} is_topmost={self._is_topmost}")

    # -- chat-focus helper --------------------------------------------------
    def _chat_focus_for(self, pid):
        """Query the chatInputFocused() rpc of a specific client's script.

        Returns True/False, or None if it can't be determined (no manager, no
        script, or rpc error)."""
        if self.manager is None or pid is None:
            return None
        script = self.manager.get_script(pid)
        if script is None:
            return None
        try:
            return bool(script.exports_sync.chat_input_focused())
        except Exception:
            return None

    def _query_zone(self):
        """Query the active client's zoneName() RPC -> {key, name} or None. Used to
        recover the current zone on a mid-session attach (the GetZoneName message may
        have fired before our handler was wired)."""
        pid = self._active_pid()
        if self.manager is None or pid is None:
            return None
        script = self.manager.get_script(pid)
        if script is None:
            return None
        try:
            return script.exports_sync.zone_name()
        except Exception:
            return None

    # -- M hotkey gating ----------------------------------------------------
    def on_m_pressed(self):
        """Called from the keyboard-hook thread. Return True to swallow the key.

        Gating (pid-agnostic by design -- works across game restarts / multibox):
          * act only when the FOREGROUND window belongs to ANY monitored mnm.exe
            (manager.monitored_pids); else let M pass through to whatever app,
          * if that client's in-game chat input box is focused, do NOT toggle and
            let M pass through so it types normally.
        Returns True (swallow) only when we actually toggle the overlay.

        Note: NOT gated on a fixed pid -- the old ``args.pid`` gate broke when the
        game restarted (new pid never matched the stale --pid).
        """
        if self.args.windowed:
            return False

        fg = foreground_pid()
        monitored = self.manager.monitored_pids if self.manager else set()
        # optional hard filter: --client pins to one pid
        pinned = getattr(self.args, "client", None)

        is_ours = fg in monitored if monitored else False
        if pinned is not None:
            is_ours = is_ours and fg == pinned

        if not is_ours:
            if self.debug:
                self._dbg(f"M keydown raw=VK_M fg={fg} monitored={sorted(monitored)} "
                          f"chat_focus=n/a action=PASS-THROUGH (foreground not a monitored mnm)")
            return False

        # chat-focus gate: query the FOREGROUND client's rpc. Fail SAFE -- pass the
        # key through whenever chat is focused (True) OR we can't determine it (None,
        # e.g. the rpc is briefly unavailable). Only a confident "not chatting"
        # (False) swallows + toggles, so typing 'm' in chat is never blocked by an
        # uncertain reading. (The cost is the toggle no-ops in that rare unknown case.)
        chat = self._chat_focus_for(fg)
        if chat or chat is None:
            if self.debug:
                self._dbg(f"M keydown raw=VK_M fg={fg} monitored={sorted(monitored)} "
                          f"chat_focus={chat} action=PASS-THROUGH "
                          f"(chat focused or undetermined)")
            return False

        # marshal the actual UI change onto the tk thread
        self.root.after(0, self._toggle)
        if self.debug:
            self._dbg(f"M keydown raw=VK_M fg={fg} monitored={sorted(monitored)} "
                      f"chat_focus={chat} action=TOGGLE (now {'hide' if self.visible else 'show'})")
        return True   # swallow so 'M' doesn't also do something in-game

    # -- LINE-tool global hotkeys (drop / undo a vertex) --------------------
    def _hotkey_ours(self):
        """True if a LINE hotkey should act now: game is foreground, not chatting.
        (Same gating as the M toggle.)"""
        if self.args.windowed:
            return False
        fg = foreground_pid()
        monitored = self.manager.monitored_pids if self.manager else set()
        pinned = getattr(self.args, "client", None)
        is_ours = (fg in monitored) if monitored else False
        if pinned is not None:
            is_ours = is_ours and fg == pinned
        if not is_ours:
            return False
        return not bool(self._chat_focus_for(fg))

    def on_drop_pressed(self):
        """DROP hotkey: add a vertex at the player's position. Swallow only while
        LINE mode is active (else let the key pass through to the game)."""
        st = self._active_state()
        if st is None or not st.line_state()[0] or not self._hotkey_ours():
            return False
        self.root.after(0, lambda: self._do_line_drop(st))
        return True

    def on_undo_pressed(self):
        """UNDO hotkey: remove the last vertex (only while LINE mode is active)."""
        st = self._active_state()
        if st is None or not st.line_state()[0] or not self._hotkey_ours():
            return False
        self.root.after(0, st.line_undo)
        return True

    def _do_line_drop(self, st):
        n = st.line_drop()
        if n is not None:
            self._last_save_msg = f"line vertex {n}"

    def _win_line_drop(self):
        """DROP via overlay-window key focus (windowed/debug); only if LINE active."""
        st = self._active_state()
        if st is not None and st.line_state()[0]:
            self._do_line_drop(st)

    def _win_line_undo(self):
        st = self._active_state()
        if st is not None and st.line_state()[0]:
            st.line_undo()

    # -- GCP triangulate: capture the player's live world pos ----------------
    def _calib_open(self):
        win = getattr(self, "_calib_win", None)
        return win is not None and win.alive()

    def on_gcp_pressed(self):
        """GCP hotkey (G): capture the player's CURRENT world (X,Z) for the dedicated
        calibration window. Swallow only while that window is open (else pass through
        to the game)."""
        if not self._calib_open():
            return False
        st = self._active_state()
        if st is None or not self._hotkey_ours():
            return False
        self.root.after(0, lambda: self._gcp_capture_world(st))
        return True

    def _win_gcp(self):
        """G via overlay-window focus (windowed/debug); only when the calib window
        is open."""
        if self._calib_open():
            st = self._active_state()
            if st is not None:
                self._gcp_capture_world(st)

    def _gcp_capture_world(self, st):
        """Grab the player's live world (X,Z) and hand it to the calibration window as
        the pending control point (it pairs the user's next image click)."""
        pos = st.current_pos() if st is not None else None
        win = getattr(self, "_calib_win", None)
        if pos is None:
            if win and win.alive():
                win.set_status("no player position")
            self._last_save_msg = "GCP: no player position"
            return
        if win and win.alive():
            win.capture_world(float(pos[0]), float(pos[2]))

    def _gcp_solve(self, auto=False):
        """Fit the 2D similarity from the GCPs and REPLACE the image anchor (cx/cz/
        scale/rot) with the solved transform. Keeps per-GCP residuals + RMS for the
        readout. The opacity/path are preserved (only the alignment source changes)."""
        if self._bg_src is None:
            self._last_save_msg = "solve: no image"
            return
        W, H = self._bg_src.width, self._bg_src.height
        cal, rms, res, err = solve_similarity_gcps(self._gcps, W, H)
        if err:
            self._gcp_rms = None
            self._gcp_res = []
            self._last_save_msg = f"solve: {err}"
            return
        # write the solved anchor into the existing cal (rendering unchanged).
        self.bg_img["cx"] = cal["cx"]
        self.bg_img["cz"] = cal["cz"]
        self.bg_img["scale"] = cal["scale"]
        self.bg_img["rot"] = cal["rot"] % 360.0
        self._bg_tkey = self._bg_tcache = None      # invalidate warp cache
        self._gcp_rms = rms
        self._gcp_res = res
        self._last_save_msg = (f"solved {len(self._gcps)} GCPs  RMS={rms:.1f}w" +
                               ("" if auto else "  (SAVE to keep)"))

    def _gcp_delete(self, index=None):
        """Delete a GCP by index (default: last). Re-solves if >=2 remain."""
        if not self._gcps:
            return
        i = len(self._gcps) - 1 if index is None else index
        if 0 <= i < len(self._gcps):
            self._gcps.pop(i)
            self._gcp_res = []
            self._gcp_rms = None
            if len(self._gcps) >= 2:
                self._gcp_solve(auto=True)
            self._last_save_msg = f"GCP removed ({len(self._gcps)} left)"

    def _gcp_clear(self):
        self._gcps = []
        self._gcp_res = []
        self._gcp_rms = None
        self._last_save_msg = "GCPs cleared"

    def _dbg(self, msg):
        print(f"[debug] {msg}")

    # -- plane selection ----------------------------------------------------
    def _axes(self, plane_axes):
        # The horizontal floor plane is FIXED to (X, Z); height is Y. Unity is
        # Y-up; M&M follows it (proven by trace bboxes / zone maps). Only an EXPLICIT
        # --plane override changes it -- there is NO auto-detection (it mislocked to
        # X,Y when the player was stationary at startup -> side view / "squished").
        if self.forced_plane == "xy":
            return 0, 1
        if self.forced_plane == "yz":
            return 1, 2
        # forced_plane "xz" or "auto" (default) -> X,Z. (plane_axes is always None now.)
        return 0, 2   # X = east (screen-x), Z = north (screen-up); height = Y

    # -- active client selection (follow foreground) ------------------------
    def _active_pid(self):
        """Which client's world to render: pinned --client, else primary()."""
        if self.manager is None:
            return None
        pinned = getattr(self.args, "client", None)
        if pinned is not None:
            return pinned if self.manager.is_ours(pinned) else None
        return self.manager.primary()

    def _active_state(self):
        """Resolve the WorldState to render (bare WorldState in --no-frida)."""
        if isinstance(self.world, WorldState):
            return self.world
        pid = self._active_pid()
        if pid is None:
            return None
        return self.world.state_for(pid)

    # -- drawing ------------------------------------------------------------
    def draw(self):
        c = self.canvas
        c.delete("all")
        self._buttons = {}          # rebuilt each frame by track-list + toolbar

        state = self._active_state()
        if state is None:
            # no client connected -> show reconnecting / no-client banner.
            self._draw_no_client(c)
            return

        # AUTO-LOAD the saved map when we first see a (new) zone for this client --
        # done here (not in the frida on_zone handler) so file I/O stays on the UI
        # thread and lazy: only when the zone actually changes, once per zone.
        self._maybe_autoload(state)

        # lay out the (wrapped) toolbar up-front so the track list knows how much
        # bottom space it occupies; both read self._tb_rows / self._toolbar_top.
        self._tb_rows, self._toolbar_top = self._layout_toolbar(
            c, self._toolbar_defs(state))

        snap, self_id, self_pos, plane_axes, target_id = state.snapshot()
        h0, h1 = self._axes(plane_axes)
        cx, cy, radius = self._radar_geom()
        scale = radius / self.range

        # heading-up mode: rotate the whole plot by -heading so the player's facing
        # points UP. cos/sin of the rotation; identity (no rotation) in north-up
        # mode or until a heading is known. The track-list bearings stay TRUE.
        hd = self._self_heading(self_id, snap)
        if self.heading_up and hd is not None:
            hr = math.radians(hd)
            rcos, rsin = math.cos(hr), math.sin(hr)
        else:
            rcos, rsin = 1.0, 0.0
        # snapshot the live transform so drag-to-move the bg image can invert it.
        self._xform = (cx, cy, scale, rcos, rsin)

        def plot(pdx, pdz):
            """world (east, north) offset -> screen (x, y), with heading rotation."""
            rx = pdx * rcos - pdz * rsin
            rz = pdx * rsin + pdz * rcos
            return cx + rx * scale, cy - rz * scale

        # radar backdrop + range rings
        for frac in (0.33, 0.66, 1.0):
            r = radius * frac
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#1faf1f", width=1)
            c.create_text(cx, cy - r - 7, fill="#2fae2f",
                          text=f"{int(self.range * frac)}", font=("Consolas", 7))
        # cardinal labels: rotate with the plot so N points at true north even in
        # heading-up mode (N is "up" only when facing north).
        for txt, ed, nd in (("N", 0, 1), ("S", 0, -1), ("E", 1, 0), ("W", -1, 0)):
            lx, ly = plot(ed * (radius + 6) / scale, nd * (radius + 6) / scale)
            c.create_text(lx, ly, fill="#2fae2f", text=txt, font=("Consolas", 9, "bold"))

        if self_pos is None:
            c.create_text(cx, cy, fill="#ffcc00",
                          text="waiting for player position...",
                          font=("Consolas", 10))
        else:
            # height axis = the one component that is NOT horizontal.
            hy = 3 - h0 - h1
            px, pz, py = self_pos[h0], self_pos[h1], self_pos[hy]
            # SINGLE SHARED ANCHOR: everything (dots, target, trace, tags) subtracts
            # the SAME RAW self position (px, pz). The player is always at screen
            # centre. We do NOT ease the self centre any more -- the live Transform
            # self position is already smooth, and an eased centre lagged the raw
            # self by a varying amount, drifting the dot field away from the (raw-
            # anchored) trace and squishing the world. Per-ENTITY easing is still OK
            # for smooth dot motion because the offset is taken against raw self.
            live_ids = {e.id for e in snap}
            rows = []
            target_screen = None
            for e in snap:
                comps = (e.x, e.y, e.z)
                ex, ez = comps[h0], comps[h1]
                # TRUE offset (authoritative) -> drives distance + bearing in the
                # track list; never smoothed, so the list stays accurate.
                dx = ex - px
                dz = ez - pz
                dy = comps[hy] - py        # height delta (+ = above the player)
                dist = math.hypot(dx, dz)
                # PLOT offset -> eased entity position relative to RAW self centre.
                if self.smooth:
                    sex, sez = self._eased(e.id, ex, ez)
                else:
                    sex, sez = ex, ez
                rows.append((dist, dx, dz, e, sex - px, sez - pz, dy))
            rows.sort(key=lambda r: r[0])
            # forget smoothing state for entities that despawned/went stale
            if self.smooth:
                for eid in [k for k in self._smooth_xz if k not in live_ids]:
                    self._smooth_xz.pop(eid, None)

            for dist, dx, dz, e, pdx, pdz, dy in rows:
                if e.id == self_id:
                    continue
                # per-category radar visibility (eye toggle on the list header) and
                # the fuzzy search box both filter the radar dots, not just the list.
                if display_category(e) in self._cat_hidden:
                    continue
                if self._search_query and not self._fuzzy_match(self._search_query, e.name):
                    continue
                # height (Y) filter: dim entities outside the +/-band of the player's
                # floor (off by default -> band None shows all). dy = entity_Y - py.
                on_floor = self.height_band is None or abs(dy) <= self.height_band
                if not on_floor and self.height_hide:
                    continue
                # the target may be out of range -- clamp its line to the rim, but
                # still draw normal dots only within range.
                if e.id == target_id:
                    target_screen = plot(pdx, pdz)
                if dist > self.range:
                    continue
                sx, sy = plot(pdx, pdz)
                col = self._dot_color(e)
                if not on_floor:
                    col = OFF_FLOOR_DIM            # dim grey for other floors
                if on_floor and is_gm(e):
                    # GM: bright star marker + "GM" tag, distinct from group-green.
                    self._draw_gm_marker(c, sx, sy)
                    if e.name:
                        c.create_text(sx + 7, sy, anchor="w", fill=GM_COLOR,
                                      text=f"GM {e.name}", font=("Consolas", 7, "bold"))
                else:
                    r = 3
                    c.create_oval(sx - r, sy - r, sx + r, sy + r, fill=col, outline="")
                    # NAME label next to EVERY visible entity (toggle: self.show_names),
                    # tinted to the dot colour so the category reads at a glance.
                    if on_floor and self.show_names and e.name:
                        c.create_text(sx + 6, sy, anchor="w", fill=col,
                                      text=e.name, font=("Consolas", 7))

            # line + ring to the current target (drawn under the player dot).
            if target_screen is not None:
                tx, ty = target_screen
                # clamp the endpoint to the radar rim if the target is out of range.
                vx, vy = tx - cx, ty - cy
                d = math.hypot(vx, vy)
                if d > radius and d > 0:
                    tx, ty = cx + vx / d * radius, cy + vy / d * radius
                c.create_line(cx, cy, tx, ty, fill=TARGET_LINE, width=2)
                c.create_oval(tx - 5, ty - 5, tx + 5, ty + 5,
                              outline=TARGET_LINE, width=2)

            # THE one shared world->screen for absolute (x,z) world points. Anchors
            # on the RAW self position (px, pz) -- the SAME anchor the dots/target now
            # use -- so dots, target, trace, tags and the loaded map background all
            # line up exactly. (Raw self gives a rigid transform: pure translation in
            # north-up, rigid rotate+translate in heading-up; same scale/rotation as
            # the dots.) Earlier the trace used raw self but the dots used an EASED
            # centre, so the two layers drifted apart during movement -> "squished".
            def world_to_screen(wx, wz):
                return plot(wx - px, wz - pz)

            # importable background-map IMAGE (wiki map), the very lowest layer:
            # drawn through the same anchor/scale/rotation, then tag_lower'd under the
            # rings + every other layer so it reads as a true backdrop.
            bg_rot_deg = hd if (self.heading_up and hd is not None) else 0.0
            self._draw_bg_image(c, world_to_screen, cx, cy, radius, scale, bg_rot_deg)

            # loaded background map (saved traces/tags for this zone) UNDER the live
            # layers, dimmer, same anchor.
            self._draw_loaded_map(c, world_to_screen, h0, h1, hy, py)
            self._draw_rooms(c, world_to_screen, h0, h1, hy, py)   # live floor fills

            # dbg carries the EXACT anchor (raw self), live scale (wheel-zoom), and
            # rotation used this frame so the transform can be verified in --debug.
            _rot_deg = (hd if (self.heading_up and hd is not None) else 0.0)
            self._draw_trace(c, world_to_screen, h0, h1, hy, py,
                             dbg=(px, pz, scale, _rot_deg))   # persistent walk-trace polyline
            self._draw_line(c, world_to_screen, h0, h1)       # LINE tool in-progress
            self._draw_tags(c, world_to_screen, h0, h1, hy, py)  # labeled map annotations

            # player marker: a directional TRIANGLE that rotates to the live facing.
            # In heading-up mode the world rotates so the facing is screen-up; in
            # north-up the map is fixed and this triangle turns as the player turns
            # (the standard minimap behaviour). yaw comes from the live Transform
            # eulerAngles.y (yaw 0=+Z north, 90=+X east).
            self._draw_player_marker(c, cx, cy, hd)

            self._draw_track_list(c, rows, self_id)

        # resize grip (bottom-right)
        w = c.winfo_width()
        h = c.winfo_height()
        for i in range(1, 4):
            off = i * 4
            c.create_line(w - off, h - 2, w - 2, h - off, fill="#1faf1f")
        # title / hint (show which client is being followed when multi-boxing)
        pid = self._active_pid()
        pid_txt = f"  pid {pid}" if pid is not None else ""
        mode = "head-up" if self.heading_up else "N-up"
        c.create_text(8, 8, anchor="nw", fill="#3fae3f",
                      text=f"MnM radar{pid_txt}  [M hide] [R {mode}]  drag wheel=zoom",
                      font=("Consolas", 7))
        # trace toolbar (clickable buttons)
        self._draw_toolbar(c, state)
        # alert banner (GM etc.) -- prominent, auto-dismisses.
        self._draw_alert_banner(c)

    def _alerts(self):
        """The shared AlertSystem lives on the WorldManager (self.world), NOT the
        ClientManager (self.manager). Returns it or None (e.g. --no-frida)."""
        return getattr(self.world, "alerts", None)

    def _watchlist(self):
        """The shared Watchlist (on the WorldManager). None in --no-frida."""
        return getattr(self.world, "watchlist", None)

    def _draw_alert_banner(self, c):
        """Draw the current alert banner across the top of the radar, if any."""
        alerts = self._alerts()
        if alerts is None:
            return
        text = alerts.banner_text()
        if not text:
            return
        w = c.winfo_width() or self.win_w
        c.create_rectangle(0, 0, w, 22, fill=GM_BANNER_BG, outline=GM_COLOR, width=2)
        c.create_text(w / 2, 11, fill="#ffffff", text=f"⚠ {text}",
                      font=("Consolas", 10, "bold"))

    # -- trace toolbar ------------------------------------------------------
    # Height-filter band presets cycled by the H button (None = OFF / show all).
    _HEIGHT_BANDS = [None, 10.0, 25.0, 60.0]

    # toolbar button row geometry (used by the wrapped layout).
    _TB_BTN_H = 16
    _TB_ROW_PITCH = 18

    def _toolbar_defs(self, state):
        """The (key, label, fill) button list for the toolbar (state-dependent)."""
        tracing = loaded = False
        line_on, line_n = (False, 0)
        if state is not None:
            try:
                tracing = state.trace_state()[0]
            except Exception:
                pass
            loaded = bool(state.loaded_copy()[3])
            line_on, line_n = state.line_state()
        hb = self.height_band
        h_label = "H:all" if hb is None else f"H:±{int(hb)}"
        return [
            ("trace", ("TRACE ON" if not tracing else "TRACING"),
             ("#1f5f1f" if not tracing else "#a04020")),
            ("line", (f"LINE({line_n})" if line_on else "LINE"),
             ("#7a5a20" if line_on else "#1f3f5f")),
            ("tag", "TAG", "#1f5f5f"),
            ("watch", "WATCH", "#5a4020"),
            ("clear", "CLEAR", "#333333"),
            ("save", "SAVE", "#1f3f6f"),
            ("load", ("HIDE MAP" if loaded else "LOAD"), ("#2f4f6f" if loaded else "#1f3f5f")),
            ("height", h_label, ("#333333" if hb is None else "#5f3f1f")),
            ("names", ("NAMES" if self.show_names else "names"),
             ("#1f5f4f" if self.show_names else "#333333")),
            ("img", ("IMG*" if self.bg_img else "IMG"),
             ("#2a4a6a" if (self._bg_panel or self.bg_img) else "#1f3f5f")),
            ("alerts", "ALERTS", ("#5a2050" if self._alerts_panel else "#3a2040")),
        ]

    def _toolbar_note(self, state):
        """Status line trailing the toolbar (counts + zone, or the last save note)."""
        nsegs = npts = ntags = 0
        zname = None
        if state is not None:
            try:
                _, npts, nsegs, ntags, zname = state.trace_state()
            except Exception:
                pass
        note = self._last_save_msg or f"{nsegs}seg {npts}pt {ntags}tag"
        if zname:
            note += f"  zone={zname}"
        return note

    def _layout_toolbar(self, c, defs):
        """Wrap the toolbar buttons into rows that fit the window width (so they never
        run off-screen as buttons are added). Returns (rows, top_y): rows is a list of
        rows, each [(key,label,fill,x0,x1),...]; top_y is the y of the topmost row so
        the track list + panels can sit ABOVE the toolbar block."""
        maxw = (c.winfo_width() or self.win_w) - 8
        h = c.winfo_height() or self.win_h
        rows = [[]]
        x = 8
        for key, label, fill in defs:
            w_px = 8 + len(label) * 7
            if rows[-1] and x + w_px > maxw:        # wrap to a new row
                rows.append([])
                x = 8
            rows[-1].append((key, label, fill, x, x + w_px))
            x += w_px + 6
        top_y = h - 4 - len(rows) * self._TB_ROW_PITCH
        return rows, top_y

    def _draw_toolbar(self, c, state):
        """Draw the wrapped toolbar rows (laid out in draw()), the status note, and
        any open second-row panel ABOVE the toolbar block. Records button bboxes for
        hit-testing in _on_press (self._buttons is reset at the start of draw())."""
        rows = self._tb_rows
        top_y = self._toolbar_top
        if rows is None:
            rows, top_y = self._layout_toolbar(c, self._toolbar_defs(state))
        for r, row in enumerate(rows):
            y1 = top_y + r * self._TB_ROW_PITCH
            y2 = y1 + self._TB_BTN_H
            for key, label, fill, x0, x1 in row:
                c.create_rectangle(x0, y1, x1, y2, fill=fill, outline="#1faf1f")
                c.create_text((x0 + x1) / 2, (y1 + y2) / 2, fill="#e0ffe0",
                              text=label, font=("Consolas", 8, "bold"))
                self._buttons[key] = (x0, y1, x1, y2)
        # status note trails the last button on the bottom row.
        last = rows[-1]
        sx = (last[-1][4] + 6) if last else 8
        sy = top_y + (len(rows) - 1) * self._TB_ROW_PITCH + self._TB_BTN_H / 2
        c.create_text(sx + 4, sy, anchor="w", fill="#88cc88",
                      text=self._toolbar_note(state), font=("Consolas", 7))
        # second-row panel (ALERTS or IMG) sits ABOVE the (possibly multi-row) toolbar.
        panel_y2 = top_y - 2
        if self._alerts_panel:
            self._draw_alert_panel(c, panel_y2)
        if self._bg_panel:
            self._draw_bg_panel(c, panel_y2)

    def _draw_alert_panel(self, c, panel_y2):
        """Row of GM-alert channel toggles above the toolbar. Each is clickable to
        enable/disable that channel for GM alerts (persisted). ``panel_y2`` is the
        bottom edge of the panel row (just above the toolbar)."""
        alerts = self._alerts()
        if alerts is None:
            return
        x = 8
        y2 = panel_y2
        y1 = y2 - 16
        c.create_text(x, (y1 + y2) / 2, anchor="w", fill="#ff8cf0",
                      text="GM:", font=("Consolas", 8, "bold"))
        x += 28
        for ch in AlertSystem.CHANNELS:
            on = alerts.channel_on("gm", ch)
            label = f"{ch}={'on' if on else 'off'}"
            w_px = 8 + len(label) * 7
            x0, x1 = x, x + w_px
            c.create_rectangle(x0, y1, x1, y2,
                               fill=("#1f5f1f" if on else "#5f1f1f"), outline="#1faf1f")
            c.create_text((x0 + x1) / 2, (y1 + y2) / 2, fill="#e0ffe0",
                          text=label, font=("Consolas", 8))
            self._buttons[f"gmch_{ch}"] = (x0, y1, x1, y2)
            x = x1 + 5

    def _hit_button(self, x, y):
        for key, (x0, y0, x1, y1) in self._buttons.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return key
        return None

    def _on_button(self, key):
        # track-list group headers (collapse/expand) -- handled before state check
        # so they work even with no active client.
        if key.startswith("grp_"):
            self._toggle_group(key[4:])
            return
        if key.startswith("eye_"):           # per-category radar visibility toggle
            self._toggle_cat_hidden(key[4:])
            return
        if key == "alerts":
            self._alerts_panel = not self._alerts_panel
            if self._alerts_panel:
                self._bg_panel = False       # the two share the second toolbar row
            return
        if key == "names":
            self.show_names = not self.show_names
            return
        if key == "img":
            self._bg_panel = not self._bg_panel
            if self._bg_panel:
                self._alerts_panel = False
            return
        if key.startswith("bg"):
            self._on_bg_button(key)
            return
        if key.startswith("gmch_"):              # GM alert channel toggle
            alerts = self._alerts()
            if alerts:
                ch = key[5:]
                new = alerts.toggle("gm", ch)
                self._last_save_msg = f"GM {ch} {'on' if new else 'off'}"
            return
        wl = self._watchlist()
        if key.startswith("fav_") and wl is not None:
            # clicking a track-list row toggles favourite on that NAME.
            payload = key[4:]
            name, _, et = payload.partition("\t")
            on = wl.toggle(name, et or "unknown")
            self._last_save_msg = f"{'watching' if on else 'unwatched'} {name}"
            return
        if key.startswith("unwatch_") and wl is not None:
            wl.remove(key[8:])
            self._last_save_msg = f"unwatched {key[8:]}"
            return
        if key == "watch":                       # open add-by-name inline entry
            self._prompt_watch()
            return
        state = self._active_state()
        if state is None:
            return
        if key == "trace":
            on = state.trace_state()[0]
            state.set_tracing(not on)        # pen up/down -> new segment on resume
            self._last_save_msg = None
        elif key == "line":
            # toggle LINE mode: enter starts a vertex run; exit finishes it.
            on = state.line_state()[0]
            if on:
                seg, room = state.line_finish()
                self._last_save_msg = ("room closed" if room else
                                       ("line saved" if seg else "line cancelled"))
            else:
                state.line_start()
                self._last_save_msg = (f"LINE mode: {self.DROP_KEY_NAME}=drop "
                                       f"{self.UNDO_KEY_NAME}=undo")
        elif key == "tag":
            self._prompt_tag(state)
        elif key == "clear":
            state.clear_trace()               # also clears rooms (see clear_trace)
            self._last_save_msg = "cleared"
        elif key == "save":
            try:
                path = state.save_trace()
                self._last_save_msg = f"saved {path.name}" if path else "nothing to save"
            except Exception as ex:
                self._last_save_msg = f"save error: {ex}"
        elif key == "load":
            # toggle: LOAD the saved map for this zone, or HIDE an already-loaded one.
            if state.loaded_copy()[3]:
                state.clear_loaded()
                self._last_save_msg = "map layer hidden"
            else:
                self._load_zone_map(state, manual=True)
        elif key == "height":
            # cycle the height-filter band; None = OFF (show all).
            try:
                i = self._HEIGHT_BANDS.index(self.height_band)
            except ValueError:
                i = 0
            self.height_band = self._HEIGHT_BANDS[(i + 1) % len(self._HEIGHT_BANDS)]

    def _load_zone_map(self, state, manual=False):
        """Load the saved map files for the state's CURRENT zone into its background
        layer. Used by the LOAD button and by auto-load on zone entry. Cheap: only
        globs/reads when invoked, never at startup."""
        with state.lock:
            zid, zname = state.zone_id, state.zone_name
        try:
            segs, tags, rooms, src = load_trace_files(zid, zname)
        except Exception as ex:
            if manual:
                self._last_save_msg = f"load error: {ex}"
            return
        if not src:
            if manual:
                self._last_save_msg = "no saved map for this zone"
            return
        state.load_map(segs, tags, rooms, src)
        self._last_save_msg = f"loaded {src}"

    def _maybe_autoload(self, state):
        """Auto-load this zone's saved map ONCE when the zone first appears/changes.
        Cheap: only acts when (zone_id, zone_name) differs from what we last handled
        for this WorldState; a no-file zone is recorded too so we don't re-glob."""
        with state.lock:
            zid, zname = state.zone_id, state.zone_name
        # mid-session attach: GetZoneName may have fired BEFORE our message handler
        # was wired, so the zonename message was missed. Query the RPC to recover the
        # current zone on demand (only while still unknown).
        if zid is None and zname is None:
            z = self._query_zone()
            if z and z.get("key"):
                state.on_zonename({"key": z.get("key"), "name": z.get("name")})
                with state.lock:
                    zid, zname = state.zone_id, state.zone_name
        if zid is None and zname is None:
            return
        key = id(state)
        if self._autoloaded.get(key) == (zid, zname):
            return                              # already handled this zone
        self._autoloaded[key] = (zid, zname)
        # only auto-load if nothing is loaded yet (don't stomp a manual load/hide).
        if not state.loaded_copy()[3]:
            self._load_zone_map(state, manual=False)
        # likewise auto-load any saved background-image calibration for this zone.
        self._maybe_autoload_bg(state)

    def _prompt_tag(self, state):
        """Begin a tag: capture the player's position NOW (so the tag anchors where
        they stood when TAG was clicked) and show a NON-BLOCKING inline Tk Entry on
        the canvas. Enter commits the label, Escape cancels. We deliberately do NOT
        use simpledialog.askstring -- it is modal and BLOCKS the Tk mainloop, which
        on the transparent topmost overlay freezes the radar/redraw and can pop
        behind the topmost window. The inline entry keeps the loop running."""
        pos = state.current_pos()
        if pos is None:
            self._last_save_msg = "tag failed (no position)"
            return
        if getattr(self, "_tag_entry", None) is not None:
            return                                 # an entry is already open
        self._tag_pos = pos
        entry = tk.Entry(self.root, font=("Consolas", 9), width=18,
                         bg="#0b160b", fg="#d8ffd8", insertbackground="#d8ffd8",
                         highlightthickness=1, highlightbackground=TAG_COLOR)
        self._tag_entry = entry
        # place it near the toolbar (bottom-left), above the buttons.
        h = self.canvas.winfo_height() or self.win_h
        entry.place(x=8, y=max(2, h - 48), width=160, height=20)
        entry.focus_set()
        entry.bind("<Return>", lambda e: self._commit_tag(state))
        entry.bind("<Escape>", lambda e: self._cancel_tag())
        entry.bind("<FocusOut>", lambda e: self._commit_tag(state))

    def _commit_tag(self, state):
        entry = getattr(self, "_tag_entry", None)
        if entry is None:
            return
        label = entry.get().strip()
        if not label:                              # blank -> auto label
            self.tag_seq += 1
            label = f"Tag {self.tag_seq}"
        ok = state.add_tag_at(label, getattr(self, "_tag_pos", None))
        self._last_save_msg = f"tagged '{label}'" if ok else "tag failed"
        self._cancel_tag()

    def _cancel_tag(self):
        entry = getattr(self, "_tag_entry", None)
        if entry is not None:
            try:
                entry.destroy()
            except Exception:
                pass
        self._tag_entry = None
        self._tag_pos = None

    # -- watchlist add-by-name (non-blocking inline entry) ------------------
    def _prompt_watch(self):
        """Add a watched name via a NON-BLOCKING inline entry (for mobs/players not
        currently up). Enter adds, Escape cancels. Same pattern as the tag entry --
        never simpledialog (modal would freeze the overlay)."""
        if getattr(self, "_watch_entry", None) is not None:
            return
        entry = tk.Entry(self.root, font=("Consolas", 9), width=20,
                         bg="#160f0b", fg="#ffe0b0", insertbackground="#ffe0b0",
                         highlightthickness=1, highlightbackground="#caa040")
        self._watch_entry = entry
        h = self.canvas.winfo_height() or self.win_h
        entry.place(x=8, y=max(2, h - 48), width=180, height=20)
        entry.focus_set()
        entry.bind("<Return>", lambda e: self._commit_watch())
        entry.bind("<Escape>", lambda e: self._cancel_watch())
        entry.bind("<FocusOut>", lambda e: self._commit_watch())

    def _commit_watch(self):
        entry = getattr(self, "_watch_entry", None)
        if entry is None:
            return
        name = entry.get().strip()
        wl = self._watchlist()
        if name and wl is not None:
            wl.add(name, "unknown")
            self._last_save_msg = f"watching {name}"
        self._cancel_watch()

    def _cancel_watch(self):
        entry = getattr(self, "_watch_entry", None)
        if entry is not None:
            try:
                entry.destroy()
            except Exception:
                pass
        self._watch_entry = None

    def _draw_no_client(self, c):
        """Banner shown when no game client is connected (overlay persists)."""
        w = c.winfo_width() or self.win_w
        h = c.winfo_height() or self.win_h
        c.create_rectangle(0, 0, w, h, fill=BG, outline="#1faf1f")
        c.create_text(w / 2, h / 2 - 8, fill="#ffcc00",
                      text="reconnecting...  no mnm.exe connected",
                      font=("Consolas", 11, "bold"))
        c.create_text(w / 2, h / 2 + 12, fill="#888888",
                      text="(start / restart the game; auto-attaches)",
                      font=("Consolas", 8))

    def _dot_color(self, e):
        cat = etype_category(e.etype)
        # IDENTITY tier wins for player-ish entities (etype 0 OR unknown/enum-only):
        # group/guild green, other player magenta. This colours pre-existing/enum
        # players + guildmates even before we ever saw them spawn. NPC etypes are
        # NEVER recoloured by tier (roster forces NPCs to "enemy").
        if cat in ("player", "default") and e.tier in TIER_COLORS:
            return TIER_COLORS[e.tier]
        if cat == "player":
            return TYPE_COLORS["player"]
        # other non-combatant categories get a fixed colour (never a con colour).
        if cat in ("object", "harvest", "corpse", "default"):
            return TYPE_COLORS[cat]
        # creature/mob (etype 1): con colour if considered, else neutral red.
        if e.con and e.con in CON_PALETTE:
            return CON_PALETTE[e.con]
        return TYPE_COLORS["npc"]

    def _self_heading(self, self_id, snap):
        for e in snap:
            if e.id == self_id:
                return e.heading
        return None

    def _draw_player_marker(self, c, cx, cy, hd):
        """Centre player icon: a filled triangle pointing at the live facing.

        Screen angle: heading-up -> always up; north-up -> rotate by the live yaw
        (sin h east, -cos h north so yaw 0 points up=N, 90 points right=E)."""
        if hd is None or self.heading_up:
            ang = 0.0                      # screen-up
        else:
            ang = math.radians(hd)
        sa, ca = math.sin(ang), math.cos(ang)

        def pt(fwd, side):
            # fwd = along facing (screen-up before rotation), side = right of facing.
            # base up-vector is (0,-1); rotate by ang (cw on screen).
            dx = side * ca + fwd * sa
            dy = side * sa - fwd * ca
            return cx + dx, cy + dy

        nose = pt(11, 0)
        left = pt(-7, -6)
        right = pt(-7, 6)
        c.create_polygon(nose[0], nose[1], left[0], left[1], right[0], right[1],
                         fill=TYPE_COLORS["self"], outline="white")

    def _draw_gm_marker(self, c, sx, sy):
        """Bright 4-point star for a GM entity (distinct from any dot/colour)."""
        R, r = 6, 2.5
        pts = []
        for i in range(8):
            ang = math.radians(i * 45)
            rad = R if i % 2 == 0 else r
            pts.extend((sx + math.sin(ang) * rad, sy - math.cos(ang) * rad))
        c.create_polygon(*pts, fill=GM_COLOR, outline="white")

    def _on_floor(self, world_y, py):
        """True if a world Y is within the player's height band (or filter is off)."""
        return self.height_band is None or abs(world_y - py) <= self.height_band

    def _draw_trace(self, c, world_plot, h0, h1, hy, py, dbg=None):
        """Draw EACH trace SEGMENT as its own polyline (no connector between
        segments) in WORLD coords via world_plot, anchored rigidly in zone space.
        Segments off the player's floor are dimmed (or hidden) per the height filter.

        ``dbg`` (optional) = (self_x, self_z, scale, rot_deg) for the change-gated
        --debug ``trace_xform`` line so the transform can be verified mathematically.
        """
        state = self._active_state()
        if state is None:
            return
        segments = state.trace_segments_copy()    # list of segments (each [(x,y,z)..])
        first_pt = last_pt = None
        for seg in segments:
            if len(seg) < 2:
                continue
            # split a segment so only same-floor sub-runs draw on-floor colour; a
            # simple per-segment floor test keeps it cheap and readable.
            seg_y = sum(p[hy] for p in seg) / len(seg)
            on_floor = self._on_floor(seg_y, py)
            if not on_floor and self.height_hide:
                continue
            flat = []
            for p in seg:
                sx, sy = world_plot(p[h0], p[h1])
                flat.extend((sx, sy))
            colour = TRACE_COLOR if on_floor else OFF_FLOOR_DIM
            c.create_line(*flat, fill=colour, width=2, smooth=False)
            if first_pt is None:
                first_pt = seg[0]
            last_pt = seg[-1]

        # --debug: log two fixed trace points' WORLD->SCREEN mapping + the exact
        # anchor/scale/rotation used this frame, change-gated on the self anchor so
        # a hallway walk shows whether a fixed world point translates rigidly.
        if self.debug and dbg is not None and first_pt is not None:
            sx0, sz0, scale, rot = dbg
            key = (round(sx0, 1), round(sz0, 1))
            if key != getattr(self, "_last_trace_dbg", None):
                self._last_trace_dbg = key
                s0 = world_plot(first_pt[h0], first_pt[h1])
                sN = world_plot(last_pt[h0], last_pt[h1])
                self._dbg(
                    f"trace_xform self=({sx0:.1f},{sz0:.1f}) scale={scale:.3f} "
                    f"rot={rot:.0f} pt0 world=({first_pt[h0]:.1f},{first_pt[h1]:.1f})->screen="
                    f"({s0[0]:.0f},{s0[1]:.0f}) ptN world=({last_pt[h0]:.1f},{last_pt[h1]:.1f})"
                    f"->screen=({sN[0]:.0f},{sN[1]:.0f})")

    def _draw_tags(self, c, world_plot, h0, h1, hy, py):
        """Draw labeled map tags anchored in WORLD coords (same transform as trace/
        dots), with a small diamond icon + offset text. Off-floor tags are dimmed
        (or hidden) by the height filter."""
        state = self._active_state()
        if state is None:
            return
        for t in state.tags_copy():
            wpt = (t["x"], t["y"], t["z"])
            on_floor = self._on_floor(wpt[hy], py)
            if not on_floor and self.height_hide:
                continue
            sx, sy = world_plot(wpt[h0], wpt[h1])
            col = TAG_COLOR if on_floor else OFF_FLOOR_DIM
            # diamond icon
            c.create_polygon(sx, sy - 5, sx + 5, sy, sx, sy + 5, sx - 5, sy,
                             fill=col, outline="white")
            label = t.get("label") or ""
            if label:
                c.create_text(sx + 7, sy, anchor="w", fill=col,
                              text=label, font=("Consolas", 7, "bold"))

    def _draw_loaded_map(self, c, world_plot, h0, h1, hy, py):
        """Draw the LOADED background map (saved traces/tags for this zone) UNDER the
        live layers, dimmer, through the SAME raw-self world_plot. Separate from the
        live trace buffer (SAVE/CLEAR don't touch it). Honours the height filter."""
        state = self._active_state()
        if state is None:
            return
        segs, tags, rooms, _src = state.loaded_copy()
        # loaded rooms (filled floors) UNDER the loaded walls.
        for room in rooms:
            if len(room) < 3:
                continue
            if not self._on_floor(sum(p[hy] for p in room) / len(room), py) \
                    and self.height_hide:
                continue
            flat = []
            for p in room:
                sx, sy = world_plot(p[h0], p[h1])
                flat.extend((sx, sy))
            c.create_polygon(*flat, fill=LOADED_ROOM_FILL, outline="",
                             stipple="gray25")
        for seg in segs:
            if len(seg) < 2:
                continue
            seg_y = sum(p[hy] for p in seg) / len(seg)
            on_floor = self._on_floor(seg_y, py)
            if not on_floor and self.height_hide:
                continue
            flat = []
            for p in seg:
                sx, sy = world_plot(p[h0], p[h1])
                flat.extend((sx, sy))
            colour = LOADED_MAP_COLOR if on_floor else OFF_FLOOR_DIM
            c.create_line(*flat, fill=colour, width=1, smooth=False)
        for t in tags:
            wpt = (t["x"], t["y"], t["z"])
            if not self._on_floor(wpt[hy], py) and self.height_hide:
                continue
            sx, sy = world_plot(wpt[h0], wpt[h1])
            c.create_polygon(sx, sy - 4, sx + 4, sy, sx, sy + 4, sx - 4, sy,
                             fill=LOADED_TAG_COLOR, outline="")
            label = t.get("label") or ""
            if label:
                c.create_text(sx + 6, sy, anchor="w", fill=LOADED_TAG_COLOR,
                              text=label, font=("Consolas", 7))

    def _draw_rooms(self, c, world_plot, h0, h1, hy, py):
        """Fill the LIVE closed-room floor polygons (semi-transparent stipple) under
        the live walls, anchored in world coords + height-filtered."""
        state = self._active_state()
        if state is None:
            return
        for room in state.rooms_copy():
            if len(room) < 3:
                continue
            if not self._on_floor(sum(p[hy] for p in room) / len(room), py) \
                    and self.height_hide:
                continue
            flat = []
            for p in room:
                sx, sy = world_plot(p[h0], p[h1])
                flat.extend((sx, sy))
            c.create_polygon(*flat, fill=ROOM_FILL, outline="", stipple="gray25")

    def _draw_line(self, c, world_plot, h0, h1):
        """Draw the LINE-tool in-progress run: committed edges between dropped
        vertices, the vertices themselves, and a rubber-band from the last vertex to
        the player's CURRENT position so the next straight segment is previewed."""
        state = self._active_state()
        if state is None:
            return
        active, _n = state.line_state()
        if not active:
            return
        verts = state.line_vertices_copy()
        pts = [world_plot(v[h0], v[h1]) for v in verts]
        if len(pts) >= 2:
            flat = [coord for p in pts for coord in p]
            c.create_line(*flat, fill=LINE_COLOR, width=2, smooth=False)
        # rubber-band from the last dropped vertex to the player (screen centre).
        if pts:
            cx, cy, _r = self._radar_geom()
            lx, ly = pts[-1]
            c.create_line(lx, ly, cx, cy, fill=LINE_RUBBER, width=1, dash=(3, 3))
        for (sx, sy) in pts:
            c.create_oval(sx - 2, sy - 2, sx + 2, sy + 2,
                          fill=LINE_VERTEX, outline=LINE_COLOR)

    # -- importable background-map image (wiki map under the radar) ---------
    def _draw_bg_image(self, c, world_to_screen, cx, cy, radius, scale, rot_deg):
        """Composite the calibrated background image onto the radar disc.

        Anchored in WORLD space (cx/cz centre, cal['scale'] world-units per SOURCE
        pixel) so it rides the SAME pan/zoom/rotation as the dots: scale the source by
        (screen px-per-world * world-per-px), rotate to match the radar rotation plus
        the user's offset, paste onto a transparent radar-sized buffer, clip to the
        disc, and fade. The heavy resize+rotate is cached on (scale, angle); only the
        per-frame paste/mask/PhotoImage is redone."""
        if not _HAVE_PIL or self.bg_img is None or self._bg_src is None:
            return
        try:
            cal = self.bg_img
            pixel_scale = float(cal["scale"]) * scale      # screen px per source px
            if pixel_scale <= 1e-4:
                return
            # the radar rotates world-north CLOCKWISE by rot_deg (heading-up); PIL
            # rotate() is CCW so -rot_deg, plus the user's own CCW-positive offset.
            angle_ccw = float(cal["rot"]) - rot_deg
            timg = self._bg_transformed(pixel_scale, angle_ccw)
            if timg is None:
                return
            scx, scy = world_to_screen(float(cal["cx"]), float(cal["cz"]))
            D = max(2, int(round(radius * 2)))
            ox = int(round((scx - cx) + radius - timg.width / 2))
            oy = int(round((scy - cy) + radius - timg.height / 2))
            buf = Image.new("RGBA", (D, D), (0, 0, 0, 0))
            buf.paste(timg, (ox, oy), timg)
            # clip to the radar disc and apply opacity in one alpha pass.
            a = ImageChops.multiply(buf.getchannel("A"), self._bg_disc_mask(D))
            op = float(cal.get("opacity", BGIMG_DEFAULT_OPACITY))
            if op < 0.999:
                a = a.point(lambda v: int(v * op))
            buf.putalpha(a)
            self._bg_photo = ImageTk.PhotoImage(buf)
            img_id = c.create_image(cx, cy, image=self._bg_photo)
            c.tag_lower(img_id)         # push UNDER the rings + every other layer
        except Exception as ex:
            if self.debug:
                self._dbg(f"bg image draw failed: {ex}")

    def _bg_transformed(self, pixel_scale, angle_ccw):
        """Scaled+rotated RGBA copy of the working source, cached on (scale, angle)."""
        key = (round(pixel_scale, 4), round(angle_ccw, 1))
        if key == self._bg_tkey and self._bg_tcache is not None:
            return self._bg_tcache
        src = self._bg_src
        w = max(1, int(round(src.width * pixel_scale)))
        h = max(1, int(round(src.height * pixel_scale)))
        if w * h > 8_000_000:           # pathological zoom -> reuse last good raster
            return self._bg_tcache
        img = src.resize((w, h), Image.BILINEAR)
        if abs(angle_ccw) > 0.05:
            img = img.rotate(angle_ccw, resample=Image.BILINEAR, expand=True)
        self._bg_tkey = key
        self._bg_tcache = img
        return img

    def _bg_disc_mask(self, diameter):
        """Circular 'L' mask (255 inside, 0 outside) sized to the radar, cached."""
        if self._bg_mask_cache is not None and self._bg_mask_cache[0] == diameter:
            return self._bg_mask_cache[1]
        mask = Image.new("L", (diameter, diameter), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, diameter - 1, diameter - 1), fill=255)
        self._bg_mask_cache = (diameter, mask)
        return mask

    # -- IMG calibration panel + actions ------------------------------------
    def _draw_bg_panel(self, c, panel_y2):
        """Second-row panel: load an image, then rotate/scale/fade/position it.
        ``panel_y2`` is the bottom edge of the panel row (just above the toolbar)."""
        x = 8
        y2 = panel_y2
        y1 = y2 - 16
        if not _HAVE_PIL:
            c.create_text(x, (y1 + y2) / 2, anchor="w", fill="#ff8c8c",
                          text="IMG needs Pillow:  pip install pillow",
                          font=("Consolas", 8, "bold"))
            return
        if self.bg_img is None:
            defs = [("bgload", "LOAD IMAGE", "#1f5f3f")]
        else:
            defs = [
                ("bgcalib", "CALIBRATE…", "#3a3050"),    # opens the dedicated window
                ("bgrotl", "R-5", "#1f3f5f"), ("bgrotr", "R+5", "#1f3f5f"),
                ("bgrotl1", "R-1", "#1a3550"), ("bgrotr1", "R+1", "#1a3550"),
                ("bgszdn", "sz-", "#3f3f1f"), ("bgszup", "sz+", "#3f3f1f"),
                ("bgopdn", "fade-", "#1f3f3f"), ("bgopup", "fade+", "#1f3f3f"),
                ("bgcenter", "CENTER", "#1f5f5f"),
                ("bgsave", "SAVE", "#1f3f6f"),
                ("bgunload", "UNLOAD", "#5f2020"),
            ]
        for key, label, fill in defs:
            w_px = 10 + len(label) * 7
            x0, x1 = x, x + w_px
            c.create_rectangle(x0, y1, x1, y2, fill=fill, outline="#1faf1f")
            c.create_text((x0 + x1) / 2, (y1 + y2) / 2, fill="#e0ffe0",
                          text=label, font=("Consolas", 8, "bold"))
            self._buttons[key] = (x0, y1, x1, y2)
            x = x1 + 4
        if self.bg_img is not None:
            cal = self.bg_img
            rms = (f"  RMS={self._gcp_rms:.1f}w" if self._gcp_rms is not None else "")
            note = (f"sc={cal['scale']:.3f} rot={cal['rot']:.0f} "
                    f"fade={cal.get('opacity', BGIMG_DEFAULT_OPACITY):.2f}{rms}  "
                    f"drag=move wheel=scale")
            c.create_text(x + 4, (y1 + y2) / 2, anchor="w", fill="#88cc88",
                          text=note, font=("Consolas", 7))

    def _on_bg_button(self, key):
        actions = {
            "bgload": lambda: self._bg_load_dialog(),
            "bgcalib": lambda: self._open_calibration_window(),
            "bgrotl": lambda: self._bg_adjust(rot=-5.0),
            "bgrotr": lambda: self._bg_adjust(rot=+5.0),
            "bgrotl1": lambda: self._bg_adjust(rot=-1.0),
            "bgrotr1": lambda: self._bg_adjust(rot=+1.0),
            "bgszup": lambda: self._bg_adjust(scale_factor=1.05),
            "bgszdn": lambda: self._bg_adjust(scale_factor=1.0 / 1.05),
            "bgopup": lambda: self._bg_adjust(op=+0.1),
            "bgopdn": lambda: self._bg_adjust(op=-0.1),
            "bgcenter": lambda: self._bg_center_here(),
            "bgsave": lambda: self._bg_save(),
            "bgunload": lambda: self._bg_unload(),
        }
        act = actions.get(key)
        if act is not None:
            act()

    def _open_calibration_window(self):
        """Open (or focus) the dedicated GCP calibration window for the current
        image. A normal interactive Toplevel -- precise picking on the full source."""
        if not _HAVE_PIL or self._bg_src is None:
            self._last_save_msg = "load an image first"
            return
        win = getattr(self, "_calib_win", None)
        if win is not None and win.alive():
            win.focus()
            return
        self._calib_win = CalibrationWindow(self)
        self._last_save_msg = "calibration window opened"

    def _bg_load_dialog(self):
        if not _HAVE_PIL:
            self._last_save_msg = "IMG needs Pillow"
            return
        try:
            path = filedialog.askopenfilename(
                title="Import background map image",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                           ("All files", "*.*")])
        except Exception as ex:
            self._last_save_msg = f"open dialog failed: {ex}"
            return
        if not path:
            return
        try:
            img = Image.open(path).convert("RGBA")
        except Exception as ex:
            self._last_save_msg = f"image load failed: {ex}"
            return
        self._bg_set_src(img)
        # default calibration: centre on the player (or 0,0), sized so the image spans
        # ~2x the current range, no rotation. The user then drags/scales/rotates.
        st = self._active_state()
        pos = st.current_pos() if st is not None else None
        cx_w, cz_w = (pos[0], pos[2]) if pos else (0.0, 0.0)
        scale = max(50.0, self.range * 2.0) / max(1, self._bg_src.width)
        self.bg_img = {"path": path, "cx": float(cx_w), "cz": float(cz_w),
                       "scale": float(scale), "rot": 0.0,
                       "opacity": BGIMG_DEFAULT_OPACITY}
        self._bg_tkey = self._bg_tcache = None
        self._last_save_msg = f"loaded {Path(path).name}  (drag to position)"

    def _bg_set_src(self, pil_img):
        """Install a downscaled RGBA working copy (keeps transforms fast). cal['scale']
        is defined against THIS working width; reloads re-downscale to the same cap so
        the stored scale stays valid."""
        img = pil_img
        big = max(img.width, img.height)
        if big > BGIMG_WORK_MAX:
            f = BGIMG_WORK_MAX / big
            img = img.resize((max(1, int(img.width * f)),
                              max(1, int(img.height * f))), Image.BILINEAR)
        self._bg_src = img
        self._bg_tkey = self._bg_tcache = None

    def _bg_adjust(self, *, rot=0.0, scale_factor=1.0, op=0.0):
        if self.bg_img is None:
            return
        cal = self.bg_img
        if rot:
            cal["rot"] = (cal["rot"] + rot) % 360.0
        if scale_factor != 1.0:
            cal["scale"] = max(1e-4, cal["scale"] * scale_factor)
        if op:
            cal["opacity"] = min(1.0, max(0.05,
                                          cal.get("opacity", BGIMG_DEFAULT_OPACITY) + op))
        if rot or scale_factor != 1.0:
            self._bg_tkey = self._bg_tcache = None     # invalidate transform cache

    def _bg_center_here(self):
        st = self._active_state()
        pos = st.current_pos() if st is not None else None
        if self.bg_img is None or pos is None:
            self._last_save_msg = "center failed (no position)"
            return
        self.bg_img["cx"], self.bg_img["cz"] = float(pos[0]), float(pos[2])
        self._last_save_msg = "image centered on player"

    def _bg_save(self):
        st = self._active_state()
        if self.bg_img is None or st is None:
            self._last_save_msg = "nothing to save"
            return
        with st.lock:
            zid, zname = st.zone_id, st.zone_name
        try:
            path = bgimg_config_path(zid, zname)
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = dict(self.bg_img, zone_id=zid, zone_name=zname)
            # store the GCPs + last solve diagnostics ADDITIVELY so the calibration
            # is re-editable; rendering reads only cx/cz/scale/rot as before.
            if self._gcps:
                payload["gcps"] = [{"px": round(g["px"], 2), "py": round(g["py"], 2),
                                    "wx": round(g["wx"], 2), "wz": round(g["wz"], 2)}
                                   for g in self._gcps]
                payload["solve_rms"] = self._gcp_rms
            path.write_text(json.dumps(payload, indent=1), encoding="utf-8")
            self._last_save_msg = f"saved {path.name}"
        except Exception as ex:
            self._last_save_msg = f"bg save failed: {ex}"

    def _bg_unload(self):
        if self._calib_win is not None and self._calib_win.alive():
            self._calib_win.close()
        self._calib_win = None
        self.bg_img = None
        self._bg_src = self._bg_tkey = self._bg_tcache = self._bg_photo = None
        self._gcps = []; self._gcp_res = []; self._gcp_rms = None
        self._last_save_msg = "image unloaded"

    def _maybe_autoload_bg(self, state):
        """Auto-load a saved bg-image calibration ONCE per zone (like the trace map).
        Skips if an image is already loaded (don't stomp a manual import)."""
        if not _HAVE_PIL or self.bg_img is not None:
            return
        with state.lock:
            zid, zname = state.zone_id, state.zone_name
        if zid is None and zname is None:
            return
        key = id(state)
        if self._bgloaded.get(key) == (zid, zname):
            return
        self._bgloaded[key] = (zid, zname)
        self._bg_load_for_zone(state, manual=False)

    def _bg_load_for_zone(self, state, manual=False):
        with state.lock:
            zid, zname = state.zone_id, state.zone_name
        path = bgimg_config_path(zid, zname)
        if not path.exists():
            if manual:
                self._last_save_msg = "no saved image for this zone"
            return
        try:
            cal = json.loads(path.read_text(encoding="utf-8"))
            img = Image.open(cal["path"]).convert("RGBA")
        except Exception as ex:
            if manual:
                self._last_save_msg = f"bg load failed: {ex}"
            return
        self._bg_set_src(img)
        self.bg_img = {"path": cal["path"], "cx": float(cal.get("cx", 0.0)),
                       "cz": float(cal.get("cz", 0.0)),
                       "scale": float(cal.get("scale", 1.0)),
                       "rot": float(cal.get("rot", 0.0)),
                       "opacity": float(cal.get("opacity", BGIMG_DEFAULT_OPACITY))}
        # restore saved GCPs (re-editable); rendering already used the saved anchor.
        self._gcps = []
        self._gcp_res = []; self._gcp_rms = cal.get("solve_rms")
        for g in (cal.get("gcps") or []):
            try:
                self._gcps.append({"px": float(g["px"]), "py": float(g["py"]),
                                   "wx": float(g["wx"]), "wz": float(g["wz"])})
            except (KeyError, TypeError, ValueError):
                pass
        self._last_save_msg = f"loaded saved image for {zname or zid}"

    def _in_radar(self, x, y):
        cx, cy, radius = self._radar_geom()
        return (x - cx) ** 2 + (y - cy) ** 2 <= radius * radius

    # -- render-time position smoothing -------------------------------------
    # Exponential ease toward the latest server position. ALPHA is the per-frame
    # fraction of the remaining gap to close (at ~10 Hz redraw, 0.35 reaches the
    # target in ~6 frames / ~0.6 s -- shorter than it looks because a new packet
    # arrives every ~0.15 s and resets the target). Snaps (no ease) on a large
    # jump so teleports / zone re-centres don't slowly drift across the radar.
    _SMOOTH_ALPHA = 0.35
    _SNAP_DIST2 = 150.0 * 150.0    # world-units^2: jump bigger than this -> snap

    def _eased(self, eid, tx, tz):
        """Return an eased (x, z) for entity ``eid`` heading toward (tx, tz)."""
        prev = self._smooth_xz.get(eid)
        if prev is None:
            self._smooth_xz[eid] = (tx, tz)
            return tx, tz
        sx, sz = prev
        ddx, ddz = tx - sx, tz - sz
        if ddx * ddx + ddz * ddz > self._SNAP_DIST2:
            self._smooth_xz[eid] = (tx, tz)      # teleport -> snap
            return tx, tz
        a = self._SMOOTH_ALPHA
        sx += ddx * a
        sz += ddz * a
        self._smooth_xz[eid] = (sx, sz)
        return sx, sz

    # collapsible track-list groups, persisted. FRIENDLY (group/guild/pet) is split
    # out from PLAYERS (everyone else) so known friends read distinctly.
    _GROUPS = (("friendly", "FRIENDLY"), ("player", "PLAYERS"),
               ("npc", "NPCs"), ("object", "OBJECTS"))
    _GROUP_KEYS = ("friendly", "player", "npc", "object", "watch")

    def _load_group_state(self):
        try:
            d = json.loads(GROUP_STATE_PATH.read_text(encoding="utf-8"))
            return {k: bool(v) for k, v in d.items() if k in self._GROUP_KEYS}
        except Exception:
            return {}

    def _save_group_state(self):
        try:
            GROUP_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            GROUP_STATE_PATH.write_text(json.dumps(self._group_collapsed, indent=1),
                                        encoding="utf-8")
        except Exception:
            pass

    def _toggle_group(self, key):
        self._group_collapsed[key] = not self._group_collapsed.get(key, False)
        self._save_group_state()

    # -- per-category radar visibility (the eye toggle on each group header) -
    def _load_cat_hidden(self):
        try:
            d = json.loads(CAT_VIS_PATH.read_text(encoding="utf-8"))
            return {k for k in d if k in ("friendly", "player", "npc", "object")}
        except Exception:
            return set()

    def _save_cat_hidden(self):
        try:
            CAT_VIS_PATH.parent.mkdir(parents=True, exist_ok=True)
            CAT_VIS_PATH.write_text(json.dumps(sorted(self._cat_hidden), indent=1),
                                    encoding="utf-8")
        except Exception:
            pass

    def _toggle_cat_hidden(self, key):
        if key in self._cat_hidden:
            self._cat_hidden.discard(key)
        else:
            self._cat_hidden.add(key)
        self._save_cat_hidden()

    # -- fuzzy name search ---------------------------------------------------
    @staticmethod
    def _fuzzy_match(query, name):
        """True if ``query`` (already lowercased) matches ``name`` as a substring OR
        an in-order subsequence (so 'ogr' matches 'Ogre', 'grdog' matches 'guard
        dog'). Empty query matches everything; an entity with no name never matches a
        non-empty query."""
        if not query:
            return True
        if not name:
            return False
        n = name.lower()
        if query in n:
            return True
        it = iter(n)
        return all(ch in it for ch in query)

    _SEARCH_PLACEHOLDER = "search names…"

    def _ensure_search_box(self):
        """Create the persistent search Entry once (placed/repositioned in draw).
        Shows greyed placeholder text while empty + unfocused; forces focus on click
        (overrideredirect topmost windows don't always auto-focus an Entry)."""
        if self._search_entry is not None:
            return
        e = tk.Entry(self.root, font=("Consolas", 8), bg="#0b160b", fg="#cfe8cf",
                     insertbackground="#cfe8cf", highlightthickness=1,
                     highlightbackground="#1f6f4f", highlightcolor="#33cc88")
        e.bind("<KeyRelease>", lambda ev: self._on_search_key())
        e.bind("<Escape>", lambda ev: self._clear_search())
        e.bind("<Button-1>", lambda ev: e.focus_set())
        e.bind("<FocusIn>", lambda ev: self._search_focus(True))
        e.bind("<FocusOut>", lambda ev: self._search_focus(False))
        self._search_entry = e
        self._search_set_placeholder()

    def _search_set_placeholder(self):
        e = self._search_entry
        e.delete(0, "end")
        e.insert(0, self._SEARCH_PLACEHOLDER)
        e.config(fg="#5f7f5f")
        self._search_ph = True
        self._search_query = ""

    def _search_focus(self, focused):
        e = self._search_entry
        if e is None:
            return
        if focused and self._search_ph:               # entering -> clear placeholder
            e.delete(0, "end")
            e.config(fg="#cfe8cf")
            self._search_ph = False
        elif not focused and not e.get().strip():      # leaving empty -> restore hint
            self._search_set_placeholder()

    def _on_search_key(self):
        if self._search_entry is None or self._search_ph:
            self._search_query = ""
            return
        self._search_query = (self._search_entry.get() or "").strip().lower()

    def _clear_search(self):
        if self._search_entry is None:
            return
        self._search_entry.delete(0, "end")
        self._search_query = ""
        if self.root.focus_get() is not self._search_entry:
            self._search_set_placeholder()

    @staticmethod
    def _fmt_dur(secs):
        """Compact m:ss / h:mm:ss for a duration (secs >= 0)."""
        secs = int(max(0, secs))
        if secs >= 3600:
            return f"{secs // 3600}h{(secs % 3600) // 60:02d}m"
        return f"{secs // 60}m{secs % 60:02d}s"

    def _draw_eye(self, c, ex, ey, hidden, key):
        """Small clickable eye icon: open (visible on radar) or struck-through
        (hidden). Registers an ``eye_<key>`` hit box."""
        col = "#8fd6ff" if not hidden else "#566"
        c.create_oval(ex - 7, ey - 4, ex + 7, ey + 4, outline=col, width=1)
        if not hidden:
            c.create_oval(ex - 2, ey - 2, ex + 2, ey + 2, fill=col, outline="")
        else:
            c.create_line(ex - 7, ey + 4, ex + 7, ey - 4, fill="#b06060", width=1)
        self._buttons[f"eye_{key}"] = (ex - 8, ey - 7, ex + 8, ey + 7)

    def _draw_track_list(self, c, rows, self_id):
        w = c.winfo_width() or self.win_w
        h = c.winfo_height() or self.win_h
        x0 = w - self.list_w() + 8
        q = self._search_query
        # persistent fuzzy-search box across the top of the list column.
        self._ensure_search_box()
        sw = self.list_w() - 16
        place = (x0, sw)
        if place != self._search_place:
            self._search_entry.place(x=x0, y=2, width=sw, height=18)
            self._search_place = place
        y = 26                                       # list starts below the search box
        # bottom limit = top of the wrapped toolbar (minus an open panel row).
        top = self._toolbar_top if self._toolbar_top is not None else (h - 26)
        if self._alerts_panel or self._bg_panel:
            top -= self._TB_ROW_PITCH
        max_y = top - 6
        eye_x = w - 14                               # eye icon column (right edge)
        wl = self._watchlist()

        # --- WATCHED group (favorites + spawn timers) -------------------------
        if wl is not None:
            wrows = [r for r in wl.snapshot() if self._fuzzy_match(q, r["name"])]
            collapsed = self._group_collapsed.get("watch", False)
            arrow = "+" if collapsed else "-"
            hdr = f"[{arrow}] WATCHED ({len(wrows)})"
            c.create_text(x0, y, anchor="w", fill="#ffd23f",
                          text=hdr, font=("Consolas", 9, "bold"))
            self._buttons["grp_watch"] = (x0 - 2, y - 7, x0 + len(hdr) * 7, y + 7)
            y += 15
            if not collapsed:
                for r in wrows:
                    if y > max_y:
                        break
                    nm = r["name"][:16]
                    if r["up"]:
                        ups = self._fmt_dur(r["up_secs"]) if r["up_secs"] is not None else "?"
                        info, col = f"up {ups}", "#33ff66"
                    elif r["predict_secs"] is not None:
                        ps = r["predict_secs"]
                        if ps > 0:
                            info = f"~{self._fmt_dur(ps)} (n={r['n_samples']})"
                        else:
                            info = f"due (n={r['n_samples']})"
                        col = "#ffcc33"
                    else:
                        info, col = "down", "#888888"
                    c.create_text(x0 + 4, y, anchor="w", fill=col,
                                  text=f"★ {nm} {info}", font=("Consolas", 8))
                    # clickable row -> unwatch this name.
                    self._buttons[f"unwatch_{r['name']}"] = (x0, y - 6, x0 + self.list_w() - 16, y + 6)
                    y += 13
                if not wrows:
                    c.create_text(x0 + 4, y, anchor="w", fill="#888888",
                                  text="(WATCH button / click a row to add)",
                                  font=("Consolas", 7))
                    y += 13
            y += 3

        # --- type groups (Friendly / Players / NPCs / Objects) ----------------
        # Friendly = group/guild/pet players (display_category); search filters which
        # entities land in each bucket so the counts + list reflect the query.
        buckets = {"friendly": [], "player": [], "npc": [], "object": []}
        for row in rows:
            e = row[3]
            if e.id == self_id:
                continue
            if q and not self._fuzzy_match(q, e.name):
                continue
            buckets[display_category(e)].append(row)
        for key, title in self._GROUPS:
            grp = buckets[key]
            collapsed = self._group_collapsed.get(key, False)
            hidden = key in self._cat_hidden
            arrow = "+" if collapsed else "-"
            hdr = f"[{arrow}] {title} ({len(grp)})"
            # dim the header when the category is hidden from the radar (eye off).
            hcol = "#7a6a3a" if hidden else "#ffd23f"
            c.create_text(x0, y, anchor="w", fill=hcol,
                          text=hdr, font=("Consolas", 9, "bold"))
            # header click toggles list collapse; clamp its hit box short of the eye.
            self._buttons[f"grp_{key}"] = (x0 - 2, y - 7,
                                           min(x0 + len(hdr) * 7, eye_x - 12), y + 7)
            self._draw_eye(c, eye_x, y, hidden, key)   # eye toggles radar visibility
            y += 15
            if collapsed:
                continue
            for dist, dx, dz, e, _pdx, _pdz, dy in grp:
                if y > max_y:
                    break
                direction = self._compass(dx, dz)
                vmark = "^" if dy > 15 else ("v" if dy < -15 else " ")
                nm = (e.name or f"#{e.id}")[:15]
                gm = is_gm(e)
                col = GM_COLOR if gm else self._dot_color(e)
                tag = "GM " if gm else ""
                star = "★" if (wl is not None and e.name and wl.is_watched(e.name)) else " "
                c.create_text(x0 + 4, y, anchor="w", fill=col,
                              text=f"{star}{dist:5.0f} {direction:<2}{vmark} {tag}{nm}",
                              font=("Consolas", 8))
                # clicking a row toggles favorite on that NAME.
                if e.name:
                    et = "player" if classify_type(e) == "player" else "npc"
                    self._buttons[f"fav_{e.name}\t{et}"] = (x0, y - 6, x0 + self.list_w() - 16, y + 6)
                y += 13
            if not grp:
                c.create_text(x0 + 4, y, anchor="w", fill="#888888",
                              text="(none)", font=("Consolas", 8))
                y += 13

    @staticmethod
    def _compass(dx, dz):
        """dx=east, dz=north -> 8-point compass."""
        ang = math.degrees(math.atan2(dx, dz)) % 360   # 0=N, 90=E
        dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
        return dirs[int((ang + 22.5) // 45) % 8]

    # -- loop ---------------------------------------------------------------
    def tick(self):
        try:
            if self.visible or self.args.windowed:
                self.draw()
                self._update_topmost()
            self._autosave_tick()      # runs even when hidden -> never lose a scan
        except Exception as e:  # keep the overlay alive
            print("[draw error]", e)
        self.root.after(TICK_MS, self.tick)

    # -- periodic auto-save (don't lose a scan if the user forgets SAVE) -----
    _AUTOSAVE_SECONDS = 30.0

    def _autosave_tick(self):
        """Every ~30s, if the live trace/tags CHANGED since the last auto-save,
        write them to the per-zone _auto file. Bounds data loss to ~30s without the
        user ever clicking SAVE. Cheap: only writes on change."""
        state = self._active_state()
        if state is None:
            return
        now = time.time()
        last = getattr(self, "_last_autosave_t", 0.0)
        if now - last < self._AUTOSAVE_SECONDS:
            return
        self._last_autosave_t = now
        try:
            _, npts, nsegs, ntags, _zn = state.trace_state()
        except Exception:
            return
        sig = (npts, nsegs, ntags)
        if sig == getattr(self, "_last_autosave_sig", None) or sig == (0, 0, 0):
            return                                  # nothing new to save
        self._last_autosave_sig = sig
        try:
            path = state.save_trace(auto=True)      # per-zone _auto file
            if path and self.debug:
                self._dbg(f"autosave -> {path.name} ({nsegs}seg {npts}pt {ntags}tag)")
        except Exception as ex:
            print("[trace] autosave failed:", ex)

    def run(self):
        self.root.after(TICK_MS, self.tick)
        try:
            self.root.mainloop()
        finally:
            # clean-exit save: flush the live trace so closing the overlay never
            # loses an unsaved scan.
            try:
                st = self._active_state()
                if st is not None:
                    st.save_trace(auto=True)
            except Exception:
                pass


# --------------------------------------------------------------------------- #
#  main                                                                        #
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="M&M live map overlay (radar + track list)")
    ap.add_argument("--pid", type=int, default=None,
                    help="OPTIONAL hard filter to a single mnm.exe pid "
                         "(default: auto-detect + follow ALL mnm.exe instances; "
                         "note a stale pid will NOT reconnect across a restart)")
    ap.add_argument("--client", type=int, default=None,
                    help="pin the radar to one mnm.exe pid (multibox); default = follow foreground")
    ap.add_argument("--range", type=float, default=400.0, help="initial radar range in world units")
    ap.add_argument("--plane", choices=["auto", "xy", "xz", "yz"], default="auto",
                    help="horizontal plane axes (default auto-detect from player motion)")
    ap.add_argument("--show", action="store_true",
                    help="start visible (default: start hidden, press M to show)")
    ap.add_argument("--windowed", action="store_true",
                    help="plain debug window (no hotkey/topmost, always visible)")
    ap.add_argument("--debug", action="store_true",
                    help="log every M keydown (raw key, fg pid, monitored set, chat-focus, "
                         "action) plus connect/disconnect events")
    ap.add_argument("--no-smooth", action="store_true",
                    help="plot raw server positions (disable render-time easing)")
    ap.add_argument("--heading-up", action="store_true",
                    help="start in heading-up mode (default: north-up; press R to toggle)")
    ap.add_argument("--no-frida", action="store_true",
                    help="UI only (no game attach) -- for layout testing")
    args = ap.parse_args()

    # --no-frida: bare WorldState, no manager (layout testing only).
    if args.no_frida:
        overlay = Overlay(WorldState(), args, manager=None)
        overlay.run()
        return 0

    if not AGENT.exists():
        print(f"agent not found: {AGENT}", file=sys.stderr)
        return 1

    debug = bool(args.debug)

    def dbg(msg):
        if debug:
            print(f"[debug] {msg}")

    world = WorldManager(debug_log=(dbg if debug else None))

    # Connect/disconnect callbacks run on the manager poll thread. On (re)connect
    # we CLEAR the client's WorldState so stale entities from a dead session go.
    def on_connect(pid, session, script):
        world.clear(pid)
        mon = sorted(manager.monitored_pids)
        print(f"[connect] mnm.exe pid {pid} attached; monitoring {mon}")
        if debug:
            dbg(f"connect pid={pid} monitored={mon} (WorldState cleared)")

    def on_disconnect(pid):
        world.drop(pid)
        mon = sorted(manager.monitored_pids)
        print(f"[disconnect] mnm.exe pid {pid} gone; monitoring {mon}")
        if debug:
            dbg(f"disconnect pid={pid} monitored={mon}")

    manager = ClientManager(
        agent_source=AGENT.read_text(encoding="utf-8"),
        on_message=world.on_message,
        on_connect=on_connect,
        on_disconnect=on_disconnect,
        pin_pid=args.pid,           # optional hard filter; default None = all mnm
    )
    manager.start()

    pids = sorted(manager.monitored_pids)
    if pids:
        print(f"monitoring mnm.exe pid(s) {pids}; press M (in-game) to toggle the radar")
    else:
        print("no mnm.exe found yet; waiting for the game to start "
              "(auto-attaches). press M (in-game) to toggle once connected.")

    overlay = Overlay(world, args, manager=manager)

    kb = None
    if IS_WIN and not args.windowed:
        kb = KeyboardHook(on_m=overlay.on_m_pressed, extra={
            Overlay.DROP_KEY: overlay.on_drop_pressed,
            Overlay.UNDO_KEY: overlay.on_undo_pressed,
            Overlay.GCP_KEY: overlay.on_gcp_pressed,
        })
        kb.start()
        dbg(f"keyboard hook installed (WH_KEYBOARD_LL): M=toggle "
            f"{Overlay.DROP_KEY_NAME}=line-drop {Overlay.UNDO_KEY_NAME}=line-undo "
            f"{Overlay.GCP_KEY_NAME}=gcp-capture")

    try:
        overlay.run()
    except KeyboardInterrupt:
        pass
    finally:
        if kb:
            kb.stop()
        manager.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
