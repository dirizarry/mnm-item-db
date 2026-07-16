#!/usr/bin/env python3
"""Live identity / roster tracker for the Monsters and Memories DPS meter.

The DPS overlay used to decide "friendly vs enemy" with a name heuristic
(``is_friendly_name`` -> "name has no leading article"). That wrongly marked
NAMED NPCs ("Thorne Grinholdt", "Garran Grinholdt") -- whose names also lack an
article -- as friendly group members.

``IdentityTracker`` replaces that with REAL identity data sourced from the game's
own authoritative per-entity methods, hooked live by ``client_re/frida_dps.js``
and delivered as ``{"type": "identity", ...}`` frida messages:

    kind="etype"  name, etype, id   <- SetEntityValuesFromPacket (spawn packet)
                                        etype 0=player 1=NPC/mob 3=corpse
                                        4=harvestable 6=object
    kind="name"   name, id          <- Client.UpdateName (entity id <-> name)
    kind="mine"   name, value, guild<- Client.get_IsMine  (value=True => self;
                                        guild = the local player's own guild)
    kind="party"  name, value       <- Client.get_IsInMyParty (True => self OR
                                        a current party member)
    kind="guild"  name, guild       <- Client.UpdateGuild (per-entity guild name)

From those signals it maintains, per game client (per pid):
    * self_name           the local player's character name ("You" maps to it)
    * group               set of names the game reports as in-my-party
    * guild               set of names whose guild == my guild (+ explicit
                          guildmates), excluding NPCs
    * name -> etype       so a named NPC is *never* promoted to friendly
    * my_guild            the local player's guild name (to match guildmates)
    * pets                names the DPS engine flagged as acting on a pet channel

and exposes ``classify(name)`` returning one of:
    "self", "pet", "group", "guild", "player", "enemy", "unknown".

Tier order (highest first): self > pet > group > guild > player > enemy.
"Friendly" for ranking = self | pet | group | guild. No NPC (etype 1/3/4/6) is
ever friendly, even if its name lacks a leading article.

Design notes
------------
* Pure data + a tiny message handler; no frida import here. The overlay owns the
  ClientManager and routes per-pid messages to a per-pid IdentityTracker, so
  multi-boxing keeps each client's identity separate and a reconnect can simply
  drop+recreate the tracker (``reset()``).
* The party signal is edge-reported by JS (only on change) and can report False
  when a member leaves, so the group set both grows and shrinks live.
* ETYPE is the player-vs-NPC backstop: any name observed with a non-player etype
  is forced to "enemy" unless the game itself put it in our group/guild (which it
  never does for NPCs).
"""
from __future__ import annotations

import threading
from typing import Optional

# Canonical alias the combat parser uses for the local player.
YOU = "You"

# etype values from SetEntityValuesFromPacket (confirmed live).
ETYPE_PLAYER = 0
ETYPE_NPC = 1
ETYPE_CORPSE = 3
ETYPE_HARVEST = 4
ETYPE_OBJECT = 6
# Anything that is not a player is a non-player entity (never friendly).
_NONPLAYER_ETYPES = {ETYPE_NPC, ETYPE_CORPSE, ETYPE_HARVEST, ETYPE_OBJECT}

# Classification tiers, best (most friendly) first.
TIER_ORDER = ("self", "pet", "group", "guild", "player", "enemy", "unknown")
_FRIENDLY_TIERS = frozenset({"self", "pet", "group", "guild"})
# Rank weight for sorting: lower = listed higher.
_TIER_RANK = {t: i for i, t in enumerate(TIER_ORDER)}


def is_friendly_tier(tier: str) -> bool:
    """True if a classify() tier counts as friendly for ranking/coloring."""
    return tier in _FRIENDLY_TIERS


def tier_rank(tier: str) -> int:
    """Sort key: self=0 ... enemy/unknown last. Lower sorts first."""
    return _TIER_RANK.get(tier, len(TIER_ORDER))


