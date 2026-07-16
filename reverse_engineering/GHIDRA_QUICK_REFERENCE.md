# Ghidra Quick Reference for Chat Function Hunting

## Essential Keyboard Shortcuts

| Action | Shortcut | Use Case |
|--------|----------|----------|
| Go to address | `G` | Jump to a specific address/offset |
| Search | `S` | Search for strings, bytes, or patterns |
| Find references | `Ctrl+Shift+F` | Find all references to selected address/function |
| Decompile | `Ctrl+E` or double-click | View C pseudo-code |
| Function graph | `Ctrl+Shift+G` | See function call graph |
| Back/Forward | `Alt+Left/Right` | Navigate history |
| Rename | `L` | Rename function/variable |
| Comment | `;` | Add comment |

## Workflow: Finding Chat Function

### Step 1: Import & Analyze

```
1. File → Import File → Select GameAssembly.dll
2. Format: PE
3. When prompted: YES to analysis
4. Wait 10-15 minutes for analysis to complete
```

### Step 2: Search for Strings

```
Search → For Strings...
- Minimum Length: 5
- Click "Search"
- Look for: "message", "chat", "channel"
- Double-click interesting string
- Right-click → References → Find References to Address
```

### Step 3: Analyze Candidate Function

When you find a function that references a chat string:

```
1. Double-click function name to open it
2. Press Ctrl+E to decompile (if not already shown)
3. Look at the decompiled C code (right panel)
4. Look for:
   - String comparisons (strcmp, strcasecmp)
   - Format strings (sprintf, snprintf)
   - Switch statements (message type checking)
   - Memory allocations (malloc, new)
```

### Step 4: Find Function Callers

```
Right-click function name → References → Show References to...
This shows what calls this function
Work upward to find the network packet handler
```

## Address Conversion

### Ghidra Address → Runtime Address

```
Ghidra typically loads DLLs at: 0x180000000
Game loads GameAssembly at: 0x7ffd9dd10000  (varies)

Formula:
Runtime = GameBase + (GhidraAddr - 0x180000000)

Example:
Ghidra shows function at:  0x180ABC123
Convert to runtime:        0x7ffd9dd10000 + (0x180ABC123 - 0x180000000)
                         = 0x7ffd9e3BC123

Use this address in Frida or x64dbg!
```

### Runtime Address → Ghidra Address

```
Ghidra = 0x180000000 + (Runtime - GameBase)

Example:
chat_addresses.txt shows: 0x7ffd9e3BC123
Convert to Ghidra:        0x180000000 + (0x7ffd9e3BC123 - 0x7ffd9dd10000)
                        = 0x180ABC123
```

## Common Patterns

### Pattern 1: String Comparison for Message Type

```c
if (strcmp(messageType, "say") == 0) {
    processSayMessage(message);
}
else if (strcmp(messageType, "tell") == 0) {
    processTellMessage(message);
}
```

**Look for:** Functions with multiple string comparisons.

### Pattern 2: Switch on Message Type Enum

```c
switch (msg->type) {
    case 0x01:  // SAY
        formatSayMessage(msg);
        break;
    case 0x02:  // TELL
        formatTellMessage(msg);
        break;
    // ...
}
```

**Look for:** Switch statements with many cases.

### Pattern 3: Format String Usage

```c
sprintf(buffer, "%s says, %s", sender, message);
```

**Look for:** Functions calling sprintf/snprintf with format strings.

## Filters and Searches

### Find All Functions

```
Window → Functions
Sort by Name or Size
Filter: (type in search box at top)
```

### Find Function Calls to recv()

```
1. Search → For Instruction Patterns
2. Pattern: "CALL [*]recv"
3. Find all network receive calls
4. Trace upward from there
```

### Find String Pool

```
1. Window → Memory Map
2. Look for .rdata section (read-only data)
3. Browse that section for string constants
```

## Tips for IL2CPP Games

### Method Names

IL2CPP often leaves method names even when obfuscated:

```
Method$ClassName$MethodName_
Method$ChatHandler$ProcessMessage_
```

Search for: `Method$*Chat*` or `Method$*Message*`

### Class Structures

C# classes become C++ classes with vtables:

```c
struct ChatMessage {
    void *vtable;      // Offset 0x00
    char *sender;      // Offset 0x08
    char *text;        // Offset 0x10
    int   channel;     // Offset 0x18
    // ...
};
```

Look for structs with string pointers at predictable offsets.

## Decompiler Tricks

### Improve Decompilation

```
Right-click in decompiler → Edit Function Signature
- Set correct return type
- Name parameters
- Improves readability
```

### Follow Data Flow

```
Click a variable → Right-click → Highlight → Forward Slices
Shows everywhere that variable is used
```

## When You Find It

### Document the Function

```
1. Name it: Right-click → Rename → "ProcessChatMessage"
2. Add comment: Press ';' → Describe what it does
3. Export signature: File → Export → Function Signatures
```

### Test with Frida

```javascript
// In Frida script:
const addr = ptr("0x7ffd9e3BC123");  // Your runtime address

Interceptor.attach(addr, {
    onEnter: function(args) {
        console.log("Chat function called!");
        // Read arguments based on decompiled signature
    }
});
```

### Create Pattern Signature

For future-proofing (when game updates):

```
1. Window → Listing (assembly view)
2. Navigate to function
3. Copy first 16-32 bytes of assembly
4. Use as signature for pattern scanning
```

## Troubleshooting

### "Analysis Not Complete"

Wait longer. Large DLLs take time. Check bottom-right for progress.

### "Can't Find String"

Try both:
- Search → For Strings (searches for readable strings)
- Search → Memory (searches raw bytes)

### "Decompiler Shows Garbage"

Some functions are too complex. Read the assembly instead:
- Window → Listing (left panel shows disassembly)

### "Too Many References"

Filter by context:
- Right-click → References → Advanced
- Filter by read/write/call

## Resources

- Official Ghidra Courses: https://ghidra-sre.org/courses/
- Ghidra Cheat Sheet: https://github.com/NationalSecurityAgency/ghidra/wiki
- x64 Assembly Reference: https://www.felixcloutier.com/x64/

## Next Steps

Once you identify the function:
1. Document it in `reverse_engineering/FINDINGS.md`
2. Create targeted Frida hook
3. Test with real chat messages
4. Success!
