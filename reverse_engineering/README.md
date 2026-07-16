# MnM Chat Function Reverse Engineering

## What We're Doing

Finding the exact function in `GameAssembly.dll` that processes incoming chat messages, so we can hook it for real-time chat capture.

## Why This Approach?

After extensive testing, we found:
- ❌ **IL2CPP exports are stripped** - Can't use frida-il2cpp-bridge
- ❌ **Network data is encrypted** - recv() hooks only see encrypted packets
- ❌ **GameAssembly functions crash when hooked** - Obfuscation prevents runtime hooking
- ❌ **Windows/Unity text APIs not used** - DirectX/OpenGL rendering bypasses them
- ✅ **Memory scanning works but is slow** - 17 messages in 311 seconds

**Solution:** Manual reverse engineering to find the chat function, then create a targeted hook.

## Files in This Directory

### Source Material
- `GameAssembly.dll` - The 96MB game DLL to analyze (copied from game directory)

### Analysis Tools
- `analyze_strings.py` - Finds chat-related strings in the DLL
- `get_chat_addresses.py` - Captures current chat memory addresses

### Output
- `chat_strings.txt` - List of chat-related strings found in DLL
- `chat_addresses.json` - Memory addresses where chat currently exists
- `chat_addresses.txt` - Human-readable address list

### Documentation
- `REVERSE_ENGINEERING_GUIDE.md` - Complete step-by-step guide
- `README.md` - This file

## Quick Start

### 1. Install Ghidra

```bash
# Download from: https://ghidra-sre.org/
# Requires Java 17+ JDK

# Windows: Run ghidraRun.bat
# Linux/Mac: Run ghidraRun.sh
```

### 2. Create Ghidra Project

1. Launch Ghidra
2. File → New Project → Non-Shared Project
3. Name: "MnM Reverse Engineering"
4. Import `GameAssembly.dll`
5. Analyze (takes 10-15 minutes)

### 3. Get Starting Points

```bash
# Capture current chat addresses (takes 5 minutes)
python get_chat_addresses.py
```

This creates `chat_addresses.txt` with memory locations of actual chat messages.

### 4. Find Functions in Ghidra

**Method A: From Memory Addresses**
1. Open `chat_addresses.txt`
2. For each address, convert to Ghidra offset
3. In Ghidra: Go To → Address → Enter offset
4. Right-click → References → Find References
5. Functions referencing that address are candidates

**Method B: Network Packet Tracing**
1. Search for `recv` or `recvfrom` calls
2. Trace upward through call graph
3. Look for packet parsing functions
4. Find chat message handler

**Method C: String Format Patterns**
1. Search for format strings: "%s says, %s"
2. Find xrefs to these strings
3. Decompile the function
4. Look for message type switch/case

See `REVERSE_ENGINEERING_GUIDE.md` for detailed instructions.

## Expected Timeline

- **Learning Ghidra basics:** 2-4 hours
- **Initial exploration:** 4-8 hours
- **Finding candidate function:** 4-8 hours
- **Verification:** 1-2 hours

**Total:** 1-2 days of focused work for someone new to reverse engineering.

## What Success Looks Like

Once you find the function:

1. **Note its address** (e.g., `0x180ABC123`)
2. **Convert to runtime address:**
   ```
   Runtime = GameAssembly_Base + (Ghidra_Addr - 0x180000000)
   ```
3. **Create targeted Frida hook:**
   ```javascript
   const chatFunc = ptr("0x7ffd9e3BC123");  // Runtime address
   Interceptor.attach(chatFunc, {
       onEnter: function(args) {
           // args[0], args[1], etc. contain chat data
           const text = args[0].readUtf8String();
           send({ type: "chat", text: text });
       }
   });
   ```

4. **Test in-game** - If it captures chat without crashing, you WIN!

## Alternative: Dynamic Analysis

If static analysis (Ghidra) is too hard:

1. **Use x64dbg** (easier, but less powerful)
2. Attach to mnm.exe
3. Set memory write breakpoint on a chat address from `chat_addresses.txt`
4. Send chat in-game
5. When breakpoint hits, look at call stack
6. Top of stack = function that wrote the chat!

## Need Help?

- Read `REVERSE_ENGINEERING_GUIDE.md` for step-by-step instructions
- Ghidra has excellent documentation: https://ghidra-sre.org/courses/
- Check IL2CPP reverse engineering guides online

## MacroQuest Comparison

MacroQuest for EverQuest uses the same approach:
- Manual reverse engineering of game binary
- Finding memory structures and functions
- Community maintains offsets for each patch
- Decades of accumulated knowledge

We're starting from scratch, but the process is the same.

Good luck! This is real reverse engineering work, and it's how all game hacks/tools are made.
