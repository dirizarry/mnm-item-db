# Agent Brief — Radar / Map Overlay Accuracy

**Goal:** the radar (`map_overlay.py`) already shows player + mob positions live and is on the
right track; fine-tune it for *positional accuracy*. It is NOT broken — tune it.

## Owns (edit only these)
- `map_overlay.py`
- `client_re/frida_map.js`
- may READ `client_re/roster.py` (reuse its `IdentityTracker` to color dots by tier).
Do NOT edit dps files, captures, `mnm_connect.py`, `zone_mapper.py`, or `reverse_engineering/scripts/mnm_re.py`.

## Environment
- Game `mnm.exe` is running; pid is auto-detected/reconnected via `client_re/mnm_connect.py`
  (`ClientManager`). NEVER hardcode a pid (ASLR base + pid change every launch).
- Frida 17.15.1. Module base: `Process.findModuleByName("GameAssembly.dll")`.
- IL2CPP: String len i32 @+0x10, UTF-16 @+0x14; arrays len@+0x18 data@+0x20.
- Run the overlay with `python map_overlay.py --debug`; `--windowed` for a normal debug window.

## Data sources (already mapped — offsets are RVAs, addr = base+RVA)
- Spawn: `SetEntityValuesFromPacket` 0x590D00 — pkt+0x10 id(i32), +0x14 etype(u16:
  0=player,1=NPC,3=corpse,4=harvest,6=object), +0x18 name(String*), pos x@+0x60 / y@+0x64 /
  z@+0x68, heading@+0x6c, scale@+0xdc.
- Live movement: `UpdatePosition` 0x62BB30 — a0=entityId(i32), a1=PositionSyncGoalData* with
  x@+0x08 / y@+0x0c / z@+0x10 / heading@+0x14 (**degrees**). (`HandlePositionUpdateNew` 0x330940 calls it.)
- Self: local-player static `**(GA_base + 0x564A6C8 + 0xb8)` (poll ~250ms) + `get_IsMine` 0x5E8AB0
  (MASK `retval & 0xff` — bool is in AL only; reading the full int marks ~30 other players as self).
- Self movement (movement only, NOT zone-in): `UpdateMyPosition` 0x62B2B0 (a0=myId, a3=Vector3*).
- Zone change: `LoadFromEnterZonePacket` 0x58E180 (resets self + clears entities).
- **Horizontal plane = (X, Z)** (components 0 and 2); **Y = height**. Heading in degrees.

## Accuracy targets to investigate
1. **Coordinate ground truth:** check whether M&M has a `/loc` (or similar) location readout; if so use it
   to verify the plane mapping, axis signs, and scale. Otherwise cross-check against known landmarks.
2. **Orientation:** confirm North-is-up and that the player heading arrow points the real facing
   (not mirrored / 90°-or-180° off). Verify entity bearings match what's on screen.
3. **Scale:** world-units → radar-pixels mapping; verify a known distance reads correctly; tune zoom range.
4. **Update coverage:** do ALL nearby entities get position updates, or do some go stale/frozen?
   (Check whether `UpdatePosition` fires for every visible mob; add a source if some are missed.)
5. **Track list:** distance + 8-point compass bearing correctness vs actual.
6. **Height / multi-level zones:** how Y is shown/filtered; entities above/below.
7. **Stale handling:** despawn + timeout tuning so dead/out-of-range entities clear promptly.
8. **Smoothing:** jitter vs lag on moving dots (interpolation if needed).

## Validate
- Live: radar dots vs actual on-screen mob positions; `/loc` vs the player dot; landmark cross-checks.
- Keep M-hotkey toggle, consider-color, drag/resize/wheel-zoom, and ClientManager auto-reconnect working.
- `node --check client_re/frida_map.js`; `python -m py_compile map_overlay.py`.

## Constraint (shared with the DPS agent if both run)
Ghidra project `reverse_engineering\MnM_ReverseEngineering` is SINGLE-PROCESS LOCKED. Check
`client_re/dumps/il2cpp/ghidra_out/` for existing decompiles FIRST; if a new one is needed, retry on
lock contention and never run two `analyzeHeadless` invocations at once. Headless command:
`& "...\ghidra_11.2.1_PUBLIC\support\analyzeHeadless.bat" "...\reverse_engineering" "MnM_ReverseEngineering" -process "GameAssembly.dll" -noanalysis -readOnly -scriptPath "...\reverse_engineering\scripts" -postScript "mnm_re.py" decompile "...\client_re\dumps\il2cpp\ghidra_out" "...\client_re\dumps\il2cpp\methods_map.json" 1 "<targets.json>"`
