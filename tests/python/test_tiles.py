"""Tile types and their functions, and the firing options of custom pieces."""

import json
import random
import unittest
from collections import Counter
from unittest import mock

from laserchess import matches, server
from laserchess.engine import Game, GameError
from laserchess.engines import create_engine
from laserchess.setups import PIECE_TYPES, get_setup
from laserchess.tiles import BUILT_IN_TILES


def tile(*functions, **settings):
    return {"functions": list(functions), **settings}


def on_enter(*effects, **conditions):
    return {"on": "enter", "if": conditions, "do": list(effects)}


def on_leave(*effects, **conditions):
    return {"on": "leave", "if": conditions, "do": list(effects)}


def board(pieces, tile_type=None, at=((2, 2),), *, size=5, types=None, owner=None, **extra):
    """``pieces`` are (id, kind, x, y) or (id, kind, x, y, orientation); ids start with r or b for the owner."""
    space = {"tile": "t", **({"allowed_owners": [owner]} if owner else {})}
    return {
        "width": size,
        "height": size,
        "players": ["red", "blue"],
        "piece_types": {**PIECE_TYPES, **(types or {})},
        "pieces": [
            {"id": name, "owner": "red" if name[0] == "r" else "blue", "kind": kind, "x": x, "y": y,
             "orientation": rest[0] if rest else 0}
            for name, kind, x, y, *rest in pieces
        ],
        **({"tile_types": {"t": tile_type}, "spaces": [{"x": x, "y": y, **space} for x, y in at]} if tile_type is not None else {}),
        **extra,
    }


def move(piece, x, y):
    return {"type": "move", "piece_id": piece, "x": x, "y": y}


def play(setup, *actions):
    game = Game(setup)
    for action in actions:
        result = game.apply_action(action)
    return game, result["resolution"]


