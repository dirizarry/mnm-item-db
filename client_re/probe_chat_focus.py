#!/usr/bin/env python3
"""Diagnostic: find the byte that flips when the in-game chat input is focused.

map_overlay.py gates the M-key radar toggle on chatInputFocused() so 'm' types
normally while chatting. That RPC reads a chat-mode byte at
    *(*(GameAssembly.dll + 0x56484C8) + 0xb8) + 0x30
If that byte does NOT actually track chat focus, M gets swallowed even while you
type -- which is the bug we're chasing.

This attaches READ-ONLY to mnm.exe and dumps the controller object's first ~0x80
bytes every 250 ms, printing a line ONLY when the bytes change. Open/close the
in-game chat box and watch which offset flips 0<->1 (or any small value): that is
the real chat-focus field. Paste the output back and we wire it in.

Usage:
    python client_re/probe_chat_focus.py
    # then in-game: press Enter to OPEN chat (note the change), type a few keys,
    # press Enter/Escape to CLOSE chat (note it flip back). Ctrl+C to stop.
"""
import sys
import time

import frida

MODULE = "GameAssembly.dll"
CLIENT_STATIC_GLOBAL = 0x56484C8     # Ghidra DAT_1856484c8
CTRL_OFF = 0xB8                      # *(static)+0xb8 -> chat/UI controller object
DUMP_LEN = 0x80                      # bytes of the controller to watch

JS = r"""
const MODULE = "%s";
const G = %d, CTRL_OFF = %d, N = %d;
function snap() {
    const m = Process.findModuleByName(MODULE);
    if (!m) return {err: "no module"};
    try {
        const p1 = m.base.add(G).readPointer();
        if (p1.isNull()) return {err: "static null"};
        const p2 = p1.add(CTRL_OFF).readPointer();
        if (p2.isNull()) return {err: "controller null"};
        const bytes = [];
        for (let i = 0; i < N; i++) bytes.push(p2.add(i).readU8());
        return {ptr: p2.toString(), bytes: bytes};
    } catch (e) { return {err: "THREW: " + e.message }; }
}
rpc.exports = { snap: snap };
""" % (MODULE, CLIENT_STATIC_GLOBAL, CTRL_OFF, DUMP_LEN)


def fmt(bytes_):
    return " ".join(f"{b:02x}" for b in bytes_)


def diff(prev, cur):
    """Offsets whose byte changed, as 'off:old->new' strings."""
    out = []
    for i, (a, b) in enumerate(zip(prev, cur)):
        if a != b:
            out.append(f"+0x{i:02x}:{a}->{b}")
    return out


def main():
    try:
        session = frida.attach("mnm.exe")
    except Exception as e:
        print("attach failed (is mnm.exe running?):", e, file=sys.stderr)
        return 2
    script = session.create_script(JS)
    script.load()
    prev = None
    print("watching chat controller bytes; open/close in-game chat now "
          "(Ctrl+C to stop)\n")
    try:
        while True:
            r = script.exports_sync.snap()
            if "err" in r:
                print("ERR:", r["err"])
                time.sleep(0.5)
                continue
            cur = r["bytes"]
            if prev is None:
                print(f"[baseline] ctrl={r['ptr']}")
                print(f"           {fmt(cur)}")
            elif cur != prev:
                ts = time.strftime("%H:%M:%S")
                print(f"[{ts}] CHANGED {', '.join(diff(prev, cur))}")
            prev = cur
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        session.detach()
    return 0


if __name__ == "__main__":
    sys.exit(main())
