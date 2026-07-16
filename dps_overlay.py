#!/usr/bin/env python3
"""
Real-time DPS-meter overlay for "Monsters and Memories" (mnm.exe).

Data source: the IL2CPP method Client.ReceiveChatMessage(string, int) at
RVA 0x314100 in GameAssembly.dll, hooked live with Frida via
client_re/frida_dps.js (same proven technique as frida_chat_direct.js).

Combat lines arrive tagged with a Channel enum int. We parse source / target /
amount / ability / heal out of the text, use the channel to disambiguate the
source<->target role, maintain per-combatant rolling stats, and render them in a
transparent, always-on-top, click-through overlay anchored over the game window.

Usage:
    python dps_overlay.py                       # attach to live mnm.exe, show overlay
    python dps_overlay.py --pid 35456           # attach to a specific pid
    python dps_overlay.py --replay              # feed chat_snapshot.json through the parser (no game, no overlay)
    python dps_overlay.py --replay --overlay    # replay AND show the overlay (parser/overlay smoke test)
    python dps_overlay.py --self-test           # run built-in parser assertions and exit

Overlay controls: black background = transparent (Windows transparentcolor).
The window is click-through so it never steals focus or blocks the game.
"""

from __future__ import annotations

import argparse
import json
import queue
import re
import sys
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).parent
SNAPSHOT_PATH = ROOT / "data" / "client" / "chat_snapshot.json"
AGENT_PATH = ROOT / "client_re" / "frida_dps.js"
PROCESS_NAME = "mnm.exe"

# Shared auto-detect / auto-reconnect / multi-client connection layer.
sys.path.insert(0, str(ROOT / "client_re"))
from mnm_connect import ClientManager, foreground_pid as _mgr_foreground_pid  # noqa: E402
# Real group/guild/self identity tracker (replaces the old name heuristic).
from roster import IdentityTracker, tier_rank, is_friendly_tier  # noqa: E402

# Sliding window (seconds) for "current" DPS, and the idle gap that ends an encounter.
WINDOW_SECONDS = 5.0
# 10s idle = end of fight (EQ-meter convention). 5s splits a single melee fight
# into fragments because the hooked combat channels see natural lulls; tune live
# with --encounter-gap.
ENCOUNTER_GAP = 10.0
# Floor for the DPS/HPS denominator: a 2-hit burst spanning <1s must not report
# thousands of DPS. Display duration is still the real elapsed time.
MIN_DPS_DURATION = 1.0
TOP_N = 12  # show a full group (friendlies ranked first) plus a few enemies
UI_HZ = 8  # overlay refresh rate

# Persistent parse history -- each finished encounter is appended here as one JSON
# line so players can keep / review / share their damage parses. Live mode saves
# automatically (disable with --no-save); replay saves only with --save-parses.
PARSES_DIR = ROOT / "data" / "client" / "parses"
PARSE_LOG = PARSES_DIR / "parses.jsonl"
# Don't log trivial blips: keep an encounter only if it dealt real damage AND ran
# at least a moment (a single stray hit between fights isn't an "encounter").
MIN_ENCOUNTER_DAMAGE = 50
MIN_ENCOUNTER_SECONDS = 3.0

# ---------------------------------------------------------------------------
# Channel classification
# ---------------------------------------------------------------------------
# Combat damage hit channels and who the *source* is.
#   19 CombatHitMine            -> source = YOU
#   20 CombatHitVictim          -> target = YOU (source = NPC/other in text)
#   21 CombatHitPet             -> source = your pet
#   22 CombatHitOther           -> source = NPC (text-derived)
#   23 CombatHitOtherPlayer     -> source = other player (text-derived)
HIT_CHANNELS = {19, 20, 21, 22, 23}
MISS_CHANNELS = {24, 25, 26, 27, 28}
# Ability hits: 30-34 Benefit (heals/buffs), 35-39 Detriment (damage).
ABILITY_HIT_CHANNELS = set(range(30, 40))
DAMAGE_SHIELD_CHANNELS = {40, 41, 42, 43}
ABILITY_MISS_CHANNELS = set(range(44, 49))
ABILITY_RESIST_CHANNELS = set(range(49, 54))

# "Pet" channels: your pet is the source.
PET_CHANNELS = {21, 26, 32, 37, 46, 51}

# Periodic-tick channels (authoritative enum, client_re/dumps/il2cpp/channel_values_final.json):
#   BuffTickDetriment Mine/Victim/Other/OtherPlayer = 78/80/82/84  (DoT damage)
#   BuffTickBenefit   Mine/Victim/Other/OtherPlayer = 59/60/61/62  (HoT healing)
# These are NOT a contiguous 59-100 block; the brief's range was approximate.
BUFF_TICK_DETRIMENT_CHANNELS = {78, 80, 82, 84}   # DoT damage
BUFF_TICK_BENEFIT_CHANNELS = {59, 60, 61, 62}     # HoT healing
# "Mine"/"Pet"/"Victim" role for the buff-tick channels.
# Detriment: Mine 78, Victim 80; Benefit: Mine 59, Victim 60. (No pet tick channel.)
MINE_TICK_CHANNELS = {59, 78}
VICTIM_TICK_CHANNELS = {60, 80}

ALL_MISS = MISS_CHANNELS | ABILITY_MISS_CHANNELS | ABILITY_RESIST_CHANNELS
ALL_DAMAGE_HIT = (HIT_CHANNELS | ABILITY_HIT_CHANNELS | DAMAGE_SHIELD_CHANNELS
                  | BUFF_TICK_DETRIMENT_CHANNELS)

# Extend the role-correction sets with the tick channels so a DoT/HoT line is
# attributed to YOU when the game tagged it Mine, and TO you when tagged Victim.
MINE_CHANNELS = {19, 24, 30, 35, 40, 44, 49} | MINE_TICK_CHANNELS
VICTIM_CHANNELS = {20, 25, 31, 36, 41, 45, 50} | VICTIM_TICK_CHANNELS

YOU = "You"  # canonical name for the local player when channel says "Mine"

# Authoritative channel name -> int (dumped from the live enum). Lets the parser
# accept both the live int feed AND captures/snapshots that store the enum NAME,
# so channel-based role correction works identically in both paths.
_CHANNEL_NAME_TO_INT: dict[str, int] = {}
try:
    _enum_path = ROOT / "client_re" / "dumps" / "il2cpp" / "channel_values_final.json"
    if _enum_path.exists():
        _CHANNEL_NAME_TO_INT = {k: int(v) for k, v in json.loads(
            _enum_path.read_text(encoding="utf-8")).items()}
except Exception:
    _CHANNEL_NAME_TO_INT = {}


def is_friendly_name(name: str) -> bool:
    """FALLBACK heuristic only -- used in --replay and before any live identity data
    has arrived (snapshots carry no roster/etype). Live classification is done by
    ``IdentityTracker.classify`` (real group/guild/self membership + entity type),
    which correctly keeps NAMED NPCs ("Thorne Grinholdt") out of the friendly tiers.

    Heuristic: M&M NPCs are named with a lowercase article ('a bulky bandit',
    'an emerald grass viper', 'the ...'); player names have none. (Named bosses
    without an article are exactly the case the live tracker fixes.)"""
    if name == YOU:
        return True
    return not name.lower().startswith(("a ", "an ", "the "))


def channel_id(raw) -> int | None:
    """Resolve a channel to its enum int.

    The live feed sends an int directly. Captures/snapshots may store either
    'channel_NN' (already numeric) or the enum NAME ('CombatHitMine'); we resolve
    the name via the authoritative enum map so channel-based role correction
    (Mine/Pet/Victim) and DoT/HoT classification work in replay too."""
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw)
    if s.startswith("channel_"):
        try:
            return int(s.split("_", 1)[1])
        except ValueError:
            return None
    # Enum name (e.g. "BuffTickDetrimentOtherPlayer").
    return _CHANNEL_NAME_TO_INT.get(s)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
# Examples this must handle (real captured lines):
#   "You crush a desert bat for 1 point of damage."
#   "You slash a forest drakeling for 17 points of damage."
#   "You pierce an emerald grass viper with your offhand for 1 point of damage."
#   "a desert bat bites YOU for 3 points of damage."
#   "an emerald grass viper bites Spuuni for 22 points of damage (1 absorbed)."
#   "Bluechew crushes a young crypt scarab for 5 points of damage."
#   "a bandit shoots Weirdbob for 55 points of damage."  (ability detriment, ch 39)
#   "Bluechew's Vampirism hits a young crypt scarab for 2 points of damage." (ability)
#   "Streetmoney's Arcane Volley hits a bulky bandit for 34 points of Magic Damage."
#   "Weirdbob's Restorative Smite heals Weirdbob for 15 Health." (heal)
#   "a bandit's Damage Shield hits Spuuni for 5 points of damage." (DS)
#   "You try to slash an emerald grass viper, but miss!" (miss)

