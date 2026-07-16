# Reverse Engineering Guide: Finding Chat Functions

## Overview

We need to manually reverse engineer GameAssembly.dll to find the chat processing functions. This is the proper MacroQuest-style approach.

## Tools Needed

### 1. Ghidra (Free)
- Download: https://ghidra-sre.org/
- Version: Latest (11.x or newer)
- Requires Java 17+ JDK

### 2. x64dbg (Optional, for dynamic analysis)
- Download: https://x64dbg.com/
- For setting breakpoints and live debugging

## Setup Steps

### Install Ghidra

```bash
# Download from https://ghidra-sre.org/
# Extract to a directory (e.g., C:\Tools\ghidra)

# Launch with:
ghidraRun.bat  # Windows
```

### Create New Project

1. Open Ghidra
2. File → New Project
3. Choose "Non-Shared Project"
4. Name: "MnM Reverse Engineering"
5. Location: This folder (reverse_engineering/)

### Import GameAssembly.dll

1. File → Import File
2. Select `GameAssembly.dll` (in this folder)
3. Format: PE (Portable Executable)
4. Click OK
5. When prompted to analyze: Click "Yes"
6. Use default analysis options
7. **This will take 5-15 minutes** - let it complete

## Finding Chat Functions

### Strategy 1: Start from Memory Addresses

We know chat exists at specific memory addresses from `chat_capture.py`. Use this to work backwards:

1. **Get Chat Memory Address**
   - Run: `python ../data/client/chat_snapshot.json` (if it exists)
   - Or run `chat_capture.py` and note addresses

2. **Convert Runtime Address to File Offset**
   - Runtime base: `0x7ffd9dd10000` (from our tests)
   - File base in Ghidra will be different (usually `0x180000000` for DLL)
   - Offset = Runtime_Addr - Runtime_Base
   - Ghidra_Addr = Ghidra_Base + Offset

3. **Find Xrefs (Cross-References)**
   - In Ghidra, go to the chat string location
   - Right-click → References → Find References to Address
   - This shows which CODE accesses this memory

### Strategy 2: Look for String Formatting Patterns

Chat messages have patterns like:
- "%s says, %s"
- "%s tells you, %s"
- "%s hits %s for %d damage"

Search for:
1. In Ghidra: Search → For Strings
2. Look for format strings with `%s`, `%d`
3. Find xrefs to these strings
4. The function using them likely formats chat

### Strategy 3: Network Packet Handlers

Chat comes from network. Look for:

1. **Search for `recv` calls**
   - In Ghidra: Search → For Instruction Patterns
   - Look for: `CALL recv` or `CALL recvfrom`
   - Find functions that call these

2. **Trace from recv upward**
   - The call stack: `recv()` → `ParsePacket()` → `ProcessChatMessage()`
   - Use Ghidra's function call graph

### Strategy 4: Common IL2CPP Patterns

Unity IL2CPP games have predictable patterns:

1. **Look for Method_* functions**
   - Search for functions named like: `Method$ChatHandler$ProcessMessage`
   - IL2CPP often leaves method names even when obfuscated

2. **String pool references**
   - IL2CPP stores strings in a pool
   - Find the pool, then find what accesses it

3. **Class vtables**
   - Virtual method tables for C# classes
   - ChatManager class will have a vtable

## Ghidra Workflow

### Step 1: Find Interesting Functions

```
Window → Functions
Sort by: Name or Size
Look for:
- Large functions (complex logic)
- Functions with many calls to string operations
- Functions called from network code
```

### Step 2: Analyze a Function

1. Double-click to open in decompiler
2. Look at the C pseudo-code (right panel)
3. Identify string operations:
   - `strcmp`, `strcpy`, `sprintf`
   - String concatenation
4. Look for conditionals checking message type

### Step 3: Set Breakpoint in x64dbg (Dynamic Analysis)

Once you identify a candidate function:

1. Note its address in Ghidra (e.g., `0x180ABC123`)
2. Convert to runtime address:
   - Runtime = GameAssembly_Base + (Ghidra_Addr - 0x180000000)
   - Example: 0x7ffd9dd10000 + (0x180ABC123 - 0x180000000) = 0x7ffd9e3BC123
3. Open x64dbg, attach to mnm.exe
4. Set breakpoint: `bp 0x7ffd9e3BC123`
5. Send chat in game
6. If it hits, you found it!

## What to Look For

### Good Indicators

- ✅ Function takes string parameters
- ✅ Has conditionals checking for "says", "tells", "shout"
- ✅ Calls other functions with formatted strings
- ✅ Has switch/case for message types (enum)
- ✅ Called from network packet handler

### False Positives

- ❌ Audio channel functions (AkChannel*)
- ❌ Debug logging functions
- ❌ UI layout code
- ❌ File I/O operations

## Quick Wins

### 1. Search for Error Messages

```ghidra
Search → For Strings → "error", "failed", "invalid"
```

Error handling often reveals what the code is trying to do.

### 2. Look at Export Table

```ghidra
Window → Exports
```

Even obfuscated DLLs may have some readable exports.

### 3. String Pool Analysis

IL2CPP stores strings in a special section. Find it:

```ghidra
Window → Memory Map
Look for: .text, .rdata, .data sections
.rdata often contains string pool
```

## Expected Time Investment

- **Basic familiarity with Ghidra:** 2-4 hours
- **Finding first candidate function:** 4-8 hours
- **Confirming it's the right function:** 1-2 hours
- **Total:** 1-2 days of focused work

## Next Steps After Finding Function

Once you identify the chat function address:

1. **Document it** in `chat_function.txt`
2. **Create Frida hook** using the exact address
3. **Test in-game** to confirm
4. **Extract the signature** (assembly bytes) for future patching

## Resources

- Ghidra Documentation: https://ghidra-sre.org/courses/
- IL2CPP Reverse Engineering: https://katyscode.wordpress.com/2021/02/23/il2cpp-finding-obfuscated-global-metadata/
- x64 Assembly Reference: https://www.felixcloutier.com/x64/

## Need Help?

If stuck:
1. Share Ghidra screenshots in Discord
2. Export function decompilation
3. Ask specific questions about assembly patterns

The key is patience and systematic exploration. You WILL find it!
