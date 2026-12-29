import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from laserchess import saved_engines, tournament
from laserchess.engine import Game, GameError

from fixtures import small_setup
from laserchess.engines import (
    EVALUATORS,
    AlphaBetaEngine,
    EngineError,
    Evaluator,
    GreedyEngine,
    create_engine,
    register_evaluator,
)


def quiet_position():
    """Fixture board after a quiet red move: blue cannot win at once, but red threatens to."""
    game = Game(small_setup())
    game.apply_action({"type": "move", "piece_id": "red-king", "x": 0, "y": 2})
    return game


def three_player_setup():
    return {
        "width": 5,
        "height": 5,
        "players": ["a", "b", "c"],
        "royal_piece_types": ["king"],
        "piece_types": {"king": {}, "laser": {"moves": [], "fire": True, "rotate": True}},
        "pieces": [
            {"id": "a-king", "kind": "king", "owner": "a", "x": 0, "y": 0},
            {"id": "a-laser", "kind": "laser", "owner": "a", "x": 0, "y": 4, "orientation": 1},
            {"id": "b-king", "kind": "king", "owner": "b", "x": 4, "y": 0},
            {"id": "c-king", "kind": "king", "owner": "c", "x": 2, "y": 2},
        ],
    }


class MakeUnmakeTests(unittest.TestCase):
    def test_unmake_restores_exact_state_over_random_games(self):
        rng = random.Random(1234)
        destructions = 0
        for _ in range(30):
            game = Game(small_setup())
            for _ in range(60):
                if game.game_over:
                    break
                before = game.as_dict()
                before_order = list(game.pieces)
                before_key = game.position_key()
                for action in game.legal_actions():
                    game.make_move(action)
                    destructions += len(game.pieces) < len(before_order)
                    game.unmake_move()
                    self.assertEqual(game.as_dict(), before)
                    self.assertEqual(list(game.pieces), before_order)
                    self.assertEqual(game.position_key(), before_key)
                    self.assertEqual(game._board, {(p.x, p.y): p for p in game.pieces.values()})
                game.apply_action(rng.choice(game.legal_actions()))
        self.assertGreater(destructions, 0, "random games should exercise destruction and restore")

    def test_make_move_matches_apply_action(self):
        rng = random.Random(99)
        game = Game(small_setup())
        for _ in range(40):
            if game.game_over:
                break
            action = rng.choice(game.legal_actions())
            reference = game.copy()
            reference.apply_action(action)
            game.make_move(action)
            self.assertEqual(game.position_key(), reference.position_key())
            self.assertEqual((game.winner, game.game_over, game.turn), (reference.winner, reference.game_over, reference.turn))

    def test_unmake_without_moves_fails(self):
        with self.assertRaises(GameError):
            Game(small_setup()).unmake_move()

    def test_trace_laser_does_not_mutate_and_predicts_destruction(self):
        game = Game(small_setup())
        game.apply_action({"type": "move", "piece_id": "red-king", "x": 0, "y": 2})
        before = game.as_dict()
        trace = game.trace_laser("blue-laser")
        self.assertEqual(game.as_dict(), before)
        self.assertIn((6, 0), trace["cells"])
        result = game.apply_action({"type": "move", "piece_id": "blue-king", "x": 6, "y": 7})
        self.assertEqual(result["resolution"]["lasers"][0]["destroyed"], trace["destroyed"])

    def test_actions_for_ignores_turn(self):
        game = Game(small_setup())
        self.assertTrue(all(action["piece_id"].startswith("blue") for action in game.actions_for("blue")))
        with self.assertRaises(GameError):
            game.legal_actions("blue")


