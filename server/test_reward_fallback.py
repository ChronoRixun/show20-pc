"""Tier rewards that fall back to 250 Stubs.

prize() pays Stubs when a reward card or pack is missing, and the tier then counts as claimed for good.
No shipped catalogue reaches that, because a program whose reward is missing is not created. This guard
fails if new content ever adds a reachable reward the catalogue lacks, before a player loses it.
"""
from pathlib import Path
import tempfile
import types
import unittest

import progression as pg
import server
from dd import LocalProfile, load_catalog

CATALOGUES = (("1.00", "catalogue-local.json", False), ("1.00", "catalogue-local.json", True),
              ("1.08", "catalogue-108.json", True))


def reachable_fallbacks(session):
    """Every card or pack tier the session can pay that would fall back to Stubs, and how many were checked."""
    progress = session.progression
    programs = {**pg.TIERS, **progress.monthly_tiers,
                **{program_id: progress.tiers(program_id) for program_id in progress.player_rewards}}
    tiers = [(program_id, tier) for program_id, rows in programs.items() for tier in rows]
    tiers += [(program_id, progress.inning_repeat_tier(index, program_id))
              for program_id in progress.innings() for index in range(3)]
    tiers += [(pg.XP_PATH, progress.repeat_tier(index)) for index in range(len(pg.REPEAT_REWARDS))]
    rewards = [(program_id, tier) for program_id, tier in tiers if tier.kind in ("card", "pack")]
    return [pg.tier_key(program_id, tier) for program_id, tier in rewards
            if progress.prize(tier)[0] != tier.kind], len(rewards)


class RewardFallbackTests(unittest.TestCase):
    def test_no_reachable_reward_falls_back_with_the_default_modes(self):
        for version, name, art_108 in CATALOGUES:
            with self.subTest(version=version, catalogue=name, art_108=art_108):
                path = Path(__file__).with_name(name)
                if not path.is_file():
                    self.skipTest(f"{name} has not been built from the game files")
                with tempfile.TemporaryDirectory() as folder:
                    profile = LocalProfile(Path(folder) / "player.json", starting_stubs=1000, starting_tickets=0,
                                           collection="fresh", catalog=load_catalog(path))
                    session = server.LocalSession(None, 0, profile=profile, version=version, log=lambda text: None,
                                                  enabled=server.DEFAULT_MODES, art_108=art_108)
                    fallbacks, checked = reachable_fallbacks(session)
                self.assertGreater(checked, 60, "the default modes should reach the monthly and player programs")
                self.assertEqual(fallbacks, [])

    def test_a_fallback_is_logged_and_kept_on_record(self):
        lines = []
        profile = types.SimpleNamespace(catalog={})
        shop = types.SimpleNamespace(available=lambda pack: False)
        progress = pg.Progression(profile, shop, lines.append)
        state = {"wallet": {"stubs": 0, "tickets": 0}, "inventory": {}}
        receipt = progress.grant(state, 99, pg.Tier(500, "card", "123"))
        self.assertEqual((receipt["kind"], receipt["amount"]), ("stubs", 250))
        self.assertEqual(state["wallet"]["stubs"], 250)
        self.assertEqual(state["progression"]["fallbacks"], ["99:500"])
        self.assertEqual(lines, ["[show20] reward_fallback tier=99:500 wanted=card:123 paid=stubs:250"])

    def test_a_paid_reward_leaves_no_record(self):
        lines = []
        profile = types.SimpleNamespace(catalog={"123": [{"name": "Synthetic"}]})
        progress = pg.Progression(profile, types.SimpleNamespace(available=lambda pack: True), lines.append)
        state = {"wallet": {"stubs": 0, "tickets": 0}, "inventory": {}}
        progress.grant(state, 99, pg.Tier(500, "card", "123"))
        self.assertEqual(state["inventory"], {"123": 1})
        self.assertNotIn("progression", state)
        self.assertEqual(lines, [])


if __name__ == "__main__":
    unittest.main()
