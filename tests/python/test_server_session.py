"""Server support for undo, history, playback, changing players and stale requests."""

import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from laserchess import server
from laserchess.engine import Game
from laserchess.engines import ENGINES, Engine, register

from fixtures import small_setup

RED_STEP = {"type": "move", "piece_id": "red-king", "x": 0, "y": 2}
RANDOM = {"type": "engine", "engine": "random", "options": {"seed": 1}}


class GatedEngine(Engine):
    """Plays the first legal action, but only once the test lets it."""

    name = "test-gated"

    def choose_action(self, game):
        GatedEngine.calls += 1
        GatedEngine.started.set()
        if not GatedEngine.release.wait(5):
            raise RuntimeError("never released")
        self.stats = {"score": float("inf"), "depth": 1}
        return game.legal_actions()[0]


class SessionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        register(GatedEngine)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.httpd.RequestHandlerClass.log_message = lambda *args: None
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        ENGINES.pop(GatedEngine.name, None)

    def setUp(self):
        GatedEngine.calls = 0
        GatedEngine.started = threading.Event()
        GatedEngine.release = threading.Event()

    def request(self, method, path, body=None):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=15)
        connection.request(method, path, None if body is None else json.dumps(body))
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
        return response.status, data

    def new_game(self, setup=None, **controllers):
        body = {"setup": setup or small_setup(), "controllers": controllers}
        status, game = self.request("POST", "/games", body)
        self.assertEqual(status, 201, game)
        return f"/games/{game['id']}", game

    def view(self, path):
        return self.request("GET", f"{path}/view")[1]

    def post(self, path, body=None, expected=200):
        status, data = self.request("POST", path, {} if body is None else body)
        self.assertEqual(status, expected, data)
        return data

    def in_background(self, path, body=None):
        result = []
        thread = threading.Thread(target=lambda: result.append(self.request("POST", path, body or {})))
        thread.start()
        return thread, result

    def test_view_bundles_state_actions_and_history(self):
        path, game = self.new_game()
        view = self.view(path)
        self.assertEqual(view["state"], game)
        self.assertEqual(view["actions"], Game(small_setup()).legal_actions())
        self.assertEqual(view["history"], [])
        unchanged = self.request("GET", f"{path}/view?since={game['version']}")[1]
        self.assertTrue(unchanged["unchanged"])

    def test_view_offers_no_actions_on_an_engine_turn(self):
        path, _ = self.new_game(red=RANDOM)
        self.assertEqual(self.view(path)["actions"], [])

    def test_history_records_origin_and_destroyed_pieces(self):
        path, _ = self.new_game()
        before = {piece["id"]: piece for piece in self.view(path)["state"]["pieces"]}
        data = self.post(f"{path}/engine-move", {"engine": "alphabeta", "options": {"depth": 2}})
        self.assertEqual(data["state"]["winner"], "red")
        [entry] = self.view(path)["history"]
        self.assertEqual((entry["turn"], entry["player"], entry["engine"]), (1, "red", "alphabeta"))
        self.assertEqual(entry["before"][0], before[data["action"]["piece_id"]])
        self.assertIn("blue-king", [piece["id"] for piece in entry["destroyed"]])
        self.assertEqual(entry["stats"], data["stats"])
        self.assertTrue(entry["game_over"])

    def test_last_action_has_what_is_needed_to_draw_beams(self):
        path, _ = self.new_game()
        last = self.post(f"{path}/actions", RED_STEP)["state"]["last_action"]
        self.assertEqual((last["before"][0]["x"], last["before"][0]["y"]), (0, 1))
        laser = last["lasers"][0]
        self.assertEqual((laser["origin"]["x"], laser["origin"]["y"]), (0, 7))
        for beam in laser["paths"]:
            self.assertIn(beam["direction"], range(4))

    def test_undo_restores_the_exact_position(self):
        path, start = self.new_game()
        states = [start]
        for _ in range(5):
            view = self.view(path)
            if view["state"]["game_over"]:
                break
            states.append(self.post(f"{path}/engine-move", {"engine": "random", "options": {"seed": 8}})["state"])
        ignored = {"revision", "version"}
        for expected in reversed(states[:-1]):
            undone = self.post(f"{path}/undo")["state"]
            self.assertEqual(
                {key: value for key, value in undone.items() if key not in ignored},
                {key: value for key, value in expected.items() if key not in ignored},
            )
        self.assertEqual(self.view(path)["history"], [])
        self.post(f"{path}/undo", expected=400)

    def test_undo_after_a_win_reopens_the_game(self):
        path, start = self.new_game()
        self.assertTrue(self.post(f"{path}/engine-move", {"engine": "alphabeta", "options": {"depth": 1}})["state"]["game_over"])
        state = self.post(f"{path}/undo")["state"]
        self.assertFalse(state["game_over"])
        self.assertIsNone(state["winner"])
        self.assertEqual(state["pieces"], start["pieces"])

    def test_undo_against_an_engine_returns_to_the_human(self):
        path, _ = self.new_game(blue=RANDOM)
        self.post(f"{path}/actions", RED_STEP)
        self.post(f"{path}/engine-move")
        data = self.post(f"{path}/undo")
        self.assertEqual(data["undone"], 2)
        self.assertEqual(data["state"]["current_player"], "red")
        self.assertFalse(data["state"]["paused"])

    def test_undo_before_the_engine_replies_takes_back_one_move(self):
        path, _ = self.new_game(blue=RANDOM)
        self.post(f"{path}/actions", RED_STEP)
        self.assertEqual(self.post(f"{path}/undo")["undone"], 1)

    def test_undo_between_engines_takes_one_move_and_pauses(self):
        path, _ = self.new_game(red=RANDOM, blue=RANDOM)
        self.post(f"{path}/engine-move")
        data = self.post(f"{path}/undo")
        self.assertEqual(data["undone"], 1)
        self.assertTrue(data["state"]["paused"])

    def test_undo_count_is_validated(self):
        path, _ = self.new_game()
        self.post(f"{path}/actions", RED_STEP)
        for count in (0, -1, 2, True, "1", 1.0):
            with self.subTest(count=count):
                self.post(f"{path}/undo", {"count": count}, expected=400)

    def test_stale_revision_is_rejected(self):
        path, game = self.new_game()
        self.post(f"{path}/actions", {**RED_STEP, "revision": game["revision"]})
        for endpoint, body in (("actions", RED_STEP), ("undo", {}), ("engine-move", {"engine": "random"})):
            with self.subTest(endpoint=endpoint):
                self.post(f"{path}/{endpoint}", {**body, "revision": game["revision"]}, expected=409)
        self.assertEqual(self.view(path)["state"]["turn"], 1)

    def test_changing_controllers(self):
        path, _ = self.new_game()
        state = self.post(f"{path}/controllers", {"controllers": {"red": RANDOM}})["state"]
        self.assertEqual(state["controllers"], {"red": RANDOM, "blue": {"type": "human"}})
        self.post(f"{path}/actions", RED_STEP, expected=400)
        self.post(f"{path}/controllers", {"controllers": {"red": {"type": "human"}}})
        self.post(f"{path}/actions", RED_STEP)

    def test_unchanged_controllers_keep_their_engine(self):
        path, game = self.new_game(red=RANDOM)
        engine = server.GAMES[game["id"]].engines["red"]
        state = self.post(f"{path}/controllers", {"controllers": {"red": RANDOM}})["state"]
        self.assertIs(server.GAMES[game["id"]].engines["red"], engine)
        self.assertEqual(state["revision"], game["revision"])

    def test_invalid_controller_change_changes_nothing(self):
        path, game = self.new_game()
        bad = {"red": RANDOM, "blue": {"type": "engine", "engine": "missing"}}
        for controllers in (bad, {}, None, ["red"], {"green": RANDOM}):
            with self.subTest(controllers=controllers):
                self.post(f"{path}/controllers", {"controllers": controllers}, expected=400)
        self.assertEqual(self.view(path)["state"], game)

    def test_playback(self):
        path, game = self.new_game(red=RANDOM)
        faster = self.post(f"{path}/playback", {"delay_ms": 0})["state"]
        self.assertEqual(faster["revision"], game["revision"])
        self.assertGreater(faster["version"], game["version"])
        paused = self.post(f"{path}/playback", {"paused": True})["state"]
        self.assertGreater(paused["revision"], faster["revision"])
        # An explicit engine-move while paused is a single step.
        stepped = self.post(f"{path}/engine-move", {"revision": paused["revision"]})["state"]
        self.assertEqual((stepped["turn"], stepped["paused"]), (1, True))

    def test_invalid_playback(self):
        path, _ = self.new_game()
        for body in ({"paused": 1}, {"delay_ms": -1}, {"delay_ms": True}, {"delay_ms": 60_001}, {"delay_ms": 1.5}):
            with self.subTest(body=body):
                self.post(f"{path}/playback", body, expected=400)

    def test_changes_discard_a_search_in_progress(self):
        gated = {"type": "engine", "engine": GatedEngine.name}
        for endpoint, body in (
            ("playback", {"paused": True}),
            ("undo", {}),
            ("controllers", {"controllers": {"blue": {"type": "human"}}}),
        ):
            with self.subTest(endpoint=endpoint):
                self.setUp()
                path, _ = self.new_game(blue=gated)
                self.post(f"{path}/actions", RED_STEP)
                thread, result = self.in_background(f"{path}/engine-move")
                self.assertTrue(GatedEngine.started.wait(5))
                state = self.post(f"{path}/{endpoint}", body)["state"]
                GatedEngine.release.set()
                thread.join(5)
                self.assertEqual(result[0][0], 409)
                self.assertEqual(self.view(path)["state"], state)

    def test_undo_then_same_turn_number_is_still_stale(self):
        path, _ = self.new_game(blue={"type": "engine", "engine": GatedEngine.name})
        self.post(f"{path}/actions", RED_STEP)
        thread, result = self.in_background(f"{path}/engine-move")
        self.assertTrue(GatedEngine.started.wait(5))
        self.post(f"{path}/undo")
        self.post(f"{path}/actions", {**RED_STEP, "x": 1, "y": 1})
        GatedEngine.release.set()
        thread.join(5)
        self.assertEqual(result[0][0], 409)
        self.assertEqual(self.view(path)["state"]["turn"], 1)

    def test_speed_change_keeps_a_search_in_progress(self):
        path, _ = self.new_game(red={"type": "engine", "engine": GatedEngine.name})
        thread, result = self.in_background(f"{path}/engine-move")
        self.assertTrue(GatedEngine.started.wait(5))
        self.post(f"{path}/playback", {"delay_ms": 1500})
        GatedEngine.release.set()
        thread.join(5)
        self.assertEqual(result[0][0], 200)
        # Infinity is not JSON that browsers accept.
        self.assertEqual(result[0][1]["stats"]["score"], "Infinity")

    def test_one_engine_instance_runs_one_search_at_a_time(self):
        path, _ = self.new_game(red={"type": "engine", "engine": GatedEngine.name})
        first, first_result = self.in_background(f"{path}/engine-move")
        self.assertTrue(GatedEngine.started.wait(5))
        second, second_result = self.in_background(f"{path}/engine-move")
        second.join(0.3)
        self.assertTrue(second.is_alive())
        self.assertEqual(GatedEngine.calls, 1)
        GatedEngine.release.set()
        first.join(5)
        second.join(5)
        self.assertEqual(sorted([first_result[0][0], second_result[0][0]]), [200, 409])
        self.assertEqual(GatedEngine.calls, 1)


if __name__ == "__main__":
    unittest.main()
