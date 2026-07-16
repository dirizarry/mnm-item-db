#!/usr/bin/env python3
"""Shared client-connection layer for the Monsters and Memories RE toolset.

``ClientManager`` is a reusable, auto-detecting / auto-reconnecting frida
attachment manager for the game process ``mnm.exe``. It exists so that every
overlay / capture tool keeps working across game restarts (the pid CHANGES on
every restart -- nothing here is ever pid-pinned) and across multi-boxing (N
instances of ``mnm.exe`` running at once).

Design
------
* Discovery uses ``frida.get_local_device().enumerate_processes()`` and matches
  ``name == 'mnm.exe'`` case-insensitively. The launcher (``mnm_launcher.exe``)
  hosts no GameAssembly.dll and is NEVER matched.
* For each discovered client we attach a frida session, create a script from the
  caller-supplied agent source, load it, and register ``session.on('detached')``
  so a dying / restarting game is noticed immediately.
* A background poll loop (~2s) attaches newly-appeared clients and drops
  dead/detached ones, firing ``on_connect(pid, session, script)`` /
  ``on_disconnect(pid)`` callbacks. This loop IS the reconnect: when the game
  restarts the old session detaches and a new ``mnm.exe`` appears with a new pid,
  which the next poll attaches.

The manager is deliberately UI-agnostic: callbacks marshal onto whatever thread
the caller needs. All callbacks are invoked from the poll thread, so callers
that touch a GUI should bounce work onto their UI thread.

Typical use::

    mgr = ClientManager(
        agent_source=Path("frida_map.js").read_text(),
        on_message=handle_message,            # (pid, message, data)
        on_connect=lambda pid, s, sc: ...,    # (re)bind state for this pid
        on_disconnect=lambda pid: ...,        # tear down state for this pid
    )
    mgr.start()
    ...
    mgr.shutdown()
"""
from __future__ import annotations

import sys
import threading
import time
from typing import Callable, Optional

import frida

PROCESS_NAME = "mnm.exe"
LAUNCHER_NAME = "mnm_launcher.exe"   # explicitly excluded -- hosts no GameAssembly.dll
DEFAULT_POLL_SECONDS = 2.0

# Optional type aliases for the callbacks (documentation only).
MessageCallback = Callable[[int, dict, Optional[bytes]], None]
ConnectCallback = Callable[[int, "frida.core.Session", "frida.core.Script"], None]
DisconnectCallback = Callable[[int], None]


# --------------------------------------------------------------------------- #
#  Win32 foreground-window helper (used by primary())                          #
# --------------------------------------------------------------------------- #
_IS_WIN = sys.platform.startswith("win")
if _IS_WIN:
    import ctypes
    from ctypes import wintypes


def foreground_pid() -> Optional[int]:
    """pid that owns the current foreground window, or None (non-Windows -> None)."""
    if not _IS_WIN:
        return None
    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    wpid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
    return wpid.value or None


# --------------------------------------------------------------------------- #
#  Per-client connection record                                               #
# --------------------------------------------------------------------------- #
class Client:
    """A single attached mnm.exe: its pid, frida session and loaded script."""

    __slots__ = ("pid", "session", "script", "alive")

    def __init__(self, pid: int, session: "frida.core.Session",
                 script: "frida.core.Script"):
        self.pid = pid
        self.session = session
        self.script = script
        self.alive = True


