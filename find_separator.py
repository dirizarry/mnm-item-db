#!/usr/bin/env python3
"""Find the actual message separator pattern."""

import sys
from client_re.process_io import (
    MEM_PRIVATE,
    close_process,
    find_process,
    iter_regions,
    open_process,
    read_memory,
)

# UTF-16-LE "says,"
SAYS_INDICATOR = b"s\x00a\x00y\x00s\x00,\x00"

def main():
    pid = find_process()
    if not pid:
        print("ERROR: mnm.exe not running")
        return 1

    handle = open_process(pid)

    print("Finding message separator patterns...")
    print("=" * 60)

    # Find a "says," and look at bytes before/after
    for base, size, prot, typ in iter_regions(handle):
        if typ != MEM_PRIVATE:
            continue
        if size < 4096 or size > 100_000_000:
            continue

        data = read_memory(handle, base, min(size, 50_000_000))
        if not data:
            continue

        pos = data.find(SAYS_INDICATOR)
        if pos > 50:
            # Show raw bytes around the message
            start = pos - 50
            end = pos + 100
            chunk = data[start:end]

            print(f"\nFound at {hex(base + pos)}")
            print(f"Raw bytes before 'says,':")
            print(chunk[:50].hex(' '))
            print(f"\nAs UTF-16-LE (with escapes):")
            try:
                text = chunk.decode('utf-16-le', errors='replace')
                print(repr(text))
            except:
                pass

            # Look for the separator pattern - go backwards from "says," to find start
            # Find what comes before the player name
            search_start = max(0, pos - 100)
            pre_chunk = data[search_start:pos]

            # The separator seems to end right before the player name or color tag
            # Let's find the last non-letter bytes before the name
            print(f"\n20 bytes immediately before 'says,': {data[pos-20:pos].hex(' ')}")

            # Only show first 3 examples
            if base > 0x1c5d0000000:
                break

    close_process(handle)

    # Now let's look at what ǁ is
    print("\n" + "=" * 60)
    print("Checking separator character 'ǁ' (U+01C1):")
    print(f"  UTF-16-LE bytes: {chr(0x01C1).encode('utf-16-le').hex(' ')}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
