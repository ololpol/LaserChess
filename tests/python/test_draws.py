"""The draw rules: third repetition, too many actions without a capture, and no lasers left."""

import random
import unittest

from laserchess.engine import Game, GameError
from laserchess.engines import AlphaBetaEngine, register_evaluator, EVALUATORS
from laserchess.setups import get_setup


def shuttle(**extra):
    """Two pieces that can only step back and forth."""
    return {
        "width": 2,
        "height": 2,
        "players": ["a", "b"],
        "piece_types": {"walker": {"moves": [[1, 0], [-1, 0]]}},
        "pieces": [
            {"id": "a", "kind": "walker", "owner": "a", "x": 0, "y": 0},
            {"id": "b", "kind": "walker", "owner": "b", "x": 0, "y": 1},
        ],
        **extra,
    }


def step(game):
    game.apply_action(game.legal_actions()[0])


class RepetitionTests(unittest.TestCase):
    def test_third_occurrence_draws(self):
        game = Game(shuttle())
        for _ in range(7):
            step(game)
        self.assertFalse(game.game_over)
        step(game)  # the starting position for the third time
        self.assertEqual((game.game_over, game.winner, game.end_reason), (True, None, "repetition"))
        self.assertEqual(game.legal_actions(), [])
        with self.assertRaises(GameError):
            game.apply_action({"type": "move", "piece_id": "a", "x": 1, "y": 0})

    def test_like_pieces_are_interchangeable(self):
        swapped = shuttle()
        swapped["pieces"][0]["id"], swapped["pieces"][1]["id"] = "b", "a"
        self.assertEqual(Game(shuttle()).state_key(), Game(swapped).state_key())

    def test_unmake_forgets_the_position(self):
        game = Game(shuttle())
        for _ in range(7):
            step(game)
        game.make_move(game.legal_actions()[0])
        self.assertTrue(game.game_over)
        game.unmake_move()
        self.assertEqual((game.game_over, game.end_reason, game.quiet_moves, game.repetitions), (False, None, 7, 2))
        step(game)
        self.assertEqual(game.end_reason, "repetition")

    def test_copy_keeps_the_history(self):
        game = Game(shuttle())
        for _ in range(7):
            step(game)
        copy = game.copy()
        step(copy)
        self.assertEqual(copy.end_reason, "repetition")
        self.assertFalse(game.game_over)


class QuietLimitTests(unittest.TestCase):
    def test_default_is_thirty(self):
        self.assertEqual(Game(shuttle()).draw_after_quiet_moves, 30)

    def test_limit_draws(self):
        game = Game(shuttle(draw_after_quiet_moves=3))
        step(game)
        step(game)
        self.assertFalse(game.game_over)
        step(game)
        self.assertEqual((game.game_over, game.winner, game.end_reason), (True, None, "move-limit"))
        self.assertEqual(game.as_dict()["end_reason"], "move-limit")

    def test_capture_resets(self):
        setup = shuttle(draw_after_quiet_moves=5)
        setup["width"] = 3
        setup["piece_types"]["laser"] = {"moves": [], "fire": True}
        setup["pieces"] += [
            {"id": "l", "kind": "laser", "owner": "a", "x": 2, "y": 0, "orientation": 2},
            {"id": "t", "kind": "walker", "owner": "b", "x": 2, "y": 1},
        ]
        game = Game(setup)
        game.quiet_moves = 4
        game.apply_action({"type": "move", "piece_id": "a", "x": 1, "y": 0})
        self.assertNotIn("t", game.pieces)
        self.assertEqual((game.quiet_moves, game.game_over), (0, False))

    def test_limit_must_be_a_positive_integer(self):
        for value in (0, -1, 2.5, True, None, "30"):
            with self.subTest(value=value), self.assertRaises(GameError):
                Game(shuttle(draw_after_quiet_moves=value))


class SymmetryTests(unittest.TestCase):
    def key(self, kind, orientation):
        setup = get_setup("balanced-10x8")
        next(piece for piece in setup["pieces"] if piece["kind"] == kind)["orientation"] = orientation
        return Game(setup).state_key()

    def test_half_turn_of_a_symmetric_piece_is_the_same_position(self):
        for kind in ("double_mirror", "splitter", "switch"):
            with self.subTest(kind=kind):
                self.assertEqual(self.key(kind, 0), self.key(kind, 2))
                self.assertEqual(self.key(kind, 1), self.key(kind, 3))
                self.assertNotEqual(self.key(kind, 0), self.key(kind, 1))

    def test_other_pieces_keep_all_four_orientations(self):
        for kind in ("mirror", "defender", "laser"):
            with self.subTest(kind=kind):
                self.assertEqual(len({self.key(kind, orientation) for orientation in range(4)}), 4)

    def test_turning_to_and_fro_by_half_turns_repeats(self):
        setup = {
            "width": 3,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {"double": {"moves": [], "rotate": True, "ray_map": [1, 0, 3, 2], "destroy_on_hit": False}},
            "pieces": [
                {"id": "a", "kind": "double", "owner": "a", "x": 0, "y": 0},
                {"id": "b", "kind": "double", "owner": "b", "x": 2, "y": 2},
            ],
        }
        game = Game(setup)
        # Each double mirror turns a quarter and back: clockwise twice is as good as there and back.
        for turn in range(8):
            piece = "a" if turn % 2 == 0 else "b"
            game.apply_action({"type": "rotate", "piece_id": piece, "direction": "cw"})
        self.assertEqual(game.end_reason, "repetition")

    def test_hash_follows_moves_captures_and_undo(self):
        rng = random.Random(3)
        for _ in range(20):
            game = Game(get_setup("original-8x8"))
            while not game.game_over:
                before = game.state_key()
                game.make_move(rng.choice(game.legal_actions()))
                after = game.state_key()
                rebuilt = Game({**game.as_dict(), "first_player": game.current_player})
                self.assertEqual(after, rebuilt.state_key())
                game.unmake_move()
                self.assertEqual(game.state_key(), before)
                game.apply_action(rng.choice(game.legal_actions()))