# Ability / damage-shield line: "<Owner>'s <Ability> hits <target> for N ..."
# Owner is either "<Name>'s" or the local-player possessive "Your" (owner=None
# then -> resolved to YOU). Both forms appear in the live combat log.
_RE_ABILITY_HIT = re.compile(
    r"^(?:(?P<owner>.+?)'s|Your) (?P<ability>.+?) hits (?P<target>.+?) for (?P<amount>[\d,]+) "
    r"(?:points? of |)(?P<dtype>[A-Za-z ]*?)?[Dd]amage\b",
)
# Periodic damage-over-time tick from a named ability:
#   "Temperate's Barbed Arrow III bleeds a bulky bandit for 21 points of damage."
#   "<Owner>'s <Ability> {bleeds|burns|sears|...} <target> for N points of damage."
# Arrives on BuffTickDetriment* channels (the ability is what ticks; the OWNER is
# the caster, so the tick must be credited to the caster's DPS, not dropped).
# Verb alternation guards against swallowing a melee line (those have no "'s").
_DOT_VERBS = (
    "bleeds", "burns", "sears", "scorches", "freezes", "shocks", "withers",
    "festers", "poisons", "corrodes", "chokes", "suffocates", "drains",
    "decays", "rots", "smolders", "blisters", "afflicts", "ravages",
)
_RE_ABILITY_DOT = re.compile(
    r"^(?:(?P<owner>.+?)'s|Your) (?P<ability>.+?) (?:" + "|".join(_DOT_VERBS) + r") "
    r"(?P<target>.+?) for (?P<amount>[\d,]+) "
    r"(?:points? of |)(?P<dtype>[A-Za-z ]*?)?[Dd]amage\b",
)
# Heal: "<Owner>'s <Ability> heals <target> for N Health." ("Your" = local player.)
_RE_HEAL = re.compile(
    r"^(?:(?P<owner>.+?)'s|Your) (?P<ability>.+?) heals (?P<target>.+?) for (?P<amount>[\d,]+) Health",
)
# Mana/resource restore (not damage, not health-heal) -> ignore for DPS/HPS.
_RE_RESTORE = re.compile(r"'s .+ restores ")

# Generic melee/ranged hit: "<source> <verb> <target> for N points of damage."
# Covers "You crush ...", "Bluechew crushes ...", "a bandit shoots Weirdbob ...",
# "a desert bat bites YOU ...".  Verb phrase may include "with your offhand"/"with their bow".
# We split on " for N point" to find the amount, then split the head on the verb.
# Known melee/ranged verbs (present + 3rd person). Order longest-first not needed
# because we anchor with word boundaries.
_HIT_VERBS = (
    "crushes", "crush", "slashes", "slash", "pierces", "pierce", "bites", "bite",
    "hits", "hit", "shoots", "shoot", "claws", "claw", "bashes", "bash",
    "stings", "sting", "kicks", "kick", "punches", "punch", "gores", "gore",
    "strikes", "strike", "smashes", "smash", "rends", "rend", "mauls", "maul",
    "stomps", "stomp", "slams", "slam", "burns", "burn", "freezes", "freeze",
    "tail slaps", "tail slap", "headbutts", "headbutt", "lashes", "lash",
)
_RE_HIT_AMOUNT = re.compile(r"^(?P<head>.+?) for (?P<amount>[\d,]+) point", re.IGNORECASE)
# Verb splitter: "<source> <verb> <rest>" with verb as a whole word.
_RE_HIT_VERB = re.compile(
    r"^(?P<source>.+?) (?P<verb>" + "|".join(re.escape(v) for v in _HIT_VERBS) + r") (?P<target>.+)$"
)
# Trailing weapon phrase to strip from the target.
_RE_WITH_WEAPON = re.compile(r"\s+with (?:your|their|his|her|its) .+$", re.IGNORECASE)

# Misses (any "but miss!/dodges!/parries!/absorb" forms, or resist).
_RE_MINE_MISS = re.compile(r"^You try to .+?, but ", re.IGNORECASE)
_RE_NAMED_MISS = re.compile(r"^(?P<source>.+?) tries to .+?, but ", re.IGNORECASE)

# A line that "absorbs the attack": "X slashes Y but they absorb the attack."
_RE_ABSORB = re.compile(r" but they absorb the attack", re.IGNORECASE)


@dataclass
class Event:
    ts: float
    kind: str          # "hit" | "miss" | "heal"
    source: str
    target: str
    amount: int
    ability: str | None
    is_crit: bool
    channel: int | None


def _norm_name(name: str | None) -> str:
    # A None owner comes from the "Your <Ability> ..." possessive branch (the
    # owner capture group doesn't fire) -> that is always the local player.
    if name is None:
        return YOU
    name = name.strip()
    # The game refers to the local player as "YOU" (melee target, all-caps),
    # "you" (heal/HoT target, lowercase), or "Your" (possessive). All map to the
    # canonical local name so damage/healing by/to the local player aggregates
    # onto one combatant.
    if name in ("YOU", "you", "Your", "your"):
        return YOU
    return name


def _to_int(s: str) -> int:
    return int(s.replace(",", ""))


def _apply_role(source: str, target: str, ch: int | None) -> tuple[str, str]:
    """Apply channel-based role correction to a (source, target) pair.

    The game tags each combat line with a channel that authoritatively states the
    local player's role: a MINE channel => the local player is the SOURCE; a
    VICTIM channel => the local player is the TARGET. When the text uses a generic
    pronoun ("Your <ability>", "you") the channel is the source of truth, so we
    pin the role even if the name parse differed. No-op when ch is None/unknown."""
    if ch in MINE_CHANNELS:
        source = YOU
    elif ch in VICTIM_CHANNELS:
        target = YOU
    return source, target


def parse_line(text: str, ch: int | None, ts: float) -> Event | None:
    """Parse a single combat chat line into an Event, or None if not combat."""
    if not text:
        return None
    t = text.strip()

    # Crit heuristic: lines that mention "critical"/"critically".
    is_crit = "critical" in t.lower()

    # --- Misses (no damage) -------------------------------------------------
    if ch in ALL_MISS or _RE_MINE_MISS.match(t) or _RE_ABSORB.search(t):
        if _RE_MINE_MISS.match(t):
            m = re.match(r"^You try to \w+ (?:.*? )??(?P<target>.+?), but ", t, re.IGNORECASE)
            target = _norm_name(m.group("target")) if m else "?"
            return Event(ts, "miss", YOU, target, 0, None, is_crit, ch)
        m = _RE_NAMED_MISS.match(t)
        if m:
            return Event(ts, "miss", _norm_name(m.group("source")), "?", 0, None, is_crit, ch)
        if _RE_ABSORB.search(t):
            mv = _RE_HIT_VERB.match(t[: _RE_ABSORB.search(t).start()])
            if mv:
                return Event(ts, "miss", _norm_name(mv.group("source")),
                             _norm_name(mv.group("target")), 0, None, is_crit, ch)
        return Event(ts, "miss", YOU if ch in MINE_CHANNELS else "?", "?", 0, None, is_crit, ch)

    # --- Mana/resource restore: ignore -------------------------------------
    if _RE_RESTORE.search(t):
        return None

    # --- Heals --------------------------------------------------------------
    m = _RE_HEAL.match(t)
    if m:
        owner, target = _apply_role(_norm_name(m.group("owner")),
                                    _norm_name(m.group("target")), ch)
        return Event(ts, "heal", owner, target, _to_int(m.group("amount")),
                     m.group("ability").strip(), is_crit, ch)

    # --- Ability / damage-shield damage hits --------------------------------
    m = _RE_ABILITY_HIT.match(t)
    if m:
        ability = m.group("ability").strip()
        owner, target = _apply_role(_norm_name(m.group("owner")),
                                    _norm_name(m.group("target")), ch)
        return Event(ts, "hit", owner, target,
                     _to_int(m.group("amount")), ability, is_crit, ch)

    # --- Periodic damage-over-time tick (DoT) -------------------------------
    # "<Owner>'s <Ability> bleeds <target> for N points of damage." Credited to
    # the CASTER (owner) so DoT damage shows up in their DPS. Checked after the
    # melee-less ability-hit form and before the generic verb splitter so the
    # caster's possessive is attributed, not the ability text as the source.
    m = _RE_ABILITY_DOT.match(t)
    if m:
        ability = m.group("ability").strip()
        owner, target = _apply_role(_norm_name(m.group("owner")),
                                    _norm_name(m.group("target")), ch)
        return Event(ts, "hit", owner, target,
                     _to_int(m.group("amount")), ability, is_crit, ch)

    # --- Generic melee / ranged hit ----------------------------------------
    ma = _RE_HIT_AMOUNT.match(t)
    if ma:
        head = ma.group("head")
        amount = _to_int(ma.group("amount"))
        mv = _RE_HIT_VERB.match(head)
        if mv:
            source = mv.group("source").strip()
            target = mv.group("target").strip()
            target = _RE_WITH_WEAPON.sub("", target)  # strip "with your offhand"
            source, target = _apply_role(_norm_name(source), _norm_name(target), ch)
            return Event(ts, "hit", source, target, amount, None, is_crit, ch)

    return None


