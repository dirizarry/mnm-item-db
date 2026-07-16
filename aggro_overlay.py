#!/usr/bin/env python3
"""
Real-time AGGRO overlay for "Monsters and Memories" (mnm.exe).

Shows which monsters currently have ME or one of MY PARTY on them -- i.e. "who has
aggro on us":
    * a monster hitting/swinging at ME            -> I have aggro
    * a monster hitting/swinging at a PARTY member -> we have aggro

DESIGN NOTE -- why combat-log, not target packets:
    The original build keyed on the per-entity target packet (ChangeTargetFromServer)
    + the IsInCombat position-sync flag. Live testing disproved that path: the mob
    actually attacking you NEVER appears in the target feed (it is edge-triggered, so
    a mob locked on you and swinging emits nothing; the target changes we receive are
    for mobs targeting OTHER players), and IsInCombat fired for only ~3% of mobs and
    missed the real attacker. The combat log is ground truth -- "a fire beetle bites
    YOU" unambiguously means that mob has aggro -- so the detector is built on it,
    exactly like the DPS meter. A mob that has hit/missed you (or a party member)
    within the grace window has aggro; it drops on death or after the grace window of
    silence (the reliable reset/leash/death proxy).

Data source: client_re/frida_aggro.js (read-only native hooks):
    combat   {text, channel}  Client.SendMessageToChat  (the combat log)
    identity {...}            spawn/UpdateName/IsMine/IsInMyParty/UpdateGuild
                              -> roster.IdentityTracker classifies attacker (enemy)
                                 and victim (self / party).
    death    {id, name}       Client.OnDeath            (drop a slain mob)

A monster DROPS OFF the list when:
    1. it dies (Client.OnDeath, matched by name)        immediate
    2. it has not hit/missed you/party for GRACE seconds (default 6) -- covers
       leash/reset/death/you-fled in one rule.

"First time I'm on top": the first hit/miss a mob lands on YOU specifically flags the
row (engine sets `newly_on_me`); the row highlights and an optional bell can fire.
By design this is "a mob is attacking me" = current aggro, which catches when you pull
threat; it cannot see that you're #2 on a hate list while the tank holds it.

Usage:
    python aggro_overlay.py                 # attach to live mnm.exe, show overlay
    python aggro_overlay.py --pid 71432     # hard-filter to one pid
    python aggro_overlay.py --client 71432  # multibox: pin overlay to one client
    python aggro_overlay.py --grace 6       # seconds of silence before a mob drops
    python aggro_overlay.py --bell          # ring the terminal bell on new aggro-on-me
    python aggro_overlay.py --console       # no overlay window; print the list to stdout
    python aggro_overlay.py --supervise     # watchdog: relaunch on crash/exit
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).parent
AGENT_PATH = ROOT / "client_re" / "frida_aggro.js"
PROCESS_NAME = "mnm.exe"

sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager, foreground_pid as _mgr_foreground_pid  # noqa: E402
from roster import IdentityTracker, YOU  # noqa: E402

# Reuse the DPS overlay's proven combat-line parser + window plumbing + palette.
from dps_overlay import (  # noqa: E402
    parse_line, channel_id, VICTIM_CHANNELS,
    _find_game_hwnd, _get_window_rect, _make_overlay_window, _set_topmost_no_activate,
    TRANSPARENT_KEY, COL_TITLE, COL_DIM, COL_ME, COL_GROUP, COL_TARGET,
)

UI_HZ = 8                  # overlay refresh rate
DEFAULT_IDLE_DIM = 3.0     # seconds of no attack before a row is greyed as "idle"
TOP_N = 16                 # max rows to render

# Removal policy (per design): a mob is removed ONLY on death or despawn -- NEVER on
# silence, because the client cannot know a mob's target, so "stopped hitting me" is
# not "lost aggro" (it may be mez'd / rooted / chasing). A quiet mob is kept and
# marked idle instead. See module docstring.


@dataclass
class Attacker:
    name: str
    first_ts: float
    last_ts: float
    on_me: bool = False           # most recent victim was the local player
    on_party: bool = False        # most recent victim was a party member / pet
    last_victim: str = ""         # display label of who it last hit
    hits: int = 0                 # hit/miss events observed against us
    newly_on_me: bool = False     # set once when it first lands on ME (alert edge)


class AggroEngine:
    """Derives the per-mob "has aggro on us" list from the combat log, for ONE client.

    Thread-safe: the frida thread calls ingest_*/note_*, the overlay thread calls
    snapshot(); an internal lock guards the shared state.
    """

    def __init__(self, idle_dim: float = DEFAULT_IDLE_DIM, on_new_aggro=None):
        self.lock = threading.RLock()
        self.identity = IdentityTracker()
        self.attackers: dict[str, Attacker] = {}   # keyed by mob NAME
        self.id2name: dict[int, str] = {}          # entity id -> name (for despawn)
        self.idle_dim = idle_dim
        self.on_new_aggro = on_new_aggro

    def reset(self):
        with self.lock:
            self.identity.reset()
            self.attackers.clear()
            self.id2name.clear()

    # -- feeds --------------------------------------------------------------
    def note_identity(self, payload: dict):
        with self.lock:
            self.identity.handle_identity_message(payload)
            eid, name = payload.get("id"), payload.get("name")
            if isinstance(eid, int) and name:
                self.id2name[eid] = name

    def _is_enemy(self, name: str | None) -> bool:
        """True if `name` is a monster (an attacker that can hold aggro on us)."""
        if not name or name in (YOU, "?"):
            return False
        tier = self.identity.classify(name)
        if tier == "unknown":
            # No live identity yet: M&M mobs read "a/an/the <thing>"; players don't.
            return name.lower().startswith(("a ", "an ", "the "))
        return tier == "enemy"

    def _victim_role(self, target: str | None):
        """Return ('me'|'party'|None, display_name) for a combat-line victim."""
        if not target or target == "?":
            return None, None
        if target in (YOU, "YOU", "you"):
            return "me", YOU
        tier = self.identity.classify(target)
        if tier in ("group", "pet"):
            return "party", target
        if tier == "self":
            return "me", YOU
        return None, None

    @staticmethod
    def _miss_victim(text: str) -> str | None:
        """Recover the victim from a named miss line ("X tries to bite <victim>, but
        ...!"). parse_line discards it; we need it for party-miss detection."""
        i = text.lower().find(", but ")
        if i < 0:
            return None
        toks = text[:i].split()
        return toks[-1] if toks else None

    def ingest_combat(self, text: str, channel, ts: float | None = None):
        """Parse one combat line; if a mob hit/missed us, record/refresh its aggro."""
        now = ts or time.time()
        ch = channel_id(channel)
        ev = parse_line(text, ch, now)
        if ev is None or ev.kind not in ("hit", "miss"):
            return
        with self.lock:
            if not self._is_enemy(ev.source):
                return
            # The channel authoritatively says "I am the victim" (covers hits AND
            # named misses, whose victim text parse_line drops). Otherwise use the
            # parsed target (hits carry it); for party misses recover the name.
            if ch in VICTIM_CHANNELS:
                role, whom = "me", YOU
            else:
                role, whom = self._victim_role(ev.target)
                if role is None and ev.kind == "miss":
                    role, whom = self._victim_role(self._miss_victim(text))
            if role is None:
                return
            a = self.attackers.get(ev.source)
            if a is None:
                a = Attacker(name=ev.source, first_ts=now, last_ts=now)
                self.attackers[ev.source] = a
            a.last_ts = now
            a.hits += 1
            a.last_victim = whom
            if role == "me":
                if not a.on_me:
                    a.newly_on_me = True
                    if self.on_new_aggro is not None:
                        try:
                            self.on_new_aggro(a)
                        except Exception:
                            pass
                a.on_me = True
                a.on_party = False
            else:  # party
                a.on_party = True
                a.on_me = False

    def note_death(self, mob_id=None, name=None, ts=None):
        """A mob died -> remove it (reliable). Matched by name (OnDeath gives both)."""
        with self.lock:
            if isinstance(mob_id, int):
                self.id2name.pop(mob_id, None)
            if name:
                self.attackers.pop(name, None)

    def note_despawn(self, mob_id=None, ts=None):
        """A mob left view/range -> remove it (reliable). id -> name via id2name."""
        if not isinstance(mob_id, int):
            return
        with self.lock:
            name = self.id2name.pop(mob_id, None)
            if name:
                self.attackers.pop(name, None)

    # -- render -------------------------------------------------------------
    def snapshot(self, now: float | None = None) -> list[dict]:
        """All tracked attackers. NEVER removes on silence -- only death/despawn do
        (handled in note_death/note_despawn). Quiet mobs are returned flagged `idle`."""
        if now is None:
            now = time.time()
        rows = []
        with self.lock:
            for a in self.attackers.values():
                idle = now - a.last_ts
                rows.append({
                    "name": a.name,
                    "on_me": a.on_me,
                    "on_party": a.on_party,
                    "whom": a.last_victim or ("YOU" if a.on_me else "—"),
                    "secs": now - a.first_ts,
                    "idle": idle,
                    "is_idle": idle > self.idle_dim,
                    "hits": a.hits,
                    "fresh": a.newly_on_me,
                })
                a.newly_on_me = False
        # Active (recently hitting) first, on-me before on-party, then most-recent.
        rows.sort(key=lambda r: (r["is_idle"], 0 if r["on_me"] else 1, r["idle"]))
        return rows


# ---------------------------------------------------------------------------
# Frida feed (multi-client, auto-reconnect) -- mirrors dps_overlay.FridaFeed.
# ---------------------------------------------------------------------------
class FridaFeed:
    def __init__(self, pin_pid=None, pinned_client=None, idle_dim=DEFAULT_IDLE_DIM, bell=False):
        self.pin_pid = pin_pid
        self.pinned_client = pinned_client
        self.idle_dim = idle_dim
        self.bell = bell
        self.lock = threading.Lock()
        self.engines: dict[int, AggroEngine] = {}
        self.status = "starting"
        self.event_count = 0
        self.manager: ClientManager | None = None

    def _new_engine(self, pid: int) -> AggroEngine:
        def on_new(att, _pid=pid):
            if self.bell:
                try:
                    sys.stdout.write("\a"); sys.stdout.flush()
                except Exception:
                    pass
        return AggroEngine(idle_dim=self.idle_dim, on_new_aggro=on_new)

    def engine_for(self, pid: int) -> AggroEngine:
        with self.lock:
            eng = self.engines.get(pid)
            if eng is None:
                eng = self._new_engine(pid)
                self.engines[pid] = eng
            return eng

    def active_pid(self):
        if self.manager is None:
            return None
        if self.pinned_client is not None:
            return self.pinned_client if self.manager.is_ours(self.pinned_client) else None
        return self.manager.primary()

    def active_engine(self):
        pid = self.active_pid()
        return self.engine_for(pid) if pid is not None else None

    def _on_message(self, pid, message, data):
        if message.get("type") != "send":
            if message.get("type") == "error":
                print(f"[frida:{pid}:error] {message.get('description', message)}")
                self.status = "error"
            return
        p = message["payload"]
        t = p.get("type")
        eng = self.engine_for(pid)
        if t == "combat":
            self.event_count += 1
            eng.ingest_combat(p.get("text", ""), p.get("channel"), p.get("ts"))
        elif t == "identity":
            eng.note_identity(p)
        elif t == "death":
            eng.note_death(p.get("id"), p.get("name"), p.get("ts"))
        elif t == "despawn":
            eng.note_despawn(p.get("id"), p.get("ts"))
        elif t == "log":
            lvl = p.get("level", "info")
            print(f"[frida:{pid}:{lvl}] {p.get('message','')}")
            if lvl == "info" and "Hooked aggro" in p.get("message", ""):
                self.status = "hooked"
            elif lvl == "error":
                self.status = "error"

    def _on_connect(self, pid, session, script):
        with self.lock:
            self.engines[pid] = self._new_engine(pid)
        self.status = "attached"
        mon = sorted(self.manager.monitored_pids) if self.manager else [pid]
        print(f"[connect] mnm.exe pid {pid} attached; monitoring {mon} (aggro engine reset)")

    def _on_disconnect(self, pid):
        with self.lock:
            self.engines.pop(pid, None)
        mon = sorted(self.manager.monitored_pids) if self.manager else []
        print(f"[disconnect] mnm.exe pid {pid} gone; monitoring {mon}")

    def start(self) -> bool:
        try:
            self.manager = ClientManager(
                agent_source=AGENT_PATH.read_text(encoding="utf-8"),
                on_message=self._on_message,
                on_connect=self._on_connect,
                on_disconnect=self._on_disconnect,
                pin_pid=self.pin_pid,
            )
            self.manager.start()
        except Exception as e:
            print(f"ERROR starting client manager: {e}")
            self.status = "error"
            return False
        pids = sorted(self.manager.monitored_pids)
        if pids:
            print(f"monitoring mnm.exe pid(s) {pids}")
        else:
            self.status = "waiting"
            print("no mnm.exe found yet; waiting for the game to start (auto-attaches).")
        return True

    def stop(self):
        if self.manager is not None:
            self.manager.shutdown()


# ---------------------------------------------------------------------------
# Overlay (tkinter; transparent + topmost + draggable). Mirrors dps_overlay.
# ---------------------------------------------------------------------------
class Overlay:
    def __init__(self, feed: FridaFeed):
        import tkinter as tk
        self.tk = tk
        self.feed = feed
        self.game_hwnd = None
        self._anchored_pid = None
        self.width = 300
        self.height = 360

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT_KEY)
        except tk.TclError:
            pass
        self.root.attributes("-alpha", 0.92)
        self.root.config(bg=TRANSPARENT_KEY)
        self.root.geometry(f"{self.width}x{self.height}+40+40")

        self.canvas = tk.Canvas(self.root, width=self.width, height=self.height,
                                bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self._style_applied = False
        self._poll_pos_counter = 0
        self._is_topmost = True
        self._drag = None
        self.anchor_dx = 12
        self.anchor_dy = 48
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

    def _apply_overlay_style(self):
        try:
            import ctypes
            user32 = ctypes.windll.user32
            top = self.root.winfo_id()
            parent = user32.GetParent(top)
            while parent:
                top = parent
                parent = user32.GetParent(top)
            _make_overlay_window(top)
            self._overlay_hwnd = top
            self._style_applied = True
        except Exception as e:
            print(f"[overlay] window style setup failed: {e}")

    def _on_press(self, e):
        self._drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y())

    def _on_drag(self, e):
        if not self._drag:
            return
        sx, sy, x0, y0 = self._drag
        nx, ny = x0 + (e.x_root - sx), y0 + (e.y_root - sy)
        self.root.geometry(f"{self.width}x{self.height}+{nx}+{ny}")
        if self.game_hwnd:
            try:
                l, t, r, b = _get_window_rect(self.game_hwnd)
                self.anchor_dx, self.anchor_dy = nx - l, ny - t
            except Exception:
                pass

    def _on_release(self, e):
        self._drag = None

    def _render_pid(self):
        return self.feed.active_pid()

    def _reposition(self):
        pid = self._render_pid()
        if pid is None:
            return
        if pid != self._anchored_pid:
            self.game_hwnd = None
            self._anchored_pid = pid
        if self.game_hwnd is None:
            self.game_hwnd = _find_game_hwnd(pid)
        if self._drag is not None:
            return
        if self.game_hwnd:
            try:
                l, t, r, b = _get_window_rect(self.game_hwnd)
                if r > l and b > t:
                    self.root.geometry(
                        f"{self.width}x{self.height}+{l + self.anchor_dx}+{t + self.anchor_dy}")
            except Exception:
                self.game_hwnd = None

    def _draw(self):
        c = self.canvas
        c.delete("all")
        now = time.time()

        c.create_rectangle(0, 0, self.width, 22, fill="#2a1616", outline="")
        c.create_text(self.width - 6, 12, anchor="e", fill=COL_DIM,
                      font=("Consolas", 8), text="drag")

        pid = self._render_pid()
        pid_txt = f" pid{pid}" if pid is not None else ""
        status = f"[{self.feed.status}{pid_txt}]"
        eng = self.feed.active_engine()

        if eng is None:
            c.create_text(8, 6, anchor="nw", fill=COL_TITLE, font=("Consolas", 11, "bold"),
                          text=f"AGGRO  {status}")
            c.create_text(8, 48, anchor="nw", fill=COL_DIM, font=("Consolas", 10),
                          text="reconnecting... no mnm.exe connected")
            return

        rows = eng.snapshot(now=now)
        n_me = sum(1 for r in rows if r["on_me"])
        c.create_text(8, 6, anchor="nw", fill=COL_TITLE, font=("Consolas", 11, "bold"),
                      text=f"AGGRO  {len(rows)} ({n_me} on you)  {status}")
        c.create_text(8, 26, anchor="nw", fill=COL_DIM, font=("Consolas", 9),
                      text=f"{'monster':<18}{'on':>9}{'t':>5}")

        y = 42
        if not rows:
            c.create_text(8, 48, anchor="nw", fill=COL_DIM, font=("Consolas", 10),
                          text="no monsters aggroed on you")
            return
        for r in rows[:TOP_N]:
            # Idle rows (gone quiet, but NOT removed -- could be mez'd/chasing/reset)
            # are greyed. Active rows colour by who they're on.
            if r["is_idle"]:
                col = COL_DIM
            elif r["on_me"]:
                col = COL_TARGET if r["fresh"] else COL_ME
            elif r["on_party"]:
                col = COL_GROUP
            else:
                col = COL_DIM
            name = r["name"]
            if len(name) > 17:
                name = name[:16] + "…"
            whom = "YOU" if r["on_me"] else (r["whom"] or "—")
            if len(whom) > 8:
                whom = whom[:7] + "…"
            # "!" new on me; "z" idle (quiet, kept until death/despawn); else active.
            marker = "!" if r["fresh"] else ("z" if r["is_idle"] else " ")
            # Active rows show seconds on the list; idle rows show idle seconds.
            tcol = f"{r['idle']:>3.0f}i" if r["is_idle"] else f"{r['secs']:>4.0f}s"
            line = f"{marker}{name:<17}{whom:>9}{tcol:>5}"
            c.create_text(8, y, anchor="nw", fill=col, font=("Consolas", 10), text=line)
            y += 18
            if y > self.height - 24:
                break

    def _tick(self):
        try:
            if not self._style_applied:
                self._apply_overlay_style()
            self._poll_pos_counter += 1
            if self._poll_pos_counter % max(1, UI_HZ * 2) == 1:
                self._reposition()
            self._update_topmost()
            self._draw()
        except Exception as e:
            try:
                print(f"[overlay] tick error (continuing): {e}")
            except Exception:
                pass
        finally:
            try:
                self.root.after(int(1000 / UI_HZ), self._tick)
            except Exception:
                pass

    def _update_topmost(self):
        try:
            import ctypes
            user32 = ctypes.windll.user32
            fg_pid = _mgr_foreground_pid()
            fg_hwnd = user32.GetForegroundWindow()
            monitored = set()
            mgr = getattr(self.feed, "manager", None)
            if mgr is not None:
                monitored = mgr.monitored_pids or set()
            try:
                own = user32.GetAncestor(self.root.winfo_id(), 2)
            except Exception:
                own = None
            if mgr is None:
                over_game = True
            else:
                over_game = (fg_pid in monitored) or (own is not None and fg_hwnd == own)
            hwnd = own or self.root.winfo_id()
            if over_game and not self._is_topmost:
                self.root.attributes("-topmost", True)
                _set_topmost_no_activate(hwnd, True)
                self._is_topmost = True
            elif not over_game and self._is_topmost:
                self.root.attributes("-topmost", False)
                _set_topmost_no_activate(hwnd, False)
                self._is_topmost = False
        except Exception:
            pass

    def run(self):
        self._reposition()
        self.root.after(200, self._tick)
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            pass