class SearchTests(unittest.TestCase):
    def test_engine_plays_under_the_games_rules(self):
        game = Game(shuttle(draw_after_quiet_moves=4))
        engine = AlphaBetaEngine(depth=6)
        while not game.game_over:
            game.apply_action(engine.select(game))
        self.assertEqual(game.turn, 4)
        self.assertEqual(engine.stats["score"], 0.0)

    def test_equal_moves_are_sampled_with_the_seed(self):
        register_evaluator(lambda game, player: 0.0, name="test-flat")
        self.addCleanup(EVALUATORS.pop, "test-flat")

        def choose(seed, depth=2):
            return str(AlphaBetaEngine(evaluator="test-flat", depth=depth, seed=seed).select(Game(get_setup())))

        self.assertEqual(choose(1), choose(1))
        self.assertGreater(len({choose(seed) for seed in range(12)}), 5)

    def test_only_the_best_moves_are_sampled(self):
        register_evaluator(lambda game, player: float(game.pieces["red-king"].y), name="test-south")
        self.addCleanup(EVALUATORS.pop, "test-south")
        game = Game(get_setup())
        king = game.pieces["red-king"]
        best = [a for a in game.legal_actions() if a["piece_id"] == king.id and a["y"] == king.y + 1]
        for seed in range(12):
            action = AlphaBetaEngine(evaluator="test-south", depth=1, seed=seed).select(game)
            self.assertIn(action, best or game.legal_actions())



def self_destructing_laser(**extra):
    """Red's only laser, whose beam four double mirrors send round into its back once (3, 1) is turned."""
    double = lambda x, y, orientation: {"kind": "double_mirror", "owner": "red", "x": x, "y": y, "orientation": orientation}
    pieces = [
        {"id": "laser", "kind": "laser", "owner": "red", "x": 1, "y": 1, "orientation": 1},
        {"id": "turn", **double(3, 1, 0)},  # sends the beam north, off the board, until turned clockwise
        {"id": "d2", **double(3, 2, 0)},
        {"id": "d3", **double(0, 2, 1)},
        {"id": "d4", **double(0, 1, 0)},
        {"id": "red-king", "kind": "king", "owner": "red", "x": 3, "y": 3},
        {"id": "blue-king", "kind": "king", "owner": "blue", "x": 0, "y": 3},
    ]
    return {
        "width": 4,
        "height": 4,
        "players": ["red", "blue"],
        "royal_piece_types": ["king"],
        "piece_types": {
            "king": {"destroy_on_hit": True},
            "laser": {"moves": [], "fire": True, "rotate": True},
            "double_mirror": {"rotate": True, "ray_map": [1, 0, 3, 2], "destroy_on_hit": False},
        },
        "pieces": pieces,
        **extra,
    }


class InsufficientMaterialTests(unittest.TestCase):
    TURN = {"type": "rotate", "piece_id": "turn", "direction": "cw"}

    def test_destroying_the_last_laser_draws_at_once(self):
        game = Game(self_destructing_laser())
        result = game.apply_action(self.TURN)
        self.assertEqual(result["resolution"]["lasers"][0]["destroyed"], ["laser"])
        self.assertEqual((game.game_over, game.winner, game.end_reason), (True, None, "insufficient-material"))
        self.assertEqual(game.as_dict()["end_reason"], "insufficient-material")
        self.assertEqual(game.legal_actions(), [])

    def test_unmake_reopens_the_game(self):
        game = Game(self_destructing_laser())
        game.make_move(self.TURN)
        self.assertEqual(game.end_reason, "insufficient-material")
        game.unmake_move()
        self.assertEqual((game.game_over, game.end_reason, game.current_player), (False, None, "red"))
        self.assertIn("laser", game.pieces)

    def test_a_remaining_laser_keeps_the_game_going(self):
        setup = self_destructing_laser()
        setup["pieces"].append({"id": "blue-laser", "kind": "laser", "owner": "blue", "x": 1, "y": 3, "orientation": 1})
        game = Game(setup)
        game.apply_action(self.TURN)
        self.assertNotIn("laser", game.pieces)
        self.assertEqual((game.game_over, game.end_reason), (False, None))

    def test_boards_without_lasers_are_not_ended(self):
        # Only losing a laser ends the game: a board that never had one plays on, as before.
        game = Game(shuttle())
        step(game)
        self.assertFalse(game.game_over)

    def test_a_king_captured_with_the_last_laser_still_wins(self):
        # A splitter at (3, 2) sends one branch south into the blue king and the other on round the
        # loop into the laser, so one action destroys both.
        setup = self_destructing_laser()
        setup["piece_types"]["splitter"] = {"rotate": True, "ray_map": [[1, 0], [0, 1], [3, 2], [2, 3]], "destroy_on_hit": False}
        setup["pieces"][2] = {"id": "d2", "kind": "splitter", "owner": "red", "x": 3, "y": 2, "orientation": 0}
        setup["pieces"][6] = {"id": "blue-king", "kind": "king", "owner": "blue", "x": 3, "y": 3}
        setup["pieces"][5] = {"id": "red-king", "kind": "king", "owner": "red", "x": 2, "y": 3}
        game = Game(setup)
        result = game.apply_action(self.TURN)
        self.assertCountEqual(result["resolution"]["lasers"][0]["destroyed"], ["laser", "blue-king"])
        self.assertEqual((game.game_over, game.winner, game.end_reason), (True, "red", "royal-captured"))


if __name__ == "__main__":
    unittest.main()
