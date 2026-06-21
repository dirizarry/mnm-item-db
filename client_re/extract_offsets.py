"""Extract IL2CPP field offsets for ChatMessageEntry via multiple methods.

Supports:
1. Frida runtime reflection (frida-il2cpp-bridge)
2. Il2CppDumper script.json parsing
3. Pattern scanning from GameAssembly.dll

Usage:
    python -m client_re.extract_offsets --frida      # Runtime reflection
    python -m client_re.extract_offsets --dumper     # Parse Il2CppDumper output
    python -m client_re.extract_offsets --patterns   # GameAssembly.dll patterns
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import struct
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from client_re.paths import DATA_CLIENT, DUMPS_DIR, ensure_out, game_assembly
from client_re.process_io import find_process

FRIDA_DIR = Path(__file__).resolve().parent / "frida"
MNMLIB_DIR = Path(__file__).resolve().parent / "mnmlib"
COMBAT_STRUCT_PATH = MNMLIB_DIR / "combat_struct.json"

# Target types to extract
TARGET_TYPES = [
    "ChatMessageEntry",
    "ChatMessageData",
    "ChatLibrary",
    "ChatMessageMudView",
]


def check_frida_installed() -> bool:
    """Check if Frida is available."""
    try:
        import frida  # noqa: F401

        return True
    except ImportError:
        return False


def check_frida_il2cpp_bridge() -> bool:
    """Check if frida-il2cpp-bridge is available for TypeScript compilation."""
    npm = shutil.which("npm")
    if not npm:
        return False
    # Check if the package is installed
    result = subprocess.run(
        ["npm", "list", "frida-il2cpp-bridge"],
        capture_output=True,
        text=True,
        cwd=str(FRIDA_DIR),
    )
    return "frida-il2cpp-bridge" in result.stdout


def run_frida_extraction() -> dict | None:
    """Run Frida script to extract offsets at runtime."""
    if not check_frida_installed():
        print("ERROR: Frida not installed. Run: pip install frida frida-tools")
        return None

    pid = find_process()
    if not pid:
        print("ERROR: mnm.exe is not running")
        return None

    print(f"[*] Found mnm.exe at PID {pid}")

    # Use the JavaScript extraction script (doesn't need npm build)
    script_path = FRIDA_DIR / "extract_metadata.js"
    if not script_path.is_file():
        print(f"ERROR: Script not found: {script_path}")
        return None

    print(f"[*] Running Frida script: {script_path}")

    try:
        import frida

        session = frida.attach(pid)
        script_code = script_path.read_text(encoding="utf-8")
        script = session.create_script(script_code)

        results = {"found": False, "types": [], "errors": []}

        def on_message(message, data):
            if message["type"] == "send":
                payload = message["payload"]
                if isinstance(payload, dict):
                    results.update(payload)
            elif message["type"] == "error":
                results["errors"].append(message.get("description", str(message)))
            print(f"[frida] {message}")

        script.on("message", on_message)
        script.load()

        # Wait briefly for script to complete
        import time

        time.sleep(3)

        script.unload()
        session.detach()

        return results

    except Exception as exc:
        print(f"ERROR: Frida extraction failed: {exc}")
        return None


def parse_dumper_script_json(script_path: Path | None = None) -> dict:
    """Parse Il2CppDumper's script.json for method addresses."""
    if script_path is None:
        # Look in standard locations
        candidates = [
            DUMPS_DIR / "il2cpp" / "script.json",
            DUMPS_DIR / "Il2CppDumper" / "script.json",
            DUMPS_DIR / "c01ns" / "script.json",
        ]
        for cand in candidates:
            if cand.is_file():
                script_path = cand
                break

    if not script_path or not script_path.is_file():
        return {"error": "script.json not found", "candidates": [str(c) for c in candidates]}

    print(f"[*] Parsing {script_path}")
    data = json.loads(script_path.read_text(encoding="utf-8"))

    # Extract methods for target types
    methods = {}
    for method in data.get("ScriptMethod", []):
        name = method.get("Name", "")
        for target in TARGET_TYPES:
            if target in name:
                if target not in methods:
                    methods[target] = []
                methods[target].append(
                    {
                        "name": name,
                        "address": method.get("Address"),
                        "signature": method.get("Signature"),
                    }
                )

    return {
        "source": str(script_path),
        "method_count": len(data.get("ScriptMethod", [])),
        "target_methods": methods,
    }


