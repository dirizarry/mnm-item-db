"""Capture all chat channels from MnM game memory.

This module reads chat messages from the game's memory, including:
- Guild: level ups, promotions, joins, leaves, kicks
- Auction: WTS/WTB listings with item links
- Combat: damage, heals, deaths, casting
- System: buffs, achievements, zone entry
- Tells: private messages
- Group/Raid: party communication
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator

from client_re.process_io import (
    MEM_PRIVATE,
    close_process,
    find_process,
    iter_regions,
    open_process,
    read_memory,
)


@dataclass
class ChatMessage:
    """A parsed chat message from game memory."""

    channel: str
    text: str
    raw: str
    address: int
    region_base: int
    timestamp: datetime = field(default_factory=datetime.now)

    def to_dict(self) -> dict:
        return {
            "channel": self.channel,
            "text": self.text,
            "raw": self.raw,
            "address": hex(self.address),
            "region_base": hex(self.region_base),
            "timestamp": self.timestamp.isoformat(),
        }


# Channel detection patterns - ORDER MATTERS (first match wins)
# More specific patterns must come before general ones
CHANNEL_PATTERNS = [
    # OOC must come before auction (OOC often contains WTS/WTB)
    ("ooc", [
        re.compile(r"says? out of character,", re.I),
        re.compile(r"\[OOC\]", re.I),
    ]),
    # Tell - both inbound and outbound
    ("tell", [
        re.compile(r"tells? you,", re.I),
        re.compile(r"You (?:tell|told) \w+,", re.I),  # outbound tells
        re.compile(r"\[Tell\]", re.I),
    ]),
    # Shout before say (shout is more specific)
    ("shout", [
        re.compile(r"shouts?,", re.I),
        re.compile(r"\[Shout\]", re.I),
    ]),
    # Group/Raid before general say
    ("group", [
        re.compile(r"(?:group says,|party says,)", re.I),
        re.compile(r"\[Group\]", re.I),
    ]),
    ("raid", [
        re.compile(r"raid says,", re.I),
        re.compile(r"\[Raid\]", re.I),
    ]),
    # Combat - expanded patterns
    ("combat", [
        re.compile(r"(?:points? of (?:\w+ )?damage)", re.I),
        re.compile(r"(?:have slain|has been slain|you have slain)", re.I),
        re.compile(r"(?:begin casting|casting is interrupted|spell fizzles)", re.I),
        re.compile(r"(?:heals? (?:you|your|\w+) for \d+)", re.I),
        re.compile(r"(?:hits? (?:you|your|\w+) for \d+)", re.I),
        re.compile(r"(?:misses?|parr(?:y|ies)|dodge(?:s)?|block(?:s)?)", re.I),
        re.compile(r"(?:You slash|You crush|You pierce|You bash)", re.I),
        re.compile(r"\[Combat\]", re.I),
    ]),
    # System messages
    ("system", [
        re.compile(r"(?:You have entered|Your .* is increased|You receive|You gain)", re.I),
        re.compile(r"Experience!", re.I),
        re.compile(r"\[System\]", re.I),
    ]),
    # Auction
    ("auction", [
        re.compile(r"\w+ auctions?,", re.I),
        re.compile(r"(?:^|\s)(?:WTS|WTB)\b", re.I),
        re.compile(r"\[Auction\]", re.I),
    ]),
    # Guild - be careful, sample data matches these patterns
    ("guild", [
        re.compile(r"leveled to \d+", re.I),
        re.compile(r"has joined the guild", re.I),
        re.compile(r"has left the guild", re.I),
        re.compile(r"has been promoted", re.I),
        re.compile(r"has been kicked", re.I),
        re.compile(r"\[Guild\]", re.I),
    ]),
    # Say (general - last resort before unknown)
    ("say", [
        re.compile(r"\w+ says?,", re.I),
        re.compile(r"\[Say\]", re.I),
    ]),
]

# Names that look like sample/tutorial data (fantasy-perfect naming)
SAMPLE_DATA_NAMES = re.compile(
    r"^(?:AerithWind|GrimReaver|EmberWisp|VexIron|StarViper|MistWalker|"
    r"NightShade|BloodRaven|MoonDrift|DuskWarden|ShadowViper|ArcaneRift|"
    r"FrostReaver|RuneViper|MistRanger|ShadowBane|NovaSpark|StormChaser|"
    r"ThornWeaver|DawnStrider|FrostWarden|SoulBinder|TideCaller|VoidStalker|"
    r"SolarFlare|BladeWarden|LunaStarlight|DuskRanger|BlazeFury|SkyLancer|"
    r"StarCrusader|StormWisp|NightStrider|KaelDraconis|TalonFrost|SylphArrow|"
    r"IronClaw|VortexTide|CinderWolf|IronSpecter|LightWraith|DawnChaser|"
    r"ThunderWisp|ZephyrBlade|RuneCrafter|FangSaber|GaleStriker|FlameSorcerer|"
    r"EmberTalon|StarReaver)\b", re.I
)

# Text indicators for chat content (UTF-16-LE encoded)
CHAT_INDICATORS = [
    # Combat
    b"p\x00o\x00i\x00n\x00t\x00s\x00 \x00o\x00f\x00 \x00d\x00a\x00m\x00a\x00g\x00e\x00",  # "points of damage"
    b"h\x00a\x00v\x00e\x00 \x00s\x00l\x00a\x00i\x00n\x00",  # "have slain"
    b"b\x00e\x00g\x00i\x00n\x00 \x00c\x00a\x00s\x00t\x00i\x00n\x00g\x00",  # "begin casting"
    b"h\x00e\x00a\x00l\x00s\x00 \x00y\x00o\x00u\x00",  # "heals you"
    # Guild
    b"l\x00e\x00v\x00e\x00l\x00e\x00d\x00 \x00t\x00o\x00",  # "leveled to"
    b"h\x00a\x00s\x00 \x00j\x00o\x00i\x00n\x00e\x00d\x00",  # "has joined"
    b"h\x00a\x00s\x00 \x00l\x00e\x00f\x00t\x00",  # "has left"
    b"p\x00r\x00o\x00m\x00o\x00t\x00e\x00d\x00",  # "promoted"
    b"k\x00i\x00c\x00k\x00e\x00d\x00",  # "kicked"
    # Auction
    b"a\x00u\x00c\x00t\x00i\x00o\x00n\x00s\x00,\x00",  # "auctions,"
    b"W\x00T\x00S\x00",  # "WTS"
    b"W\x00T\x00B\x00",  # "WTB"
    # System
    b"Y\x00o\x00u\x00 \x00h\x00a\x00v\x00e\x00 \x00e\x00n\x00t\x00e\x00r\x00e\x00d\x00",  # "You have entered"
    b"Y\x00o\x00u\x00 \x00r\x00e\x00c\x00e\x00i\x00v\x00e\x00",  # "You receive"
    b"Y\x00o\x00u\x00 \x00g\x00a\x00i\x00n\x00",  # "You gain"
    b"E\x00x\x00p\x00e\x00r\x00i\x00e\x00n\x00c\x00e\x00",  # "Experience"
    # Tell - inbound and outbound
    b"t\x00e\x00l\x00l\x00s\x00 \x00y\x00o\x00u\x00,\x00",  # "tells you,"
    b"Y\x00o\x00u\x00 \x00t\x00o\x00l\x00d\x00",  # "You told"
    b"Y\x00o\x00u\x00 \x00t\x00e\x00l\x00l\x00",  # "You tell"
    # Say/Shout
    b"s\x00a\x00y\x00s\x00,\x00",  # "says,"
    b"s\x00h\x00o\x00u\x00t\x00s\x00,\x00",  # "shouts,"
    # OOC - out of character
    b"o\x00u\x00t\x00 \x00o\x00f\x00 \x00c\x00h\x00a\x00r\x00a\x00c\x00t\x00e\x00r\x00",  # "out of character"
    # More combat patterns
    b"Y\x00o\x00u\x00 \x00s\x00l\x00a\x00s\x00h\x00",  # "You slash"
    b"Y\x00o\x00u\x00 \x00c\x00r\x00u\x00s\x00h\x00",  # "You crush"
    b"Y\x00o\x00u\x00 \x00p\x00i\x00e\x00r\x00c\x00e\x00",  # "You pierce"
    b"Y\x00o\x00u\x00 \x00b\x00a\x00s\x00h\x00",  # "You bash"
    b"h\x00i\x00t\x00s\x00 \x00y\x00o\x00u\x00",  # "hits you"
    b"m\x00i\x00s\x00s\x00e\x00s\x00",  # "misses"
]


def _extract_line_at(data: bytes, pos: int, max_len: int = 400) -> str | None:
    """Extract UTF-16-LE line around position.

    Message format discovered:
    [4 bytes hash][c1 01 = ǁ][10 bytes nulls][4 bytes length][UTF-16-LE text]
    """
    # Method 1: Try to use the length-prefixed format
    # Look backwards for the separator (c1 01) + header pattern
    search_start = max(0, pos - max_len)
    search_chunk = data[search_start:pos]

    # Find the last c1 01 before our position
    sep_pos = search_chunk.rfind(b"\xc1\x01")
    if sep_pos >= 0:
        abs_sep = search_start + sep_pos + 2  # Position after c1 01
        # Check if we have the header structure: 10 nulls + 4 byte length
        if abs_sep + 14 <= len(data):
            header = data[abs_sep:abs_sep+14]
            # Should be mostly nulls then a length
            if header[:8] == b"\x00" * 8:  # At least 8 nulls
                try:
                    msg_len = int.from_bytes(data[abs_sep+10:abs_sep+14], 'little')
                    if 5 < msg_len < 500:
                        text_start = abs_sep + 14
                        text_end = text_start + (msg_len * 2)
                        if text_end <= len(data) and text_start < pos < text_end + 50:
                            text = data[text_start:text_end].decode("utf-16-le", errors="replace")
                            text = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text).strip()
                            if len(text) > 10:
                                return text
                except:
                    pass

    # Method 2: Fallback - scan for boundaries
    start = pos
    while start > 0 and start > pos - max_len:
        two_bytes = data[start-2:start]
        # Stop at null-null, newline, or high control chars that indicate structure
        if two_bytes == b"\x00\x00":
            break
        if two_bytes in (b"\x0a\x00", b"\x0d\x00"):
            break
        # Stop if we hit the separator marker
        if two_bytes == b"\xc1\x01":
            # Skip past the header (14 bytes: 10 nulls + 4 length)
            start = start + 14
            break
        start -= 2

    # Find end
    end = pos
    while end < len(data) and end < pos + max_len:
        two_bytes = data[end:end+2]
        if two_bytes == b"\x00\x00":
            break
        if two_bytes in (b"\x0a\x00", b"\x0d\x00"):
            break
        end += 2

    if end - start < 20:
        return None

    try:
        text = data[start:end].decode("utf-16-le", errors="replace")
        text = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text).strip()
        return text if len(text) > 10 else None
    except Exception:
        return None


def _clean_message(text: str) -> str:
    """Clean up message text, removing garbage and extracting readable content."""
    # Remove color codes like <color=#009C00>
    text = re.sub(r"<color=[^>]+>", "", text)
    text = re.sub(r"</color>", "", text)

    # Clean up item links but preserve item name
    # <link="item|43e9d5b85dbdc81fa268...">Item Name</link>
    text = re.sub(r'<link="[^"]+">([^<]+)</link>', r"[\1]", text)

    # Remove other XML-like tags
    text = re.sub(r"<[^>]+>", "", text)

    # Normalize whitespace
    text = re.sub(r"\s+", " ", text).strip()

    return text


def _classify_channel(text: str) -> str:
    """Classify message channel based on content. Order matters - first match wins."""
    for channel, patterns in CHANNEL_PATTERNS:
        for pattern in patterns:
            if pattern.search(text):
                return channel
    return "unknown"


def _is_sample_data(text: str) -> bool:
    """Check if message looks like sample/tutorial data."""
    # Check for known sample data names
    if SAMPLE_DATA_NAMES.search(text):
        return True
    # Filter class/ability help text
    if text.startswith("Experienced "):
        return True
    # Filter garbage - too many non-printable or unusual chars
    non_printable = sum(1 for c in text if ord(c) < 32 or ord(c) > 126)
    if non_printable > len(text) * 0.3:
        return True
    # Filter high noise ratio (lots of special chars, minimal words)
    alpha_ratio = sum(1 for c in text if c.isalpha()) / max(len(text), 1)
    if alpha_ratio < 0.4:
        return True
    return False


def scan_chat_regions(
    handle,
    *,
    max_regions: int | None = None,
    max_bytes: int = 5_000_000_000,  # 5GB - scan everything
    target_regions: list[int] | None = None,  # If set, only scan these bases
) -> Iterator[ChatMessage]:
    """Scan memory regions for chat messages."""
    scanned = 0
    total_bytes = 0
    seen_texts: set[str] = set()

    for base, size, _prot, typ in iter_regions(handle):
        if typ != MEM_PRIVATE:
            continue
        # Allow larger regions - chat might be anywhere
        if size < 4096 or size > 100_000_000:
            continue

        # If targeting specific regions, skip others
        if target_regions and base not in target_regions:
            continue

        scanned += 1
        if max_regions and scanned > max_regions:
            break

        # Read full region
        data = read_memory(handle, base, min(size, 50_000_000))
        if not data:
            continue

        total_bytes += len(data)
        if total_bytes > max_bytes:
            break

        # Search for all indicators
        for indicator in CHAT_INDICATORS:
            idx = 0
            while True:
                pos = data.find(indicator, idx)
                if pos < 0:
                    break
                idx = pos + 2

                raw = _extract_line_at(data, pos)
                if not raw:
                    continue

                # Deduplicate
                if raw in seen_texts:
                    continue
                seen_texts.add(raw)

                text = _clean_message(raw)
                if len(text) < 15:
                    continue

                # Filter out sample/tutorial data
                if _is_sample_data(text):
                    continue

                channel = _classify_channel(text)

                yield ChatMessage(
                    channel=channel,
                    text=text,
                    raw=raw,
                    address=base + pos,
                    region_base=base,
                )


def capture_chat(
    pid: int | None = None,
    *,
    channels: list[str] | None = None,
    max_messages: int = 10000,
    target_regions: list[int] | None = None,
) -> list[ChatMessage]:
    """Capture chat messages from game memory.

    Args:
        pid: Process ID (auto-detected if None)
        channels: Filter to specific channels (all if None)
        max_messages: Maximum messages to return
        target_regions: If set, only scan these memory region bases (much faster)

    Returns:
        List of ChatMessage objects
    """
    pid = pid or find_process()
    if not pid:
        raise RuntimeError("mnm.exe is not running")

    handle = open_process(pid)
    messages: list[ChatMessage] = []

    try:
        for msg in scan_chat_regions(handle, target_regions=target_regions):
            if channels and msg.channel not in channels:
                continue
            messages.append(msg)
            if len(messages) >= max_messages:
                break
    finally:
        close_process(handle)

    return messages


def save_chat_log(
    messages: list[ChatMessage],
    output_path: str | Path,
    *,
    format: str = "json",
) -> Path:
    """Save captured messages to file.

    Args:
        messages: List of ChatMessage objects
        output_path: Output file path
        format: "json", "txt", or "csv"

    Returns:
        Path to saved file
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if format == "json":
        data = {
            "captured_at": datetime.now().isoformat(),
            "message_count": len(messages),
            "messages": [m.to_dict() for m in messages],
        }
        output_path.write_text(json.dumps(data, indent=2, ensure_ascii=False))

    elif format == "txt":
        lines = []
        for m in messages:
            lines.append(f"[{m.channel.upper()}] {m.text}")
        output_path.write_text("\n".join(lines), encoding="utf-8")

    elif format == "csv":
        import csv
        with output_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(["timestamp", "channel", "text", "address"])
            for m in messages:
                writer.writerow([m.timestamp.isoformat(), m.channel, m.text, hex(m.address)])

    else:
        raise ValueError(f"Unknown format: {format}")

    return output_path