class EffectTests(unittest.TestCase):
    def test_turn(self):
        for effect, expected in (({"by": 1}, 2), ({"by": 3}, 0), ({"to": 3}, 3)):
            with self.subTest(effect=effect):
                game, _ = play(board([("r", "mirror", 1, 2, 1)], tile(on_enter({"effect": "turn", **effect}))), move("r", 2, 2))
                self.assertEqual(game.pieces["r"].orientation, expected)

    def test_destroy_and_win_by_it(self):
        setup = board([("r", "king", 1, 2), ("b", "king", 4, 4)], tile(on_enter({"effect": "destroy"})),
                      royal_piece_types=["king"])
        game, resolution = play(setup, move("r", 2, 2))
        self.assertEqual((list(game.pieces), game.winner, game.end_reason), (["b"], "blue", "royal-captured"))
        self.assertEqual(game.quiet_moves, 0)
        self.assertEqual(resolution["tiles"][0]["before"]["id"], "r")
        self.assertIsNone(resolution["tiles"][0]["after"])

    def test_switch_side_and_transform(self):
        functions = on_enter({"effect": "switch_side"}, {"effect": "transform", "into": "splitter"})
        game, _ = play(board([("r", "mirror", 1, 2)], tile(functions)), move("r", 2, 2))
        self.assertEqual((game.pieces["r"].owner, game.pieces["r"].kind), ("blue", "splitter"))
        self.assertTrue(game.legal_actions(), "blue can now use it")

    def test_a_piece_that_becomes_a_laser_fires_at_once(self):
        setup = board([("r", "mirror", 1, 2, 1), ("b", "king", 4, 2)], tile(on_enter({"effect": "transform", "into": "laser"})))
        game, resolution = play(setup, move("r", 2, 2))
        self.assertEqual(resolution["lasers"][0]["destroyed"], ["b"])

    def test_a_laser_that_switches_side_does_not_fire_for_its_old_owner(self):
        types = {"cart": {"fire": True}}
        setup = board([("r", "cart", 1, 2, 1), ("b", "king", 4, 2)], tile(on_enter({"effect": "switch_side"})), types=types)
        game, resolution = play(setup, move("r", 2, 2))
        self.assertEqual(resolution["lasers"], [])
        self.assertIn("b", game.pieces)

    def test_move_destinations(self):
        cases = [
            ({"by": [1, -2]}, 0, (3, 0)),
            ({"by": [0, -1], "relative_to": "piece"}, 1, (3, 2)),
            ({"by": [1, -1], "relative_to": "piece"}, 2, (1, 3)),
            ({"to": [4, 0]}, 0, (4, 0)),
            ({"to": "next_tile"}, 0, (0, 4)),
            ({"by": [3, 0]}, 0, (2, 2)),  # off the board
            ({"to": [9, 9]}, 0, (2, 2)),
            ({"to": [4, 4]}, 0, (2, 2)),  # taken
            ({"to": "opposite"}, 0, (2, 2)),  # the centre square is its own opposite
        ]
        for effect, orientation, expected in cases:
            with self.subTest(effect=effect):
                setup = board([("r", "mirror", 1, 2, orientation), ("b", "king", 4, 4)],
                              tile(on_enter({"effect": "move", **effect})), [(2, 2), (0, 4)])
                game, _ = play(setup, move("r", 2, 2))
                self.assertEqual((game.pieces["r"].x, game.pieces["r"].y), expected)
                self.assertEqual(game._board, {(p.x, p.y): p for p in game.pieces.values()})

    def test_move_to_the_opposite_square(self):
        game, _ = play(board([("r", "king", 1, 2)], tile(on_enter({"effect": "move", "to": "opposite"})), [(1, 1)]), move("r", 1, 1))
        self.assertEqual((game.pieces["r"].x, game.pieces["r"].y), (3, 3))

    def test_next_tile_goes_round_and_skips_taken_and_forbidden_squares(self):
        portal = tile(on_enter({"effect": "move", "to": "next_tile"}))
        squares = [(0, 0), (2, 2), (4, 4)]
        game, _ = play(board([("r", "king", 1, 2), ("b", "king", 4, 4)], portal, squares), move("r", 2, 2))
        self.assertEqual((game.pieces["r"].x, game.pieces["r"].y), (0, 0))

    def test_cannot_be_moved_onto_a_square_of_the_other_player(self):
        setup = board([("r", "king", 1, 2)], tile(on_enter({"effect": "move", "to": [4, 0]})))
        setup["spaces"].append({"x": 4, "y": 0, "allowed_owners": ["blue"]})
        game, resolution = play(setup, move("r", 2, 2))
        self.assertEqual((game.pieces["r"].x, game.pieces["r"].y), (2, 2))
        self.assertNotIn("tiles", resolution)

    def test_landing_on_a_tile_does_not_set_it_off(self):
        portal = tile(on_enter({"effect": "move", "to": "next_tile"}), on_leave({"effect": "destroy"}))
        game, _ = play(board([("r", "king", 1, 2)], portal, [(2, 2), (4, 4)]), move("r", 2, 2))
        self.assertEqual((game.pieces["r"].x, game.pieces["r"].y), (4, 4))

    def test_targets(self):
        pieces = [("r", "king", 1, 2), ("r2", "mirror", 3, 3), ("b", "mirror", 3, 1), ("b2", "mirror", 4, 2), ("b3", "mirror", 2, 0)]
        cases = {
            ("adjacent", "any"): {"r2", "b"}, ("adjacent", "enemy"): {"b"}, ("adjacent", "own"): {"r2"},
            ("row", "any"): {"b2"}, ("column", "enemy"): {"b3"}, ("column", "own"): set(),
        }
        for (target, whose), expected in cases.items():
            with self.subTest(target=target, whose=whose):
                effect = {"effect": "destroy", "target": target, "whose": whose}
                game, _ = play(board(pieces, tile(on_enter(effect))), move("r", 2, 2))
                self.assertEqual({name for name, *_ in pieces} - set(game.pieces), expected)

    def test_a_bomb_destroys_its_piece_and_the_neighbours(self):
        bomb = on_enter({"effect": "destroy"}, {"effect": "destroy", "target": "adjacent"})
        game, _ = play(board([("r", "king", 1, 2), ("b", "mirror", 3, 1)], tile(bomb)), move("r", 2, 2))
        self.assertEqual(list(game.pieces), [])

    def test_extra_turn(self):
        game, _ = play(board([("r", "king", 1, 2), ("b", "king", 4, 4)], tile(on_enter({"effect": "extra_turn"}))), move("r", 2, 2))
        self.assertEqual((game.current_player, game.turn), ("red", 1))
        game.apply_action(move("r", 3, 2))
        self.assertEqual(game.current_player, "blue")

    def test_win_ends_the_game_before_lasers_fire(self):
        setup = board([("r", "king", 1, 2), ("r2", "laser", 0, 4, 0), ("r3", "king", 0, 0), ("b", "king", 4, 4)],
                      tile(on_enter({"effect": "win"}, kinds=["king"])), royal_piece_types=["king"])
        game, resolution = play(setup, move("r", 2, 2))
        self.assertEqual((game.winner, game.game_over, game.end_reason, resolution["lasers"]), ("red", True, "tile-win", []))
        self.assertEqual(game.legal_actions(), [])


