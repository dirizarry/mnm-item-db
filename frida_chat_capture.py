#!/usr/bin/env python3
"""
Real-time chat capture using Frida + IL2CPP hooking.

This attaches to mnm.exe and hooks chat message handling to capture
messages the instant they're received by the game client.

Requirements:
    pip install frida frida-tools

Usage:
    python frida_chat_capture.py              # Attach to running mnm.exe
    python frida_chat_capture.py --spawn      # Spawn new game process
    python frida_chat_capture.py --discover   # Just discover classes, don't hook

The captured messages are written to data/client/chat_snapshot.json
for the live dashboard to consume.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from threading import Lock

# Check for frida
try:
    import frida
except ImportError:
    print("ERROR: Frida not installed. Run: pip install frida frida-tools")
    print("\nOn Windows, run in PowerShell as Administrator:")
    print("  pip install frida frida-tools")
    sys.exit(1)

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager  # noqa: E402

DATA_CLIENT = ROOT / "data" / "client"
SNAPSHOT_PATH = DATA_CLIENT / "chat_snapshot.json"
AGENT_PATH = ROOT / "client_re" / "frida_chat_agent.js"
SIMPLE_AGENT_PATH = ROOT / "client_re" / "frida_chat_simple.js"
NETWORK_AGENT_PATH = ROOT / "client_re" / "frida_chat_network.js"
UNITY_AGENT_PATH = ROOT / "client_re" / "frida_chat_unity.js"
INTERCEPT_AGENT_PATH = ROOT / "client_re" / "frida_chat_intercept.js"
DIRECT_AGENT_PATH = ROOT / "client_re" / "frida_chat_direct.js"

# Also try frida-il2cpp-bridge if available
IL2CPP_BRIDGE_PATH = ROOT / "client_re" / "node_modules" / "frida-il2cpp-bridge" / "dist" / "index.js"

PROCESS_NAME = "mnm.exe"

# Full IL2CPP `Channel` enum (value == ordinal position; the enum is contiguous).
# Names from metadata reconstruction; value=position confirmed byte-accurate against 51
# distinct live observations spanning 1..101 (see client_re/build_channel_inventory.py,
# data/client/channel_inventory.json). Entries marked "# live" were seen in capture.
CHANNEL_NAMES = {
    0: 'None',
    1: 'Error', # live
    2: 'Warning', # live
    3: 'Information', # live
    4: 'System',
    5: 'Help',
    6: 'Say', # live
    7: 'Tell', # live
    8: 'TellSent', # live
    9: 'Party', # live
    10: 'Shout', # live
    11: 'OOC', # live
    12: 'Auction', # live
    13: 'Guild', # live
    14: 'GuildOfficer',
    15: 'Emote', # live
    16: 'Pet',
    17: 'Roll',
    18: 'GM',
    19: 'CombatHitMine', # live
    20: 'CombatHitVictim', # live
    21: 'CombatHitPet',
    22: 'CombatHitOther', # live
    23: 'CombatHitOtherPlayer', # live
    24: 'CombatMissMine', # live
    25: 'CombatMissVictim', # live
    26: 'CombatMissPet',
    27: 'CombatMissOther', # live
    28: 'CombatMissOtherPlayer', # live
    29: 'LOS', # live
    30: 'AbilityHitBenefitMine',
    31: 'AbilityHitBenefitVictim',
    32: 'AbilityHitBenefitPet',
    33: 'AbilityHitBenefitOther', # live
    34: 'AbilityHitBenefitOtherPlayer', # live
    35: 'AbilityHitDetrimentMine',
    36: 'AbilityHitDetrimentVictim',
    37: 'AbilityHitDetrimentPet',
    38: 'AbilityHitDetrimentOther', # live
    39: 'AbilityHitDetrimentOtherPlayer', # live
    40: 'DamageShieldHitMine',
    41: 'DamageShieldHitVictim', # live
    42: 'DamageShieldHitOther', # live
    43: 'DamageShieldHitOtherPlayer',
    44: 'AbilityMissMine',
    45: 'AbilityMissVictim',
    46: 'AbilityMissPet',
    47: 'AbilityMissOther',
    48: 'AbilityMissOtherPlayer',
    49: 'AbilityResistMine',
    50: 'AbilityResistVictim',
    51: 'AbilityResistPet',
    52: 'AbilityResistOther',
    53: 'AbilityResistOtherPlayer',
    54: 'AbilityStatus',
    55: 'AbilityMine',
    56: 'AbilityPet',
    57: 'AbilityOther',
    58: 'AbilityOtherPlayer',
    59: 'BuffTickBenefitMine',
    60: 'BuffTickBenefitVictim',
    61: 'BuffTickBenefitOther',
    62: 'BuffTickBenefitOtherPlayer', # live
    63: 'BuffApplyBenefitMine',
    64: 'BuffApplyBenefitVictim', # live
    65: 'BuffApplyBenefitOther', # live
    66: 'BuffApplyBenefitOtherPlayer',
    67: 'BuffFadeBenefitMine',
    68: 'BuffFadeBenefitVictim', # live
    69: 'BuffFadeBenefitOther', # live
    70: 'BuffFadeBenefitOtherPlayer',
    71: 'BuffTickDetrimentMine',
    72: 'BuffTickDetrimentVictim',
    73: 'BuffTickDetrimentOther',
    74: 'BuffTickDetrimentOtherPlayer', # live
    75: 'BuffApplyDetrimentMine', # live
    76: 'BuffApplyDetrimentVictim', # live
    77: 'BuffApplyDetrimentOther',
    78: 'BuffApplyDetrimentOtherPlayer', # live
    79: 'BuffFadeDetrimentMine', # live
    80: 'BuffFadeDetrimentVictim', # live
    81: 'BuffFadeDetrimentOther', # live
    82: 'BuffFadeDetrimentOtherPlayer',
    83: 'DeathMe',
    84: 'DeathMine',
    85: 'DeathOther',
    86: 'DeathOtherPlayer',
    87: 'Experience', # live
    88: 'Loot', # live
    89: 'Coin',
    90: 'Status', # live
    91: 'Faction', # live
    92: 'Skill', # live
    93: 'Action', # live
    94: 'ConsiderGREY',
    95: 'ConsiderLIGHTGREEN', # live
    96: 'ConsiderGREEN', # live
    97: 'ConsiderLIGHTBLUE',
    98: 'ConsiderBLUE', # live
    99: 'ConsiderWHITE', # live
    100: 'ConsiderYELLOW', # live
    101: 'ConsiderRED', # live
    102: 'Who',
    103: 'Hardcore',
    104: 'Mud',
    105: 'MudError',
}


class ChatCapture:
    """Frida-based real-time chat capture controller."""

    def __init__(self, *, discover_only: bool = False, simple_mode: bool = False, network_mode: bool = False, unity_mode: bool = False, intercept_mode: bool = False, direct_mode: bool = False):
        self.discover_only = discover_only
        self.simple_mode = simple_mode
        self.network_mode = network_mode
        self.unity_mode = unity_mode
        self.intercept_mode = intercept_mode
        self.direct_mode = direct_mode
        self.messages: list[dict] = []
        self.seen: set[str] = set()
        self.lock = Lock()
        self.session = None
        self.script = None
        self.manager: "ClientManager | None" = None
        self.running = False
        self.discovered_types: list[dict] = []
        self.hooked_methods: list[str] = []

        # Load existing messages
        self._load_state()

    def _load_state(self):
        """Load existing messages from snapshot."""
        if SNAPSHOT_PATH.exists():
            try:
                data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
                self.messages = data.get("messages", [])
                for m in self.messages:
                    self.seen.add(m.get("raw", m.get("text", "")))
                print(f"Loaded {len(self.messages)} existing messages")
            except Exception as e:
                print(f"Warning: Could not load snapshot: {e}")

    def _save_state(self):
        """Save messages to snapshot."""
        DATA_CLIENT.mkdir(parents=True, exist_ok=True)
        data = {
            "captured_at": datetime.now().isoformat(),
            "message_count": len(self.messages),
            "capture_mode": "frida",
            "messages": self.messages,
        }
        SNAPSHOT_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    def _on_message(self, message, data):
        """Handle messages from Frida agent."""
        if message["type"] == "send":
            payload = message["payload"]
            msg_type = payload.get("type")

            if msg_type == "chat":
                # Real-time chat message captured!
                msg_data = payload.get("data", {})
                self._add_message(msg_data)

            elif msg_type == "log":
                level = payload.get("level", "info")
                text = payload.get("message", "")
                self._log(level, text)

            elif msg_type == "discovery":
                self.discovered_types = payload.get("types", [])
                self.hooked_methods = payload.get("hooks", [])
                print(f"\nDiscovery results:")
                print(f"  Chat types found: {len(self.discovered_types)}")
                print(f"  Methods hooked: {len(self.hooked_methods)}")
                for hook in self.hooked_methods:
                    print(f"    - {hook}")

        elif message["type"] == "error":
            print(f"[AGENT ERROR] {message.get('description', message)}")

    def _add_message(self, msg_data: dict):
        """Add a captured chat message."""
        text = msg_data.get("text") or msg_data.get("raw", "")
        if not text:
            return

        key = text
        with self.lock:
            if key in self.seen:
                return  # Duplicate

            self.seen.add(key)
            self.messages.append({
                "text": text,
                "channel": self._classify_channel(msg_data),
                "sender": msg_data.get("sender"),
                "timestamp": datetime.now().isoformat(),
                "raw": text,
                "source": "frida",
            })

            # Keep only last 2000
            if len(self.messages) > 2000:
                removed = self.messages[:-2000]
                self.messages = self.messages[-2000:]
                for m in removed:
                    self.seen.discard(m.get("raw", ""))

            self._save_state()

        # Print to console
        channel = self._classify_channel(msg_data)
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [{channel}] {text[:80]}")

    def _classify_channel(self, msg_data: dict) -> str:
        """Classify message channel from IL2CPP data."""
        channel_id = msg_data.get("channel")
        text = msg_data.get("text", "").lower()

        # MessageType enum IDs (from Ghidra RE + live capture).
        # See client_re/dumps/il2cpp/chat_pipeline.md for full inventory & validation.
        if channel_id is not None:
            return CHANNEL_NAMES.get(channel_id, f"channel_{channel_id}")

        # Fallback: pattern matching on text
        if any(x in text for x in ["hits ", "misses ", "damage", "heals "]):
            return "combat"
        if text.startswith("wts ") or text.startswith("wtb "):
            return "auction"

        return "unknown"

    def _log(self, level: str, text: str):
        """Handle log message from agent."""
        ts = datetime.now().strftime("%H:%M:%S")
        prefix = {"info": "[i]", "warn": "[!]", "error": "[E]"}.get(level, "[?]")
        print(f"{ts} {prefix} {text}")

    def _build_agent_script(self) -> str:
        """Build the complete agent script with IL2CPP bridge if available."""
        # Direct mode hooks the resolved native chat function by RVA (no il2cpp-bridge)
        if self.direct_mode:
            if DIRECT_AGENT_PATH.exists():
                print("Using direct native-address hook (Client.ReceiveChatMessage @ RVA 0x314100)")
                return DIRECT_AGENT_PATH.read_text(encoding="utf-8")
            else:
                raise FileNotFoundError(f"Direct agent not found: {DIRECT_AGENT_PATH}")

        # Intercept mode hooks IL2CPP string functions for real-time capture
        if self.intercept_mode:
            if INTERCEPT_AGENT_PATH.exists():
                print("Using IL2CPP intercept agent (real-time)")
                return INTERCEPT_AGENT_PATH.read_text(encoding="utf-8")
            else:
                raise FileNotFoundError(f"Intercept agent not found: {INTERCEPT_AGENT_PATH}")

        # Unity mode scans memory for chat patterns
        if self.unity_mode:
            if UNITY_AGENT_PATH.exists():
                print("Using Unity memory scan agent")
                return UNITY_AGENT_PATH.read_text(encoding="utf-8")
            else:
                raise FileNotFoundError(f"Unity agent not found: {UNITY_AGENT_PATH}")

        # Network mode hooks recv/WSARecv for true real-time capture
        if self.network_mode:
            if NETWORK_AGENT_PATH.exists():
                print("Using network hook agent (real-time)")
                return NETWORK_AGENT_PATH.read_text(encoding="utf-8")
            else:
                raise FileNotFoundError(f"Network agent not found: {NETWORK_AGENT_PATH}")

        # Simple mode uses the lightweight memory scanning agent
        if self.simple_mode:
            if SIMPLE_AGENT_PATH.exists():
                print("Using simple memory-scan agent")
                return SIMPLE_AGENT_PATH.read_text(encoding="utf-8")
            else:
                raise FileNotFoundError(f"Simple agent not found: {SIMPLE_AGENT_PATH}")

        parts = []

        # Try to include frida-il2cpp-bridge
        if IL2CPP_BRIDGE_PATH.exists():
            print("Loading frida-il2cpp-bridge...")
            parts.append(IL2CPP_BRIDGE_PATH.read_text(encoding="utf-8"))
        else:
            # Minimal IL2CPP stubs - the agent will need to work without full bridge
            print("Note: frida-il2cpp-bridge not found, using basic hooks")
            parts.append("""
