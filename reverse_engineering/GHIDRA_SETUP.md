# Ghidra Setup - Quick Start Guide

## Prerequisites

✅ **Ghidra is downloaded and extracted** (in `ghidra_11.2.1_PUBLIC/`)
✅ **GameAssembly.dll is ready** (in this directory)
✅ **Chat addresses captured** (in `chat_addresses.txt`)

⚠️ **Java 17+ required** - See `INSTALL_JAVA.md` if not installed

## Step 1: Launch Ghidra

### On Windows:
```cmd
cd C:\Users\84dan\Projects\mnm-item-db\reverse_engineering
ghidra_11.2.1_PUBLIC\ghidraRun.bat
```

Or double-click: `ghidra_11.2.1_PUBLIC\ghidraRun.bat`

### On Linux/Mac:
```bash
cd reverse_engineering
./ghidra_11.2.1_PUBLIC/ghidraRun
```

**First launch takes ~30 seconds** - be patient!

## Step 2: Create New Project

1. Ghidra opens → File → **New Project**
2. Select: **Non-Shared Project**
3. Click **Next**
4. Project Name: `MnM_ReverseEngineering`
5. Project Directory: Browse to `C:\Users\84dan\Projects\mnm-item-db\reverse_engineering`
6. Click **Finish**

## Step 3: Import GameAssembly.dll

1. File → **Import File**
2. Navigate to: `C:\Users\84dan\Projects\mnm-item-db\reverse_engineering\GameAssembly.dll`
3. Click **Select File to Import**
4. Format should auto-detect as: **Portable Executable (PE)**
5. Click **OK**
6. When prompted "Would you like to analyze now?": Click **Yes**
7. Analysis Options dialog appears:
   - Use **default settings** (all checkboxes)
   - Click **Analyze**

**⏱️ This takes 10-15 minutes!** Ghidra will analyze the 96MB DLL.

Progress shown in bottom-right corner. You can minimize Ghidra and come back later.

## Step 4: While Analysis Runs...

Read these guides:
- `REVERSE_ENGINEERING_GUIDE.md` - Complete walkthrough
- `GHIDRA_QUICK_REFERENCE.md` - Keyboard shortcuts
- `chat_addresses.txt` - Your starting points

## Step 5: Once Analysis Completes

Double-click `GameAssembly.dll` in the project to open it.

You'll see:
- **Left panel:** Assembly listing
- **Middle:** Function list
- **Right:** Decompiler (C pseudo-code)

## Your First Search

Let's practice with a simple search:

1. Press **S** (Search)
2. Select: **For Strings...**
3. Minimum Length: **5**
4. Click **Search**
5. Wait for string scan to complete
6. Browse the results - look for anything chat-related

## Using Chat Addresses

Open `chat_addresses.txt` to see actual chat memory locations:

```
Message: Panic says, "Hail, Karpal."
Runtime Address: 0x282f6f595c0
```

**Note:** These are runtime heap addresses, NOT in GameAssembly.dll.

This means:
- ❌ Can't navigate directly to them in Ghidra
- ✅ Use them with x64dbg for dynamic analysis
- ✅ Look for functions that ALLOCATE and WRITE to heap

## Finding the Chat Function

Three approaches (see `REVERSE_ENGINEERING_GUIDE.md` for details):

### Approach A: Search for recv() calls
```
1. Search → For Instruction Patterns
2. Enter: CALL
3. Find calls to recv/recvfrom
4. Trace upward to packet handlers
```

### Approach B: String format patterns
```
1. Search → For Strings
2. Look for: "%s says", "%s tells"
3. Find References to these strings
4. The function using them formats chat
```

### Approach C: Look for Method$ names
```
1. Window → Functions
2. Filter box: "Method$"
3. Look for: ChatHandler, ChatManager, ProcessMessage
```

## Keyboard Shortcuts You'll Use

| Key | Action |
|-----|--------|
| **G** | Go to address |
| **S** | Search |
| **Ctrl+Shift+F** | Find references |
| **L** | Rename function/variable |
| **;** | Add comment |
| **Ctrl+E** | Decompile (if not showing) |

## Getting Help

If stuck:
- Check `GHIDRA_QUICK_REFERENCE.md`
- Read official docs: https://ghidra-sre.org/courses/
- Export function decompilation to share for advice

## Expected Timeline

- **Setup & import:** 15-20 minutes (automated)
- **Learning Ghidra:** 2-4 hours
- **Finding chat function:** 4-12 hours (varies by experience)

## Success Looks Like

Once you find a candidate function:
1. Note its Ghidra address (e.g., `0x180ABC123`)
2. Convert to runtime address
3. Create Frida hook
4. Test in-game
5. If captures chat: **YOU WIN!**

## Next Steps

1. Wait for analysis to finish
2. Open `REVERSE_ENGINEERING_GUIDE.md`
3. Start exploring with the search techniques
4. Document findings as you go

Good luck! This is real reverse engineering - take your time and be methodical.
