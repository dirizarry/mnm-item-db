# ⚡ START HERE - Reverse Engineering Setup Complete!

## ✅ What's Ready

Everything is set up and ready to go:

### Downloaded & Installed
- ✅ **Ghidra 11.2.1** (405 MB) - Extracted and ready
- ✅ **GameAssembly.dll** (96 MB) - Copied from game
- ✅ **Chat addresses captured** (24 real messages found)

### Analysis Tools
- ✅ `analyze_strings.py` - Find strings in DLL
- ✅ `get_chat_addresses.py` - Capture chat memory locations

### Documentation
- ✅ `README.md` - Project overview
- ✅ `GHIDRA_SETUP.md` - Step-by-step Ghidra setup
- ✅ `REVERSE_ENGINEERING_GUIDE.md` - Complete walkthrough
- ✅ `GHIDRA_QUICK_REFERENCE.md` - Keyboard shortcuts
- ✅ `INSTALL_JAVA.md` - Java installation guide

### Starting Data
- ✅ `chat_addresses.txt` - 24 real chat messages with addresses
- ✅ `chat_addresses.json` - Same data in JSON format

## 🚀 Quick Start (3 Steps)

### Step 1: Install Java (if needed)

Check if you have Java:
```cmd
java -version
```

If not installed, follow: **`INSTALL_JAVA.md`**

Recommended: [Microsoft OpenJDK 21](https://learn.microsoft.com/en-us/java/openjdk/download)

### Step 2: Launch Ghidra

**Easy way:** Double-click `launch_ghidra.bat`

**Manual way:**
```cmd
cd C:\Users\84dan\Projects\mnm-item-db\reverse_engineering
ghidra_11.2.1_PUBLIC\ghidraRun.bat
```

### Step 3: Follow Setup Guide

Open and follow: **`GHIDRA_SETUP.md`**

It will walk you through:
1. Creating a project
2. Importing GameAssembly.dll
3. Running analysis (auto, takes 10-15 min)
4. Your first searches

## 📊 What We Found

### Chat Messages Captured
```
✓ "Panic says, "Hail, Karpal.""
✓ "Stayhigh auctions, "WTB [Polished Iron Boots]""
✓ "You have entered Night Harbor."
...and 21 more
```

### Key Finding
**All chat is in heap memory** (not in GameAssembly.dll static data)

This means:
- Look for functions that **allocate** memory (malloc, new)
- Look for functions that **write** to heap
- Set memory write breakpoints in x64dbg

### GameAssembly.dll Stats
- Size: 96.9 MB
- Exports: 251 (245 obfuscated)
- IL2CPP exports: 0 (completely stripped)
- Base address: `0x7FFD9DD10000` (runtime)

## 📖 Reading Order

1. **START_HERE.md** ← You are here
2. **INSTALL_JAVA.md** (if Java not installed)
3. **GHIDRA_SETUP.md** (launch Ghidra, import DLL)
4. **REVERSE_ENGINEERING_GUIDE.md** (find the function)
5. **GHIDRA_QUICK_REFERENCE.md** (while working)

## 🎯 Your Mission

Find the function in GameAssembly.dll that processes incoming chat messages.

**Three Approaches:**

### Approach A: Trace from recv()
1. Find `recv()` or `recvfrom()` calls
2. Trace upward to packet handler
3. Find chat message processor

### Approach B: String Format Patterns
1. Search for strings like `"%s says, %s"`
2. Find functions that reference them
3. Decompile and analyze

### Approach C: IL2CPP Method Names
1. Search for `Method$Chat*` or `Method$*Message*`
2. Even obfuscated IL2CPP leaves some names
3. Check these functions

## ⏱️ Expected Time

- **Java install:** 5-10 minutes
- **Ghidra setup:** 15 minutes (mostly automated)
- **Learning basics:** 2-4 hours
- **Finding function:** 4-12 hours (first time)

**Total: 1-2 days** of focused work

## 🏆 Success Criteria

You've succeeded when you can:

1. Identify a function address (e.g., `0x180ABC123`)
2. Convert it to runtime address
3. Hook it with Frida
4. Capture chat messages in real-time
5. **No crashes, no lag**

## 🆘 If You Get Stuck

### Can't install Java?
- See `INSTALL_JAVA.md` for 3 different options
- Restart computer after installing

### Ghidra won't launch?
- Check Java version: `java -version`
- Must be Java 17 or newer
- Try running from Command Prompt to see errors

### Analysis taking forever?
- First analysis of a 96MB DLL takes 10-15 minutes
- Check progress in bottom-right corner
- Be patient, it only happens once

### Can't find anything?
- Follow `REVERSE_ENGINEERING_GUIDE.md` step-by-step
- Try all three approaches (recv, strings, methods)
- Consider using x64dbg for dynamic analysis

### Want to give up?
- This is HARD. MacroQuest took years to develop.
- Memory scanning (chat_capture.py) already works
- Real-time isn't critical for most use cases
- But if you persist, you'll learn valuable skills!

## 📁 Directory Structure

```
reverse_engineering/
├── START_HERE.md              ← You are here!
├── README.md                  ← Project overview
├── INSTALL_JAVA.md            ← Java installation
├── GHIDRA_SETUP.md            ← Ghidra setup guide
├── REVERSE_ENGINEERING_GUIDE.md ← Complete walkthrough
├── GHIDRA_QUICK_REFERENCE.md  ← Shortcuts & tips
│
├── launch_ghidra.bat          ← Quick launcher
│
├── GameAssembly.dll           ← Game binary (96 MB)
├── ghidra_11.2.1_PUBLIC/      ← Ghidra installation
│   └── ghidraRun.bat          ← Ghidra launcher
│
├── chat_addresses.txt         ← 24 real chat messages
├── chat_addresses.json        ← Same in JSON
│
├── analyze_strings.py         ← String analysis tool
└── get_chat_addresses.py      ← Address capture tool
```

## 🎓 What You'll Learn

This project teaches:
- ✅ Binary reverse engineering
- ✅ x64 assembly language
- ✅ Memory management & heap allocation
- ✅ Network protocol analysis
- ✅ Game hacking fundamentals
- ✅ Ghidra / IDA Pro usage
- ✅ Debugging with x64dbg
- ✅ IL2CPP Unity internals

**These are professional-level skills used by:**
- Security researchers
- Game cheat developers
- Malware analysts
- Vulnerability researchers

## 💪 You Got This!

Everything is ready. The documentation is complete. The tools are set up.

Now it's up to you to:
1. Install Java
2. Launch Ghidra
3. Follow the guides
4. Find that function!

**Good luck, and enjoy the hunt!** 🎯

---

## Quick Links

- [Install Java](INSTALL_JAVA.md)
- [Setup Ghidra](GHIDRA_SETUP.md)
- [Main Guide](REVERSE_ENGINEERING_GUIDE.md)
- [Ghidra Shortcuts](GHIDRA_QUICK_REFERENCE.md)
- [Project Summary](../CHAT_DECRYPTION_SUMMARY.md)