# ---------------------------------------------------------------------------
# Console mode (no window) -- useful for headless verification.
# ---------------------------------------------------------------------------
def run_console(feed: FridaFeed):
    print("Aggro console mode. Ctrl-C to stop.")
    last_sig = None
    try:
        while True:
            time.sleep(0.5)
            eng = feed.active_engine()
            if eng is None:
                continue
            rows = eng.snapshot()
            sig = tuple((r["name"], r["on_me"]) for r in rows)
            if sig == last_sig:
                continue
            last_sig = sig
            if not rows:
                print("[aggro] (clear)")
                continue
            parts = []
            for r in rows:
                tgt = "YOU" if r["on_me"] else r["whom"]
                tag = f"{r['name']}→{tgt}"
                tag += f"(idle {r['idle']:.0f}s)" if r["is_idle"] else f"({r['secs']:.0f}s)"
                parts.append(tag)
            print(f"[aggro {len(rows)}] " + ", ".join(parts))
    except KeyboardInterrupt:
        print("\nstopped.")


# ---------------------------------------------------------------------------
def _supervise() -> int:
    import subprocess
    child_args = [a for a in sys.argv[1:] if a != "--supervise"]
    cmd = [sys.executable, "-u", str(Path(__file__).resolve())] + child_args
    backoff = 2.0
    print("[supervisor] aggro overlay watchdog active; relaunches on exit. Ctrl-C to stop.")
    try:
        while True:
            t0 = time.time()
            try:
                rc = subprocess.call(cmd)
            except Exception as e:
                rc = -1
                print(f"[supervisor] launch error: {e}")
            ran = time.time() - t0
            backoff = 2.0 if ran > 30 else min(backoff * 2, 30.0)
            print(f"[supervisor] overlay exited (rc={rc}) after {ran:.0f}s; restarting in {backoff:.0f}s")
            time.sleep(backoff)
    except KeyboardInterrupt:
        print("\n[supervisor] stopped by user.")
        return 0