def poll_new_messages(
    state: dict,
    *,
    pid: int | None = None,
    channels: list[str] | None = None,
) -> list[ChatMessage]:
    """Poll for new messages since last call.

    Args:
        state: State dict (modified in place)
        pid: Process ID
        channels: Filter channels

    Returns:
        New messages since last poll
    """
    pid = pid or find_process()
    if not pid:
        return []

    handle = open_process(pid)
    seen = state.setdefault("seen_texts", set())
    new_messages: list[ChatMessage] = []

    try:
        for msg in scan_chat_regions(handle, max_regions=500):
            if channels and msg.channel not in channels:
                continue
            if msg.raw in seen:
                continue
            seen.add(msg.raw)
            new_messages.append(msg)
    finally:
        close_process(handle)

    return new_messages


# CLI interface
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Capture MnM chat messages")
    parser.add_argument("--channels", nargs="+", help="Filter channels")
    parser.add_argument("--output", "-o", help="Output file path")
    parser.add_argument("--format", "-f", choices=["json", "txt", "csv"], default="json")
    parser.add_argument("--max", "-m", type=int, default=1000, help="Max messages")
    args = parser.parse_args()

    print("Capturing chat messages from MnM...")
    messages = capture_chat(channels=args.channels, max_messages=args.max)

    print(f"Found {len(messages)} messages")

    # Group by channel
    by_channel: dict[str, list[ChatMessage]] = {}
    for m in messages:
        by_channel.setdefault(m.channel, []).append(m)

    for channel, msgs in sorted(by_channel.items(), key=lambda x: -len(x[1])):
        print(f"  {channel}: {len(msgs)}")

    # Print samples
    print("\nSample messages:")
    for channel, msgs in by_channel.items():
        print(f"\n[{channel.upper()}]")
        for m in msgs[:3]:
            text = m.text[:70] + "..." if len(m.text) > 70 else m.text
            print(f"  {text}")

    # Save if output specified
    if args.output:
        path = save_chat_log(messages, args.output, format=args.format)
        print(f"\nSaved to {path}")