# ---------------------------------------------------------------------------
# DPS aggregation engine
# ---------------------------------------------------------------------------
@dataclass
class CombatantStats:
    name: str
    total_damage: int = 0
    total_healing: int = 0
    hits: int = 0
    misses: int = 0
    crits: int = 0
    heals: int = 0
    abilities: dict = field(default_factory=lambda: defaultdict(int))  # ability -> damage
    # rolling (ts, amount) for windowed dps/hps
    dmg_window: deque = field(default_factory=deque)
    heal_window: deque = field(default_factory=deque)
    last_action: float = 0.0

    def trim(self, now: float, window: float = WINDOW_SECONDS):
        cutoff = now - window
        while self.dmg_window and self.dmg_window[0][0] < cutoff:
            self.dmg_window.popleft()
        while self.heal_window and self.heal_window[0][0] < cutoff:
            self.heal_window.popleft()

    def window_dps(self, now: float) -> float:
        self.trim(now)
        if not self.dmg_window:
            return 0.0
        total = sum(a for _, a in self.dmg_window)
        return total / WINDOW_SECONDS

    def window_hps(self, now: float) -> float:
        self.trim(now)
        if not self.heal_window:
            return 0.0
        total = sum(a for _, a in self.heal_window)
        return total / WINDOW_SECONDS


