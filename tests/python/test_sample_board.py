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


RESTRICTED_BOARDS = ("guarded-kings-10x8", "home-ranks-8x8", "one-way-lanes-10x8")


class RestrictedSquareBoardTests(unittest.TestCase):
    """Boards with squares that only one player may enter."""

    def test_each_board_has_restricted_squares_for_both_sides(self):
        for name in RESTRICTED_BOARDS:
            with self.subTest(name=name):
                owners = [space["allowed_owners"] for space in get_setup(name)["spaces"]]
                self.assertIn(("red",), [tuple(o) for o in owners])
                self.assertIn(("blue",), [tuple(o) for o in owners])

    def test_restricted_squares_are_point_symmetric_with_owners_swapped(self):
        other = {"red": "blue", "blue": "red"}
        for name in RESTRICTED_BOARDS:
            with self.subTest(name=name):
                game = Game(get_setup(name))
                for (x, y), space in game.spaces.items():
                    mirrored = game.spaces.get((game.width - 1 - x, game.height - 1 - y))
                    self.assertIsNotNone(mirrored, (x, y))
                    self.assertEqual(
                        mirrored["allowed_owners"], tuple(other[owner] for owner in space["allowed_owners"])
                    )

    def test_pieces_are_symmetric_and_no_beam_hits_anything_at_the_start(self):
        for name in RESTRICTED_BOARDS:
            with self.subTest(name=name):
                game = Game(get_setup(name))
                width, height = game.width, game.height
                red = {(p.kind, p.x, p.y, p.orientation) for p in game.pieces.values() if p.owner == "red"}
                blue = {
                    (p.kind, width - 1 - p.x, height - 1 - p.y, (p.orientation + 2) % 4)
                    for p in game.pieces.values()
                    if p.owner == "blue"
                }
                self.assertEqual(red, blue)
                for beam in game.preview_lasers():
                    self.assertEqual(beam["removed"], [])

    def test_no_action_puts_a_piece_on_another_players_square(self):
        for name in RESTRICTED_BOARDS:
            game = Game(get_setup(name))
            for player in game.players:
                with self.subTest(name=name, player=player):
                    for action in game.actions_for(player):
                        piece = game.pieces[action["piece_id"]]
                        if action["type"] == "move":
                            destinations = [(piece, (action["x"], action["y"]))]
                        elif action["type"] == "swap":
                            target = game.pieces[action["target_id"]]
                            destinations = [(piece, (target.x, target.y)), (target, (piece.x, piece.y))]
                        else:
                            continue
                        for mover, square in destinations:
                            allowed = game.spaces.get(square, {}).get("allowed_owners")
                            self.assertTrue(allowed is None or mover.owner in allowed, (action, square))

    def test_no_forced_win_within_three_plies(self):
        for name in RESTRICTED_BOARDS:
            setup = get_setup(name)
            for first in ("red", "blue"):
                with self.subTest(name=name, first=first):
                    engine = AlphaBetaEngine(depth=3, time_limit=60.0)
                    engine.select(Game({**setup, "first_player": first}))
                    self.assertEqual(engine.stats["depth"], 3)
                    self.assertLess(abs(engine.stats["score"]), WIN / 2)

if __name__ == "__main__":
    unittest.main()
