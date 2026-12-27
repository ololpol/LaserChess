import unittest

from laserchess.engine import Game, default_setup
from laserchess.engines import AlphaBetaEngine
from laserchess.engines.alphabeta import WIN
from laserchess.setups import SETUPS, get_setup


class SampleBoardTests(unittest.TestCase):
    def setUp(self):
        self.setup = default_setup()
        self.game = Game(self.setup)

    def test_every_player_has_every_piece_type(self):
        for player in self.game.players:
            kinds = {piece.kind for piece in self.game.pieces.values() if piece.owner == player}
            self.assertEqual(kinds, set(self.game.piece_types), player)

    def test_layout_is_point_symmetric(self):
        width, height = self.game.width, self.game.height
        red = {(p.kind, p.x, p.y, p.orientation) for p in self.game.pieces.values() if p.owner == "red"}
        blue = {
            (p.kind, width - 1 - p.x, height - 1 - p.y, (p.orientation + 2) % 4)
            for p in self.game.pieces.values()
            if p.owner == "blue"
        }
        self.assertEqual(red, blue)

    def test_no_beam_hits_anything_at_the_start(self):
        for piece in list(self.game.pieces.values()):
            if self.game.piece_types[piece.kind].can_fire:
                self.assertEqual(self.game.trace_laser(piece.id)["destroyed"], [])

    def test_no_forced_win_within_three_plies(self):
        for first in self.game.players:
            with self.subTest(first=first):
                engine = AlphaBetaEngine(depth=3, time_limit=60.0)
                engine.select(Game({**self.setup, "first_player": first}))
                self.assertEqual(engine.stats["depth"], 3)
                self.assertLess(abs(engine.stats["score"]), WIN / 2)


class NamedSetupTests(unittest.TestCase):
    def test_all_named_setups_are_valid(self):
        for name in SETUPS:
            with self.subTest(name=name):
                game = Game(get_setup(name))
                self.assertEqual(game.players, ["red", "blue"])

    def test_symmetric_candidates_have_every_piece_type(self):
        for name in SETUPS:
            if name == "original-8x8":
                continue
            with self.subTest(name=name):
                game = Game(get_setup(name))
                for player in game.players:
                    kinds = {p.kind for p in game.pieces.values() if p.owner == player}
                    self.assertEqual(kinds, set(game.piece_types))

    def test_get_setup_returns_independent_copies(self):
        first = get_setup("candidate-142")
        first["pieces"].clear()
        first["piece_types"]["king"]["destroy_on_hit"] = False
        again = get_setup("candidate-142")
        self.assertTrue(again["pieces"])
        self.assertIs(again["piece_types"]["king"]["destroy_on_hit"], True)

    def test_default_is_the_named_default(self):
        self.assertEqual(default_setup(), get_setup("balanced-10x8"))


if __name__ == "__main__":
    unittest.main()