class DpsEngine:
    """Maintains per-combatant stats and encounter timing. Thread-safe enough for
    one producer (frida/replay) + one consumer (overlay) via the internal lock."""

    def __init__(self, identity: "IdentityTracker | None" = None,
                 on_encounter_end=None):
        self.lock = threading.Lock()
        self.combatants: dict[str, CombatantStats] = {}
        self.encounter_start: float | None = None
        self.encounter_last: float = 0.0
        self.my_target: str | None = None  # last thing YOU hit; used for default focus
        self.last_event: Event | None = None
        # Damage dealt TO each target this encounter -> used to name the fight
        # ("vs a silent bandit") in the saved/per-encounter parse.
        self.target_damage: dict[str, int] = defaultdict(int)
        # Finalized encounters this session (newest last). Each is a summary dict
        # from _encounter_summary_locked(); also what gets persisted.
        self.history: list[dict] = []
        # Called once with the summary dict each time an encounter finalizes
        # (idle-gap reset, disconnect, or explicit finalize()). Used to persist.
        self.on_encounter_end = on_encounter_end
        # Real group/guild/self identity for this client. Replay passes None and
        # falls back to the name heuristic; live mode always provides one.
        self.identity = identity if identity is not None else IdentityTracker()
        # --- Per-mob encounter tracking (entity-id driven, not a timer) ---------
        # Your current target from Client.Target (id + name); the encounter is
        # anchored to the specific entity id you are damaging, and ends exactly at
        # that id's Client.OnDeath -- no fixed idle window. The idle gap remains
        # only as a fallback when the death/target signal is missing.
        self.current_target_id: int | None = None
        self.current_target_name: str | None = None
        self.encounter_mob_id: int | None = None    # the entity id this fight is about
        self.encounter_mob_name: str | None = None
        self.encounter_killed = False               # did encounter_mob_id die?
        self.id2name: dict[int, str] = {}           # entity id -> name (target/death feed)
        # Display linger: hold the last finished fight's rows so the overlay keeps
        # showing it for LINGER_SECONDS instead of blanking the instant a mob dies.
        self._hold: tuple | None = None             # (end_ts, dur, rows)

    def _get(self, name: str) -> CombatantStats:
        cs = self.combatants.get(name)
        if cs is None:
            cs = CombatantStats(name=name)
            self.combatants[name] = cs
        return cs

    def reset_encounter(self):
        self.combatants.clear()
        self.target_damage.clear()
        self.encounter_start = None
        self.encounter_last = 0.0
        self.my_target = None
        self.encounter_mob_id = None
        self.encounter_mob_name = None
        self.encounter_killed = False
        self._hold = None

    def _clear_combat_locked(self):
        """Drop the working set for the next encounter (lock held)."""
        self.combatants.clear()
        self.target_damage.clear()
        self.encounter_start = None
        self.my_target = None
        self.encounter_mob_id = None
        self.encounter_mob_name = None
        self.encounter_killed = False

    # -- entity-id feeds (from frida_dps.js Client.Target / Client.OnDeath) -----
    def set_target(self, tid, name):
        """Record your current target (Client.Target). tid=None clears it."""
        with self.lock:
            self.current_target_id = tid
            if name:
                self.current_target_name = name
                if tid is not None:
                    self.id2name[tid] = name
            elif tid is None:
                self.current_target_name = None

    def note_death(self, tid, name):
        """An entity died (Client.OnDeath). If it's the mob this encounter is about,
        finalize the encounter NOW (precise end, no timer)."""
        if tid is None:
            return None
        finalized = None
        with self.lock:
            if name:
                self.id2name[tid] = name
            if self.encounter_mob_id is not None and tid == self.encounter_mob_id:
                # Exact id match -- the mob this encounter is about died.
                self.encounter_killed = True
                finalized = self._finalize_locked()
            elif (self.encounter_mob_id is None and name
                  and name == self.encounter_mob_name):
                # No id was learned (target pre-dated attach); close by name. Can be
                # fooled by a same-named mob dying, but only used as a fallback.
                self.encounter_killed = True
                finalized = self._finalize_locked()
        if finalized is not None and self.on_encounter_end is not None:
            try:
                self.on_encounter_end(finalized)
            except Exception as e:
                print(f"[parse] on_encounter_end failed: {e}")
        return finalized

    def ingest(self, ev: Event):
        if ev is None:
            return
        finalized = None
        with self.lock:
            now = ev.ts
            is_your_hit = (ev.kind == "hit" and ev.source == YOU)
            # The entity id you're hitting (only your own target is id-resolvable).
            tid = self.current_target_id if is_your_hit else None

            # Per-mob boundary: finalize the previous fight when EITHER the idle gap
            # elapses (fallback) OR you start damaging a DIFFERENT entity id than the
            # one this encounter is about. The mob's own death is handled in
            # note_death(); this catches "moved on to the next mob".
            boundary = False
            if self.encounter_start is not None:
                if self.encounter_last and (now - self.encounter_last) > ENCOUNTER_GAP:
                    boundary = True
                elif (is_your_hit and tid is not None
                      and self.encounter_mob_id is not None
                      and tid != self.encounter_mob_id):
                    boundary = True
            if boundary:
                finalized = self._finalize_locked()

            if self.encounter_start is None:
                self.encounter_start = now
            self.encounter_last = now
            self.last_event = ev

            # Anchor the encounter to the first entity id you damage. If no target
            # id is known yet (target was selected before we attached, so no
            # Client.Target event fired), fall back to anchoring by the mob NAME
            # from your hit so OnDeath can still close it by name.
            if is_your_hit and self.encounter_mob_id is None:
                if tid is not None:
                    self.encounter_mob_id = tid
                    self.encounter_mob_name = self.id2name.get(tid, self.current_target_name)
                elif ev.target and ev.target != "?" and self.encounter_mob_name is None:
                    self.encounter_mob_name = ev.target

            if ev.kind == "miss":
                if ev.source and ev.source != "?":
                    cs = self._get(ev.source)
                    cs.misses += 1
                    cs.last_action = now
            elif ev.kind == "heal":
                cs = self._get(ev.source)
                cs.total_healing += ev.amount
                cs.heals += 1
                cs.heal_window.append((now, ev.amount))
                if ev.is_crit:
                    cs.crits += 1
                if ev.ability:
                    cs.abilities[f"{ev.ability} (heal)"] += ev.amount
                cs.last_action = now
            else:
                # hit
                # Pet attribution: a hit on a PET channel means the source is YOUR
                # pet -- tell the identity tracker so classify() ranks it friendly.
                if ev.channel in PET_CHANNELS and ev.source and ev.source not in ("?", YOU):
                    self.identity.note_pet(ev.source)
                cs = self._get(ev.source)
                cs.total_damage += ev.amount
                cs.hits += 1
                cs.dmg_window.append((now, ev.amount))
                if ev.is_crit:
                    cs.crits += 1
                if ev.ability:
                    cs.abilities[ev.ability] += ev.amount
                else:
                    cs.abilities["melee/ranged"] += ev.amount
                cs.last_action = now
                # Track damage taken per target (used to name the encounter).
                if ev.target and ev.target != "?":
                    self.target_damage[ev.target] += ev.amount
                if ev.source == YOU and ev.target and ev.target != "?":
                    self.my_target = ev.target
        # Fire the persistence callback outside the lock (it may do file I/O).
        if finalized is not None and self.on_encounter_end is not None:
            try:
                self.on_encounter_end(finalized)
            except Exception as e:
                print(f"[parse] on_encounter_end failed: {e}")

    def snapshot(self, now: float | None = None):
        """Return (encounter_seconds, sorted_rows) for rendering. Each row is a dict."""
        if now is None:
            now = time.time()
        with self.lock:
            if self.encounter_start is None:
                # No active fight: keep showing the LAST fight until the next one
                # starts, so the meter never blanks the instant a mob dies.
                if self._hold is not None:
                    end_ts, hdur, hrows = self._hold
                    return hdur, hrows
                return 0.0, []
            dur = max(0.001, self.encounter_last - self.encounter_start)
            return dur, self._rows_locked(now)

    def _rows_locked(self, now: float):
        """Build the sorted per-combatant rows (caller must hold self.lock)."""
        if self.encounter_start is None:
            return []
        dur = max(0.001, self.encounter_last - self.encounter_start)
        # DPS/HPS use a floored duration so sub-second bursts don't read as
        # thousands of DPS; the reported encounter duration stays the real value.
        rate_dur = max(dur, MIN_DPS_DURATION)
        rows = []
        if True:
            for cs in self.combatants.values():
                total = cs.total_damage
                if total == 0 and cs.total_healing == 0 and cs.misses == 0:
                    continue
                attempts = cs.hits + cs.misses
                # REAL identity: self/pet/group/guild/player/enemy/unknown. The
                # tracker uses the game's own membership + entity type, so named
                # NPCs ("Thorne Grinholdt") classify as enemy despite no article.
                tier = self.identity.classify(cs.name)
                friendly = is_friendly_tier(tier)
                sort_tier = tier
                if tier == "unknown":
                    # No live identity yet (e.g. replay / pre-roster): fall back
                    # to the name heuristic just for RANKING. We don't claim a
                    # confirmed-friendly tier (no group/guild color), but we do
                    # keep likely players above mobs so they stay on the list.
                    if is_friendly_name(cs.name):
                        sort_tier = "player"
                    else:
                        sort_tier = "enemy"
                rows.append({
                    "name": cs.name,
                    "total": total,
                    "dps": total / rate_dur,
                    "cur_dps": cs.window_dps(now),
                    "healing": cs.total_healing,
                    "hps": cs.total_healing / rate_dur,
                    "cur_hps": cs.window_hps(now),
                    "hits": cs.hits,
                    "misses": cs.misses,
                    "crits": cs.crits,
                    "hit_pct": (cs.hits / attempts * 100.0) if attempts else 0.0,
                    "abilities": dict(cs.abilities),
                    "is_me": tier == "self" or cs.name == YOU,
                    "is_target": cs.name == self.my_target,
                    "is_friendly": friendly,
                    "tier": tier,
                    "sort_tier": sort_tier,
                })
            # Rank by identity tier (self > pet > group > guild > player > enemy),
            # then by total damage desc within a tier. Keeps your real group/guild
            # pinned to the top and enemies (incl. named NPCs) at the bottom.
            rows.sort(key=lambda r: (tier_rank(r["sort_tier"]), -r["total"]))
            return rows

    # -- encounter finalize / persistence ----------------------------------
    def _is_enemy_name(self, name: str) -> bool:
        """Best-effort enemy check for naming a fight (lock held)."""
        tier = self.identity.classify(name)
        if tier == "unknown":
            return not is_friendly_name(name)
        return not is_friendly_tier(tier)

    def _encounter_title_locked(self) -> str:
        """Name the fight by the enemy that took the most damage (lock held)."""
        best, best_amt = None, -1
        for name, amt in self.target_damage.items():
            if name in ("?", YOU) or not self._is_enemy_name(name):
                continue
            if amt > best_amt:
                best, best_amt = name, amt
        if best is None and self.target_damage:
            best = max(self.target_damage, key=self.target_damage.get)
        return best or "combat"

    def _encounter_summary_locked(self) -> dict | None:
        """Build a persistable summary of the current encounter, or None if it's
        below the keep threshold / empty (lock held)."""
        if self.encounter_start is None:
            return None
        dur = max(0.001, self.encounter_last - self.encounter_start)
        rows = self._rows_locked(self.encounter_last)
        if not rows:
            return None
        total_dmg = sum(r["total"] for r in rows)
        if total_dmg < MIN_ENCOUNTER_DAMAGE and dur < MIN_ENCOUNTER_SECONDS:
            return None
        combatants = [{
            "name": r["name"], "tier": r["tier"],
            "total": r["total"], "dps": round(r["dps"], 1),
            "healing": r["healing"], "hps": round(r["hps"], 1),
            "hits": r["hits"], "misses": r["misses"], "crits": r["crits"],
            "hit_pct": round(r["hit_pct"], 1),
            "is_me": r["is_me"], "is_friendly": r["is_friendly"],
        } for r in rows]
        # Prefer the actual targeted-entity name (id-exact) over the text heuristic.
        mob_name = self.encounter_mob_name or self.id2name.get(self.encounter_mob_id)
        title = mob_name or self._encounter_title_locked()
        return {
            "title": title,
            "mob_id": self.encounter_mob_id,
            "mob_name": mob_name,
            "killed": self.encounter_killed,
            "your_damage": self.combatants[YOU].total_damage if YOU in self.combatants else 0,
            "started_at": time.strftime("%Y-%m-%d %H:%M:%S",
                                        time.localtime(self.encounter_start)),
            "start": round(self.encounter_start, 3),
            "end": round(self.encounter_last, 3),
            "duration": round(dur, 1),
            "total_damage": total_dmg,
            "combatants": combatants,
        }

    def _finalize_locked(self) -> dict | None:
        """Snapshot + record the current encounter, then clear it (lock held)."""
        summary = self._encounter_summary_locked()
        if summary is not None:
            self.history.append(summary)
        # Hold the final view so the overlay lingers on it instead of blanking.
        if self.encounter_start is not None:
            dur = max(0.001, self.encounter_last - self.encounter_start)
            rows = self._rows_locked(self.encounter_last)
            if rows:
                self._hold = (self.encounter_last, dur, rows)
        self._clear_combat_locked()
        return summary

    def finalize(self) -> dict | None:
        """Flush any in-progress encounter (end of replay / disconnect / shutdown).
        Returns the summary (also appended to history and passed to the callback)."""
        finalized = None
        with self.lock:
            if self.encounter_start is not None:
                finalized = self._finalize_locked()
        if finalized is not None and self.on_encounter_end is not None:
            try:
                self.on_encounter_end(finalized)
            except Exception as e:
                print(f"[parse] on_encounter_end failed: {e}")
        return finalized