def parse_dumper_dump_cs(dump_path: Path | None = None) -> dict:
    """Parse Il2CppDumper's dump.cs for type definitions and field offsets."""
    if dump_path is None:
        candidates = [
            DUMPS_DIR / "il2cpp" / "dump.cs",
            DUMPS_DIR / "Il2CppDumper" / "dump.cs",
            DUMPS_DIR / "c01ns" / "dump.cs",
        ]
        for cand in candidates:
            if cand.is_file():
                dump_path = cand
                break

    if not dump_path or not dump_path.is_file():
        return {"error": "dump.cs not found"}

    print(f"[*] Parsing {dump_path}")
    content = dump_path.read_text(encoding="utf-8", errors="replace")

    # Parse class definitions
    types = {}
    # Regex to match class definitions: public class ClassName : BaseClass
    class_pattern = re.compile(
        r"(?:public|internal|private)?\s*(?:sealed\s+)?class\s+(\w+)(?:\s*:\s*(\w+))?",
        re.MULTILINE,
    )
    # Regex to match field definitions with offset comments: // 0x18
    field_pattern = re.compile(
        r"(?:public|private|protected|internal)?\s*(\w+)\s+(\w+);\s*//\s*0x([0-9A-Fa-f]+)",
        re.MULTILINE,
    )

    # Find target type definitions
    for target in TARGET_TYPES:
        # Find class definition
        class_match = re.search(
            rf"(?:public|internal)?\s*(?:sealed\s+)?class\s+{target}\s*(?::\s*(\w+))?\s*{{",
            content,
        )
        if not class_match:
            continue

        start_idx = class_match.end()
        # Find the end of class (matching braces)
        brace_count = 1
        end_idx = start_idx
        for i in range(start_idx, min(start_idx + 10000, len(content))):
            if content[i] == "{":
                brace_count += 1
            elif content[i] == "}":
                brace_count -= 1
                if brace_count == 0:
                    end_idx = i
                    break

        class_body = content[start_idx:end_idx]

        # Extract fields with offsets
        fields = []
        for match in field_pattern.finditer(class_body):
            field_type, field_name, offset_hex = match.groups()
            fields.append(
                {
                    "name": field_name,
                    "type": field_type,
                    "offset": int(offset_hex, 16),
                }
            )

        types[target] = {
            "base": class_match.group(1) if class_match.lastindex >= 1 else None,
            "fields": fields,
        }

    return {"source": str(dump_path), "types": types}


def extract_mov_offsets_from_dll(addresses: list[int]) -> dict:
    """Extract field offsets by disassembling MOV instructions at given addresses."""
    try:
        dll_path = game_assembly()
    except FileNotFoundError:
        return {"error": "GameAssembly.dll not found"}

    if not dll_path.is_file():
        return {"error": f"GameAssembly.dll not found at {dll_path}"}

    print(f"[*] Analyzing {dll_path}")
    data = dll_path.read_bytes()

    results = {}
    for addr in addresses:
        if addr < 0 or addr >= len(data) - 8:
            continue

        # Read instruction bytes
        instr = data[addr : addr + 8]

        # Pattern: 48 8B [modrm] [imm8] = MOV rax, [rcx + imm8]
        # Pattern: 48 8B [modrm] [imm32] = MOV rax, [rcx + imm32]
        offset = None
        if len(instr) >= 4 and instr[0] == 0x48 and instr[1] == 0x8B:
            modrm = instr[2]
            mod = (modrm >> 6) & 0x3
            rm = modrm & 0x7

            if mod == 0x01:  # [reg + imm8]
                offset = instr[3]
            elif mod == 0x02:  # [reg + imm32]
                offset = struct.unpack_from("<I", instr, 3)[0]

        if offset is not None:
            results[addr] = {"offset": offset, "instruction": instr[:4].hex()}

    return {"source": str(dll_path), "mov_offsets": results}


def generate_combat_struct_update(offsets: dict) -> dict:
    """Generate combat_struct.json update from extracted offsets."""
    update = {
        "version": 2,
        "generated": datetime.now(timezone.utc).isoformat(),
        "source": "extract_offsets.py",
        "entry": {},
        "queue": {},
    }

    # Map discovered offsets to combat_struct.json fields
    entry_type = offsets.get("types", {}).get("ChatMessageEntry", {})
    if entry_type:
        fields = entry_type.get("fields", [])
        for field in fields:
            name_lower = field["name"].lower()
            offset = field["offset"]

            if "text" in name_lower or "message" in name_lower:
                update["entry"]["text_offset"] = offset
            elif "channel" in name_lower:
                update["entry"]["channel_offset"] = offset
                update["entry"]["channel_is_string"] = "string" in field.get("type", "").lower()
            elif "time" in name_lower or "stamp" in name_lower:
                update["entry"]["timestamp_offset"] = offset

        update["entry"]["all_fields"] = fields

    return update


