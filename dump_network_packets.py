#!/usr/bin/env python3
"""Dump raw network packets to analyze encryption/compression."""

import sys
import time
from pathlib import Path
from collections import defaultdict

try:
    import frida
except ImportError:
    print("ERROR: Frida not installed")
    sys.exit(1)

# Simpler Frida script that just dumps packet data
FRIDA_SCRIPT = """
"use strict";

const ws2 = Process.findModuleByName("ws2_32.dll");
const recvfrom = ws2.findExportByName("recvfrom");

let packetCount = 0;
const sizeCounts = {};

Interceptor.attach(recvfrom, {
    onEnter: function(args) {
        this.buf = args[1];
    },
    onLeave: function(retval) {
        const size = retval.toInt32();
        if (size > 0 && size <= 65536) {
            packetCount++;

            // Track packet size distribution
            sizeCounts[size] = (sizeCounts[size] || 0) + 1;

            // Send first 200 bytes of larger packets
            if (size >= 50 && packetCount <= 50) {
                const data = this.buf.readByteArray(Math.min(size, 200));
                send({
                    type: "packet",
                    id: packetCount,
                    size: size,
                    data: Array.from(new Uint8Array(data))
                });
            }
        }
    }
});

rpc.exports = {
    getStats: () => ({ count: packetCount, sizes: sizeCounts })
};

console.log("Hooked recvfrom. Capturing packets...");
"""

def dump_packet(packet_id, size, data):
    """Pretty print a packet."""
    print(f"\n{'='*70}")
    print(f"Packet #{packet_id} ({size} bytes total, showing first {len(data)} bytes)")
    print(f"{'='*70}")

    # Hex dump
    print("\nHex:")
    for i in range(0, len(data), 16):
        chunk = data[i:i+16]
        hex_str = ' '.join(f'{b:02x}' for b in chunk)
        ascii_str = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
        print(f"  {i:04x}  {hex_str:<48s}  {ascii_str}")

    # ASCII extraction
    ascii_strings = []
    current = ""
    for b in data:
        if 32 <= b < 127:
            current += chr(b)
        else:
            if len(current) >= 4:
                ascii_strings.append(current)
            current = ""
    if len(current) >= 4:
        ascii_strings.append(current)

    if ascii_strings:
        print("\nASCII strings found:")
        for s in ascii_strings:
            print(f"  {s}")

    # Check for compression signatures
    if len(data) >= 2:
        if data[0:2] == [0x78, 0x9c]:
            print("\n⚠ Possible zlib compression (0x78 0x9c header)")
        elif data[0:2] == [0x78, 0xda]:
            print("\n⚠ Possible zlib compression (0x78 0xda header)")
        elif data[0:2] == [0x1f, 0x8b]:
            print("\n⚠ Possible gzip compression")

    # Look for chat indicators
    indicators = [
        b"says,", b"tells you", b"auction", b"WTS", b"WTB",
        b"hits", b"damage", b"You have"
    ]
    for ind in indicators:
        ind_bytes = list(ind)
        for i in range(len(data) - len(ind_bytes)):
            if data[i:i+len(ind_bytes)] == ind_bytes:
                print(f"\n✓ Found chat indicator: {ind.decode()}")

def main():
    device = frida.get_local_device()

    # Find mnm.exe
    pid = None
    for proc in device.enumerate_processes():
        if proc.name.lower() == "mnm.exe":
            pid = proc.pid
            print(f"Found {proc.name} (PID {pid})")
            break

    if not pid:
        print("ERROR: mnm.exe not found")
        return 1

    print("Attaching...")
    session = device.attach(pid)
    script = session.create_script(FRIDA_SCRIPT)

    packets = []

    def on_message(message, data):
        if message["type"] == "send":
            payload = message["payload"]

            if payload.get("type") == "packet":
                packet_id = payload["id"]
                size = payload["size"]
                packet_data = payload["data"]

                packets.append((packet_id, size, packet_data))
                dump_packet(packet_id, size, packet_data)

    script.on("message", on_message)
    print("Loading...")
    script.load()

    print("\n" + "="*70)
    print("Capturing network packets...")
    print("ACTION: Move around in game, send chat messages, fight mobs")
    print("Capturing first 50 packets with size >= 50 bytes")
    print("="*70)

    try:
        time.sleep(30)
    except KeyboardInterrupt:
        print("\nInterrupted")

    print("\n" + "="*70)
    print("=== Summary ===")
    print("="*70)

    try:
        stats = script.exports_sync.get_stats()
        print(f"\nTotal packets captured: {stats['count']}")
        print(f"Packets dumped for analysis: {len(packets)}")

        print("\nPacket size distribution:")
        sizes = sorted(stats['sizes'].items(), key=lambda x: -x[1])
        for size, count in sizes[:15]:
            print(f"  {size:4d} bytes: {count:4d} packets")
    except Exception as e:
        print(f"Could not get stats: {e}")

    session.detach()

    # Save packets to file
    output_file = Path("data/client/network_packets_dump.txt")
    output_file.parent.mkdir(parents=True, exist_ok=True)

    with output_file.open("w", encoding="utf-8") as f:
        f.write("Network Packet Dump\n")
        f.write("="*70 + "\n\n")

        for packet_id, size, data in packets:
            f.write(f"Packet #{packet_id} ({size} bytes)\n")
            f.write("-"*70 + "\n")

            # Hex dump
            for i in range(0, len(data), 16):
                chunk = data[i:i+16]
                hex_str = ' '.join(f'{b:02x}' for b in chunk)
                ascii_str = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
                f.write(f"{i:04x}  {hex_str:<48s}  {ascii_str}\n")

            f.write("\n")

    print(f"\nPacket dump saved to: {output_file}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