class TriggerTests(unittest.TestCase):
    def test_leaving(self):
        setup = board([("r", "mirror", 2, 2), ("b", "king", 4, 4)], tile(on_leave({"effect": "turn", "by": 1})))
        game, _ = play(setup, move("r", 3, 2))
        self.assertEqual(game.pieces["r"].orientation, 1)

    def test_turning_on_a_tile_and_starting_on_it_do_nothing(self):
        functions = tile(on_enter({"effect": "destroy"}), on_leave({"effect": "destroy"}))
        game, _ = play(board([("r", "mirror", 2, 2)], functions), {"type": "rotate", "piece_id": "r", "direction": "cw"})
        self.assertIn("r", game.pieces)

    def test_moving_from_tile_to_tile_leaves_before_entering(self):
        functions = tile(on_leave({"effect": "turn", "to": 2}), on_enter({"effect": "turn", "by": 1}))
        game, _ = play(board([("r", "mirror", 1, 2)], functions, [(1, 2), (2, 2)]), move("r", 2, 2))
        self.assertEqual(game.pieces["r"].orientation, 3)

    def test_a_piece_sent_away_by_the_tile_it_left_does_not_enter(self):
        functions = tile(on_leave({"effect": "move", "to": [4, 4]}), on_enter({"effect": "destroy"}))
        game, _ = play(board([("r", "mirror", 1, 2)], functions, [(1, 2), (2, 2)]), move("r", 2, 2))
        self.assertEqual((game.pieces["r"].x, game.pieces["r"].y), (4, 4))

    def test_a_swap_sets_off_tiles_for_both_pieces(self):
        functions = tile(on_enter({"effect": "turn", "by": 1}), on_leave({"effect": "turn", "by": 1}))
        game, _ = play(board([("r", "switch", 1, 2), ("b", "mirror", 2, 2)], functions),
                       {"type": "swap", "piece_id": "r", "target_id": "b"})
        self.assertEqual((game.pieces["r"].orientation, game.pieces["b"].orientation), (1, 1))

    def test_conditions(self):
        cases = [
            ({"kinds": ["mirror", "ghost"]}, True), ({"kinds": ["king"]}, False),
            ({"orientations": [1]}, True), ({"orientations": [0, 2, 3]}, False),
            ({"players": [0]}, True), ({"players": [1]}, False),
            ({"columns": [2, 4]}, True), ({"columns": [0, 1]}, False), ({"rows": [2, 2]}, True), ({"rows": [3, 9]}, False),
            ({"kinds": ["mirror"], "players": [1]}, False),
        ]
        for conditions, expected in cases:
            with self.subTest(conditions=conditions):
                setup = board([("r", "mirror", 1, 2, 1)], tile(on_enter({"effect": "destroy"}, **conditions)))
                game, _ = play(setup, move("r", 2, 2))
                self.assertEqual("r" not in game.pieces, expected)

    def test_two_functions_can_trade_two_states(self):
        functions = tile(on_enter({"effect": "transform", "into": "splitter"}, kinds=["mirror"]),
                         on_enter({"effect": "transform", "into": "mirror"}, kinds=["splitter"]))
        for kind, expected in (("mirror", "splitter"), ("splitter", "mirror")):
            game, _ = play(board([("r", kind, 1, 2)], functions), move("r", 2, 2))
            self.assertEqual(game.pieces["r"].kind, expected)


class EntryTests(unittest.TestCase):
    def test_one_player_tiles(self):
        pieces = [("r", "king", 1, 2), ("b", "king", 3, 2)]
        for owner, red, blue in (("red", True, False), ("blue", False, True)):
            game = Game(board(pieces, tile(one_player=True), owner=owner))
            self.assertEqual(move("r", 2, 2) in game.actions_for("red"), red)
            self.assertEqual(move("b", 2, 2) in game.actions_for("blue"), blue)

    def test_tiles_for_both_players(self):
        game = Game(board([("r", "king", 1, 2), ("b", "king", 3, 2)], tile()))
        self.assertIn(move("r", 2, 2), game.actions_for("red"))
        self.assertIn(move("b", 2, 2), game.actions_for("blue"))

    def test_the_owner_must_match_the_toggle(self):
        with self.assertRaisesRegex(GameError, "needs one player"):
            Game(board([], tile(one_player=True)))
        with self.assertRaisesRegex(GameError, "open to everyone"):
            Game(board([], tile(), owner="red"))


class RestrictedTileTests(unittest.TestCase):
    def setup_with(self, space, **extra):
        return {**board([("r", "king", 0, 0), ("b", "king", 4, 4)]), "spaces": [{"x": 2, "y": 2, **space}], **extra}

    def test_a_space_with_just_an_owner_is_a_restricted_tile(self):
        old = Game(self.setup_with({"allowed_owners": ["red"]}))
        new = Game(self.setup_with({"allowed_owners": ["red"], "tile": "restricted"},
                                   tile_types={"restricted": BUILT_IN_TILES["restricted"]}))
        self.assertEqual({**old.as_dict(), "id": None}, {**new.as_dict(), "id": None})
        self.assertEqual(matches.board_id(old), matches.board_id(new))
        self.assertFalse(old._tiles_act, "searching such boards must not get slower")

    def test_other_uses_of_the_name_and_of_owners_are_left_alone(self):
        taken = Game(self.setup_with({"allowed_owners": ["red"]}, tile_types={"restricted": tile()}))
        several = Game(self.setup_with({"allowed_owners": ["red", "blue"]}))
        for game in (taken, several):
            self.assertIsNone(game.spaces[2, 2]["tile"])


