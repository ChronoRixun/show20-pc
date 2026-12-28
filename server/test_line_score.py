"""Show 21's line-score fault (12-26: its game writes the newest inning first, so the page after a nine-inning game
showed zeros), checked against Show 20's decoder. Show 20 takes each inning's number from its own header, so the
order of the innings must not matter. No multi-inning upload of Show 20 is stored yet (the walks play one inning),
so both orders are tested."""
import unittest

from cpu import inning_runs

AWAY = [0, 1, 0, 2, 0, 0, 3, 0, 1]
HOME = [1, 0, 0, 0, 4, 0, 0, 2, 0]
LEGEND = "^n^Game Log Legend^n^K: Strikeout BB: Walk^n^Box Score^n^Runs: 7 Hits: 11^n^"


def inning(number):
    return (f"^c1^Inning {number}:^c0^^n^Birds batting. ^n^Runs: {AWAY[number - 1]} Hits: 1 Walks: 0 Errors: 0 "
            f"Pitches: 12^n^Home Club batting. ^n^Runs: {HOME[number - 1]} Hits: 2 Walks: 1 Errors: 0 Pitches: 15^n^")


TOTALS = {"away": {"runs": sum(AWAY)}, "home": {"runs": sum(HOME)}}
EXPECTED = {"away": {str(n): r for n, r in enumerate(AWAY, 1)}, "home": {str(n): r for n, r in enumerate(HOME, 1)}}


class LineScoreOrderTests(unittest.TestCase):
    def test_first_inning_first(self):
        self.assertEqual(inning_runs("".join(inning(n) for n in range(1, 10)) + LEGEND, TOTALS), EXPECTED)

    def test_newest_inning_first_as_in_show_21(self):
        self.assertEqual(inning_runs("".join(inning(n) for n in range(9, 0, -1)) + LEGEND, TOTALS), EXPECTED)

    def test_extra_innings_newest_first(self):
        away, home = AWAY + [0, 1], HOME + [0, 0]
        log = "".join((f"^c1^Inning {n}:^c0^^n^Birds batting. ^n^Runs: {away[n - 1]} Hits: 0 Walks: 0 Errors: 0 "
                       f"Pitches: 9^n^Home Club batting. ^n^Runs: {home[n - 1]} Hits: 0 Walks: 0 Errors: 0 Pitches: 9^n^")
                      for n in range(11, 0, -1)) + LEGEND
        line = inning_runs(log, {"away": {"runs": sum(away)}, "home": {"runs": sum(home)}})
        self.assertEqual(line["away"]["11"], 1)
        self.assertEqual(line["home"]["5"], 4)


if __name__ == "__main__":
    unittest.main()
