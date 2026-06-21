# Frida Scripts for IL2CPP Extraction

This directory contains Frida scripts for runtime extraction of IL2CPP metadata and field offsets.

## Prerequisites

```bash
pip install frida frida-tools
```

For TypeScript scripts (optional):
```bash
npm install frida-il2cpp-bridge
npm install -g frida-compile
```

## Scripts

### extract_metadata.js

Scans process memory for decrypted IL2CPP metadata (magic `0xFAB11BAF`).

```bash
# Attach to running game
frida -n mnm.exe -l extract_metadata.js --no-pause

# Output: /tmp/mnm_metadata_v39_0.dat (if found)
```

**Note**: If metadata is decrypted per-field (not as a full buffer), this may not find a complete dump. In that case, use `il2cpp_reflect.ts` instead.

### il2cpp_reflect.ts

Uses frida-il2cpp-bridge for runtime reflection to extract type information without needing decrypted metadata files.

```bash
# Compile TypeScript to JavaScript
frida-compile il2cpp_reflect.ts -o _agent.js

# Run
frida -n mnm.exe -l _agent.js --no-pause

# Output: /tmp/mnm_il2cpp_offsets.json
```

## Workflow Integration

These scripts are integrated into the main CLI:

```bash
# Option 1: Parse existing Il2CppDumper output (recommended)
python mnm_client_db.py --extract-offsets

# Option 2: Controlled experiment (no external tools)
python mnm_client_db.py --controlled-discovery-prepare
# Send messages in-game...
python mnm_client_db.py --controlled-discovery-scan

# Option 3: Direct Frida extraction
python -m client_re.extract_offsets --frida
```

## Output

All scripts output JSON that can be merged into `client_re/mnmlib/combat_struct.json`:

```json
{
  "entry": {
    "text_offset": 24,
    "channel_offset": 32,
    "timestamp_offset": 40
  }
}
```

## Security Notes

- These scripts only READ memory; they do not modify the game
- Frida may be detected by anti-cheat systems
- For production use, prefer offline extraction via Il2CppDumper
- Run in non-competitive contexts (practice server, solo play)

## References

- [frida-il2cpp-bridge](https://github.com/vfsfitvnm/frida-il2cpp-bridge)
- [Il2CppDumper](https://github.com/Perfare/Il2CppDumper)
- [Il2CppInspectorRedux](https://github.com/LukeFZ/Il2CppInspectorRedux) (v39 support)