class ValidationTests(unittest.TestCase):
    def test_bad_definitions(self):
        turn = {"effect": "turn", "by": 1}
        bad = [
            None, [], tile(one_player=1), tile(color="red"), tile(symbol="abc"), tile(extra=1), {"functions": {}},
            tile("x"), tile({"on": "stay", "do": [turn]}), tile({"on": "enter", "do": []}), tile({"on": "enter"}),
            tile({"on": "enter", "do": [turn], "iff": {}}), tile({"on": "enter", "do": [turn], "if": []}),
            tile(*[on_enter(turn)] * 21), tile(on_enter(*[turn] * 11)),
            *(tile(on_enter(turn, **conditions)) for conditions in (
                {"kind": ["king"]}, {"kinds": []}, {"kinds": "king"}, {"orientations": [4]}, {"orientations": [True]},
                {"players": [2]}, {"players": ["red"]}, {"rows": [3, 1]}, {"rows": [1]}, {"columns": [-1, 2]})),
            *(tile(on_enter(effect)) for effect in (
                None, {}, {"effect": "explode"}, {"effect": ["turn"]}, {"effect": "turn"}, {"effect": "turn", "by": 1, "to": 1},
                {"effect": "turn", "by": 4}, {"effect": "turn", "to": True}, {"effect": "destroy", "target": "board"},
                {"effect": "destroy", "target": "row", "whose": "mine"}, {"effect": "destroy", "by": 1},
                {"effect": "transform"}, {"effect": "transform", "into": "ghost"}, {"effect": "move"},
                {"effect": "move", "by": [0, 0]}, {"effect": "move", "by": 1}, {"effect": "move", "to": [-1, 0]},
                {"effect": "move", "to": "home"}, {"effect": "move", "by": [0, 1], "relative_to": "sun"},
                {"effect": "move", "by": [0, 1], "target": "row"}, {"effect": "win", "target": "row"},
                {"effect": "destroy", "target": ["row"]})),
        ]
        for definition in bad:
            with self.subTest(definition=definition), self.assertRaises(GameError):
                Game(board([], definition, [(2, 2)]) if definition is not None else {**board([]), "tile_types": {"t": None}})

    def test_unknown_tile(self):
        for name in ("x", 3, ["t"]):
            with self.subTest(name=name), self.assertRaises(GameError):
                Game({**board([]), "spaces": [{"x": 0, "y": 0, "tile": name}]})

    def test_bad_piece_options(self):
        for definition in ({"fire_directions": []}, {"fire_directions": [0, 0]}, {"fire_directions": [4]}, {"fire_directions": 0},
                           {"fire_when": "never"}, {"symbol": "abc"}, {"symbol": 3}):
            with self.subTest(definition=definition), self.assertRaises(GameError):
                Game(board([], types={"x": {"fire": True, **definition}}))


class FiringTests(unittest.TestCase):
    def test_every_direction_fires_and_turns_with_the_piece(self):
        types = {"cross": {"fire": True, "rotate": True, "fire_directions": [0, 1], "destroy_on_hit": False}}
        pieces = [("r", "cross", 2, 2), ("b0", "king", 2, 0), ("b1", "king", 4, 2), ("b2", "king", 2, 4), ("b3", "king", 0, 2)]
        game, resolution = play(board(pieces, types=types), {"type": "rotate", "piece_id": "r", "direction": "cw"})
        self.assertEqual(set(game.pieces), {"r", "b0", "b3"})
        self.assertEqual([path["direction"] for path in resolution["lasers"][0]["paths"]], [1, 2])

    def test_firing_only_when_acting(self):
        types = {"gun": {"fire": True, "rotate": True, "fire_when": "acting"}}
        setup = board([("r", "gun", 2, 4), ("r2", "king", 0, 0), ("b", "king", 3, 0), ("b2", "king", 4, 2)], types=types)
        game = Game(setup)
        self.assertEqual(game.apply_action(move("r2", 0, 1))["resolution"]["lasers"], [])
        game.apply_action(move("b2", 4, 3))
        self.assertEqual(game.apply_action(move("r", 3, 4))["resolution"]["lasers"][0]["destroyed"], ["b"])

    def test_may_turn_while_any_beam_stays_on_the_board(self):
        types = {"twin": {"fire": True, "rotate": True, "fire_directions": [0, 2]}, "one": {"fire": True, "rotate": True}}
        for kind, turns in (("twin", 2), ("one", 1)):
            game = Game(board([("r", kind, 0, 0, 1)], types=types))
            self.assertEqual(sum(action["type"] == "rotate" for action in game.legal_actions()), turns, kind)