class IdentityTracker:
    """Maintains live identity for ONE game client and classifies names.

    Thread-safe: ``handle_identity_message`` (frida thread) and ``classify`` /
    ``snapshot`` (overlay thread) share an internal lock.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.self_name: Optional[str] = None
        self.my_guild: Optional[str] = None
        self.group: set[str] = set()
        self.guild: set[str] = set()        # names confirmed in my guild
        self.pets: set[str] = set()
        self._etype: dict[str, int] = {}    # name -> etype
        self._guild_of: dict[str, str] = {} # name -> that entity's guild name
        self._id_to_name: dict[int, str] = {}

    # -- lifecycle ----------------------------------------------------------
    def reset(self) -> None:
        """Clear all state (used on reconnect to a fresh game session)."""
        with self._lock:
            self.self_name = None
            self.my_guild = None
            self.group.clear()
            self.guild.clear()
            self.pets.clear()
            self._etype.clear()
            self._guild_of.clear()
            self._id_to_name.clear()

    # -- canonicalization ---------------------------------------------------
    def canonical(self, name: Optional[str]) -> Optional[str]:
        """Map the combat parser's "You" alias to the real local name (if known)."""
        if name is None:
            return None
        if name == YOU:
            with self._lock:
                return self.self_name or YOU
        return name

    # -- ingest -------------------------------------------------------------
    def handle_identity_message(self, payload: dict) -> None:
        """Process one ``type=="identity"`` frida payload from frida_dps.js."""
        kind = payload.get("kind")
        name = payload.get("name")
        if not name:
            return
        with self._lock:
            if kind == "etype":
                et = payload.get("etype")
                if et is not None:
                    self._etype[name] = int(et)
                eid = payload.get("id")
                if isinstance(eid, int):
                    self._id_to_name[eid] = name
                self._reconcile_guild(name)
            elif kind == "name":
                eid = payload.get("id")
                if isinstance(eid, int):
                    self._id_to_name[eid] = name
            elif kind == "mine":
                if payload.get("value"):
                    self.self_name = name
                    g = payload.get("guild")
                    if g:
                        self.my_guild = g
                    # The self entity is implicitly not an enemy NPC.
                    self._etype.setdefault(name, ETYPE_PLAYER)
                    self._reconcile_all_guild()
            elif kind == "party":
                if payload.get("value"):
                    self.group.add(name)
                    self._etype.setdefault(name, ETYPE_PLAYER)
                else:
                    self.group.discard(name)
            elif kind == "guild":
                g = payload.get("guild")
                if g:
                    self._guild_of[name] = g
                else:
                    self._guild_of.pop(name, None)
                self._reconcile_guild(name)

    def note_pet(self, name: Optional[str]) -> None:
        """The DPS engine saw ``name`` act on a pet channel -> remember it as a pet.

        (Pet attribution lives in the combat parser; this lets classify() rank a
        pet above generic players. NPC etype still wins, so an NPC mis-flagged as
        a pet stays an enemy.)"""
        if not name or name == YOU:
            return
        with self._lock:
            self.pets.add(name)

    # -- guild reconciliation ----------------------------------------------
    def _reconcile_guild(self, name: str) -> None:
        """Recompute whether ``name`` belongs to my guild (NPCs excluded)."""
        if self._etype.get(name) in _NONPLAYER_ETYPES:
            self.guild.discard(name)
            return
        g = self._guild_of.get(name)
        if g and self.my_guild and g == self.my_guild:
            self.guild.add(name)
        else:
            self.guild.discard(name)

    def _reconcile_all_guild(self) -> None:
        for n in list(self._guild_of.keys()):
            self._reconcile_guild(n)

    # -- classification -----------------------------------------------------
    def classify(self, name: Optional[str]) -> str:
        """Return the identity tier for ``name``.

        One of: self, pet, group, guild, player, enemy, unknown.
        Tiers (best first): self > pet > group > guild > player > enemy.

        A NAMED NPC (etype NPC/corpse/harvest/object) is forced to "enemy" --
        this is the fix for named NPCs like "Thorne Grinholdt". The one exception
        is a confirmed PET: your pet IS an NPC entity (etype 1), but the game
        attributes its hits to a dedicated pet channel, so a name flagged via
        ``note_pet`` is authoritatively yours and ranks as "pet" (friendly).
        Group/guild membership is only honored for player-etyped entities so a
        stale name collision can never promote a mob.
        """
        if not name:
            return "unknown"
        with self._lock:
            cn = self.canonical(name)

            # Self (either the alias or the resolved local name).
            if name == YOU or (self.self_name is not None and cn == self.self_name):
                return "self"

            # Pet: confirmed by the game's pet damage channel, so it wins over the
            # NPC-etype backstop (a pet is an NPC entity but it is YOURS).
            if cn in self.pets:
                return "pet"

            et = self._etype.get(cn)
            is_nonplayer = et in _NONPLAYER_ETYPES

            if is_nonplayer:
                # Named NPC -> always enemy (the core bug fix). Group/guild are
                # NOT consulted, so a leaked guild tag on a mob cannot help it.
                return "enemy"

            # Player-etyped (or not-yet-typed): honor real group/guild membership.
            if cn in self.group:
                return "group"
            if cn in self.guild:
                return "guild"
            if et == ETYPE_PLAYER:
                return "player"
            # No etype seen yet and no membership -> unknown (heuristic fallback
            # is applied by the overlay only for ranking, never coloring).
            return "unknown"

    def is_friendly(self, name: Optional[str]) -> bool:
        """True if ``name`` is self/pet/group/guild (never an NPC)."""
        return is_friendly_tier(self.classify(name))

    # -- introspection (verification / debugging) ---------------------------
    def snapshot(self) -> dict:
        with self._lock:
            return {
                "self_name": self.self_name,
                "my_guild": self.my_guild,
                "group": sorted(self.group),
                "guild": sorted(self.guild),
                "pets": sorted(self.pets),
                "etype": dict(self._etype),
            }


__all__ = [
    "IdentityTracker",
    "YOU",
    "is_friendly_tier",
    "tier_rank",
    "TIER_ORDER",
    "ETYPE_PLAYER",
    "ETYPE_NPC",
]
