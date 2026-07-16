"""Tests for client_re/mine_chat_items.py — chat item/loot mining."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "mine_chat_items", ROOT / "client_re" / "mine_chat_items.py"
)
mci = importlib.util.module_from_spec(_spec)
assert _spec and _spec.loader
# Register before exec so dataclass() can resolve the module's __dict__.
sys.modules["mine_chat_items"] = mci
_spec.loader.exec_module(mci)


class TestParseItemTokens:
    """Token regex: canonical [item|id|inst|name] and UI <link> forms."""

    def test_canonical_token(self):
        text = 'wts [item|d8319bac8d031775edde8eb1|6710681|Copper Ore] 25s'
        toks = mci.parse_item_tokens(text)
        assert toks == [("d8319bac8d031775edde8eb1", "6710681", "Copper Ore")]

    def test_multiple_tokens(self):
        text = (
            "WTS [item|64d7255fca3095ebe04ec9fd|7150112|Cinder Beetle Serrated Mandible]3g "
            "[item|05cab3c75c0f833fdf4fd41a|7154446|Bonebreakers]8g"
        )
        toks = mci.parse_item_tokens(text)
        names = [t[2] for t in toks]
        assert names == ["Cinder Beetle Serrated Mandible", "Bonebreakers"]

    def test_name_with_apostrophe_and_colon(self):
        text = "[item|3cf0b17f09cec00ae1d4bfd3|6550152|Maleq's Toothpick]"
        toks = mci.parse_item_tokens(text)
        assert toks[0][2] == "Maleq's Toothpick"

    def test_ui_link_form(self):
        raw = (
            'Kobayashi auctions, "<link="item|755128b42298f29e4f855fee|6030951">'
            '<color=green><b><u>[Chipped Amber]</u></b></color></link> 10s"'
        )
        toks = mci.parse_item_tokens(raw)
        assert ("755128b42298f29e4f855fee", "6030951", "Chipped Amber") in toks

    def test_dedup_within_string(self):
        text = (
            "[item|d8319bac8d031775edde8eb1|111|Copper Ore] "
            "[item|d8319bac8d031775edde8eb1|222|Copper Ore]"
        )
        toks = mci.parse_item_tokens(text)
        # Same id+name -> single entry.
        assert len(toks) == 1

    def test_no_tokens(self):
        assert mci.parse_item_tokens('WTB Monk wepon') == []

    def test_id_must_be_24_hex(self):
        # Too short / non-hex must not match.
        assert mci.parse_item_tokens("[item|abc|1|Thing]") == []
        assert mci.parse_item_tokens("[item|zzzz9471f975601473792884|1|Thing]") == []


class TestParseLootLine:
    """Loot-line detection and mob-name extraction."""

    def test_basic_loot_line(self):
        text = "--You loot [item|3b9eae4b79a3090957aed13e|7166704|Bat Wing] from a desert bat's corpse.--"
        result = mci.parse_loot_line(text)
        assert result == ("3b9eae4b79a3090957aed13e", "Bat Wing", "a desert bat")

    def test_loot_line_zero_instance(self):
        text = "--You loot [item|3b9eae4b79a3090957aed13e|0|Bat Wing] from a desert bat's corpse.--"
        result = mci.parse_loot_line(text)
        assert result is not None
        assert result[1] == "Bat Wing"
        assert result[2] == "a desert bat"

    def test_mob_keeps_article(self):
        text = "You loot [item|ecfab4f31a58122a9c917a93|7166706|Bat Tooth] from a desert bat's corpse."
        _id, name, mob = mci.parse_loot_line(text)
        assert mob == "a desert bat"

    def test_auction_mention_is_not_loot(self):
        text = 'Soulz auctions, "wts [item|6ed09b0b4384c814676c13e0|4996877|Cinder Beetle Mandible] 25s"'
        assert mci.parse_loot_line(text) is None


class TestMine:
    """End-to-end: loot vs mention distinction and aggregation."""

    def _msg(self, text, ts="2026-06-23T00:00:00", raw=None):
        return {"text": text, "raw": raw if raw is not None else text, "timestamp": ts}

    def test_loot_creates_drop_and_source(self):
        msgs = [
            self._msg(
                "--You loot [item|3b9eae4b79a3090957aed13e|7166704|Bat Wing] from a desert bat's corpse.--"
            )
        ]
        catalog, drops = mci.mine(msgs)
        assert "3b9eae4b79a3090957aed13e" in catalog
        rec = catalog["3b9eae4b79a3090957aed13e"]
        assert rec.loot_count == 1
        assert rec.mention_count == 0
        assert rec.sources == {"a desert bat"}
        assert ("3b9eae4b79a3090957aed13e", "a desert bat") in drops

    def test_mention_has_no_drop(self):
        msgs = [self._msg('wts [item|d8319bac8d031775edde8eb1|6710681|Copper Ore] 25s')]
        catalog, drops = mci.mine(msgs)
        rec = catalog["d8319bac8d031775edde8eb1"]
        assert rec.mention_count == 1
        assert rec.loot_count == 0
        assert rec.sources == set()
        assert drops == {}

    def test_drop_observations_aggregate(self):
        line = "--You loot [item|3b9eae4b79a3090957aed13e|7166704|Bat Wing] from a desert bat's corpse.--"
        catalog, drops = mci.mine([self._msg(line), self._msg(line)])
        obs = drops[("3b9eae4b79a3090957aed13e", "a desert bat")]
        assert obs.observations == 2

    def test_same_item_looted_and_mentioned(self):
        loot = "--You loot [item|3b9eae4b79a3090957aed13e|0|Bat Wing] from a desert bat's corpse.--"
        mention = "wts [item|3b9eae4b79a3090957aed13e|999|Bat Wing]"
        catalog, drops = mci.mine([self._msg(loot), self._msg(mention)])
        rec = catalog["3b9eae4b79a3090957aed13e"]
        assert rec.loot_count == 1
        assert rec.mention_count == 1
        assert len(drops) == 1

    def test_first_last_seen(self):
        a = self._msg('[item|d8319bac8d031775edde8eb1|1|Copper Ore]', ts="2026-06-23T01:00:00")
        b = self._msg('[item|d8319bac8d031775edde8eb1|1|Copper Ore]', ts="2026-06-23T05:00:00")
        catalog, _ = mci.mine([b, a])
        rec = catalog["d8319bac8d031775edde8eb1"]
        assert rec.first_seen == "2026-06-23T01:00:00"
        assert rec.last_seen == "2026-06-23T05:00:00"


class TestToCrowdDrops:
    """crowd-drops.json shaping for build_relations compatibility."""

    def test_shape(self):
        obs = mci.DropObservation(
            item_id="x", item_name="Bat Wing", mob_name="a desert bat", observations=2
        )
        rows = mci.to_crowd_drops({obs.key(): obs})
        assert rows == [
            {
                "item_name": "Bat Wing",
                "mob_name": "a desert bat",
                "zone": None,
                "observations": 2,
                "contributors": 1,
                "source": "frida_chat",
            }
        ]


class TestIterMessages:
    """Loading from snapshot JSON and JSONL."""

    def test_snapshot_messages(self, tmp_path):
        import json

        snap = tmp_path / "snap.json"
        snap.write_text(json.dumps({"messages": [{"text": "hi"}]}), encoding="utf-8")
        msgs = mci.iter_messages(snap, tmp_path / "missing.jsonl")
        assert msgs == [{"text": "hi"}]

    def test_jsonl_messages(self, tmp_path):
        import json

        jl = tmp_path / "log.jsonl"
        jl.write_text(json.dumps({"text": "a"}) + "\n" + json.dumps({"text": "b"}) + "\n", encoding="utf-8")
        msgs = mci.iter_messages(tmp_path / "missing.json", jl)
        assert [m["text"] for m in msgs] == ["a", "b"]

    def test_missing_files(self, tmp_path):
        assert mci.iter_messages(tmp_path / "no.json", tmp_path / "no.jsonl") == []