# ---------------------------------------------------------------------------
# Parse persistence (per-encounter damage logs players can keep / review / share)
# ---------------------------------------------------------------------------
def persist_encounter(summary: dict, path: Path = PARSE_LOG) -> None:
    """Append one finished-encounter summary to the parse log (JSONL)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(summary, ensure_ascii=False) + "\n")
    except Exception as e:
        print(f"[parse] could not write {path}: {e}")


def load_parses(path: Path = PARSE_LOG) -> list[dict]:
    """Read all saved encounter summaries (newest last). Empty if none yet."""
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _print_encounter(summary: dict, idx: int | None = None) -> None:
    head = f"[{idx}] " if idx is not None else ""
    mid = summary.get("mob_id")
    idtag = f"#{mid}" if mid is not None else ""
    killtag = "  [KILLED]" if summary.get("killed") else ""
    print(f"{head}{summary.get('started_at','?')}  vs {summary.get('title','combat')}{idtag}"
          f"  ({summary.get('duration',0):.0f}s, {summary.get('total_damage',0)} dmg){killtag}")
    print(f"  {'Combatant':<20}{'Total':>8}{'DPS':>8}{'Hits':>6}{'Crit':>6}{'Hit%':>6}")
    any_approx = False
    for r in summary.get("combatants", [])[:TOP_N]:
        # "~" marks non-self rows: server-echoed to this client, so approximate
        # (only your own damage is authoritative -- see resist-vs-hit desync).
        marker = "" if r.get("is_me") else "~"
        any_approx = any_approx or bool(marker)
        nm = marker + r["name"] + (" *" if r.get("is_me") else "")
        print(f"  {nm:<20}{r['total']:>8}{r['dps']:>8.0f}"
              f"{r['hits']:>6}{r['crits']:>6}{r['hit_pct']:>5.0f}%")
        if r.get("healing"):
            print(f"    {'+healing':<18}{r['healing']:>8}{r['hps']:>8.0f}")
    if any_approx:
        print("  ~ = as your client received it (others approximate; only You is exact)")


# ---------------------------------------------------------------------------
# Replay (testing without the game)
# ---------------------------------------------------------------------------
def load_snapshot_messages(path: Path = SNAPSHOT_PATH):
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("messages", [])


def _parse_ts(raw) -> float | None:
    """ISO-8601 capture timestamp -> epoch seconds, or None if absent/unparseable."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw)).timestamp()
    except (ValueError, TypeError):
        return None


def run_replay(engine: DpsEngine, speed: float = 0.0, feed_queue: "queue.Queue|None" = None,
               verbose: bool = True) -> None:
    """Feed chat_snapshot.json through the parser. Uses each message's REAL
    timestamp when present so the encounter idle-gap segmentation reproduces the
    actual fights; falls back to synthetic 0.2s spacing for any line missing one."""
    msgs = load_snapshot_messages()
    synthetic_base = time.time() - len(msgs) * 0.2
    parsed = 0
    for i, m in enumerate(msgs):
        ch = channel_id(m.get("channel"))
        ts = _parse_ts(m.get("timestamp"))
        if ts is None:
            ts = synthetic_base + i * 0.2
        ev = parse_line(m.get("text", ""), ch, ts)
        if ev:
            parsed += 1
            engine.ingest(ev)
            if feed_queue is not None:
                feed_queue.put(ev)
        if speed > 0:
            time.sleep(speed)
    # Close out the final in-progress encounter so it lands in history too.
    engine.finalize()
    if verbose:
        print(f"\nReplay complete: {len(msgs)} lines, {parsed} parsed as combat events.")
        print(f"Encounters detected: {len(engine.history)} "
              f"(idle-gap = {ENCOUNTER_GAP:.0f}s)\n")
        for i, enc in enumerate(engine.history, 1):
            _print_encounter(enc, i)
            print()


def _print_table(dur: float, rows):
    print(f"{'Combatant':<22}{'Total':>9}{'DPS':>9}{'Cur':>8}{'Hits':>6}{'Miss':>6}{'Crit':>6}{'Hit%':>7}")
    print("-" * 73)
    for r in rows[:TOP_N]:
        tag = " *" if r["is_me"] else (" >" if r["is_target"] else "  ")
        print(f"{(r['name']+tag):<22}{r['total']:>9}{r['dps']:>9.1f}{r['cur_dps']:>8.1f}"
              f"{r['hits']:>6}{r['misses']:>6}{r['crits']:>6}{r['hit_pct']:>6.0f}%")
        if r["healing"]:
            print(f"  {'  +healing':<20}{r['healing']:>9}{r['hps']:>9.1f}")


# ---------------------------------------------------------------------------
# Self test (parser assertions)
# ---------------------------------------------------------------------------
def self_test() -> int:
    cases = [
        # (text, channel, expect kind, source, target, amount, ability_or_None)
        ("You crush a desert bat for 1 point of damage.", 19, "hit", YOU, "a desert bat", 1, None),
        ("You slash a forest drakeling for 17 points of damage.", 19, "hit", YOU, "a forest drakeling", 17, None),
        ("You pierce an emerald grass viper with your offhand for 1 point of damage.", 19, "hit", YOU, "an emerald grass viper", 1, None),
        ("a desert bat bites YOU for 3 points of damage.", 20, "hit", "a desert bat", YOU, 3, None),
        ("an emerald grass viper bites Spuuni for 22 points of damage (1 absorbed).", 23, "hit", "an emerald grass viper", "Spuuni", 22, None),
        ("Bluechew crushes a young crypt scarab for 5 points of damage.", 22, "hit", "Bluechew", "a young crypt scarab", 5, None),
        ("a bandit shoots Weirdbob for 55 points of damage.", 39, "hit", "a bandit", "Weirdbob", 55, None),
        ("Bluechew's Vampirism hits a young crypt scarab for 2 points of damage.", 38, "hit", "Bluechew", "a young crypt scarab", 2, "Vampirism"),
        ("Streetmoney's Arcane Volley hits a bulky bandit for 34 points of Magic Damage.", 38, "hit", "Streetmoney", "a bulky bandit", 34, "Arcane Volley"),
        ("a bandit's Damage Shield hits Spuuni for 5 points of damage.", 42, "hit", "a bandit", "Spuuni", 5, "Damage Shield"),
        ("Weirdbob's Restorative Smite heals Weirdbob for 15 Health.", 34, "heal", "Weirdbob", "Weirdbob", 15, "Restorative Smite"),
        ("You try to slash an emerald grass viper, but miss!", 24, "miss", YOU, "an emerald grass viper", 0, None),
        ("Weirdbob tries to slash a bulky bandit, but a bulky bandit parries!", 27, "miss", "Weirdbob", "?", 0, None),
        ("Weirdbob slashes a silent bandit but they absorb the attack.", 27, "miss", "Weirdbob", "a silent bandit", 0, None),
        ("Streetmoney's Arcane Invocation restores 84 of their Mana.", 34, None, None, None, None, None),
        # --- DoT (periodic damage tick) credited to the CASTER, not dropped ---
        ("Temperate's Barbed Arrow III bleeds a bulky bandit for 21 points of damage.", 84, "hit", "Temperate", "a bulky bandit", 21, "Barbed Arrow III"),
        ("a spectral wraith's Soul Rot burns Spuuni for 30 points of damage.", 82, "hit", "a spectral wraith", "Spuuni", 30, "Soul Rot"),
        # DoT cast BY the local player: MINE tick channel pins source to YOU.
        ("Your Barbed Arrow III bleeds a bulky bandit for 18 points of damage.", 78, "hit", YOU, "a bulky bandit", 18, "Barbed Arrow III"),
        # --- HoT (periodic heal tick) -- BuffTickBenefit, lowercase "you" target ---
        ("Katy's Touch of Earth heals you for 44 Health.", 60, "heal", "Katy", YOU, 44, "Touch of Earth"),
        ("Katy's Touch of Earth heals Spuuni for 44 Health.", 62, "heal", "Katy", "Spuuni", 44, "Touch of Earth"),
        # --- Self-cast spell damage (AbilityHitDetrimentMine, ch 35). These enter
        #     via SendMessageToChat (local), NOT ReceiveChatMessage -- captured live
        #     now that frida_dps.js hooks the sink. "Your <spell> hits ... for N
        #     points of <element> Damage" with arbitrary damage-type words. ---
        ("Your Arcane Spear III hits a skeletal monk for 104 points of Magic Damage.", 35, "hit", YOU, "a skeletal monk", 104, "Arcane Spear III"),
        ("Your Discharge II hits a skeletal vicar for 64 points of Electric Damage.", 35, "hit", YOU, "a skeletal vicar", 64, "Discharge II"),
        # --- Channel role correction: MINE channel pins source to YOU even when
        #     the text shows the local player's real name. ---
        ("Velikovsky crushes a desert bat for 5 points of damage.", 19, "hit", YOU, "a desert bat", 5, None),
        # crit suffix "(Critical)" is detected (is_crit handled separately below).
        ("Temperate pierces Thorne Grinholdt with their bow for 50 points of damage. (Critical)", 22, "hit", "Temperate", "Thorne Grinholdt", 50, None),
    ]
    # Extra crit-flag check (is_crit isn't in the tuple schema above).
    crit_ev = parse_line("Temperate pierces a bandit for 9 points of damage. (Critical)", 22, 100.0)
    crit_ok = crit_ev is not None and crit_ev.is_crit
    passed = 0
    failed = 0
    if crit_ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL: crit detection -> {crit_ev}")
    for text, ch, ek, es, et, ea, eab in cases:
        ev = parse_line(text, ch, 100.0)
        if ek is None:
            ok = ev is None
        else:
            ok = (ev is not None and ev.kind == ek and ev.source == es
                  and ev.target == et and ev.amount == ea and ev.ability == eab)
        if ok:
            passed += 1
        else:
            failed += 1
            print(f"FAIL: {text!r}\n      got {ev}")
    total = passed + failed
    print(f"\nParser self-test: {passed} passed, {failed} failed ({total} cases).")
    return 0 if failed == 0 else 1


