#!/usr/bin/env python3
"""
Analyze GameAssembly.dll to find chat-related string references.

This helps identify which functions reference chat-related strings,
narrowing down where to look in a disassembler.
"""

import struct
import re
from pathlib import Path
from collections import defaultdict

DLL_PATH = Path(__file__).parent / "GameAssembly.dll"

def read_dll():
    """Read the DLL file."""
    if not DLL_PATH.exists():
        print(f"ERROR: {DLL_PATH} not found")
        print("Run this from reverse_engineering/ directory")
        return None

    return DLL_PATH.read_bytes()

def find_strings(data, min_length=4):
    """Find ASCII and UTF-16 strings in the binary."""

    # ASCII strings (null-terminated)
    ascii_strings = {}
    pattern = rb'[\x20-\x7E]{' + str(min_length).encode() + rb',}\x00'
    for match in re.finditer(pattern, data):
        offset = match.start()
        string = match.group()[:-1].decode('ascii', errors='replace')
        ascii_strings[offset] = string

    # UTF-16 LE strings
    utf16_strings = {}
    for i in range(0, len(data) - 20, 2):
        # Look for UTF-16 null-terminated strings
        chars = []
        j = i
        while j < len(data) - 1:
            low = data[j]
            high = data[j + 1]

            if low == 0 and high == 0:
                # Null terminator
                if len(chars) >= min_length:
                    try:
                        string = bytes(chars).decode('utf-16-le', errors='replace')
                        if all(c.isprintable() or c.isspace() for c in string):
                            utf16_strings[i] = string
                    except:
                        pass
                break

            if high != 0 or low < 0x20 or low > 0x7E:
                break

            chars.append(low)
            chars.append(high)
            j += 2

            if len(chars) > 1000:  # Sanity check
                break

    return ascii_strings, utf16_strings

def find_chat_strings(ascii_strings, utf16_strings):
    """Filter to chat-related strings."""

    chat_keywords = [
        'say', 'says', 'said',
        'tell', 'tells', 'told',
        'shout', 'shouts',
        'auction', 'auctions',
        'chat', 'message',
        'channel',
        'ooc', 'guild',
        'damage', 'hits', 'misses',
        'you have entered',
        'you receive',
        'WTS', 'WTB'
    ]

    chat_ascii = {}
    for offset, string in ascii_strings.items():
        lower = string.lower()
        if any(kw in lower for kw in chat_keywords):
            chat_ascii[offset] = string

    chat_utf16 = {}
    for offset, string in utf16_strings.items():
        lower = string.lower()
        if any(kw in lower for kw in chat_keywords):
            chat_utf16[offset] = string

    return chat_ascii, chat_utf16

def find_xrefs(data, target_offset, window=4):
    """
    Find potential cross-references to an offset.
    In PE files, offsets are often stored as RVAs (Relative Virtual Addresses).
    """

    # Try different offset formats
    xrefs = []

    # As little-endian DWORD (4 bytes)
    target_bytes = struct.pack('<I', target_offset & 0xFFFFFFFF)

    pos = 0
    while True:
        pos = data.find(target_bytes, pos)
        if pos == -1:
            break
        xrefs.append(pos)
        pos += 1

    return xrefs

def main():
    print("="*70)
    print("GameAssembly.dll String Analysis")
    print("="*70)
    print()

    data = read_dll()
    if not data:
        return 1

    print(f"DLL size: {len(data):,} bytes")
    print()

    print("Scanning for strings...")
    ascii_strings, utf16_strings = find_strings(data, min_length=5)

    print(f"Found {len(ascii_strings):,} ASCII strings")
    print(f"Found {len(utf16_strings):,} UTF-16 strings")
    print()

    print("Filtering for chat-related strings...")
    chat_ascii, chat_utf16 = find_chat_strings(ascii_strings, utf16_strings)

    print(f"Found {len(chat_ascii)} chat-related ASCII strings")
    print(f"Found {len(chat_utf16)} chat-related UTF-16 strings")
    print()

    # Output results
    output_file = Path(__file__).parent / "chat_strings.txt"

    with output_file.open('w', encoding='utf-8') as f:
        f.write("Chat-Related Strings in GameAssembly.dll\n")
        f.write("="*70 + "\n\n")

        f.write("ASCII STRINGS:\n")
        f.write("-"*70 + "\n")
        for offset, string in sorted(chat_ascii.items()):
            f.write(f"0x{offset:08X}: {string}\n")

            # Find potential xrefs
            xrefs = find_xrefs(data, offset, window=4)
            if xrefs:
                f.write(f"  -> Referenced at {len(xrefs)} locations:\n")
                for xref in xrefs[:5]:  # Show first 5
                    f.write(f"     0x{xref:08X}\n")
            f.write("\n")

        f.write("\n" + "="*70 + "\n\n")
        f.write("UTF-16 STRINGS:\n")
        f.write("-"*70 + "\n")
        for offset, string in sorted(chat_utf16.items()):
            f.write(f"0x{offset:08X}: {string}\n\n")

    print(f"Results saved to: {output_file}")
    print()

    # Show some examples
    print("Sample chat-related strings found:")
    print("-"*70)

    for offset, string in list(sorted(chat_ascii.items()))[:10]:
        print(f"  0x{offset:08X}: {string}")

    print()
    print("Next steps:")
    print("  1. Review chat_strings.txt for interesting strings")
    print("  2. Use the offsets to find functions in Ghidra/IDA")
    print("  3. Look for xrefs (cross-references) to these strings")
    print("  4. The function referencing the string likely processes chat")

    return 0

if __name__ == "__main__":
    import sys
    sys.exit(main())
