# Client RE status

Last run: 2026-06-21T23:15:40.619357+00:00

## Outputs

- **chat_capture**: `data\client\guild_auction.json`

## Summary

- Chat capture: 110 messages

## Next steps (manual)

1. Install [Il2CppDumper](https://github.com/Perfare/Il2CppDumper); set `MNM_IL2CPP_DUMPER`.
2. Import `client_re/dumps/il2cpp/script.json` into Ghidra with `GameAssembly.dll`.
3. Trace `ChatLibrary` / `ChatMessageEntry` for Option F combat memory harvest.
4. Run `python mnm_client_db.py --resolve-signatures` then `--verify-signatures`.
