# Agent Brief — DPS Meter Accuracy

**Goal:** the DPS meter (`dps_overlay.py`) already parses combat live and ranks friend/foe correctly;
fine-tune it for *numerical accuracy*. It is NOT broken — tune it.

## Owns (edit only these)
- `dps_overlay.py`
- `client_re/frida_dps.js`
- `client_re/roster.py` (identity/friend-foe; edit if classification needs tuning)
Do NOT edit map files, captures, `mnm_connect.py`, `zone_mapper.py`, or `reverse_engineering/scripts/mnm_re.py`.

## Environment
- Game `mnm.exe` running; pid auto-detected/reconnected via `client_re/mnm_connect.py`. Never hardcode a pid.
- Frida 17.15.1. IL2CPP String: len i32 @+0x10, UTF-16 @+0x14.
- `python dps_overlay.py --replay` feeds `data/client/chat_snapshot.json` through the parser (no game) and
  prints the table — primary accuracy harness. `--self-test` runs parser assertions (keep at 15/15).

## Data source
`ReceiveChatMessage` 0x314100 (a0=String msg, a1=channel int). Combat `Channel` ids:
- 19–23 CombatHit{Mine,Victim,Pet,Other,OtherPlayer}; 24–28 CombatMiss*.
- 30–34 AbilityHitBenefit* (heals/buffs); 35–39 AbilityHitDetriment* (**spell damage**).
- 40–43 DamageShieldHit*; 44–48 AbilityMiss*; 49–53 AbilityResist*.
- 59–100 Buff{Tick,Apply,Fade}{Benefit,Detriment}* — **BuffTickDetriment = periodic DoT damage; BuffTickBenefit = HoT healing.**
- 102–108 Death*; 87 Experience; 88 Loot; etc.
Parser regexes + channel sets are in `dps_overlay.py`. Friend/foe is via `roster.py` (self/pet/group/guild
from `get_IsMine` 0x5E8AB0, `get_IsInMyParty` 0x5E8970, `UpdateGuild` 0x5FF5F0, spawn etype 0x590D00+0x14;
MASK these bool returns with `& 0xff`).

## Accuracy targets to investigate
1. **Count exactly once, correct amount:** every damage line credited once; handle elemental/"Magic Damage",
   "(N absorbed)", and crit lines (verify crit detection + that absorbed amounts aren't mis-summed).
2. **DoT / HoT:** are periodic ticks on BuffTickDetriment (damage) and BuffTickBenefit (healing) channels
   counted toward DPS/HPS and attributed to the caster? (Likely the current gap.)
3. **Pet attribution:** pet damage credited to owner vs shown as the pet; confirm pet channels (21/26/32/37/46/51).
4. **Encounter segmentation:** the 5s-gap reset — verify it handles multi-mob pulls and doesn't split/merge
   fights wrongly; confirm total vs current(windowed) DPS math.
5. **Coverage:** ranged/multi-word verbs, all source roles (Mine/Other/OtherPlayer), resists/misses for hit%.
6. **Healing/HPS** correctness and the healers footer.

## Validate (ground truth = the raw chat lines)
- `--replay` on `chat_snapshot.json`: sum the amounts in the raw damage lines and confirm the engine's
  per-combatant totals match (no double-count, no dropped lines). Add unit cases for any new format.
- Live fight: spot-check a few hits against the on-screen combat log.
- Keep `--self-test` green and ClientManager auto-reconnect + group/guild ranking intact.
- `node --check client_re/frida_dps.js`; `python -m py_compile dps_overlay.py client_re/roster.py`.

## Constraint (shared with the radar agent if both run)
Ghidra project is SINGLE-PROCESS LOCKED. Most needed functions are already in
`client_re/dumps/il2cpp/ghidra_out/` — check there first; if a new decompile is needed, retry on lock and
never run two `analyzeHeadless` at once. (Headless command in RADAR_ACCURACY.md / RESUME.md.)
