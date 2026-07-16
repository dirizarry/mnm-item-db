#!/usr/bin/env python3
"""
Find the function that writes chat messages to memory.

Approach:
1. Use chat_capture.py to find where chat messages are stored in memory
2. Use Frida MemoryAccessMonitor to watch those addresses for writes
3. When something writes chat, we'll catch the function that did it!

This is how MacroQuest developers reverse engineer games.