# ---------------------------------------------------------------------------
# Frida live feed
# ---------------------------------------------------------------------------
def find_pid() -> int | None:
    import frida
    device = frida.get_local_device()
    for proc in device.enumerate_processes():
        if proc.name.lower() == PROCESS_NAME.lower():
            return proc.pid
    for proc in device.enumerate_processes():
        if "mnm" in proc.name.lower():
            return proc.pid
    return None


class FridaFeed:
    """Multi-client frida feed for the DPS overlay.

    Uses the shared ClientManager so the meter survives game restarts (the old
    session detaches -> a new mnm.exe is auto-attached) and supports multi-boxing
    (one DpsEngine per pid; the overlay renders the foreground / primary client).

    On reconnect the per-pid DpsEngine is RESET (a fresh game has no carry-over
    combat), so stale encounter state from the dead session is discarded.

    ``pin_pid`` is an optional hard filter to one pid (default None = all mnm).
    """

    def __init__(self, pin_pid: int | None = None, pinned_client: int | None = None,
                 save: bool = True, parse_log: Path = PARSE_LOG):
        self.pin_pid = pin_pid
        self.pinned_client = pinned_client    # render-pin (multibox); None = foreground
        self.lock = threading.Lock()
        self.engines: dict[int, DpsEngine] = {}
        self.status = "starting"
        self.event_count = 0
        self.manager: "ClientManager | None" = None
        self.save = save                      # persist finished encounters to disk
        self.parse_log = parse_log

    def _new_engine(self, pid: int) -> DpsEngine:
        """Create a per-client engine whose finished encounters are persisted."""
        cb = (lambda summary, _pid=pid: self._save_encounter(_pid, summary)) if self.save else None
        return DpsEngine(on_encounter_end=cb)

    def _save_encounter(self, pid: int, summary: dict) -> None:
        summary = dict(summary, pid=pid)
        persist_encounter(summary, self.parse_log)
        top = summary["combatants"][0] if summary.get("combatants") else None
        top_txt = f"; top {top['name']} {top['dps']:.0f} dps" if top else ""
        print(f"[parse] saved: vs {summary['title']} "
              f"({summary['duration']:.0f}s, {summary['total_damage']} dmg{top_txt})")

    # -- per-pid engine -----------------------------------------------------
    def engine_for(self, pid: int) -> DpsEngine:
        with self.lock:
            eng = self.engines.get(pid)
            if eng is None:
                eng = self._new_engine(pid)
                self.engines[pid] = eng
            return eng

    def active_pid(self) -> int | None:
        """Which client to render: pinned --client, else primary()/foreground."""
        if self.manager is None:
            return None
        if self.pinned_client is not None:
            return self.pinned_client if self.manager.is_ours(self.pinned_client) else None
        return self.manager.primary()

    def active_engine(self) -> DpsEngine | None:
        pid = self.active_pid()
        if pid is None:
            return None
        return self.engine_for(pid)

    # -- ClientManager callbacks -------------------------------------------
    def _on_message(self, pid, message, data):
        if message.get("type") == "send":
            p = message["payload"]
            if p.get("type") == "combat":
                # channel arrives as an int from frida_dps.js; route through
                # channel_id() anyway so a name/string would still resolve.
                ev = parse_line(p.get("text", ""), channel_id(p.get("channel")),
                                p.get("ts", time.time()))
                if ev:
                    self.event_count += 1
                    self.engine_for(pid).ingest(ev)
            elif p.get("type") == "identity":
                # Real group/guild/self/etype signal -> this client's tracker.
                self.engine_for(pid).identity.handle_identity_message(p)
            elif p.get("type") == "target":
                # Your current target (Client.Target): id + name for id-exact attribution.
                self.engine_for(pid).set_target(p.get("id"), p.get("name"))
            elif p.get("type") == "death":
                # An entity died (Client.OnDeath): ends the encounter if it's your mob.
                self.engine_for(pid).note_death(p.get("id"), p.get("name"))
            elif p.get("type") == "log":
                lvl = p.get("level", "info")
                print(f"[frida:{pid}:{lvl}] {p.get('message','')}")
                if lvl == "info" and "Hooked" in p.get("message", ""):
                    self.status = "hooked"
                elif lvl == "error":
                    self.status = "error"
        elif message.get("type") == "error":
            print(f"[frida:{pid}:error] {message.get('description', message)}")
            self.status = "error"

    def _on_connect(self, pid, session, script):
        # reset the engine for a freshly (re)connected client.
        with self.lock:
            self.engines[pid] = self._new_engine(pid)
        self.status = "attached"
        mon = sorted(self.manager.monitored_pids) if self.manager else [pid]
        print(f"[connect] mnm.exe pid {pid} attached; monitoring {mon} (DPS engine reset)")

    def _on_disconnect(self, pid):
        with self.lock:
            eng = self.engines.pop(pid, None)
        # Persist the fight that was in progress when the client vanished.
        if eng is not None:
            eng.finalize()
        mon = sorted(self.manager.monitored_pids) if self.manager else []
        print(f"[disconnect] mnm.exe pid {pid} gone; monitoring {mon}")

    def start(self) -> bool:
        try:
            self.manager = ClientManager(
                agent_source=AGENT_PATH.read_text(encoding="utf-8"),
                on_message=self._on_message,
                on_connect=self._on_connect,
                on_disconnect=self._on_disconnect,
                pin_pid=self.pin_pid,
            )
            self.manager.start()
        except Exception as e:
            print(f"ERROR starting client manager: {e}")
            self.status = "error"
            return False
        pids = sorted(self.manager.monitored_pids)
        if pids:
            print(f"monitoring mnm.exe pid(s) {pids}")
        else:
            self.status = "waiting"
            print("no mnm.exe found yet; waiting for the game to start (auto-attaches).")
        return True

    def stop(self):
        # Flush any in-progress fights so a Ctrl-C mid-combat still saves the parse.
        with self.lock:
            engines = list(self.engines.values())
        for eng in engines:
            eng.finalize()
        if self.manager is not None:
            self.manager.shutdown()


# ---------------------------------------------------------------------------
# Overlay (tkinter, transparent + topmost + click-through)
# ---------------------------------------------------------------------------
TRANSPARENT_KEY = "#000001"  # near-black used as the transparent color key

# colors
COL_TITLE = "#7fd0ff"
COL_ME = "#ffe06a"       # self
COL_TARGET = "#ff9a6a"   # your current target (overrides tier color)
COL_PET = "#d6b3ff"      # your pet
COL_GROUP = "#9affc0"    # group / party member
COL_GUILD = "#7fc8ff"    # guild member
COL_PLAYER = "#cfe0cf"   # other player (not group/guild)
COL_NPC = "#cfcfcf"      # enemy NPC / unknown
COL_HEAL = "#a0ffd0"
COL_DIM = "#8a8a8a"

# Identity tier -> overlay color. Self and target are handled specially.
TIER_COLORS = {
    "self": COL_ME,
    "pet": COL_PET,
    "group": COL_GROUP,
    "guild": COL_GUILD,
    "player": COL_PLAYER,
    "enemy": COL_NPC,
    "unknown": COL_NPC,
}


