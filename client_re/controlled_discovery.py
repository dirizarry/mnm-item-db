"""Controlled experiment approach for discovering ChatMessageEntry offsets.

Instead of heuristic pattern matching on ambiguous data, this approach:
1. Generates unique signature strings to send in-game
2. Scans memory for the exact signature
3. Traces back to the containing object
4. Infers field offsets from known string position

Usage:
    # Step 1: Generate test messages
    python -m client_re.controlled_discovery --prepare

    # Step 2: Send the messages in-game (copy/paste into chat)

    # Step 3: Scan and discover
    python -m client_re.controlled_discovery --scan --wait 30
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import time
from datetime import datetime, timezone
from pathlib import Path

from client_re.paths import DATA_CLIENT, ensure_out
from client_re.process_io import (
    close_process,
    find_process,
    iter_region_data,
    open_process,
    read_i32,
    read_memory,
    read_ptr,
)

MNMLIB_DIR = Path(__file__).resolve().parent / "mnmlib"
COMBAT_STRUCT_PATH = MNMLIB_DIR / "combat_struct.json"

# Signature format that's unlikely to appear naturally
SIGNATURE_PREFIX = "[MNMREX_"
SIGNATURE_SUFFIX = "]"


def generate_session_id() -> str:
    """Generate a unique session ID for this discovery run."""
    ts = int(time.time())
    return f"{ts:08X}"


def generate_signature(session_id: str, message_num: int) -> str:
    """Generate a deterministic unique string for this experiment."""
    return f"{SIGNATURE_PREFIX}{session_id}_{message_num:03d}{SIGNATURE_SUFFIX}"


def prepare_experiment(count: int = 5) -> dict:
    """Prepare a series of unique strings to send in-game."""
    session_id = generate_session_id()
    messages = [generate_signature(session_id, i) for i in range(count)]

    experiment = {
        "session_id": session_id,
        "generated": datetime.now(timezone.utc).isoformat(),
        "count": count,
        "messages": messages,
        "instructions": [
            "In-game, send these messages via /say, /emote, or party chat:",
            "Wait 1-2 seconds between each message for reliable detection.",
            "After sending all messages, run: python -m client_re.controlled_discovery --scan",
        ],
    }

    # Save experiment config
    out_path = ensure_out() / f"discovery_experiment_{session_id}.json"
    out_path.write_text(json.dumps(experiment, indent=2), encoding="utf-8")

    return experiment


def scan_for_signature(handle, signature: bytes, max_regions: int = 500) -> list[dict]:
    """Find all occurrences of signature in process memory."""
    hits = []
    regions_scanned = 0

    for base, data in iter_region_data(handle, heap_only=True):
        if regions_scanned >= max_regions:
            break
        regions_scanned += 1

        idx = 0
        while True:
            hit = data.find(signature, idx)
            if hit < 0:
                break
            hits.append(
                {
                    "address": base + hit,
                    "region_base": base,
                    "region_offset": hit,
                    "context_before": data[max(0, hit - 32) : hit].hex(),
                    "context_after": data[hit + len(signature) : hit + len(signature) + 32].hex(),
                }
            )
            idx = hit + 1

    return hits


def trace_to_container(handle, string_addr: int, search_radius: int = 4096) -> list[dict]:
    """Find all pointers to this address in nearby memory."""
    pointer_bytes = struct.pack("<Q", string_addr)
    containers = []

    # Read a region around the string to find pointers to it
    for base, data in iter_region_data(handle, heap_only=True, max_bytes=100_000_000):
        idx = 0
        while True:
            hit = data.find(pointer_bytes, idx)
            if hit < 0:
                break
            container_addr = base + hit
            containers.append(
                {
                    "container_address": container_addr,
                    "pointer_offset": hit,
                    "points_to": string_addr,
                }
            )
            idx = hit + 1

    return containers


def analyze_object_structure(handle, object_addr: int, string_field_offset: int) -> dict:
    """Analyze the structure around a discovered object."""
    # Read object header and surrounding memory
    header_size = 256
    data = read_memory(handle, object_addr, header_size)
    if not data:
        return {"error": "Could not read object memory"}

    # Find all likely pointers and int32s
    pointers = []
    int32s = []

    for off in range(0, min(len(data), header_size) - 8, 8):
        # Check for pointer
        ptr = struct.unpack_from("<Q", data, off)[0]
        if 0x10000 < ptr < 0x7FFFFFFF0000:
            # Validate pointer by trying to read from it
            test = read_memory(handle, ptr, 8)
            if test:
                pointers.append(
                    {
                        "offset": off,
                        "value": ptr,
                        "valid": True,
                    }
                )

        # Check for reasonable int32
        val = struct.unpack_from("<i", data, off)[0]
        if 0 < val < 65536:  # Reasonable range for sizes, IDs
            int32s.append({"offset": off, "value": val})

    return {
        "object_address": object_addr,
        "known_string_offset": string_field_offset,
        "header_hex": data[:64].hex(),
        "pointers": pointers[:20],  # Limit output
        "int32s": int32s[:20],
    }


def infer_entry_offsets(handle, string_hits: list[dict]) -> dict:
    """Infer ChatMessageEntry field offsets from discovered string locations."""
    if not string_hits:
        return {"error": "No string hits to analyze"}

    # For each string hit, find containing objects
    analyses = []

    for hit in string_hits[:5]:  # Analyze up to 5 hits
        string_addr = hit["address"]

        # Find pointers to this string
        containers = trace_to_container(handle, string_addr)

        for container in containers[:3]:  # Check up to 3 containers per string
            container_addr = container["container_address"]
            # The container might be pointing to the string field
            # So the object start is container_addr - field_offset
            # We need to guess/discover the field offset

            # Assume the string pointer is at various common offsets
            for candidate_offset in [0x10, 0x18, 0x20, 0x28, 0x30, 0x38, 0x40]:
                object_start = container_addr - candidate_offset
                analysis = analyze_object_structure(handle, object_start, candidate_offset)
                if "error" not in analysis:
                    analyses.append(
                        {
                            "string_address": string_addr,
                            "container_address": container_addr,
                            "candidate_object_start": object_start,
                            "candidate_text_offset": candidate_offset,
                            "analysis": analysis,
                        }
                    )

    # Find consensus offsets
    offset_votes = {}
    for a in analyses:
        off = a["candidate_text_offset"]
        offset_votes[off] = offset_votes.get(off, 0) + 1

    best_offset = max(offset_votes.items(), key=lambda x: x[1])[0] if offset_votes else None

    return {
        "analyses_count": len(analyses),
        "offset_votes": offset_votes,
        "best_text_offset": best_offset,
        "confidence": "high" if offset_votes.get(best_offset, 0) >= 3 else "medium",
        "analyses": analyses[:10],  # Include first 10 for review
    }


def run_discovery_scan(session_id: str | None = None, wait_seconds: float = 0) -> dict:
    """Scan for experiment signatures and discover offsets."""
    pid = find_process()
    if not pid:
        return {"error": "mnm.exe is not running"}

    # Find most recent experiment
    if session_id is None:
        experiments = sorted(DATA_CLIENT.glob("discovery_experiment_*.json"), reverse=True)
        if not experiments:
            return {"error": "No experiment prepared. Run --prepare first."}
        experiment_path = experiments[0]
        experiment = json.loads(experiment_path.read_text(encoding="utf-8"))
        session_id = experiment["session_id"]
        messages = experiment["messages"]
    else:
        messages = [generate_signature(session_id, i) for i in range(10)]

    print(f"[*] Scanning for session {session_id} signatures...")
    print(f"[*] Looking for {len(messages)} unique messages")

    if wait_seconds > 0:
        print(f"[*] Waiting {wait_seconds}s for messages to appear in memory...")
        time.sleep(wait_seconds)

    handle = open_process(pid)
    try:
        all_hits = []
        for msg in messages:
            # Search for UTF-8 encoding
            sig_bytes = msg.encode("utf-8")
            hits = scan_for_signature(handle, sig_bytes)
            for hit in hits:
                hit["message"] = msg
                hit["encoding"] = "utf-8"
            all_hits.extend(hits)

            # Also search UTF-16
            sig_bytes_utf16 = msg.encode("utf-16-le")
            hits_utf16 = scan_for_signature(handle, sig_bytes_utf16)
            for hit in hits_utf16:
                hit["message"] = msg
                hit["encoding"] = "utf-16-le"
            all_hits.extend(hits_utf16)

        print(f"[*] Found {len(all_hits)} signature occurrences")

        if not all_hits:
            return {
                "session_id": session_id,
                "found": False,
                "error": "No signatures found in memory. Did you send the messages in-game?",
                "tips": [
                    "Make sure the game is running and messages were sent",
                    "Try running --scan again immediately after sending messages",
                    "Messages may be garbage collected after some time",
                ],
            }

        # Infer offsets from discovered strings
        offsets = infer_entry_offsets(handle, all_hits)

        result = {
            "session_id": session_id,
            "found": True,
            "hit_count": len(all_hits),
            "hits": all_hits[:20],  # Limit output
            "inferred_offsets": offsets,
            "generated": datetime.now(timezone.utc).isoformat(),
        }

        # Save results
        out_path = ensure_out() / f"discovery_result_{session_id}.json"
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"[*] Results saved to {out_path}")

        return result

    finally:
        close_process(handle)


def apply_discovered_offsets(result: dict, dry_run: bool = True) -> dict:
    """Apply discovered offsets to combat_struct.json."""
    offsets = result.get("inferred_offsets", {})
    text_offset = offsets.get("best_text_offset")

    if text_offset is None:
        return {"error": "No text_offset discovered"}

    if not COMBAT_STRUCT_PATH.is_file():
        return {"error": f"combat_struct.json not found at {COMBAT_STRUCT_PATH}"}

    config = json.loads(COMBAT_STRUCT_PATH.read_text(encoding="utf-8"))

    # Update entry offsets
    if "entry" not in config:
        config["entry"] = {}

    old_offset = config["entry"].get("text_offset")
    config["entry"]["text_offset"] = text_offset
    config["entry"]["discovery_method"] = "controlled_experiment"
    config["entry"]["discovery_session"] = result.get("session_id")
    config["entry"]["discovery_confidence"] = offsets.get("confidence", "unknown")

    print(f"  text_offset: {old_offset} -> {text_offset}")

    if dry_run:
        print("\n[DRY RUN] Would write:")
        print(json.dumps(config, indent=2))
    else:
        COMBAT_STRUCT_PATH.write_text(json.dumps(config, indent=2), encoding="utf-8")
        print(f"\n[*] Updated {COMBAT_STRUCT_PATH}")

    return config


def main():
    parser = argparse.ArgumentParser(description="Controlled offset discovery")
    parser.add_argument("--prepare", action="store_true", help="Generate test messages")
    parser.add_argument("--scan", action="store_true", help="Scan memory for signatures")
    parser.add_argument("--wait", type=float, default=0, help="Wait N seconds before scanning")
    parser.add_argument("--session", type=str, help="Session ID to scan for")
    parser.add_argument("--apply", action="store_true", help="Apply discovered offsets")
    parser.add_argument("--count", type=int, default=5, help="Number of test messages")
    args = parser.parse_args()

    if args.prepare:
        print("=== Preparing Discovery Experiment ===")
        experiment = prepare_experiment(count=args.count)

        print(f"\nSession ID: {experiment['session_id']}")
        print(f"\nSend these messages in-game (via /say, /emote, or party chat):\n")
        for msg in experiment["messages"]:
            print(f"  {msg}")
        print(f"\nThen run: python -m client_re.controlled_discovery --scan")
        print(f"\nExperiment saved to: data/client/discovery_experiment_{experiment['session_id']}.json")

    elif args.scan:
        print("=== Running Discovery Scan ===")
        result = run_discovery_scan(session_id=args.session, wait_seconds=args.wait)

        if result.get("found"):
            print(f"\n[+] Found {result['hit_count']} signature occurrences")
            offsets = result.get("inferred_offsets", {})
            print(f"\n[+] Best text_offset: {offsets.get('best_text_offset')}")
            print(f"    Confidence: {offsets.get('confidence')}")

            if args.apply:
                print("\n=== Applying Discovered Offsets ===")
                apply_discovered_offsets(result, dry_run=False)
            else:
                print("\n[*] To apply these offsets, run with --apply")
        else:
            print(f"\n[-] {result.get('error', 'Discovery failed')}")
            for tip in result.get("tips", []):
                print(f"    - {tip}")

    else:
        parser.print_help()
        print("\nWorkflow:")
        print("  1. python -m client_re.controlled_discovery --prepare")
        print("  2. Send the generated messages in-game")
        print("  3. python -m client_re.controlled_discovery --scan")
        print("  4. python -m client_re.controlled_discovery --scan --apply")


if __name__ == "__main__":
    main()