class AlphaBetaTests(unittest.TestCase):
    def test_finds_win_in_one(self):
        game = Game(small_setup())  # red can hit blue's king immediately
        engine = AlphaBetaEngine(time_limit=2.0)
        game.apply_action(engine.select(game))
        self.assertEqual(game.winner, "red")
        self.assertGreater(engine.stats["score"], 900_000)

    def test_defends_against_win_in_one(self):
        game = quiet_position()  # blue to move; red threatens the mirror tactic
        # Without this the test would pass on any position that has no threat.
        threat = game.copy()
        threat.current_player = "red"
        threat.apply_action({"type": "move", "piece_id": "red-mirror", "x": 3, "y": 7})
        self.assertEqual(threat.winner, "red")
        for evaluator in ("standard", "material", "beam-pressure"):
            with self.subTest(evaluator=evaluator):
                trial = game.copy()
                trial.apply_action(AlphaBetaEngine(evaluator=evaluator, depth=2, time_limit=5.0).select(trial))
                for reply in trial.legal_actions():
                    after = trial.copy()
                    after.apply_action(reply)
                    self.assertNotEqual(after.winner, "red", f"{reply} wins for red")

    def test_search_does_not_change_live_game(self):
        game = quiet_position()
        before = game.as_dict()
        AlphaBetaEngine(depth=3, time_limit=1.0).select(game)
        self.assertEqual(game.as_dict(), before)

    def test_respects_time_limit(self):
        engine = AlphaBetaEngine(depth=50, time_limit=0.3)
        engine.select(quiet_position())
        self.assertLess(engine.stats["seconds"], 1.0)
        self.assertGreaterEqual(engine.stats["depth"], 1)

    def test_three_player_paranoid_search(self):
        game = Game(three_player_setup())
        engine = AlphaBetaEngine(depth=3, time_limit=1.0)
        self.assertIn(engine.select(game), game.legal_actions())

    def test_option_validation(self):
        for options in ({"depth": 0}, {"time_limit": 0}, {"evaluator": "missing"}, {"evaluator_params": {"nope": 1}}):
            with self.subTest(options=options), self.assertRaises(EngineError):
                AlphaBetaEngine(**options)
        self.assertIn("standard", AlphaBetaEngine.info()["choices"]["evaluator"])

    def test_evaluator_params_change_behaviour(self):
        engine = AlphaBetaEngine(evaluator_params={"mobility": 0.0, "royal_value": 50.0})
        self.assertEqual(engine.evaluator.params["royal_value"], 50.0)
        self.assertEqual(engine.evaluator.params["mobility"], 0.0)
        self.assertEqual(engine.evaluator.params["material"], 1.0)

    def test_plain_function_evaluator(self):
        calls = []

        def prefer_blue_king_south(game, player):
            calls.append(player)
            king = game.pieces.get("blue-king")
            return king.y if king else 0.0

        engine = AlphaBetaEngine(evaluator=prefer_blue_king_south, depth=1)
        self.assertEqual(engine.options["evaluator"], "prefer_blue_king_south")
        engine.select(quiet_position())
        self.assertTrue(calls)
        self.assertEqual(set(calls), {"blue"})
        with self.assertRaises(EngineError):
            AlphaBetaEngine(evaluator=prefer_blue_king_south, evaluator_params={"x": 1})

    def test_evaluator_instance_and_registration(self):
        class Constant(Evaluator):
            name = "test-constant"
            params = {"value": 1.0}

            def evaluate(self, game, player):
                return self.params["value"]

        engine = AlphaBetaEngine(evaluator=Constant(value=3), depth=1)
        engine.select(quiet_position())
        self.assertEqual(engine.stats["evaluator"], "test-constant")

        @register_evaluator(name="test-zero")
        def zero(game, player):
            """Always zero."""
            return 0.0

        try:
            engine = create_engine("alphabeta", {"evaluator": "test-zero", "depth": 1})
            self.assertEqual(engine.evaluator.description, "Always zero.")
            engine.select(quiet_position())
        finally:
            EVALUATORS.pop("test-zero", None)

    def test_beats_greedy(self):
        game = Game(small_setup())
        game.apply_action({"type": "move", "piece_id": "red-king", "x": 0, "y": 2})
        engines = {"red": GreedyEngine(seed=3), "blue": AlphaBetaEngine(depth=3, time_limit=0.3)}
        while not game.game_over and game.turn < 80:
            game.apply_action(engines[game.current_player].select(game))
        self.assertNotEqual(game.winner, "red")


class TournamentTests(unittest.TestCase):
    def test_schedule_alternates_sides_and_shares_openings(self):
        a, b = tournament.Entrant("a", "random"), tournament.Entrant("b", "random")
        jobs = tournament.schedule([a, b], 2)
        self.assertEqual([(first.label, opening) for first, _, opening in jobs], [("a", 0), ("b", 0), ("a", 1), ("b", 1)])

    def test_play_game_reports_labels(self):
        result = tournament.play_game(
            small_setup(),
            tournament.Entrant("ab", "alphabeta", {"depth": 2, "time_limit": 0.2}),
            tournament.Entrant("rnd", "random", {"seed": 1}),
            
        )
        self.assertEqual(result.winner, "ab")  # red has a win in one on the fixture board

    def test_main_plays_the_saved_engines(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            setup_file = folder / "setup.json"
            setup_file.write_text(json.dumps(small_setup()))
            output = folder / "results.json"
            with mock.patch.object(saved_engines, "ENGINES_DIR", folder / "engines"):
                saved_engines.create("mat", "alphabeta", {"evaluator": "material", "depth": 2, "time_limit": 0.1})
                saved_engines.create("rnd", "random")
                saved_engines.create("grab", "greedy")
                (folder / "engines" / "broken.json").write_text("{")
                arguments = ["--openings", "1", "--quiet-limit", "30", "--setup", str(setup_file),
                             "--json", str(output), "--no-submit"]

                def play(*extra):
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                        self.assertEqual(tournament.main([*arguments, *extra]), 0)
                    results = json.loads(output.read_text())
                    return len(results), {r["first"] for r in results} | {r["second"] for r in results}

                self.assertEqual(play(), (6, {"mat", "rnd", "grab"}))
                self.assertEqual(play("--engine", "mat", "rnd"), (2, {"mat", "rnd"}))
                with self.assertRaisesRegex(SystemExit, "no saved engine"):
                    tournament.main(["--engine", "mat", "missing", "--no-submit"])


if __name__ == "__main__":
    unittest.main()