def main():
    ap = argparse.ArgumentParser(description="Real-time aggro overlay for Monsters and Memories")
    ap.add_argument("--pid", type=int, help="hard filter to a single mnm.exe pid")
    ap.add_argument("--client", type=int, help="pin overlay to one mnm.exe pid (multibox)")
    ap.add_argument("--idle-dim", type=float, default=DEFAULT_IDLE_DIM, dest="idle_dim",
                    help=f"seconds of no attack before a mob is greyed as idle (still kept; "
                         f"default {DEFAULT_IDLE_DIM:.0f}). Mobs are only REMOVED on death/despawn.")
    ap.add_argument("--bell", action="store_true", help="ring the terminal bell when a mob first hits YOU")
    ap.add_argument("--console", action="store_true", help="no overlay window; print the list to stdout")
    ap.add_argument("--supervise", action="store_true", help="watchdog: relaunch on crash/exit")
    args = ap.parse_args()

    if args.supervise:
        return _supervise()

    feed = FridaFeed(pin_pid=args.pid, pinned_client=args.client, idle_dim=args.idle_dim, bell=args.bell)
    if not feed.start():
        print("Could not start frida feed.")
        return 1

    try:
        if args.console:
            run_console(feed)
        else:
            print("Aggro overlay starting (transparent, topmost, draggable via the title bar). "
                  "Auto-attaches/reconnects to mnm.exe. Close with Ctrl-C here.")
            Overlay(feed).run()
    finally:
        feed.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