def _find_game_hwnd(pid: int):
    """Return the main visible top-level HWND owned by pid, or None."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid:
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                area = (rect.right - rect.left) * (rect.bottom - rect.top)
                found.append((area, hwnd))
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    if not found:
        return None
    found.sort(reverse=True)  # largest window
    return found[0][1]


def _get_window_rect(hwnd):
    import ctypes
    from ctypes import wintypes
    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _make_overlay_window(hwnd):
    """Apply WS_EX_LAYERED | WS_EX_NOACTIVATE (NO WS_EX_TRANSPARENT).

    Dropping WS_EX_TRANSPARENT makes the window's painted pixels clickable so it
    can be DRAGGED; the color-keyed transparent background still lets clicks on
    empty areas pass through to the game. WS_EX_NOACTIVATE keeps a drag-click from
    stealing focus from the game window."""
    import ctypes
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_NOACTIVATE = 0x08000000
    user32 = ctypes.windll.user32
    # 64-bit safe variants
    GetWindowLong = user32.GetWindowLongPtrW if hasattr(user32, "GetWindowLongPtrW") else user32.GetWindowLongW
    SetWindowLong = user32.SetWindowLongPtrW if hasattr(user32, "SetWindowLongPtrW") else user32.SetWindowLongW
    style = GetWindowLong(hwnd, GWL_EXSTYLE)
    style |= WS_EX_LAYERED | WS_EX_NOACTIVATE
    style &= ~WS_EX_TRANSPARENT   # ensure NOT click-through, so it is draggable
    SetWindowLong(hwnd, GWL_EXSTYLE, style)


def _set_topmost_no_activate(hwnd, topmost: bool):
    """Raise into / drop out of the always-on-top band without activating.
    topmost=False lets other apps cover the overlay when the game isn't focused."""
    import ctypes
    if not hwnd:
        return
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    ctypes.windll.user32.SetWindowPos(
        hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST, 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


class Overlay:
    def __init__(self, engine: DpsEngine | None = None, feed: "FridaFeed|None" = None,
                 game_pid: int | None = None):
        import tkinter as tk
        self.tk = tk
        # In live mode engine is None and the rendered engine is resolved per-frame
        # from the feed (follow foreground). In replay mode a fixed engine is passed.
        self.engine = engine
        self.feed = feed
        self.game_pid = game_pid          # fixed pid for replay; live mode tracks foreground
        self.game_hwnd = None
        self._anchored_pid = None         # pid the overlay is currently anchored to
        self.width = 360
        self.height = 320

        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.attributes("-transparentcolor", TRANSPARENT_KEY)
        except tk.TclError:
            pass
        self.root.attributes("-alpha", 0.92)
        self.root.config(bg=TRANSPARENT_KEY)
        self.root.geometry(f"{self.width}x{self.height}+40+40")

        self.canvas = tk.Canvas(self.root, width=self.width, height=self.height,
                                bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self._style_applied = False
        self._poll_pos_counter = 0
        # Topmost only while the game (or this overlay) is foreground, so it doesn't
        # float over every other app -- same behavior as the radar.
        self._is_topmost = True

        # Drag-to-move. The overlay normally re-anchors to the game window's corner
        # every ~2s; dragging updates this offset (relative to that corner) so it
        # stays where you put it AND still follows the game window if it moves.
        self._drag = None                 # (mouse_x0, mouse_y0, win_x0, win_y0)
        self.anchor_dx = 12               # offset from game window's left
        self.anchor_dy = 48               # offset from game window's top
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)

    def _apply_overlay_style(self):
        try:
            hwnd = self.root.winfo_id()
            # tkinter's winfo_id may be a child; get the real top-level via GetParent loop
            import ctypes
            user32 = ctypes.windll.user32
            top = hwnd
            parent = user32.GetParent(top)
            while parent:
                top = parent
                parent = user32.GetParent(top)
            _make_overlay_window(top)
            self._overlay_hwnd = top
            self._style_applied = True
        except Exception as e:
            print(f"[overlay] window style setup failed: {e}")

    # -- drag to move -------------------------------------------------------
    def _on_press(self, e):
        self._drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y())

    def _on_drag(self, e):
        if not self._drag:
            return
        sx, sy, x0, y0 = self._drag
        nx = x0 + (e.x_root - sx)
        ny = y0 + (e.y_root - sy)
        self.root.geometry(f"{self.width}x{self.height}+{nx}+{ny}")
        # Re-derive the offset from the game window so _reposition keeps it here.
        if self.game_hwnd:
            try:
                l, t, r, b = _get_window_rect(self.game_hwnd)
                self.anchor_dx = nx - l
                self.anchor_dy = ny - t
            except Exception:
                pass

    def _on_release(self, e):
        self._drag = None

    def _render_engine(self) -> "DpsEngine | None":
        """Engine to render: fixed (replay) or the foreground client's (live)."""
        if self.engine is not None:
            return self.engine
        if self.feed is not None:
            return self.feed.active_engine()
        return None

    def _render_pid(self) -> int | None:
        """Game pid to anchor to: fixed (replay) or foreground client (live)."""
        if self.feed is not None:
            return self.feed.active_pid()
        return self.game_pid

    def _reposition(self):
        """Anchor overlay to the top-left corner of the (foreground) game window."""
        pid = self._render_pid()
        if pid is None:
            return
        # follow the foreground client: re-resolve hwnd when the pid changes.
        if pid != self._anchored_pid:
            self.game_hwnd = None
            self._anchored_pid = pid
        if self.game_hwnd is None:
            self.game_hwnd = _find_game_hwnd(pid)
        if self._drag is not None:
            return  # don't fight an in-progress drag
        if self.game_hwnd:
            try:
                l, t, r, b = _get_window_rect(self.game_hwnd)
                if r > l and b > t:
                    # honor the user's dragged offset relative to the game corner
                    x = l + self.anchor_dx
                    y = t + self.anchor_dy
                    self.root.geometry(f"{self.width}x{self.height}+{x}+{y}")
            except Exception:
                self.game_hwnd = None

    def _draw(self):
        c = self.canvas
        c.delete("all")
        now = time.time()

        # Faint title bar = a reliable grab surface for dragging (the rest of the
        # window is color-key transparent and passes clicks through to the game).
        c.create_rectangle(0, 0, self.width, 22, fill="#16202a", outline="")
        c.create_text(self.width - 6, 12, anchor="e", fill=COL_DIM,
                      font=("Consolas", 8), text="drag")

        engine = self._render_engine()
        status = ""
        if self.feed is not None:
            pid = self._render_pid()
            pid_txt = f" pid{pid}" if pid is not None else ""
            status = f"  [{self.feed.status}{pid_txt} {self.feed.event_count}ev]"

        if engine is None:
            # no client connected -> overlay persists, show reconnecting banner.
            c.create_text(8, 6, anchor="nw", fill=COL_TITLE,
                          font=("Consolas", 11, "bold"),
                          text=f"DPS{status}")
            c.create_text(8, 48, anchor="nw", fill=COL_DIM, font=("Consolas", 10),
                          text="reconnecting... no mnm.exe connected")
            return

        dur, rows = engine.snapshot(now=now)

        c.create_text(8, 6, anchor="nw", fill=COL_TITLE,
                      font=("Consolas", 11, "bold"),
                      text=f"DPS  {dur:5.0f}s{status}")

        # header
        c.create_text(8, 26, anchor="nw", fill=COL_DIM, font=("Consolas", 9),
                      text=f"{'name':<14}{'dps':>6}{'cur':>6}{'tot':>7}")

        y = 42
        any_approx = False
        for r in rows[:TOP_N]:
            # Color by REAL identity tier; current target wins for visibility.
            if r["is_me"]:
                col = COL_ME
            elif r["is_target"]:
                col = COL_TARGET
            else:
                col = TIER_COLORS.get(r.get("tier", "unknown"), COL_NPC)
            # Only YOUR own damage is authoritative; everyone else is server-echoed
            # to this client and can diverge from their own log (resist-vs-hit
            # desync, un-broadcast ticks). Mark non-self rows approximate with "~".
            approx = not r["is_me"]
            any_approx = any_approx or approx
            name = ("~" if approx else "") + r["name"]
            if len(name) > 13:
                name = name[:12] + "…"
            line = f"{name:<14}{r['dps']:>6.0f}{r['cur_dps']:>6.0f}{r['total']:>7}"
            c.create_text(8, y, anchor="nw", fill=col, font=("Consolas", 10), text=line)
            y += 18
            if y > self.height - 40:
                break

        # healers footer
        healers = [r for r in rows if r["healing"] > 0]
        if healers:
            y = min(y + 4, self.height - 22)
            top_heal = max(healers, key=lambda r: r["healing"])
            c.create_text(8, y, anchor="nw", fill=COL_HEAL, font=("Consolas", 9),
                          text=f"HPS {top_heal['name'][:12]:<12}{top_heal['hps']:>5.0f}  tot {top_heal['healing']}")
            y += 16
        # legend: explain the ~ marker once, at the bottom.
        if any_approx:
            c.create_text(8, min(y, self.height - 14), anchor="nw", fill=COL_DIM,
                          font=("Consolas", 8), text="~ as your client sees it (others approx)")

        if not rows:
            c.create_text(8, 48, anchor="nw", fill=COL_DIM, font=("Consolas", 10),
                          text="waiting for combat...")

    def _tick(self):
        # DURABILITY: every step is best-effort and the next tick is ALWAYS
        # rescheduled (in finally). A transient render/win32 error must never skip
        # the reschedule -- that would freeze the overlay permanently (process
        # alive but not updating), which looks like "the meter stopped working".
        try:
            if not self._style_applied:
                self._apply_overlay_style()
            self._poll_pos_counter += 1
            if self._poll_pos_counter % max(1, UI_HZ * 2) == 1:
                self._reposition()
            self._update_topmost()
            self._draw()
        except Exception as e:
            try:
                print(f"[overlay] tick error (continuing): {e}")
            except Exception:
                pass
        finally:
            try:
                self.root.after(int(1000 / UI_HZ), self._tick)
            except Exception:
                pass

    def _update_topmost(self):
        """Float topmost ONLY while a monitored mnm.exe (or this overlay) is the
        foreground window -- so the meter doesn't sit on top of every other app."""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            fg_pid = _mgr_foreground_pid()
            fg_hwnd = user32.GetForegroundWindow()
            # monitored game pids (live mode); replay/no-feed -> always topmost.
            monitored = set()
            mgr = getattr(self.feed, "manager", None) if self.feed else None
            if mgr is not None:
                monitored = mgr.monitored_pids or set()
            try:
                own = user32.GetAncestor(self.root.winfo_id(), 2)  # GA_ROOT
            except Exception:
                own = None
            # over_game: a monitored client is foreground, OR our own window is
            # (so dragging the meter doesn't make it drop itself). No feed -> stay up.
            if mgr is None:
                over_game = True
            else:
                over_game = (fg_pid in monitored) or (own is not None and fg_hwnd == own)
            hwnd = own or self.root.winfo_id()
            if over_game and not self._is_topmost:
                self.root.attributes("-topmost", True)
                _set_topmost_no_activate(hwnd, True)
                self._is_topmost = True
            elif not over_game and self._is_topmost:
                # Tk's -topmost must be cleared too, else Windows re-applies it.
                self.root.attributes("-topmost", False)
                _set_topmost_no_activate(hwnd, False)
                self._is_topmost = False
        except Exception:
            pass

    def run(self):
        self._reposition()
        self.root.after(200, self._tick)
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            pass


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def _supervise() -> int:
    """Relaunch the overlay as a child process whenever it exits, so a crash or a
    fatal frida/tk error self-heals. Ctrl-C stops the whole thing."""
    import subprocess
    child_args = [a for a in sys.argv[1:] if a != "--supervise"]
    cmd = [sys.executable, "-u", str(Path(__file__).resolve())] + child_args
    backoff = 2.0
    print(f"[supervisor] DPS overlay watchdog active; relaunches on exit. "
          f"Ctrl-C to stop.\n[supervisor] cmd: {' '.join(cmd)}")
    try:
        while True:
            t0 = time.time()
            print("[supervisor] launching overlay ...")
            try:
                rc = subprocess.call(cmd)
            except Exception as e:
                rc = -1
                print(f"[supervisor] launch error: {e}")
            ran = time.time() - t0
            # A long run = healthy -> reset backoff; an instant exit = crash-loop -> back off.
            backoff = 2.0 if ran > 30 else min(backoff * 2, 30.0)
            print(f"[supervisor] overlay exited (rc={rc}) after {ran:.0f}s; "
                  f"restarting in {backoff:.0f}s")
            time.sleep(backoff)
    except KeyboardInterrupt:
        print("\n[supervisor] stopped by user.")
        return 0


