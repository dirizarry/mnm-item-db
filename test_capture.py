#!/usr/bin/env python3
"""Direct test of capture_chat function."""

import time
from client_re.chat_capture import capture_chat

print("Testing capture_chat()...")
start = time.time()

try:
    messages = capture_chat(max_messages=500)
    elapsed = time.time() - start

    print(f"\nCaptured {len(messages)} messages in {elapsed:.1f}s")

    # Group by channel
    by_channel = {}
    for m in messages:
        by_channel.setdefault(m.channel, []).append(m)

    print("\nBy channel:")
    for ch, msgs in sorted(by_channel.items(), key=lambda x: -len(x[1])):
        print(f"  {ch}: {len(msgs)}")

    print("\nFirst 20 messages:")
    for m in messages[:20]:
        print(f"  [{m.channel}] {m.text[:60]}")

except Exception as e:
    print(f"ERROR: {e}")
    import traceback
    traceback.print_exc()
