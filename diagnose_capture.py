#!/usr/bin/env python3
"""Diagnose chat capture - see what we're scanning and missing."""

import sys
from datetime import datetime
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

    print(f"Scanning PID {pid} for 'says,' pattern...")
    print("=" * 60)

    total_regions = 0
    scanned_regions = 0
    skipped_too_small = 0
    skipped_too_large = 0
    skipped_wrong_type = 0
    total_bytes = 0
    regions_with_says = 0
    all_says_count = 0

    says_locations = []

    for base, size, prot, typ in iter_regions(handle):
        total_regions += 1

        if typ != MEM_PRIVATE:
            skipped_wrong_type += 1
            continue
        if size < 4096:
            skipped_too_small += 1
            continue
        if size > 100_000_000:
            skipped_too_large += 1
            continue

        scanned_regions += 1
        data = read_memory(handle, base, min(size, 50_000_000))
        if not data:
            continue

        total_bytes += len(data)

        # Count "says," occurrences
        count = data.count(SAYS_INDICATOR)
        if count > 0:
            regions_with_says += 1
            all_says_count += count

            # Extract a sample
            pos = data.find(SAYS_INDICATOR)
            if pos > 0:
                # Get surrounding text
                start = max(0, pos - 100)
                end = min(len(data), pos + 200)
                try:
                    sample = data[start:end].decode("utf-16-le", errors="replace")
                    sample = sample.replace("\x00", "").strip()[:80]
                    says_locations.append({
                        "base": hex(base),
                        "size": size,
                        "count": count,
                        "sample": sample
                    })
                except:
                    pass

    close_process(handle)

    print(f"\nRegion Statistics:")
    print(f"  Total regions:      {total_regions}")
    print(f"  Scanned:            {scanned_regions}")
    print(f"  Skipped (type):     {skipped_wrong_type}")
    print(f"  Skipped (small):    {skipped_too_small}")
    print(f"  Skipped (>100MB):   {skipped_too_large}")
    print(f"  Total bytes:        {total_bytes / 1_000_000_000:.2f} GB")

    print(f"\n'says,' Pattern Results:")
    print(f"  Regions with 'says,': {regions_with_says}")
    print(f"  Total occurrences:    {all_says_count}")

    if says_locations:
        print(f"\nSample locations (first 10):")
        for loc in says_locations[:10]:
            print(f"  {loc['base']} ({loc['size']//1024}KB) x{loc['count']}: {loc['sample'][:60]}")

    # Now look for specific missing names
    print("\n" + "=" * 60)
    print("Searching for specific missing names...")

    missing_names = ["Psyker", "Hunt", "Clock", "Gaucha", "Deceiver", "Pookyness", "Tom"]

    handle = open_process(pid)
    for name in missing_names:
        name_bytes = name.encode("utf-16-le")
        found = False
        for base, size, prot, typ in iter_regions(handle):
            if typ != MEM_PRIVATE:
                continue
            if size < 4096 or size > 100_000_000:
                continue
            data = read_memory(handle, base, min(size, 50_000_000))
            if data and name_bytes in data:
                found = True
                pos = data.find(name_bytes)
                start = max(0, pos - 20)
                end = min(len(data), pos + 100)
                try:
                    sample = data[start:end].decode("utf-16-le", errors="replace")
                    sample = sample.replace("\x00", "").strip()[:60]
                    print(f"  {name}: FOUND at {hex(base)} - '{sample}'")
                except:
                    print(f"  {name}: FOUND at {hex(base)} (decode error)")
                break
        if not found:
            print(f"  {name}: NOT FOUND in any scanned region")

    close_process(handle)

    return 0

if __name__ == "__main__":
    sys.exit(main())