def apply_to_combat_struct(update: dict, dry_run: bool = True) -> dict:
    """Apply extracted offsets to combat_struct.json."""
    if not COMBAT_STRUCT_PATH.is_file():
        return {"error": f"combat_struct.json not found at {COMBAT_STRUCT_PATH}"}

    config = json.loads(COMBAT_STRUCT_PATH.read_text(encoding="utf-8"))

    # Merge entry offsets
    if "entry" in update and update["entry"]:
        if "entry" not in config:
            config["entry"] = {}

        for key in ["text_offset", "channel_offset", "channel_is_string", "timestamp_offset"]:
            if key in update["entry"] and update["entry"][key] is not None:
                old_val = config["entry"].get(key)
                new_val = update["entry"][key]
                config["entry"][key] = new_val
                print(f"  {key}: {old_val} -> {new_val}")

    config["extraction_source"] = update.get("source", "extract_offsets.py")
    config["extraction_date"] = datetime.now(timezone.utc).isoformat()

    if dry_run:
        print("\n[DRY RUN] Would write:")
        print(json.dumps(config, indent=2))
    else:
        COMBAT_STRUCT_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
        print(f"\n[*] Updated {COMBAT_STRUCT_PATH}")

    return config


def main():
    parser = argparse.ArgumentParser(description="Extract IL2CPP field offsets")
    parser.add_argument("--frida", action="store_true", help="Use Frida runtime reflection")
    parser.add_argument("--dumper", action="store_true", help="Parse Il2CppDumper output")
    parser.add_argument("--patterns", action="store_true", help="Scan GameAssembly.dll patterns")
    parser.add_argument("--apply", action="store_true", help="Apply to combat_struct.json")
    parser.add_argument("--script-json", type=Path, help="Path to script.json")
    parser.add_argument("--dump-cs", type=Path, help="Path to dump.cs")
    args = parser.parse_args()

    if not any([args.frida, args.dumper, args.patterns]):
        parser.print_help()
        print("\n[*] Checking available extraction methods...")

        # Auto-detect best method
        if find_process():
            print("  - mnm.exe is running: --frida available")
        else:
            print("  - mnm.exe not running: --frida unavailable")

        dumper_found = any(
            (DUMPS_DIR / d / "dump.cs").is_file() for d in ["il2cpp", "Il2CppDumper", "c01ns"]
        )
        if dumper_found:
            print("  - Il2CppDumper output found: --dumper available (RECOMMENDED)")
        else:
            print("  - Il2CppDumper output not found: run Il2CppDumper first")

        try:
            ga = game_assembly()
            print(f"  - GameAssembly.dll found: --patterns available")
        except FileNotFoundError:
            print("  - GameAssembly.dll not found: --patterns unavailable")

        return

    results = {}

    if args.frida:
        print("\n=== Frida Runtime Reflection ===")
        results["frida"] = run_frida_extraction()

    if args.dumper:
        print("\n=== Il2CppDumper Output Parsing ===")
        script_result = parse_dumper_script_json(args.script_json)
        dump_result = parse_dumper_dump_cs(args.dump_cs)
        results["dumper"] = {
            "script_json": script_result,
            "dump_cs": dump_result,
        }

    if args.patterns:
        print("\n=== GameAssembly.dll Pattern Scanning ===")
        # Get method addresses from dumper if available
        script_result = parse_dumper_script_json(args.script_json)
        addresses = []
        for type_name, methods in script_result.get("target_methods", {}).items():
            for method in methods:
                if "get_" in method.get("name", ""):
                    addr = method.get("address")
                    if addr:
                        addresses.append(addr)
        if addresses:
            results["patterns"] = extract_mov_offsets_from_dll(addresses)
        else:
            print("  No method addresses found. Run --dumper first.")

    # Output results
    print("\n=== Results ===")
    print(json.dumps(results, indent=2))

    # Generate update
    update = {}
    if "dumper" in results and results["dumper"].get("dump_cs"):
        update = generate_combat_struct_update(results["dumper"]["dump_cs"])
    elif "frida" in results and results["frida"]:
        update = results["frida"]

    if update and args.apply:
        print("\n=== Applying to combat_struct.json ===")
        apply_to_combat_struct(update, dry_run=False)
    elif update:
        print("\n[*] To apply these offsets, run with --apply")

    # Save full results
    out_path = ensure_out() / "extract_offsets_results.json"
    out_path.write_text(
        json.dumps(
            {
                "generated": datetime.now(timezone.utc).isoformat(),
                "results": results,
                "update": update,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n[*] Full results saved to {out_path}")


if __name__ == "__main__":
    main()
