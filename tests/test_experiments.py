"""Tournament openings, per-game seeds and confidence intervals."""

import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from laserchess import leaderboard, saved_engines, tournament
from laserchess.engine import Game
from laserchess.setups import get_setup

from fixtures import small_setup


class OpeningTests(unittest.TestCase):
    def test_openings_leave_the_kings_safe(self):
        for setup in (get_setup("original-8x8"), small_setup()):
            openings = tournament.generate_openings(setup, 30, 2, seed=1)
            positions = set()
            for moves in openings:
                self.assertEqual(len(moves), 2)
                game = Game(setup)
                for action in moves:
                    game.apply_action(action)
                self.assertFalse(game.game_over)
                self.assertFalse(tournament._can_capture_at_once(game))
                positions.add(game.state_key())
            self.assertEqual(len(positions), 30)

    def test_the_seed_decides_them(self):
        setup = get_setup()
        self.assertEqual(tournament.generate_openings(setup, 5, 2, 1), tournament.generate_openings(setup, 5, 2, 1))
        self.assertNotEqual(tournament.generate_openings(setup, 5, 2, 1), tournament.generate_openings(setup, 5, 2, 2))

    def test_no_plies(self):
        self.assertEqual(tournament.generate_openings(get_setup(), 3, 0, 1), [[], [], []])


class ScheduleTests(unittest.TestCase):
    def test_every_engine_plays_each_side_of_each_opening_equally(self):
        entrants = [tournament.Entrant(name, "random") for name in "abc"]
        jobs = tournament.schedule(entrants, 4)
        self.assertEqual(len(jobs), 3 * 4 * 2)
        for a in "abc":
            for b in set("abc") - {a}:
                for opening in range(4):
                    seats = [(first.label, second.label) for first, second, index in jobs
                             if index == opening and {first.label, second.label} == {a, b}]
                    self.assertEqual(sorted(seats), sorted([(a, b), (b, a)]))


class MainTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        patch = mock.patch.object(saved_engines, "ENGINES_DIR", self.folder / "engines")
        patch.start()
        self.addCleanup(patch.stop)
        saved_engines.create("fixed", "random", {"seed": 5})
        saved_engines.create("grab", "greedy", {"seed": 5})

    def play(self, *extra):
        output = self.folder / "out.json"
        seeds = []
        build = tournament.build_engine

        def recording(entrant, seed=None):
            if seed is not None:
                seeds.append((entrant.label, seed))
            return build(entrant, seed)

        arguments = ["--openings", "3", "--no-submit", "--json", str(output), *extra]
        with mock.patch.object(tournament, "build_engine", recording):
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(tournament.main(arguments), 0)
        games = [{key: value for key, value in game.items() if key not in ("seconds", "performance")}
                 for game in json.loads(output.read_text())]
        return games, seeds, printed.getvalue()

    def test_seeds_differ_between_games_despite_a_saved_seed(self):
        games, seeds, printed = self.play("--seed", "7")
        self.assertEqual(len(seeds), len(set(seeds)))
        self.assertEqual(len({seed for _, seed in seeds}), 2 * len(games))
        self.assertIn("95% interval", printed)
        self.assertIn("fixed vs grab" if "fixed vs grab:" in printed else "grab vs fixed", printed)

    def test_a_seed_repeats_the_run_and_without_one_runs_differ(self):
        self.assertEqual(self.play("--seed", "7")[0], self.play("--seed", "7")[0])
        self.assertNotEqual(self.play()[0], self.play()[0])


class IntervalTests(unittest.TestCase):
    def test_coverage(self):
        rng = random.Random(1)
        for chances in ((0.3, 0.3, 0.4), (0.6, 0.2, 0.2), (0.1, 0.8, 0.1)):
            truth = chances[1] * 0.5 + chances[2]
            covered = 0
            for _ in range(1000):
                scores = [sum(rng.choices((0, 0.5, 1), chances, k=2)) / 2 for _ in range(50)]
                low, high = leaderboard.paired_interval(scores)
                covered += low <= truth <= high
            self.assertGreater(covered, 920)

    def test_identical_results_are_not_certain(self):
        low, high = leaderboard.paired_interval([1.0] * 3)
        self.assertLess(low, 0.7)
        self.assertEqual(high, 1.0)

    def test_rating_margins_shrink_with_games(self):
        def margin(games):
            pairs = {("a", "b"): [games, 0, games], ("b", "a"): [games, 0, games]}
            return leaderboard.rating_margins(pairs, leaderboard.ratings(pairs))["a"]

        self.assertAlmostEqual(margin(100) / margin(400), 2, delta=0.05)
        # 200 even games: the difference is known to about +-48 Elo, so each side to half of that.
        self.assertAlmostEqual(margin(100), 24, delta=2)


if __name__ == "__main__":
    unittest.main()