#: A tile with every effect, for boards that use all of them.
EVERYTHING = {
    "spin": tile(on_enter({"effect": "turn", "by": 1}, {"effect": "turn", "by": 3, "target": "row"}),
                 on_leave({"effect": "turn", "to": 2})),
    "portal": tile(on_enter({"effect": "move", "to": "next_tile"})),
    "jump": tile(on_leave({"effect": "move", "by": [0, -2], "relative_to": "piece"})),
    "bribe": tile(on_enter({"effect": "switch_side"}, {"effect": "switch_side", "target": "adjacent", "whose": "enemy"},
                           kinds=["mirror", "laser", "cart"])),
    "forge": tile(on_enter({"effect": "transform", "into": "cart"}, kinds=["defender"]),
                  on_enter({"effect": "transform", "into": "defender"}, kinds=["cart"])),
    "mine": tile(on_enter({"effect": "destroy", "target": "adjacent"}, {"effect": "destroy"}, {"effect": "extra_turn"})),
    "goal": tile(on_enter({"effect": "win"}, players=[0], rows=[0, 6])),
    "home": tile(on_enter({"effect": "extra_turn"}), one_player=True),
}


def busy_setup(rng):
    setup = get_setup("balanced-10x8")
    setup["piece_types"]["cart"] = {"fire": True, "rotate": True, "fire_directions": [0, 3], "fire_when": "acting"}
    setup["tile_types"] = EVERYTHING
    taken = {(piece["x"], piece["y"]) for piece in setup["pieces"]}
    free = [(x, y) for x in range(10) for y in range(8) if (x, y) not in taken]
    setup["spaces"] = [
        {"x": x, "y": y, "tile": name, **({"allowed_owners": [rng.choice(["red", "blue"])]} if name == "home" else {})}
        for (x, y), name in zip(rng.sample(free, 24), list(EVERYTHING) * 3)
    ]
    return setup


class SearchTests(unittest.TestCase):
    def test_unmake_restores_everything_and_hashes_stay_right(self):
        rng = random.Random(7)
        seen = Counter()
        for _ in range(25):
            game = Game(busy_setup(rng))
            while not game.game_over and game.turn < 50:
                before, order, keys = game.as_dict(), list(game.pieces), (game.position_key(), game.state_key())
                actions = game.legal_actions()
                if not actions:
                    break
                for action in actions:
                    game.make_move(action)
                    fresh = 0
                    for piece in game.pieces.values():
                        fresh ^= game._piece_hash(piece.kind, piece.owner, piece.x, piece.y, piece.orientation)
                    self.assertEqual(game._hash, fresh)
                    self.assertEqual(game._board, {(p.x, p.y): p for p in game.pieces.values()})
                    game.unmake_move()
                    self.assertEqual(game.as_dict(), before)
                    self.assertEqual(list(game.pieces), order)
                    self.assertEqual((game.position_key(), game.state_key()), keys)
                    self.assertEqual(game._board, {(p.x, p.y): p for p in game.pieces.values()})
                action = rng.choice(actions)
                quick = game.copy()
                quick.make_move(action)
                resolution = game.apply_action(action)["resolution"]
                self.assertEqual(game.position_key(), quick.position_key())
                seen.update(event["effect"] for event in resolution.get("tiles", []))
        self.assertEqual(set(seen), {"turn", "move", "switch_side", "transform", "destroy", "extra_turn", "win"})

    def test_engines_play_boards_with_tiles(self):
        rng = random.Random(3)
        for name, options in (("random", {}), ("greedy", {}), ("alphabeta", {"depth": 2, "time_limit": 5.0})):
            engine = create_engine(name, {**options, "seed": 1})
            game = Game(busy_setup(rng))
            for _ in range(6):
                if game.game_over or not game.legal_actions():
                    break
                game.apply_action(engine.select(game))

    def test_alphabeta_finds_a_win_on_a_tile(self):
        setup = board([("r", "king", 1, 2), ("b", "king", 4, 4)], tile(on_enter({"effect": "win"})), royal_piece_types=["king"])
        self.assertEqual(create_engine("alphabeta", {"depth": 2}).select(Game(setup)), move("r", 2, 2))

    def test_facing_counts_for_repetition_when_a_tile_looks_at_it(self):
        def key(orientation, conditions):
            setup = board([("r", "king", 0, 0, orientation)], tile(on_enter({"effect": "destroy"}, **conditions)))
            return Game(setup).state_key()

        self.assertEqual(key(0, {}), key(1, {}))
        self.assertNotEqual(key(0, {"orientations": [0]}), key(1, {"orientations": [0]}))


