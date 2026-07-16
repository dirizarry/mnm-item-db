#!/usr/bin/env python3
"""List GameAssembly.dll exports to find hookable functions."""

import sys
from pathlib import Path

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed. Run: pip install frida frida-tools")
    sys.exit(1)

SCRIPT_PATH = Path(__file__).parent / "client_re" / "frida_list_exports.js"

def main():
    device = frida.get_local_device()

    # Find mnm.exe (prefer main game over launcher)
    pid = None
    launcher_pid = None
    for proc in device.enumerate_processes():
        if proc.name.lower() == "mnm.exe":
            pid = proc.pid
            print(f"Found {proc.name} (PID {pid})")
            break
        elif "mnm" in proc.name.lower() and not launcher_pid:
            launcher_pid = proc.pid

    if not pid and launcher_pid:
        # Fall back to launcher if game not found
        pid = launcher_pid
        print(f"Found mnm_launcher.exe (PID {pid}) - game may not be running yet")

    if not pid:
        print("ERROR: mnm.exe not found")
        return 1

    print("Attaching...")
    session = device.attach(pid)

    script_code = SCRIPT_PATH.read_text(encoding="utf-8")
    script = session.create_script(script_code)

    def on_message(message, data):
        if message["type"] == "send":
            print(message["payload"])
        elif message["type"] == "error":
            print(f"ERROR: {message}")

    script.on("message", on_message)
    script.load()

    # Give it a moment to run
    import time
    time.sleep(2)

    session.detach()
    return 0

if __name__ == "__main__":
    sys.exit(main())
