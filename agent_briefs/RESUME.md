# Resume — Next Session

Two parallel goals: **radar accuracy** and **DPS accuracy**. Both tools already show correct-looking
live data; this is fine-tuning. Spawn one dedicated agent each from the briefs in this folder:
- [RADAR_ACCURACY.md](RADAR_ACCURACY.md)
- [DPS_ACCURACY.md](DPS_ACCURACY.md)

## Relaunch the live tooling (all auto-detect the game; no pid args)
```
python capture_world.py                 # spawns/positions -> world_log.jsonl + zone maps
python frida_chat_capture.py --direct   # chat/combat/loot -> chat_snapshot.json
python dps_overlay.py                   # DPS meter overlay
python map_overlay.py                   # radar; press M in-game to toggle
```
All run through `ClientManager` (auto-detect + auto-reconnect across game restarts; multi-client follows
the foreground window). The game pid + GameAssembly.dll base change every launch — never hardcode them.

## Can both accuracy agents run simultaneously?
**Yes.** They edit disjoint files (radar: `map_overlay.py`/`frida_map.js`; DPS:
`dps_overlay.py`/`frida_dps.js`/`roster.py`), `methods_map.json` is read-only, and Frida allows many
concurrent sessions on the live game.

**One real blocker: the Ghidra project is SINGLE-PROCESS LOCKED** (`reverse_engineering\MnM_ReverseEngineering`,
program `GameAssembly.dll`). Two simultaneous `analyzeHeadless` runs fail. Mitigation (in both briefs):
check `client_re/dumps/il2cpp/ghidra_out/` for existing decompiles first (most are already there); if a
new one is needed, retry on lock contention and never run two headless invocations at once.

No other conflicts: each restarts only its own overlay window to test; both can attach Frida to the game.

## Quick orientation (durable facts also in memory: network-protocol / metadata-reconstruction)
- Transports: Phoenix/WebSocket = lobby only; **LiteNetLib UDP = game stream** (captured via decoded
  handlers, hooked by RVA — no frida-il2cpp-bridge, it hangs here).
- Channel enum (chat/combat/system categories) is byte-accurate: `data/client/channel_inventory.json`.
- No client navmesh (server-authoritative) — zone maps come from the position cloud (`zone_mapper.py`).
- Gotcha: `get_IsMine`/`get_IsInMyParty` return the bool in AL only — MASK `retval & 0xff`.