class DrawTests(unittest.TestCase):
    TYPES = {"cannon": {"fire": True}}

    def reason_after_last_laser(self, *effects, kinds=None, placed=True, extra=()):
        """How the game stands after red's laser, the only one unless ``extra`` has another, destroys itself."""
        conditions = {"kinds": kinds} if kinds else {}
        setup = board(
            [("r", "king", 0, 4), ("r2", "laser", 0, 2, 1), ("r3", "mirror", 4, 4), ("b", "king", 4, 0),
             ("b2", "defender", 3, 0), *extra],
            tile(on_enter(*effects, **conditions)), [(2, 4)], types=self.TYPES, royal_piece_types=["king"],
        )
        if not placed:
            setup["spaces"] = []
        # The reflector sends the beam straight back, and this laser's front is not protected.
        setup["piece_types"]["laser"] = {**setup["piece_types"]["laser"], "destroy_on_hit": True}
        setup["piece_types"]["reflector"] = {"ray_map": [2, 3, 0, 1], "destroy_on_hit": False}
        setup["pieces"].append({"id": "b3", "owner": "blue", "kind": "reflector", "x": 3, "y": 2})
        game, resolution = play(setup, move("r3", 4, 3))
        self.assertEqual(resolution["lasers"][0]["destroyed"], ["r2"])
        return game.end_reason

    def test_tiles_that_cannot_decide_the_game_do_not_prevent_the_draw(self):
        forge = {"effect": "transform", "into": "splitter"}
        for effects in ([forge], [{"effect": "turn", "by": 1}], [{"effect": "move", "to": "next_tile"}],
                        [{"effect": "extra_turn"}], [{"effect": "switch_side"}], [forge, {"effect": "turn", "by": 1}]):
            for kinds in (None, ["mirror"]):
                with self.subTest(effects=effects, kinds=kinds):
                    self.assertEqual(self.reason_after_last_laser(*effects, kinds=kinds), "insufficient-material")

    def test_tiles_that_win_destroy_or_make_firing_pieces_prevent_it(self):
        for effect in ({"effect": "win"}, {"effect": "destroy"}, {"effect": "destroy", "target": "row", "whose": "enemy"},
                       {"effect": "transform", "into": "laser"}, {"effect": "transform", "into": "cannon"}):
            with self.subTest(effect=effect):
                self.assertIsNone(self.reason_after_last_laser({"effect": "turn", "by": 1}, effect, kinds=["mirror"]))
                # Having the tile type without a square of it changes nothing.
                self.assertEqual(self.reason_after_last_laser(effect, placed=False), "insufficient-material")

    def test_any_custom_piece_that_fires_prevents_it(self):
        self.assertIsNone(self.reason_after_last_laser({"effect": "turn", "by": 1}, extra=[("b4", "cannon", 0, 0, 1)]))

    def test_losing_the_last_royal_piece_wins_instead(self):
        setup = board([("r", "king", 0, 4), ("r2", "cart", 1, 2, 1), ("b", "king", 4, 2)],
                      tile(on_enter({"effect": "turn", "by": 1})), [(0, 0)], royal_piece_types=["king"],
                      types={"cart": {"fire": True, "destroy_on_hit": True}, "splitter": {}})
        setup["piece_types"]["half"] = {"ray_map": [None, [1, 3], None, None], "destroy_on_hit": False}
        setup["pieces"].append({"id": "b2", "owner": "blue", "kind": "half", "x": 3, "y": 2})
        game, resolution = play(setup, move("r", 0, 3))
        self.assertEqual(set(resolution["lasers"][0]["destroyed"]), {"b", "r2"})
        self.assertEqual((game.winner, game.end_reason), ("red", "royal-captured"))

    def test_turning_the_last_laser_into_something_else_draws_too(self):
        forge = tile(on_enter({"effect": "transform", "into": "defender"}, kinds=["cart"]))
        game, _ = play(board([("r", "cart", 1, 1), ("b", "king", 4, 4)], forge, types={"cart": {"fire": True}}), move("r", 2, 2))
        self.assertEqual(game.end_reason, "insufficient-material")

    # ---- tiles that can no longer be set off

    LANCER = {"effect": "transform", "into": "cart"}

    def reason_after_losing_the_cart(self, pieces, *tiles, **extra):
        """How the game stands once red's cart, the only firing piece, became a king. ``tiles``: (definition, owner or None)."""
        setup = board([("r", "cart", 1, 1), *pieces], tile(on_enter({"effect": "transform", "into": "king"}, kinds=["cart"])),
                      types={"cart": {"fire": True}}, **extra)
        for index, (definition, owner) in enumerate(tiles):
            setup["tile_types"][f"t{index}"] = definition
            setup["spaces"].append({"x": index, "y": 4, "tile": f"t{index}", **({"allowed_owners": [owner]} if owner else {})})
        game, _ = play(setup, move("r", 2, 2))
        return game.end_reason

    def assert_alive(self, *args, **extra):
        self.assertIsNone(self.reason_after_losing_the_cart(*args, **extra))

    def assert_drawn(self, *args, **extra):
        self.assertEqual(self.reason_after_losing_the_cart(*args, **extra), "insufficient-material")

    def test_a_tile_counts_only_while_something_can_set_it_off(self):
        defender, mirror = ("b", "defender", 4, 0), ("b", "mirror", 4, 0)
        for effect in (self.LANCER, {"effect": "destroy"}, {"effect": "win"}):
            with self.subTest(effect=effect):
                forge = (tile(on_enter(effect, kinds=["defender"])), None)
                self.assert_alive([defender], forge)
                self.assert_drawn([mirror], forge)

    def test_pieces_that_other_tiles_can_make_count(self):
        mirror = ("b", "mirror", 4, 0)
        to_lancer = (tile(on_enter(self.LANCER, kinds=["defender"])), None)
        to_defender = (tile(on_leave({"effect": "transform", "into": "defender"}, kinds=["splitter"])), None)
        to_splitter = (tile(on_enter({"effect": "transform", "into": "splitter"}, kinds=["mirror"])), None)
        self.assert_alive([mirror], to_lancer, to_defender, to_splitter)  # mirror, splitter, defender, cart
        self.assert_drawn([mirror], to_lancer, to_defender)
        self.assert_drawn([mirror], to_lancer, to_splitter)
        # Made out of a neighbour, by a piece that stays what it is.
        around = {"effect": "transform", "into": "defender", "target": "adjacent", "whose": "enemy"}
        self.assert_alive([mirror], to_lancer, (tile(on_enter(around, kinds=["king"])), None))
        self.assert_drawn([mirror], to_lancer, (tile(on_enter(around, kinds=["switch"])), None))
        self.assert_drawn([], to_lancer, (tile(on_enter(around, kinds=["king"])), None))  # there is no enemy

    def test_whose_tile_it_is_counts(self):
        defender = ("b", "defender", 4, 0)
        own = tile(on_enter(self.LANCER, kinds=["defender"]), one_player=True)
        by_owner = tile(on_enter(self.LANCER, kinds=["defender"], players=[0]))
        bribe = (tile(on_enter({"effect": "switch_side"})), None)
        self.assert_alive([defender], (own, "blue"))
        for forge in ((own, "red"), (by_owner, None)):
            self.assert_drawn([defender], forge)
            self.assert_alive([defender], forge, bribe)

    def test_where_the_tile_is_counts(self):
        defender = ("b", "defender", 4, 0)
        self.assert_alive([defender], (tile(on_enter(self.LANCER, rows=[4, 4])), None))
        self.assert_drawn([defender], (tile(on_enter(self.LANCER, rows=[0, 3])), None))

    def test_effects_of_one_visit_add_up(self):
        """The mirror changes sides and type together; only a red splitter can go on to be a cart."""
        both = on_enter({"effect": "switch_side"}, {"effect": "transform", "into": "splitter"}, kinds=["mirror"], players=[1])
        forge = (tile(on_enter(self.LANCER, kinds=["splitter"], players=[0])), None)
        self.assert_alive([("b", "mirror", 4, 0)], (tile(both), None), forge)
        self.assert_drawn([("r2", "king", 4, 0)], (tile(both), None), forge)

    def test_the_last_piece_a_tile_needs_can_go_after_the_lasers(self):
        pieces = [("b", "defender", 3, 3), ("b2", "king", 4, 0)]
        setup = board([("r", "cart", 1, 1), *pieces], tile(on_enter({"effect": "transform", "into": "king"})),
                      [(2, 2), (4, 4)], types={"cart": {"fire": True}})
        setup["tile_types"]["forge"] = tile(on_enter(self.LANCER, kinds=["defender"]))
        setup["spaces"].append({"x": 0, "y": 4, "tile": "forge"})
        game, _ = play(setup, move("r", 2, 2))
        self.assertIsNone(game.end_reason)
        before = game.as_dict()
        game.make_move(move("b", 4, 4))  # the defender becomes a king instead
        self.assertEqual(game.end_reason, "insufficient-material")
        game.unmake_move()
        self.assertEqual(game.as_dict(), before)

    def test_the_rule_can_be_turned_off(self):
        self.assert_drawn([])
        self.assert_alive([], insufficient_material_draw=False)
        for value in (None, 0, "no"):
            with self.subTest(value=value), self.assertRaises(GameError):
                Game(board([], insufficient_material_draw=value))

    def test_other_draws_still_apply_when_it_is_off(self):
        setup = board([("r", "king", 0, 0), ("b", "king", 4, 4)], insufficient_material_draw=False, draw_after_quiet_moves=2)
        game, _ = play(setup, move("r", 0, 1), move("b", 4, 3))
        self.assertEqual(game.end_reason, "move-limit")

    def test_turning_it_off_is_part_of_the_board(self):
        pieces = [("r", "king", 0, 0), ("b", "king", 4, 4)]
        on, off = Game(board(pieces)), Game(board(pieces, insufficient_material_draw=False))
        self.assertFalse(Game(off.as_dict()).insufficient_material_draw)
        self.assertNotEqual(matches.board_id(on), matches.board_id(off))
        self.assertEqual(matches.board_id(on), matches.board_id(Game(board(pieces, insufficient_material_draw=True))))

    def test_a_board_without_material_from_the_start_is_not_drawn_for_it(self):
        game, _ = play(board([("r", "mirror", 1, 2)], tile(on_enter({"effect": "transform", "into": "king"}))), move("r", 2, 2))
        self.assertIsNone(game.end_reason)

    def test_a_saved_game_played_on_past_the_draw_opens_as_a_draw(self):
        setup = board([("r", "cart", 1, 1), ("b", "king", 4, 4), ("r2", "king", 0, 4)],
                      tile(on_enter({"effect": "transform", "into": "defender"}, kinds=["cart"])), types={"cart": {"fire": True}})
        with mock.patch.object(server, "STORE", server.GameStore()), mock.patch.dict(server.GAMES, clear=True):
            session = server.create_session(Game(setup), None)
            session.game._draws_without_material = False  # as under an older rule
            for action in (move("r", 2, 2), move("b", 3, 3), move("r2", 0, 3)):
                session.play(action)
            game_id, version = session.game.id, session.version
            for _ in range(2):  # also when it has been saved as a draw
                server.GAMES.clear()
                with self.assertLogs("laserchess.server", "WARNING"):
                    restored = server.find_session(game_id)
                self.assertEqual((restored.game.turn, restored.game.end_reason), (1, "insufficient-material"))
                self.assertEqual(restored.version, version + 1)
                self.assertTrue(server.STORE.summaries()[0]["game_over"])
                self.assertEqual(len(server.STORE.load(game_id)[1]), 3, "nothing played is lost")


