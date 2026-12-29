"""Tournament openings, per-game seeds and confidence intervals."""

import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from laserchess import elo, experiment, leaderboard, saved_engines, tournament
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


    def test_everyone_has_played_about_as_many_games_at_every_point(self):
        for count in (2, 3, 4, 7, 10, 28):
            with self.subTest(entrants=count):
                entrants = [tournament.Entrant(f"e{n}", "random") for n in range(count)]
                games = dict.fromkeys((entrant.label for entrant in entrants), 0)
                first = dict(games)
                for a, b, _ in tournament.schedule(entrants, 3):
                    games[a.label] += 1
                    games[b.label] += 1
                    first[a.label] += 1
                    # One entrant sits out each round when the number is odd.
                    self.assertLessEqual(max(games.values()) - min(games.values()), 1 if count % 2 == 0 else 2)
                    self.assertTrue(all(abs(2 * first[label] - games[label]) <= 1 for label in games))

    def test_rounds_pair_everyone_once(self):
        entrants = [tournament.Entrant(f"e{n}", "random") for n in range(7)]
        rounds = tournament.rounds(entrants)
        self.assertEqual(len(rounds), 7)
        met = [frozenset((a.label, b.label)) for pairs in rounds for a, b in pairs]
        self.assertEqual(len(met), len(set(met)))
        self.assertEqual(len(met), 21)
        for pairs in rounds:
            playing = [entrant.label for pair in pairs for entrant in pair]
            self.assertEqual(len(playing), len(set(playing)))


class ReportTests(unittest.TestCase):
    @staticmethod
    def result(first, second, winner_seat):
        winner = None if winner_seat is None else (first, second)[winner_seat]
        return tournament.GameResult(first, second, winner, "royal-captured", 10, 0, 1.0, winner_seat=winner_seat)

    def test_ratings_are_the_leaderboards(self):
        played = [self.result("a", "b", 0), self.result("b", "c", None), self.result("c", "a", 1),
                  self.result("a", "c", 1), self.result("b", "a", 0)]
        ratings = experiment.elo_ratings(played)
        self.assertEqual(ratings["a"]["games"], 4)
        # The leaderboard replays stored matches by time; here they are in the order the games finished.
        stored = [{"engines": [{"id": r.first}, {"id": r.second}], "winner": r.winner_seat, "played": 100 + n,
                   "id": f"z{9 - n}"} for n, r in enumerate(played)]
        self.assertEqual(ratings, elo.replay(stored))
        self.assertNotEqual(ratings, experiment.elo_ratings(played[::-1]))

    def test_table_shows_elo_and_records(self):
        played = [self.result("a", "b", 0)]
        entrants = {label: tournament.Entrant(label, "random") for label in "ab"}
        lines = experiment.table(played, experiment.elo_ratings(played), entrants).splitlines()
        self.assertIn("rated", lines[0])
        self.assertEqual(lines[1].split()[1:4], ["a", "1520", "1"])
        self.assertEqual(lines[2].split()[1:4], ["b", "1480", "1"])
        marked = experiment.table(played, experiment.elo_ratings(played), entrants, frozenset("b")).splitlines()
        self.assertEqual(marked[2].split()[1:3], ["b", "*"])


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
