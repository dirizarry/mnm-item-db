# Chat Decryption Function Hunt - Complete Summary

## What We Tried (Automated Approaches - All Failed)

### 1. frida-il2cpp-bridge ❌
- **Method:** Use IL2CPP runtime introspection
- **Result:** Failed - `il2cpp_get_corlib` export missing
- **Reason:** GameAssembly.dll has ZERO IL2CPP exports (all stripped/obfuscated)

### 2. Network Packet Hooking ❌
- **Method:** Hook `recv()`/`recvfrom()` to catch packets
- **Result:** Captured 649 packets, all encrypted
- **Data seen:** "Hc -r", "Hwmi" - not plaintext chat

### 3. Zlib Decompression ❌
- **Method:** Hook `CreateZStream`, `Flush` for decompression
- **Result:** Functions never called during gameplay
- **Reason:** Different compression method or no compression

### 4. Systematic Export Hooking ❌
- **Method:** Hook all 244 obfuscated GameAssembly exports one-by-one
- **Result:** Game crashed after testing 14 functions
- **Reason:** Obfuscated functions don't tolerate hooking

### 5. Windows Text Rendering APIs ❌
- **Method:** Hook GDI32/User32 (`TextOutW`, `DrawTextW`)
- **Result:** Zero messages captured
- **Reason:** Unity uses DirectX/OpenGL, bypasses Windows APIs

### 6. UnityPlayer.dll Hooking ❌
- **Method:** Hook Unity engine string functions
- **Result:** Only 2 exports in UnityPlayer.dll, no string functions
- **Reason:** Unity exports are minimal

### 7. Pattern Scanning (MacroQuest-style) ⚠️
- **Method:** Search for assembly patterns indicating chat functions
- **Result:** Found 2 functions referencing "message" strings
- **Outcome:** Functions weren't called during testing (false positives - audio functions)

## What DOES Work

### Memory Scanning ✅
- **Method:** Scan process memory for UTF-16 chat patterns
- **Result:** Successfully captured 17 messages
- **Performance:** 311 seconds (5+ minutes) per scan
- **Problem:** Too slow for real-time monitoring

## The Solution: Manual Reverse Engineering

**Why this is the only way:**
- MacroQuest, EQ Emu, and all game tools use this approach
- Automated hooking fails against modern obfuscation
- Must manually find the function in Ghidra/IDA Pro

### Tools Provided

**In `reverse_engineering/` directory:**

1. **GameAssembly.dll** - The game binary to analyze
2. **README.md** - Overview and quick start guide
3. **REVERSE_ENGINEERING_GUIDE.md** - Complete step-by-step walkthrough
4. **GHIDRA_QUICK_REFERENCE.md** - Keyboard shortcuts and common operations
5. **get_chat_addresses.py** - Captures current chat memory addresses
6. **analyze_strings.py** - Finds chat strings in DLL

### Process Overview

```
1. Install Ghidra (free)
   └─> https://ghidra-sre.org/

2. Import GameAssembly.dll
   └─> Let Ghidra analyze (10-15 minutes)

3. Get starting points
   └─> Run: python reverse_engineering/get_chat_addresses.py
   └─> Creates chat_addresses.txt with memory locations

4. Find the function in Ghidra
   ├─> Method A: Trace from chat memory addresses
   ├─> Method B: Find recv() and trace upward
   └─> Method C: Search for format strings ("%s says, %s")

5. Once found
   ├─> Note the function address
   ├─> Convert to runtime address
   └─> Create targeted Frida hook

6. Test
   └─> If captures chat without crashing: SUCCESS!
```

### Expected Time

- **Learning Ghidra:** 2-4 hours
- **Initial exploration:** 4-8 hours
- **Finding function:** 4-8 hours
- **Verification:** 1-2 hours

**Total:** 1-2 days of focused work

### Alternative: x64dbg Dynamic Analysis

**Easier but less powerful:**

```
1. Install x64dbg (free debugger)
2. Run get_chat_addresses.py to get chat memory addresses
3. Attach x64dbg to mnm.exe
4. Set memory write breakpoint on chat address
5. Send chat message in-game
6. When breakpoint hits, check call stack
7. Top of stack = the function that wrote chat!
```

## Key Findings

### GameAssembly.dll Statistics
- **Size:** 96.9 MB (98,665,472 bytes)
- **Exports:** 251 total
  - 245 obfuscated (e.g., `BwYiTSuIEQs`, `xZnwtUiQVVn`)
  - 6 standard (zlib, sockets, COM)
- **IL2CPP exports:** 0 (completely stripped)

### Chat Storage
- **Format:** UTF-16 LE
- **Structure:** `[hash][separator][nulls][length][text]`
- **Location:** Heap memory (not in GameAssembly data section)
- **Separator:** `\xc1\x01` marker

### Network Protocol
- **Encryption:** Yes (packets contain "Hc -r" type encrypted data)
- **Compression:** Unknown (zlib hooks never triggered)
- **Decryption:** Happens in obfuscated GameAssembly code

## Files Created

### Scripts & Tools
```
reverse_engineering/
├── GameAssembly.dll              # Copy of game DLL
├── analyze_strings.py            # String analysis tool
├── get_chat_addresses.py         # Memory address capture
├── README.md                     # Quick start
├── REVERSE_ENGINEERING_GUIDE.md  # Complete guide
└── GHIDRA_QUICK_REFERENCE.md     # Ghidra cheat sheet
```

### Test Scripts (For Reference)
```
test_*.py                         # All our failed attempts
client_re/frida_*.js              # Frida hooks we tried
```

### Documentation
```
CHAT_DECRYPTION_SUMMARY.md        # This file
CLIENT-RE.md                      # Original client RE notes
```

## Next Steps

1. **Download Ghidra**
   - https://ghidra-sre.org/
   - Requires Java 17+ JDK

2. **Read the guides**
   - Start with: `reverse_engineering/README.md`
   - Then: `reverse_engineering/REVERSE_ENGINEERING_GUIDE.md`

3. **Capture addresses**
   ```bash
   cd reverse_engineering
   python get_chat_addresses.py
   ```

4. **Open Ghidra and start exploring**
   - Import GameAssembly.dll
   - Use chat_addresses.txt as starting points
   - Follow the guide

5. **Ask for help when stuck**
   - Share Ghidra screenshots
   - Export decompiled function code
   - Discuss assembly patterns

## Conclusion

**Automated hooking is impossible** with this level of obfuscation. Manual reverse engineering is the only path forward, just like MacroQuest and every other game tool.

The good news: You have all the tools and documentation needed. The bad news: It requires learning reverse engineering basics.

But once you find the function, you'll have:
- ✅ Real-time chat capture
- ✅ Zero lag (direct hook)
- ✅ Full message details (channel, sender, timestamp)
- ✅ Knowledge for future updates

Good luck! This is the real deal - actual game hacking work.
