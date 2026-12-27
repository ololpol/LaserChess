import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from laserchess import server
from laserchess.engine import Game

from fixtures import small_setup
from laserchess.engines import (
    ENGINES,
    Engine,
    EngineError,
    GreedyEngine,
    RandomEngine,
    create_engine,
    register,
)


def _win_in_one_setup():
    return {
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
            {"id": "mover", "kind": "mover", "owner": "a", "x": 1, "y": 1},
        ],
    }


class EngineBaseTests(unittest.TestCase):
    def test_options_are_validated_against_defaults(self):
        self.assertEqual(RandomEngine(seed=3).options, {"seed": 3})
        with self.assertRaises(EngineError):
            RandomEngine(depth=2)

    def test_typed_options(self):
        class Tuned(Engine):
            name = "tuned"
            options = {"depth": 2, "temperature": 0.5, "verbose": False}

            def choose_action(self, game):
                return game.legal_actions()[0]

        self.assertEqual(Tuned(temperature=1).options["temperature"], 1.0)
        for bad in ({"depth": "3"}, {"depth": True}, {"verbose": 1}, {"temperature": "hot"}):
            with self.subTest(bad=bad), self.assertRaises(EngineError):
                Tuned(**bad)

    def test_select_rejects_illegal_actions(self):
        class Cheater(Engine):
            name = "cheater"

            def choose_action(self, game):
                return {"type": "pass"}

        with self.assertRaises(EngineError):
            Cheater().select(Game(small_setup()))

    def test_engine_cannot_mutate_live_game(self):
        class Vandal(Engine):
            name = "vandal"

            def choose_action(self, game):
                game.pieces.clear()
                return {"type": "move", "piece_id": "red-king", "x": 1, "y": 0}

        game = Game(small_setup())
        before = game.as_dict()
        Vandal().select(game)
        self.assertEqual(game.as_dict(), before)

    def test_supports_hook(self):
        class TwoPlayerOnly(RandomEngine):
            name = "two-player-only"

            def supports(self, game):
                return len(game.players) == 2

        setup = small_setup()
        setup["players"].append("green")
        with self.assertRaises(EngineError):
            TwoPlayerOnly().select(Game(setup))

    def test_registry(self):
        self.assertIs(ENGINES["random"], RandomEngine)
        self.assertIsInstance(create_engine("greedy", {"seed": 1}), GreedyEngine)
        with self.assertRaises(EngineError):
            create_engine("missing")
        with self.assertRaises(ValueError):
            class Duplicate(RandomEngine):
                pass
            register(Duplicate)  # inherits name "random"

    def test_greedy_takes_a_winning_move(self):
        game = Game(_win_in_one_setup())
        action = GreedyEngine(seed=0).select(game)
        game.apply_action(action)
        self.assertEqual(game.winner, "a")

    def test_engines_play_a_full_game(self):
        game = Game(small_setup())
        players = {"red": GreedyEngine(seed=1), "blue": RandomEngine(seed=2)}
        for _ in range(200):
            if game.game_over:
                break
            game.apply_action(players[game.current_player].select(game))
        self.assertGreater(game.turn, 0)


class EngineEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, method, path, body=None):
        connection = HTTPConnection(*self.httpd.server_address)
        payload = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def test_list_engines(self):
        status, data = self.request("GET", "/engines")
        self.assertEqual(status, 200)
        names = [engine["name"] for engine in data["engines"]]
        self.assertIn("random", names)
        self.assertIn("greedy", names)

    def test_engine_move_applies_action(self):
        _, game = self.request("POST", "/games", {"setup": small_setup()})
        status, data = self.request("POST", f"/games/{game['id']}/engine-move", {"engine": "random", "options": {"seed": 4}})
        self.assertEqual(status, 200)
        self.assertEqual(data["player"], "red")
        self.assertEqual(data["state"]["current_player"], "blue")
        self.assertEqual(data["resolution"]["player"], "red")

    def test_engine_move_suggestion_does_not_apply(self):
        _, game = self.request("POST", "/games", {"setup": small_setup()})
        status, data = self.request("POST", f"/games/{game['id']}/engine-move", {"engine": "greedy", "apply": False})
        self.assertEqual(status, 200)
        self.assertNotIn("state", data)
        _, state = self.request("GET", f"/games/{game['id']}")
        self.assertEqual(state["turn"], 0)

    def test_engine_move_errors(self):
        _, game = self.request("POST", "/games", {"setup": small_setup()})
        path = f"/games/{game['id']}/engine-move"
        self.assertEqual(self.request("POST", path, {"engine": "nope"})[0], 400)
        self.assertEqual(self.request("POST", path, {"engine": "random", "options": {"bad": 1}})[0], 400)
        self.assertEqual(self.request("POST", "/games/missing/engine-move", {"engine": "random"})[0], 404)

    def test_default_setup_endpoint(self):
        status, data = self.request("GET", "/default-setup")
        self.assertEqual(status, 200)
        self.assertEqual(data["setup"]["players"], ["red", "blue"])

    def test_setups_endpoint_and_setup_name(self):
        status, data = self.request("GET", "/setups")
        self.assertEqual(status, 200)
        names = [entry["name"] for entry in data["setups"]]
        self.assertIn(data["default"], names)
        self.assertIn("compact-8x8", names)
        compact = next(entry for entry in data["setups"] if entry["name"] == "compact-8x8")
        self.assertEqual((compact["width"], compact["height"]), (8, 8))
        self.assertEqual(compact["setup"]["width"], 8)
        self.assertTrue(compact["description"])

        status, game = self.request("POST", "/games", {"setup_name": "compact-8x8"})
        self.assertEqual(status, 201)
        self.assertEqual((game["width"], game["height"]), (8, 8))
        self.assertEqual(self.request("POST", "/games", {"setup_name": "nope"})[0], 400)
        both = {"setup_name": "compact-8x8", "setup": small_setup()}
        self.assertEqual(self.request("POST", "/games", both)[0], 400)

    def test_controllers_default_to_human(self):
        _, game = self.request("POST", "/games", {"setup": small_setup()})
        self.assertEqual(game["controllers"], {"red": {"type": "human"}, "blue": {"type": "human"}})
        path = f"/games/{game['id']}/engine-move"
        self.assertEqual(self.request("POST", path, {})[0], 400)

    def test_game_against_configured_engine(self):
        body = {"setup": small_setup(), "controllers": {"blue": {"type": "engine", "engine": "random", "options": {"seed": 1}}}}
        status, game = self.request("POST", "/games", body)
        self.assertEqual(status, 201)
        self.assertEqual(game["controllers"]["blue"], {"type": "engine", "engine": "random", "options": {"seed": 1}})
        game_id = game["id"]
        # (0, 2) is out of blue's laser line, so the game continues after blue replies.
        _, data = self.request("POST", f"/games/{game_id}/actions", {"type": "move", "piece_id": "red-king", "x": 0, "y": 2})
        self.assertEqual(data["state"]["current_player"], "blue")
        self.assertIn("controllers", data["state"])
        # A human may not act for the engine's side.
        _, actions = self.request("GET", f"/games/{game_id}/actions")
        status, _ = self.request("POST", f"/games/{game_id}/actions", actions["actions"][0])
        self.assertEqual(status, 400)
        status, data = self.request("POST", f"/games/{game_id}/engine-move", {})
        self.assertEqual(status, 200)
        self.assertEqual((data["engine"], data["player"]), ("random", "blue"))
        self.assertEqual(data["state"]["turn"], 2)

    def test_engine_vs_engine(self):
        engine = {"type": "engine", "engine": "greedy", "options": {"seed": 3}}
        _, game = self.request("POST", "/games", {"setup": small_setup(), "controllers": {"red": engine, "blue": engine}})
        for _ in range(4):
            status, data = self.request("POST", f"/games/{game['id']}/engine-move", {})
            self.assertEqual(status, 200)
            if data["state"]["game_over"]:
                break

    def test_alphabeta_over_http(self):
        _, data = self.request("GET", "/engines")
        alphabeta = next(engine for engine in data["engines"] if engine["name"] == "alphabeta")
        self.assertIn("material", alphabeta["choices"]["evaluator"])
        engine = {"type": "engine", "engine": "alphabeta",
                  "options": {"evaluator": "material", "evaluator_params": {"royal_value": 30}, "time_limit": 0.5}}
        status, game = self.request("POST", "/games", {"setup": small_setup(), "controllers": {"red": engine}})
        self.assertEqual(status, 201)
        self.assertEqual(game["controllers"]["red"]["options"]["evaluator_params"], {"royal_value": 30})
        status, data = self.request("POST", f"/games/{game['id']}/engine-move", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["stats"]["evaluator"], "material")
        self.assertEqual(data["state"]["winner"], "red")  # the fixture board's win in one

    def test_invalid_controllers(self):
        for controllers in (
            {"green": {"type": "human"}},
            {"red": {"type": "robot"}},
            {"red": {"type": "engine", "engine": "missing"}},
            {"red": {"type": "engine", "engine": "random", "options": {"seed": [1]}}},
            ["red"],
        ):
            with self.subTest(controllers=controllers):
                status, data = self.request("POST", "/games", {"setup": small_setup(), "controllers": controllers})
                self.assertEqual(status, 400, data)


if __name__ == "__main__":
    unittest.main()
