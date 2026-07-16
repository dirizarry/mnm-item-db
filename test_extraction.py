#!/usr/bin/env python3
"""Test extraction logic on real memory data."""

import sys
from client_re.process_io import (
    MEM_PRIVATE,
    close_process,
    find_process,
    iter_regions,
    open_process,
    read_memory,
)
from client_re.chat_capture import _extract_line_at, _clean_message, _classify_channel

# UTF-16-LE "says,"
SAYS_INDICATOR = b"s\x00a\x00y\x00s\x00,\x00"

def main():
    pid = find_process()
    if not pid:
        print("ERROR: mnm.exe not running")
        return 1

    handle = open_process(pid)

    print("Testing extraction on 'says,' occurrences...")
    print("=" * 70)

    found = 0
    extracted = 0
    failed = []

    for base, size, prot, typ in iter_regions(handle):
        if typ != MEM_PRIVATE:
            continue
        if size < 4096 or size > 100_000_000:
            continue

        data = read_memory(handle, base, min(size, 50_000_000))
        if not data:
            continue

        # Find all "says," occurrences
        idx = 0
        while True:
            pos = data.find(SAYS_INDICATOR, idx)
            if pos < 0:
                break
            idx = pos + 2
            found += 1

            # Try extraction
            raw = _extract_line_at(data, pos)
            if raw:
                extracted += 1
                text = _clean_message(raw)
                channel = _classify_channel(text)
                print(f"[{channel}] {text[:70]}")
            else:
                # Log failure with context
                start = max(0, pos - 50)
                end = min(len(data), pos + 100)
                context = data[start:end]
                try:
                    ctx_text = context.decode('utf-16-le', errors='replace')[:60]
                except:
                    ctx_text = "<decode error>"
                failed.append(ctx_text)

        if found > 100:  # Limit for testing
            break

    close_process(handle)

    print("\n" + "=" * 70)
    print(f"Found {found} 'says,' occurrences")
    print(f"Successfully extracted: {extracted}")
    print(f"Failed to extract: {found - extracted}")

    if failed:
        print(f"\nFirst 5 failed extractions (context):")
        for f in failed[:5]:
            print(f"  {f}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