class DocumentTests(unittest.TestCase):
    def test_state_is_a_setup_that_gives_the_same_game(self):
        game = Game(busy_setup(random.Random(1)))
        state = game.as_dict()
        json.dumps(state)
        again = Game(state)  # without going through JSON, as when a web game is reported to the leaderboard
        self.assertEqual({**again.as_dict(), "id": None}, {**state, "id": None})
        self.assertEqual(matches.board_id(again), matches.board_id(game))

    def test_restricted_boards_can_be_reported_to_the_leaderboard(self):
        game = Game(get_setup("guarded-kings-10x8"))
        self.assertEqual(matches.board_id(Game(game.as_dict())), matches.board_id(game))

    def test_built_in_boards_keep_their_leaderboard_ids(self):
        known = {
            "balanced-10x8": "b743f64a4fc56aec",
            "candidate-129": "5d8794c96d639a10",
            "candidate-142": "a3ccd60a3ac71bf4",
            "candidate-126": "82d0ade3928a75a9",
            "compact-8x8": "9923534c2adff67b",
            "guarded-kings-10x8": "e2b8a42b77ff6460",
            "home-ranks-8x8": "ff6f05d4083c72cc",
            "one-way-lanes-10x8": "40565a71298e6a9f",
            "original-8x8": "587666ee7d7e3ba5",
        }
        self.assertEqual({name: matches.board_id(Game(get_setup(name))) for name in known}, known)

    def test_board_id_depends_on_functions_but_not_on_looks(self):
        def identify(definition, **extra):
            return matches.board_id(Game(board([("r", "king", 0, 0), ("b", "king", 4, 4)], definition, **extra)))

        turn = on_enter({"effect": "turn", "by": 1}, players=[0])
        first = identify(tile(turn))
        self.assertEqual(first, identify(tile(turn, symbol="X", color="#123456")))
        self.assertNotEqual(first, identify(tile(on_enter({"effect": "turn", "by": 2}, players=[0]))))
        self.assertNotEqual(first, identify(tile(turn), first_player="blue"))

    def test_saved_games_replay_exactly(self):
        rng = random.Random(11)
        session = server.create_session(Game(busy_setup(rng)), None)
        for _ in range(12):
            if session.game.game_over:
                break
            session._record(rng.choice(session.game.legal_actions()), None, None)
        self.assertTrue(any(entry["tiles"] for entry in session.history))
        document = json.loads(json.dumps({
            "setup": {**session.initial.as_dict(), "first_player": session.initial.current_player},
            "controllers": session.controllers, "paused": False, "delay_ms": 0, "revision": 0, "version": 0,
            "board": "x", "created": 0, "position": server.position_digest(session.game),
        }))
        moves = [{"action": action, "engine": None, "stats": None} for action in session.played]
        restored = server.GameSession.restore(session.game.id, document, moves)
        self.assertEqual(restored.game.as_dict(), session.game.as_dict())


if __name__ == "__main__":
    unittest.main()
