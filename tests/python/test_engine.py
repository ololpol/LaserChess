import json
import re
import unittest
from pathlib import Path

from laserchess.engine import DIRECTIONS, Game, GameError
from laserchess.setups import PIECE_TYPES

from fixtures import small_setup

NORTH, EAST, SOUTH, WEST = range(4)
# For each orientation, the mirror's two reflecting sides. The other two are vulnerable.
REFLECTING_SIDES = ((SOUTH, WEST), (WEST, NORTH), (NORTH, EAST), (EAST, SOUTH))


class GameTests(unittest.TestCase):
    def setUp(self):
        self.game = Game(small_setup())

    def test_default_movement_includes_diagonals(self):
        actions = self.game.legal_actions()
        self.assertIn({"type": "move", "piece_id": "red-king", "x": 1, "y": 0}, actions)

    def test_pass_and_manual_fire_are_not_valid_actions(self):
        actions = self.game.legal_actions()
        self.assertFalse(any(action["type"] in ("pass", "fire") for action in actions))
        before = self.game.as_dict()
        for action in (
            {"type": "pass"},
            {"type": "fire", "piece_id": "red-laser"},
        ):
            with self.subTest(action=action), self.assertRaises(GameError):
                self.game.apply_action(action)
            self.assertEqual(self.game.as_dict(), before)

    def test_laser_fires_automatically_after_move(self):
        result = self.game.apply_action({"type": "move", "piece_id": "red-king", "x": 1, "y": 0})
        self.assertEqual(self.game.current_player, "blue")
        self.assertEqual(self.game.turn, 1)
        self.assertEqual(len(result["resolution"]["lasers"]), 1)
        self.assertEqual(result["resolution"]["lasers"][0]["piece_id"], "red-laser")
        self.assertFalse(result["state"]["game_over"])
        self.assertIsNone(result["state"]["winner"])

    def test_automatic_fire_can_end_the_game(self):
        setup = {
            "width": 4,
            "height": 3,
            "players": ["a", "b"],
            "royal_piece_types": ["king"],
            "piece_types": {
                "laser": {"moves": [], "fire": True},
                "king": {"moves": []},
                "mover": {},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": 0, "y": 1, "orientation": 1},
                {"id": "a-king", "kind": "king", "owner": "a", "x": 0, "y": 0},
                {"id": "b-king", "kind": "king", "owner": "b", "x": 3, "y": 1},
                {"id": "mover", "kind": "mover", "owner": "a", "x": 1, "y": 0},
            ],
        }
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 2, "y": 0})
        self.assertEqual(result["resolution"]["lasers"][0]["destroyed"], ["b-king"])
        self.assertTrue(result["state"]["game_over"])
        self.assertEqual(result["state"]["winner"], "a")

    def test_rejects_non_neighbor_move_without_mutation(self):
        before = self.game.as_dict()
        with self.assertRaises(GameError):
            self.game.apply_action({"type": "move", "piece_id": "red-king", "x": 2, "y": 0})
        self.assertEqual(self.game.as_dict(), before)

    def test_reflecting_mirror_faces_redirect_and_survive(self):
        game = Game(self._mirror_setup(laser_position=(0, 1), laser_orientation=1, target_position=(2, 2)))
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 2})
        laser = result["resolution"]["lasers"][0]
        self.assertEqual(laser["path"], [
            {"x": 1, "y": 1},
            {"x": 2, "y": 1},
            {"x": 2, "y": 2},
        ])
        self.assertEqual(laser["destroyed"], ["target"])
        self.assertIn("mirror", game.pieces)

    def test_mirror_ray_map_rotates_with_piece_orientation(self):
        setup = self._mirror_setup(laser_position=(0, 1), laser_orientation=1, target_position=(2, 0))
        setup["pieces"][1]["orientation"] = 1
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 2})
        laser = result["resolution"]["lasers"][0]
        self.assertEqual(laser["path"][-1], {"x": 2, "y": 0})
        self.assertEqual(laser["destroyed"], ["target"])
        self.assertIn("mirror", game.pieces)

    def test_mirror_vulnerable_faces_rotate_with_piece_orientation(self):
        setup = self._mirror_setup(laser_position=(4, 1), laser_orientation=3, target_position=(4, 0))
        setup["pieces"][1]["orientation"] = 1
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 2})
        laser = result["resolution"]["lasers"][0]
        self.assertEqual(laser["destroyed"], ["mirror"])
        self.assertEqual(laser["stop_reason"], "piece")

    def test_mirror_reflects_only_between_its_two_reflecting_sides(self):
        for orientation, (first, second) in enumerate(REFLECTING_SIDES):
            for entry, leave in ((first, second), (second, first)):
                with self.subTest(orientation=orientation, entry=entry):
                    beam = self._shoot_mirror(orientation, entry)
                    self.assertEqual(beam["destroyed"], [])
                    dx, dy = DIRECTIONS[leave]
                    after_mirror = beam["path"][beam["path"].index({"x": 2, "y": 2}) + 1:]
                    self.assertEqual(after_mirror, [{"x": 2 + dx * step, "y": 2 + dy * step} for step in (1, 2)])

    def test_mirror_is_destroyed_from_both_other_sides(self):
        for orientation, reflecting in enumerate(REFLECTING_SIDES):
            for entry in set(range(4)) - set(reflecting):
                with self.subTest(orientation=orientation, entry=entry):
                    beam = self._shoot_mirror(orientation, entry)
                    self.assertEqual(beam["destroyed"], ["mirror"])
                    self.assertEqual(beam["path"][-1], {"x": 2, "y": 2})
                    self.assertEqual(beam["stop_reason"], "piece")

    def test_documented_mirror_matches_the_shipped_mirror(self):
        readme = Path(__file__).resolve().parents[2] / "README.md"
        example = re.search(r'```json\n(\{\n  "setup".*?)\n```', readme.read_text(encoding="utf-8"), re.DOTALL)
        mirror = json.loads(example.group(1))["setup"]["piece_types"]["mirror"]
        self.assertEqual(mirror, PIECE_TYPES["mirror"])

    def test_defender_absorbs_on_safe_face_and_breaks_on_other_faces(self):
        setup = {
            "width": 4,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {
                "laser": {"moves": [], "fire": True},
                "defender": {
                    "moves": [],
                    "ray_map": [None, None, None, None],
                    "destroy_on_hit": [False, True, True, True],
                },
                "mover": {},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": 2, "y": 2, "orientation": 0},
                {"id": "defender", "kind": "defender", "owner": "b", "x": 2, "y": 1},
                {"id": "mover", "kind": "mover", "owner": "a", "x": 0, "y": 0},
            ],
        }
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 0})
        self.assertEqual(result["resolution"]["lasers"][0]["destroyed"], [])
        self.assertIn("defender", game.pieces)

        setup["pieces"][0].update(x=0, y=1, orientation=1)
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 0})
        self.assertEqual(result["resolution"]["lasers"][0]["destroyed"], ["defender"])
        self.assertNotIn("defender", game.pieces)

    def test_double_mirror_reflects_without_vulnerable_sides(self):
        setup = {
            "width": 4,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {
                "laser": {"moves": [], "fire": True},
                "double_mirror": {
                    "moves": [],
                    "ray_map": [1, 0, 3, 2],
                    "destroy_on_hit": False,
                },
                "target": {"moves": []},
                "mover": {},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": 0, "y": 1, "orientation": 1},
                {"id": "double-mirror", "kind": "double_mirror", "owner": "b", "x": 2, "y": 1},
                {"id": "target", "kind": "target", "owner": "b", "x": 2, "y": 0},
                {"id": "mover", "kind": "mover", "owner": "a", "x": 0, "y": 0},
            ],
        }
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 0})
        self.assertEqual(result["resolution"]["lasers"][0]["destroyed"], ["target"])
        self.assertIn("double-mirror", game.pieces)

    def test_destroyed_piece_stops_beam_even_if_it_has_a_ray_map(self):
        setup = {
            "width": 4,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {
                "laser": {"moves": [], "fire": True},
                "king": {"moves": [], "ray_map": [1, 0, 3, 2]},
                "target": {"moves": []},
                "mover": {},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": 0, "y": 1, "orientation": 1},
                {"id": "king", "kind": "king", "owner": "b", "x": 2, "y": 1},
                {"id": "behind", "kind": "target", "owner": "b", "x": 2, "y": 0},
                {"id": "mover", "kind": "mover", "owner": "a", "x": 0, "y": 0},
            ],
        }
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 0})
        laser = result["resolution"]["lasers"][0]
        self.assertEqual(laser["destroyed"], ["king"])
        self.assertEqual(laser["stop_reason"], "piece")
        self.assertIn("behind", game.pieces)

    def test_splitter_creates_two_independent_beam_paths(self):
        setup = {
            "width": 5,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {
                "laser": {"moves": [], "fire": True},
                "splitter": {
                    "moves": [],
                    "ray_map": [[1, 0], [0, 1], [3, 2], [2, 3]],
                    "destroy_on_hit": False,
                },
                "target": {"moves": []},
                "mover": {},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": 0, "y": 1, "orientation": 1},
                {"id": "splitter", "kind": "splitter", "owner": "b", "x": 2, "y": 1},
                {"id": "east-target", "kind": "target", "owner": "b", "x": 3, "y": 1},
                {"id": "north-target", "kind": "target", "owner": "b", "x": 2, "y": 0},
                {"id": "mover", "kind": "mover", "owner": "a", "x": 0, "y": 0},
            ],
        }
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 0})
        laser = result["resolution"]["lasers"][0]
        self.assertEqual(len(laser["paths"]), 2)
        self.assertEqual(set(laser["destroyed"]), {"east-target", "north-target"})
        self.assertIn({"x": 3, "y": 1}, laser["path"])
        self.assertIn({"x": 2, "y": 0}, laser["path"])

    def test_switch_swaps_with_adjacent_non_switch_piece(self):
        setup = {
            "width": 3,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {
                "switch": {"moves": [], "swap": True, "ray_map": [1, 0, 3, 2], "destroy_on_hit": False},
                "king": {"moves": []},
            },
            "pieces": [
                {"id": "switch", "kind": "switch", "owner": "a", "x": 1, "y": 1},
                {"id": "king", "kind": "king", "owner": "b", "x": 2, "y": 1},
            ],
        }
        game = Game(setup)
        action = {"type": "swap", "piece_id": "switch", "target_id": "king"}
        self.assertIn(action, game.legal_actions())
        game.apply_action(action)
        self.assertEqual((game.pieces["switch"].x, game.pieces["switch"].y), (2, 1))
        self.assertEqual((game.pieces["king"].x, game.pieces["king"].y), (1, 1))

    def test_switch_swap_respects_color_restricted_destination(self):
        setup = {
            "width": 3,
            "height": 2,
            "players": ["red", "blue"],
            "spaces": [{"x": 0, "y": 0, "allowed_owners": ["red"]}],
            "piece_types": {
                "switch": {"moves": [], "swap": True},
                "king": {"moves": []},
            },
            "pieces": [
                {"id": "switch", "kind": "switch", "owner": "red", "x": 0, "y": 0},
                {"id": "king", "kind": "king", "owner": "blue", "x": 1, "y": 0},
            ],
        }
        game = Game(setup)
        self.assertNotIn(
            {"type": "swap", "piece_id": "switch", "target_id": "king"},
            game.legal_actions(),
        )

    def test_color_restricted_space_is_only_enterable_by_allowed_owner(self):
        setup = {
            "width": 3,
            "height": 2,
            "players": ["red", "blue"],
            "spaces": [{"x": 1, "y": 0, "allowed_owners": ["blue"]}],
            "piece_types": {"walker": {}},
            "pieces": [
                {"id": "red-piece", "kind": "walker", "owner": "red", "x": 0, "y": 0},
                {"id": "blue-piece", "kind": "walker", "owner": "blue", "x": 2, "y": 0},
            ],
        }
        game = Game(setup)
        forbidden = {"type": "move", "piece_id": "red-piece", "x": 1, "y": 0}
        self.assertNotIn(forbidden, game.legal_actions())
        with self.assertRaises(GameError):
            game.apply_action(forbidden)
        game.apply_action({"type": "move", "piece_id": "red-piece", "x": 0, "y": 1})
        self.assertIn(
            {"type": "move", "piece_id": "blue-piece", "x": 1, "y": 0},
            game.legal_actions(),
        )

    def test_vulnerable_mirror_face_absorbs_and_destroys_mirror(self):
        game = Game(self._mirror_setup(laser_position=(2, 0), laser_orientation=2, target_position=(4, 2)))
        result = game.apply_action({"type": "move", "piece_id": "mover", "x": 1, "y": 2})
        laser = result["resolution"]["lasers"][0]
        self.assertEqual(laser["stop_reason"], "piece")
        self.assertEqual(laser["destroyed"], ["mirror"])
        self.assertNotIn("mirror", game.pieces)

    def _shoot_laser(self, target_orientation, laser_type=None):
        """Red's laser fires east into a blue laser facing `target_orientation`; returns the game and red's shot."""
        setup = {
            "width": 4,
            "height": 2,
            "players": ["red", "blue"],
            "piece_types": {"laser": laser_type or {"moves": [], "fire": True, "rotate": True}, "walker": {}},
            "pieces": [
                {"id": "red-laser", "kind": "laser", "owner": "red", "x": 0, "y": 1, "orientation": 1},
                {"id": "blue-laser", "kind": "laser", "owner": "blue", "x": 3, "y": 1, "orientation": target_orientation},
                {"id": "walker", "kind": "walker", "owner": "red", "x": 0, "y": 0},
            ],
        }
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "walker", "x": 1, "y": 0})
        return game, result["resolution"]["lasers"][0]

    def test_laser_front_absorbs_beams(self):
        # Facing west, the blue laser's front is toward red's beam.
        game, shot = self._shoot_laser(3)
        self.assertEqual((shot["destroyed"], shot["stop_reason"]), ([], "piece"))
        self.assertIn("blue-laser", game.pieces)
        self.assertEqual(game.as_dict()["piece_types"]["laser"]["destroy_on_hit"], [True, True, False, True])

    def test_laser_sides_and_back_are_vulnerable(self):
        for orientation in (0, 1, 2):
            with self.subTest(orientation=orientation):
                game, shot = self._shoot_laser(orientation)
                self.assertEqual(shot["destroyed"], ["blue-laser"])
                self.assertNotIn("blue-laser", game.pieces)

    def test_laser_type_can_still_choose_its_vulnerable_sides(self):
        game, shot = self._shoot_laser(3, {"moves": [], "fire": True, "rotate": True, "destroy_on_hit": True})
        self.assertEqual(shot["destroyed"], ["blue-laser"])

    def test_laser_cannot_rotate_outside_board(self):
        setup = {
            "width": 4,
            "height": 4,
            "players": ["a", "b"],
            "piece_types": {
                "laser": {"moves": [], "fire": True, "rotate": True},
                "king": {"moves": []},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": 0, "y": 0, "orientation": 1},
                {"id": "king", "kind": "king", "owner": "b", "x": 3, "y": 3},
            ],
        }
        game = Game(setup)
        actions = game.legal_actions()
        self.assertIn({"type": "rotate", "piece_id": "laser", "direction": "cw"}, actions)
        self.assertNotIn({"type": "rotate", "piece_id": "laser", "direction": "ccw"}, actions)
        before = game.as_dict()
        with self.assertRaises(GameError):
            game.apply_action({"type": "rotate", "piece_id": "laser", "direction": "ccw"})
        self.assertEqual(game.as_dict(), before)

    def test_special_space_blocks_automatic_laser_and_movement(self):
        setup = small_setup()
        setup["spaces"] = [
            {"x": 1, "y": 7, "blocks_movement": True},
            {"x": 1, "y": 0, "blocks_movement": True},
        ]
        game = Game(setup)
        result = game.apply_action({"type": "move", "piece_id": "red-king", "x": 0, "y": 0})
        self.assertEqual(result["resolution"]["lasers"][0]["stop_reason"], "space")
        self.assertNotIn(
            {"type": "move", "piece_id": "red-king", "x": 1, "y": 0},
            game.legal_actions(),
        )

    def test_invalid_setup_rejected(self):
        setup = small_setup()
        setup["pieces"][0]["x"] = 100
        with self.assertRaises(GameError):
            Game(setup)

    @staticmethod
    def _mirror_setup(laser_position, laser_orientation, target_position):
        target_x, target_y = target_position
        laser_x, laser_y = laser_position
        return {
            "width": 5,
            "height": 3,
            "players": ["a", "b"],
            "piece_types": {
                "laser": {"moves": [], "fire": True},
                "mirror": {**PIECE_TYPES["mirror"], "moves": []},
                "target": {"moves": [], "destroy_on_hit": True},
                "mover": {},
            },
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": laser_x, "y": laser_y,
                 "orientation": laser_orientation},
                {"id": "mirror", "kind": "mirror", "owner": "b", "x": 2, "y": 1},
                {"id": "target", "kind": "target", "owner": "b", "x": target_x, "y": target_y},
                {"id": "mover", "kind": "mover", "owner": "a", "x": 0, "y": 2},
            ],
        }

    @staticmethod
    def _shoot_mirror(orientation, entry_side):
        """Fire at the shipped mirror's ``entry_side`` in the middle of a 5x5 board."""
        dx, dy = DIRECTIONS[entry_side]
        laser = (2 + 2 * dx, 2 + 2 * dy)
        mover = next(corner for corner in ((0, 0), (4, 4)) if corner != laser)
        game = Game({
            "width": 5,
            "height": 5,
            "players": ["a", "b"],
            "piece_types": {"laser": {"moves": [], "fire": True}, "mirror": PIECE_TYPES["mirror"], "mover": {"rotate": True}},
            "pieces": [
                {"id": "laser", "kind": "laser", "owner": "a", "x": laser[0], "y": laser[1],
                 "orientation": (entry_side + 2) % 4},
                {"id": "mirror", "kind": "mirror", "owner": "b", "x": 2, "y": 2, "orientation": orientation},
                {"id": "mover", "kind": "mover", "owner": "a", "x": mover[0], "y": mover[1]},
            ],
        })
        result = game.apply_action({"type": "rotate", "piece_id": "mover", "direction": "cw"})
        return result["resolution"]["lasers"][0]


if __name__ == "__main__":
    unittest.main()