def main():
    global ENCOUNTER_GAP
    ap = argparse.ArgumentParser(description="Real-time DPS overlay for Monsters and Memories")
    ap.add_argument("--pid", type=int, help="OPTIONAL hard filter to a single mnm.exe pid "
                    "(default: auto-detect + follow ALL instances)")
    ap.add_argument("--client", type=int, help="pin the meter to one mnm.exe pid (multibox); "
                    "default = follow foreground")
    ap.add_argument("--replay", action="store_true", help="Feed chat_snapshot.json through the parser (test mode)")
    ap.add_argument("--overlay", action="store_true", help="Force showing the overlay (default on for live; opt-in for replay)")
    ap.add_argument("--replay-speed", type=float, default=0.0, help="Seconds between replayed lines (0 = instant)")
    ap.add_argument("--self-test", action="store_true", help="Run parser assertions and exit")
    ap.add_argument("--history", nargs="?", type=int, const=0, metavar="N",
                    help="Print the saved per-encounter parses and exit (optionally only the last N)")
    ap.add_argument("--no-save", action="store_true",
                    help="Live mode: do NOT persist finished encounters to the parse log")
    ap.add_argument("--save-parses", action="store_true",
                    help="Replay mode: also append the detected encounters to the parse log")
    ap.add_argument("--parse-log", type=Path, default=PARSE_LOG,
                    help=f"Path to the per-encounter parse log (default: {PARSE_LOG})")
    ap.add_argument("--encounter-gap", type=float, default=ENCOUNTER_GAP, metavar="SECONDS",
                    help=f"Idle seconds that end an encounter (default: {ENCOUNTER_GAP:.0f}; "
                         "raise it if single fights split into fragments)")
    ap.add_argument("--supervise", action="store_true",
                    help="Watchdog: relaunch the overlay automatically if it ever exits or "
                         "crashes (Ctrl-C to stop). Most durable way to run it.")
    args = ap.parse_args()

    # Process-level durability: re-exec the overlay as a child and restart on exit.
    if args.supervise:
        return _supervise()

    # Apply the encounter-gap override globally (ingest reads the module value).
    ENCOUNTER_GAP = args.encounter_gap

    if args.self_test:
        return self_test()

    if args.history is not None:
        parses = load_parses(args.parse_log)
        if not parses:
            print(f"No saved parses yet at {args.parse_log}")
            return 0
        shown = parses[-args.history:] if args.history and args.history > 0 else parses
        print(f"{len(shown)} of {len(parses)} saved encounter(s) from {args.parse_log}:\n")
        first = len(parses) - len(shown) + 1
        for i, enc in enumerate(shown, first):
            _print_encounter(enc, i)
            print()
        return 0

    if args.replay:
        # Replay persists only when explicitly asked (it's test/review data).
        cb = (lambda s: persist_encounter(s, args.parse_log)) if args.save_parses else None
        engine = DpsEngine(on_encounter_end=cb)
        if args.overlay:
            # Run replay in a thread (slow) while the overlay renders live.
            speed = args.replay_speed if args.replay_speed > 0 else 0.05
            th = threading.Thread(target=run_replay, args=(engine, speed, None, False), daemon=True)
            th.start()
            print("Replay feeding engine; overlay window opening (no game pid -> fixed position).")
            Overlay(engine, feed=None, game_pid=None).run()
        else:
            run_replay(engine, speed=args.replay_speed, verbose=True)
        if args.save_parses:
            print(f"Saved {len(engine.history)} encounter(s) to {args.parse_log}")
        return 0

    # Live mode -- auto-detect + auto-reconnect + multi-client (follow foreground).
    feed = FridaFeed(pin_pid=args.pid, pinned_client=args.client,
                     save=not args.no_save, parse_log=args.parse_log)
    if not feed.start():
        print("Could not start frida feed. Use --replay to validate the parser offline.")
        return 1

    print("Overlay starting (transparent, topmost, draggable via the title bar). "
          "Auto-attaches/reconnects to mnm.exe. Close with Ctrl-C here.")
    try:
        # engine=None -> overlay renders the foreground client's engine each frame.
        Overlay(engine=None, feed=feed, game_pid=None).run()
    finally:
        feed.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
