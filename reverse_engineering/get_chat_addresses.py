#!/usr/bin/env python3
"""
Capture chat message addresses from memory to use as starting points in Ghidra.

This bridges the gap between our working memory scanner and manual reverse engineering.
"""

import sys
from pathlib import Path

# Add parent to path for imports
sys.path.insert(0, str(Path(__file__).parent.parent))

from client_re.chat_capture import capture_chat
from client_re.process_io import find_process
import json

def main():
    print("="*70)
    print("Capturing Chat Memory Addresses for Reverse Engineering")
    print("="*70)
    print()

    try:
        pid = find_process()
        print(f"Found mnm.exe (PID {pid})")
    except RuntimeError as e:
        print(f"ERROR: {e}")
        return 1

    print("\nScanning memory for chat messages...")
    print("This will take a few minutes...")
    print()

    messages = capture_chat(pid=pid, max_messages=50)

    print(f"\nFound {len(messages)} chat messages")
    print()

    # Get GameAssembly base address
    try:
        import frida
        device = frida.get_local_device()
        session = device.attach(pid)
        script = session.create_script('''
            const ga = Process.findModuleByName("GameAssembly.dll");
            send({ base: ga.base.toString(), size: ga.size });
        ''')

        result = {}
        def on_message(message, data):
            if message['type'] == 'send':
                result.update(message['payload'])

        script.on('message', on_message)
        script.load()

        import time
        time.sleep(0.5)

        ga_base = int(result['base'], 16)
        ga_size = result['size']

        session.detach()
    except Exception as e:
        print(f"Warning: Could not get GameAssembly base: {e}")
        ga_base = 0x7ffd9dd10000  # Default from our tests
        ga_size = 101588992

    print(f"GameAssembly.dll base: 0x{ga_base:016X}")
    print(f"GameAssembly.dll size: {ga_size:,} bytes")
    print()

    # Convert addresses to offsets
    address_data = []

    for msg in messages:
        runtime_addr = msg.address
        offset_from_base = runtime_addr - ga_base

        # Check if address is within GameAssembly
        in_gameassembly = 0 <= offset_from_base < ga_size

        address_data.append({
            'text': msg.text,
            'channel': msg.channel,
            'runtime_address': hex(runtime_addr),
            'offset_from_base': hex(offset_from_base) if in_gameassembly else 'NOT IN GAMEASSEMBLY',
            'region_base': hex(msg.region_base),
            'in_gameassembly': in_gameassembly
        })

    # Save to JSON
    output_file = Path(__file__).parent / "chat_addresses.json"
    with output_file.open('w') as f:
        json.dump({
            'gameassembly_base': hex(ga_base),
            'gameassembly_size': ga_size,
            'messages': address_data
        }, f, indent=2)

    print(f"Results saved to: {output_file}")
    print()

    # Also save human-readable format
    txt_file = Path(__file__).parent / "chat_addresses.txt"
    with txt_file.open('w', encoding='utf-8') as f:
        f.write("Chat Message Memory Addresses\n")
        f.write("="*70 + "\n\n")
        f.write(f"GameAssembly.dll Base: 0x{ga_base:016X}\n")
        f.write(f"GameAssembly.dll Size: {ga_size:,} bytes\n\n")
        f.write("="*70 + "\n\n")

        for data in address_data:
            f.write(f"Message: {data['text'][:60]}\n")
            f.write(f"Channel: {data['channel']}\n")
            f.write(f"Runtime Address: {data['runtime_address']}\n")
            f.write(f"Offset from GA base: {data['offset_from_base']}\n")
            f.write(f"Region Base: {data['region_base']}\n")
            f.write(f"In GameAssembly: {'YES' if data['in_gameassembly'] else 'NO'}\n")
            f.write("\n")

    print(f"Human-readable format saved to: {txt_file}")
    print()

    # Show statistics
    in_ga = sum(1 for d in address_data if d['in_gameassembly'])
    print(f"Statistics:")
    print(f"  Total messages: {len(address_data)}")
    print(f"  In GameAssembly.dll: {in_ga}")
    print(f"  In other memory: {len(address_data) - in_ga}")
    print()

    if in_ga == 0:
        print("⚠ WARNING: No messages found in GameAssembly.dll!")
        print("Chat data is stored in separate memory regions (heap allocations).")
        print()
        print("For Ghidra analysis:")
        print("  1. Focus on functions that ALLOCATE and WRITE to heap")
        print("  2. Look for malloc/new calls followed by string copy")
        print("  3. Set memory write breakpoints in x64dbg on heap regions")
    else:
        print("Next steps:")
        print("  1. Open GameAssembly.dll in Ghidra")
        print("  2. Use the offsets above to navigate to chat storage")
        print("  3. Find xrefs (cross-references) to those locations")
        print("  4. The xref will show which function writes chat")

    return 0

if __name__ == "__main__":
    sys.exit(main())