# --------------------------------------------------------------------------- #
#  ClientManager                                                               #
# --------------------------------------------------------------------------- #
class ClientManager:
    """Discovers, attaches, and auto-reconnects to all mnm.exe instances.

    Parameters
    ----------
    agent_source:
        The JS agent text to inject into every client (caller-supplied).
    on_message:
        ``(pid, message, data)`` -- called for every frida script message. The
        pid lets multi-client consumers route messages to per-pid state.
    on_connect:
        ``(pid, session, script)`` -- called right after a client's script is
        loaded (covers both first connect and reconnect after a restart).
    on_disconnect:
        ``(pid)`` -- called when a client's session detaches / dies.
    pin_pid:
        If given, ONLY this pid is ever attached (a hard filter). Default None =
        manage all mnm.exe instances. Note this is an optional filter, NOT a
        pinned-once-at-startup pid: if that exact pid restarts with a new pid it
        will not auto-reconnect (by design -- use None for that).
    poll_seconds:
        Discovery / reconnect poll interval.
    """

    def __init__(
        self,
        agent_source: str,
        *,
        on_message: Optional[MessageCallback] = None,
        on_connect: Optional[ConnectCallback] = None,
        on_disconnect: Optional[DisconnectCallback] = None,
        pin_pid: Optional[int] = None,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
    ):
        self.agent_source = agent_source
        self.on_message = on_message
        self.on_connect = on_connect
        self.on_disconnect = on_disconnect
        self.pin_pid = pin_pid
        self.poll_seconds = poll_seconds

        self._device = frida.get_local_device()
        self._clients: dict[int, Client] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        # pids whose 'detached' fired since the last poll -- reaped next loop.
        self._detached: set[int] = set()

    # -- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        """Begin the background discover/reconnect loop (one immediate sweep)."""
        if self._thread is not None:
            return
        self._poll_once()                 # attach whatever is already running
        self._thread = threading.Thread(target=self._run, name="mnm-clientmgr",
                                        daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(self.poll_seconds)
            if self._stop.is_set():
                break
            try:
                self._poll_once()
            except Exception as e:        # never let the loop die
                print(f"[clientmgr] poll error: {e}", file=sys.stderr)

    def shutdown(self) -> None:
        """Stop polling and cleanly detach every managed client."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.poll_seconds + 1.0)
            self._thread = None
        with self._lock:
            pids = list(self._clients.keys())
        for pid in pids:
            self._drop(pid, notify=False)

    # -- discovery / reconnect ---------------------------------------------
    def discover_pids(self) -> set[int]:
        """Return the set of live mnm.exe pids (never the launcher)."""
        found: set[int] = set()
        try:
            for p in self._device.enumerate_processes():
                name = (p.name or "").lower()
                if name == LAUNCHER_NAME:        # explicit exclude
                    continue
                if name == PROCESS_NAME.lower():
                    if self.pin_pid is not None and p.pid != self.pin_pid:
                        continue
                    found.add(p.pid)
        except Exception as e:
            print(f"[clientmgr] enumerate_processes failed: {e}", file=sys.stderr)
        return found

    def _poll_once(self) -> None:
        """One discovery sweep: reap dead/detached, attach newcomers."""
        # 1. reap sessions that fired 'detached' since last poll.
        with self._lock:
            detached = list(self._detached)
            self._detached.clear()
        for pid in detached:
            self._drop(pid, notify=True)

        live = self.discover_pids()

        # 2. drop clients whose process is gone (covers crashes that didn't
        #    fire 'detached' before we polled).
        with self._lock:
            known = set(self._clients.keys())
        for pid in known - live:
            self._drop(pid, notify=True)

        # 3. attach newcomers.
        for pid in live - known:
            self._attach(pid)

    def _attach(self, pid: int) -> None:
        """Attach + load the agent on a single newly-appeared client."""
        with self._lock:
            if pid in self._clients:
                return
        try:
            session = self._device.attach(pid)

            def _on_detached(reason, *_, _pid=pid):
                # Runs on a frida thread; just flag for the poll loop to reap.
                with self._lock:
                    self._detached.add(_pid)

            session.on("detached", _on_detached)

            script = session.create_script(self.agent_source)

            if self.on_message is not None:
                def _on_msg(message, data, _pid=pid):
                    try:
                        self.on_message(_pid, message, data)
                    except Exception as e:
                        print(f"[clientmgr] on_message error (pid {_pid}): {e}",
                              file=sys.stderr)
                script.on("message", _on_msg)

            script.load()
        except Exception as e:
            # Common when the game is still loading or briefly racing a restart;
            # the next poll retries.
            print(f"[clientmgr] attach failed for pid {pid} (will retry): {e}",
                  file=sys.stderr)
            return

        with self._lock:
            self._clients[pid] = Client(pid, session, script)

        if self.on_connect is not None:
            try:
                self.on_connect(pid, session, script)
            except Exception as e:
                print(f"[clientmgr] on_connect error (pid {pid}): {e}",
                      file=sys.stderr)

    def _drop(self, pid: int, *, notify: bool) -> None:
        """Tear down a single client and (optionally) fire on_disconnect."""
        with self._lock:
            client = self._clients.pop(pid, None)
        if client is None:
            return
        client.alive = False
        try:
            client.script.unload()
        except Exception:
            pass
        try:
            client.session.detach()
        except Exception:
            pass
        if notify and self.on_disconnect is not None:
            try:
                self.on_disconnect(pid)
            except Exception as e:
                print(f"[clientmgr] on_disconnect error (pid {pid}): {e}",
                      file=sys.stderr)

    # -- queries ------------------------------------------------------------
    @property
    def monitored_pids(self) -> set[int]:
        """Live set of currently-attached mnm.exe pids."""
        with self._lock:
            return set(self._clients.keys())

    def is_ours(self, pid: Optional[int]) -> bool:
        """True if pid is one of the mnm.exe clients we currently manage."""
        if pid is None:
            return False
        with self._lock:
            return pid in self._clients

    def get_script(self, pid: int) -> Optional["frida.core.Script"]:
        """Loaded frida script for a pid, or None if not attached."""
        with self._lock:
            client = self._clients.get(pid)
            return client.script if client else None

    def get_session(self, pid: int) -> Optional["frida.core.Session"]:
        with self._lock:
            client = self._clients.get(pid)
            return client.session if client else None

    def primary(self) -> Optional[int]:
        """The pid the user is 'looking at'.

        The foreground window's pid if it is one of ours, otherwise the single /
        first managed client (sorted for determinism). None if no clients.
        """
        with self._lock:
            if not self._clients:
                return None
            fg = foreground_pid()
            if fg in self._clients:
                return fg
            return sorted(self._clients.keys())[0]


__all__ = [
    "ClientManager",
    "Client",
    "foreground_pid",
    "PROCESS_NAME",
    "LAUNCHER_NAME",
]