// Minimal Il2Cpp stub - real implementation needs frida-il2cpp-bridge
// Install: npm install frida-il2cpp-bridge
if (typeof Il2Cpp === 'undefined') {
    console.log('[WARN] Il2Cpp bridge not loaded. Install with:');
    console.log('  cd client_re && npm install frida-il2cpp-bridge');

    // Create minimal stub that will trigger proper error in agent
    var Il2Cpp = {
        perform: function(fn) {
            setTimeout(function() {
                try { fn(); } catch(e) { console.log('Il2Cpp.perform error:', e); }
            }, 1000);
        },
        domain: { assemblies: [] }
    };
}
""")

        # Add the main agent
        if AGENT_PATH.exists():
            parts.append(AGENT_PATH.read_text(encoding="utf-8"))
        else:
            raise FileNotFoundError(f"Agent script not found: {AGENT_PATH}")

        return "\n\n".join(parts)

    def _on_manager_message(self, pid, message, data):
        """ClientManager adapter -> existing single-arg message handler."""
        self._on_message(message, data)

    def attach(self, pid: int | None = None, spawn: bool = False):
        """Attach to (or spawn) the game.

        Normal attach uses the shared ClientManager so capture auto-detects and
        auto-reconnects across game restarts and multiple instances; the snapshot
        output format is unchanged. ``--spawn`` keeps the legacy single-session
        path (the manager doesn't spawn processes)."""
        try:
            script_source = self._build_agent_script()

            if spawn:
                # Spawn new process (legacy single-session path).
                print(f"Spawning {PROCESS_NAME}...")
                device = get_device()
                pid = device.spawn([PROCESS_NAME])
                self.session = device.attach(pid)
                device.resume(pid)
                self.script = self.session.create_script(script_source)
                self.script.on("message", self._on_message)
                self.script.load()
            else:
                # Auto-detect + auto-reconnect + multi-client via ClientManager.
                def on_connect(cpid, session, script):
                    print(f"[connect] mnm.exe pid {cpid} attached")

                def on_disconnect(cpid):
                    print(f"[disconnect] mnm.exe pid {cpid} gone (will reattach on restart)")

                self.manager = ClientManager(
                    agent_source=script_source,
                    on_message=self._on_manager_message,
                    on_connect=on_connect,
                    on_disconnect=on_disconnect,
                    pin_pid=pid,
                )
                self.manager.start()
                pids = sorted(self.manager.monitored_pids)
                if not pids:
                    print(f"No {PROCESS_NAME} found yet; waiting for the game (auto-attaches).")
                    print("\nAvailable processes containing 'mnm' or 'monster':")
                    try:
                        device = get_device()
                        for proc in device.enumerate_processes():
                            name = proc.name.lower()
                            if "mnm" in name or "monster" in name or "memory" in name:
                                print(f"  PID {proc.pid:6}  {proc.name}")
                    except Exception:
                        pass
                else:
                    print(f"Attached to mnm.exe pid(s) {pids}.")

            if self.direct_mode:
                print("Agent loaded. Native RVA hook active - send a chat line in-game.")
            elif self.intercept_mode:
                print("Agent loaded. IL2CPP hooks active - capturing in real-time.")
            elif self.network_mode:
                print("Agent loaded. Network hooks active.")
            elif self.unity_mode:
                print("Agent loaded. Memory scanning active.")
            else:
                print("Agent loaded. Waiting for IL2CPP initialization...")
            return True

        except frida.ProcessNotFoundError:
            print(f"ERROR: Process {PROCESS_NAME} not found")
            return False
        except Exception as e:
            print(f"ERROR: Failed to attach: {e}")
            return False

    def _find_process(self) -> int | None:
        """Find game process ID."""
        try:
            device = get_device()
            procs = device.enumerate_processes()
            # Try exact match first
            for proc in procs:
                if proc.name.lower() == PROCESS_NAME.lower():
                    return proc.pid
            # Try partial match (e.g., "mnm" matches "MnM.exe")
            for proc in procs:
                if PROCESS_NAME.lower().replace(".exe", "") in proc.name.lower():
                    print(f"Found partial match: {proc.name} (PID {proc.pid})")
                    return proc.pid
        except Exception as e:
            print(f"Error enumerating processes: {e}")
        return None

    def run(self):
        """Main capture loop."""
        self.running = True
        print("\n" + "=" * 60)
        print("Real-time chat capture active")
        print("Open http://localhost:5000/log to view messages")
        print("Press Ctrl+C to stop")
        print("=" * 60 + "\n")

        try:
            while self.running:
                time.sleep(0.1)
        except KeyboardInterrupt:
            print("\nStopping...")
        finally:
            self.stop()

    def stop(self):
        """Clean up and stop capture."""
        self.running = False
        if self.manager is not None:
            try:
                self.manager.shutdown()
            except Exception:
                pass
        if self.script:
            try:
                self.script.unload()
            except Exception:
                pass
        if self.session:
            try:
                self.session.detach()
            except Exception:
                pass
        print(f"Captured {len(self.messages)} total messages")

    def _any_script(self):
        """A live script: the spawn-path script, or any managed client's."""
        if self.script is not None:
            return self.script
        if self.manager is not None:
            for pid in sorted(self.manager.monitored_pids):
                sc = self.manager.get_script(pid)
                if sc is not None:
                    return sc
        return None

    def discover_classes(self, filter_pattern: str = "chat") -> list[dict]:
        """Discover IL2CPP classes matching pattern."""
        script = self._any_script()
        if not script:
            print("ERROR: Not attached")
            return []

        try:
            return script.exports.list_classes(filter_pattern)
        except Exception as e:
            print(f"ERROR: Discovery failed: {e}")
            return []


def get_device():
    """Get the local Frida device."""
    return frida.get_local_device()


def list_processes(filter_name: str = ""):
    """List running processes to help find the game."""
    print("Running processes:")
    print("-" * 50)
    device = get_device()
    for proc in device.enumerate_processes():
        name = proc.name.lower()
        if not filter_name or filter_name.lower() in name:
            print(f"  PID {proc.pid:6}  {proc.name}")
    print("-" * 50)


def main():
    parser = argparse.ArgumentParser(description="Real-time chat capture using Frida")
    parser.add_argument("--spawn", action="store_true", help="Spawn new game process")
    parser.add_argument("--discover", action="store_true", help="Just discover classes")
    parser.add_argument("--simple", action="store_true", help="Use simple memory-scan mode (no IL2CPP bridge)")
    parser.add_argument("--network", action="store_true", help="Hook network recv (traffic is encrypted)")
    parser.add_argument("--unity", action="store_true", help="Scan memory for chat patterns")
    parser.add_argument("--intercept", action="store_true", help="Hook IL2CPP string functions (real-time, recommended)")
    parser.add_argument("--direct", action="store_true", help="Hook Client.ReceiveChatMessage by RVA directly (real-time, no il2cpp-bridge)")
    parser.add_argument("--pid", type=int, help="Attach to specific PID")
    parser.add_argument("--filter", default="chat", help="Class name filter for discovery")
    parser.add_argument("--list", action="store_true", help="List running processes")
    parser.add_argument("--process", default="mnm.exe", help="Process name to attach to")
    args = parser.parse_args()

    # List mode - just show processes and exit
    if args.list:
        list_processes(args.process.replace(".exe", ""))
        return 0

    # Update process name if specified
    global PROCESS_NAME
    PROCESS_NAME = args.process

    capture = ChatCapture(discover_only=args.discover, simple_mode=args.simple, network_mode=args.network, unity_mode=args.unity, intercept_mode=args.intercept, direct_mode=args.direct)

    if not capture.attach(pid=args.pid, spawn=args.spawn):
        print("\nTip: Run with --list to see all running processes")
        print("     Run as Administrator if process exists but can't attach")
        return 1

    if args.discover:
        # Wait for IL2CPP to initialize
        print("Waiting for IL2CPP initialization...")
        time.sleep(5)
        classes = capture.discover_classes(args.filter)
        print(f"\nFound {len(classes)} classes matching '{args.filter}':")
        for c in classes[:50]:  # Limit output
            print(f"  {c.get('namespace', '')}.{c['name']} ({c.get('assembly', '')})")
        capture.stop()
        return 0

    capture.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
