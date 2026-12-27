"""Games are saved as they are played and resumed after a restart."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from laserchess import server
from laserchess.engines import ENGINES, Engine, register
from laserchess.game_store import GameStore, StoreBusy, StoreError
from laserchess.setups import SETUPS, get_setup

from fixtures import small_setup

JSON_TYPE = {"Content-Type": "application/json"}
RED_STEP = {"type": "move", "piece_id": "red-king", "x": 0, "y": 2}
GREEDY = {"type": "engine", "engine": "greedy", "options": {"seed": 4}}
ROOT = Path(__file__).resolve().parent.parent


class SlowEngine(Engine):
    """Waits until the test lets it move."""

    name = "test-slow"

    def choose_action(self, game):
        SlowEngine.started.set()
        SlowEngine.release.wait(5)
        return game.legal_actions()[0]


class SavedGameCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "saved_games" / "games.sqlite3"
        self.addCleanup(setattr, server, "STORE", server.STORE)
        self.addCleanup(server.GAMES.clear)
        server.GAMES.clear()
        server.STORE = GameStore(self.path)
        self.addCleanup(lambda: server.STORE.close())
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def restart(self):
        server.STORE.close()
        server.GAMES.clear()
        server.STORE = GameStore(self.path)

    def edit_database(self, sql, values=()):
        """Change the file behind the server's back, as if it were damaged."""
        server.STORE.close()
        server.GAMES.clear()
        database = sqlite3.connect(str(self.path))
        with database:
            database.execute(sql, values)
        database.close()
        server.STORE = GameStore(self.path)

    def request(self, method, path, body=None, headers=JSON_TYPE):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        connection.request(method, path, None if body is None else json.dumps(body), dict(headers))
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def post(self, path, body=None, expected=200):
        status, data = self.request("POST", path, {} if body is None else body)
        self.assertEqual(status, expected, data)
        return data

    def new_game(self, **body):
        body.setdefault("setup", small_setup())
        return f"/games/{self.post('/games', body, 201)['id']}"

    def view(self, path):
        status, data = self.request("GET", f"{path}/view")
        self.assertEqual(status, 200, data)
        return data

    def games(self):
        return self.request("GET", "/games")[1]["games"]

    def assert_survives_restart(self, path):
        before = self.view(path)
        self.restart()
        self.assertEqual(self.view(path), before)
        return before


class RestartTests(SavedGameCase):
    def test_new_game_survives(self):
        self.assert_survives_restart(self.new_game())

    def test_moves_history_and_last_action_survive(self):
        path = self.new_game(controllers={"blue": GREEDY})
        self.post(f"{path}/actions", RED_STEP)
        self.post(f"{path}/engine-move")
        view = self.assert_survives_restart(path)
        self.assertEqual(len(view["history"]), 2)
        self.assertEqual(view["history"][1]["engine"], "greedy")

    def test_engine_statistics_survive(self):
        path = self.new_game()
        self.post(f"{path}/engine-move", {"engine": "alphabeta", "options": {"depth": 2}})
        self.assertEqual(self.assert_survives_restart(path)["history"][0]["stats"]["evaluator"], "standard")

    def test_every_named_board_survives_play(self):
        for name in SETUPS:
            with self.subTest(name=name):
                path = f"/games/{self.post('/games', {'setup_name': name}, 201)['id']}"
                for turn in range(12):
                    if self.view(path)["state"]["game_over"]:
                        break
                    self.post(f"{path}/engine-move", {"engine": "random", "options": {"seed": turn}})
                self.assert_survives_restart(path)

    def test_unusual_setup_survives(self):
        setup = {
            "width": 6,
            "height": 4,
            "players": ["amy", "bén", "cy\ud800"],
            "first_player": "bén",
            "piece_types": {
                "gun": {"fire": True, "rotate": True, "moves": []},
                "odd": {"ray_map": [2, None, [1, 3], 0], "destroy_on_hit": [False, True, False, False], "swap": True},
                "plain": {"moves": [[1, 0], [0, 1]]},
            },
            "spaces": [
                {"x": 1, "y": 1, "blocks_movement": True},
                {"x": 2, "y": 2, "allowed_owners": ["amy"]},
                {"x": 4, "y": 2, "ray_map": [1, None, 3, 2], "destroy_on_hit": True},
            ],
            # No ids: the ones generated at creation must be kept.
            "pieces": [
                {"kind": "gun", "owner": "amy", "x": 0, "y": 0, "orientation": 1},
                {"kind": "plain", "owner": "bén", "x": 3, "y": 0},
                {"kind": "odd", "owner": "cy\ud800", "x": 5, "y": 3},
            ],
        }
        path = self.new_game(setup=setup)
        self.assert_survives_restart(path)
        self.post(f"{path}/actions", self.view(path)["actions"][0])
        self.assert_survives_restart(path)
        self.post(f"{path}/undo")
        self.assert_survives_restart(path)

    def test_undo_then_other_moves_survive(self):
        path = self.new_game()
        for turn in range(5):
            self.post(f"{path}/engine-move", {"engine": "random", "options": {"seed": turn + 20}})
            if self.view(path)["state"]["game_over"]:
                break
        self.post(f"{path}/undo")
        self.post(f"{path}/undo")
        self.assert_survives_restart(path)
        self.post(f"{path}/engine-move", {"engine": "random", "options": {"seed": 99}})
        self.assert_survives_restart(path)

    def test_undo_works_after_a_restart(self):
        path = self.new_game()
        start = self.view(path)["state"]["pieces"]
        self.post(f"{path}/actions", RED_STEP)
        self.restart()
        self.assertEqual(self.post(f"{path}/undo")["state"]["pieces"], start)
        self.assert_survives_restart(path)

    def test_settings_and_counters_survive(self):
        path = self.new_game()
        self.post(f"{path}/controllers", {"controllers": {"red": GREEDY}})
        self.post(f"{path}/playback", {"paused": True, "delay_ms": 1500})
        state = self.assert_survives_restart(path)["state"]
        self.assertEqual((state["paused"], state["delay_ms"], state["controllers"]["red"]), (True, 1500, GREEDY))

    def test_engine_plays_on_after_a_restart(self):
        path = self.new_game(controllers={"red": GREEDY})
        self.restart()
        self.assertEqual(self.post(f"{path}/engine-move")["engine"], "greedy")

    def test_finished_game_can_be_reopened_and_undone(self):
        path = self.new_game()
        self.post(f"{path}/engine-move", {"engine": "alphabeta", "options": {"depth": 1}})
        self.assertTrue(self.assert_survives_restart(path)["state"]["game_over"])
        self.assertFalse(self.post(f"{path}/undo")["state"]["game_over"])
        self.restart()
        self.assertFalse(self.games()[0]["game_over"])

    def test_requests_made_before_a_restart_stay_valid_or_stale(self):
        path = self.new_game()
        old = self.view(path)["state"]["revision"]
        self.post(f"{path}/actions", RED_STEP)
        current = self.view(path)["state"]["revision"]
        self.restart()
        self.post(f"{path}/undo", {"revision": old}, expected=409)
        self.post(f"{path}/undo", {"revision": current})

    def test_extra_request_fields_are_not_stored(self):
        path = self.new_game()
        self.post(f"{path}/actions", {**RED_STEP, "junk": "x" * 1000})
        self.assertEqual(server.STORE.load(path.split("/")[-1])[1][0]["action"], RED_STEP)


class ListTests(SavedGameCase):
    def test_list_is_newest_change_first_and_survives(self):
        first = self.new_game()
        second = self.new_game(controllers={"blue": GREEDY})
        self.assertEqual([game["id"] for game in self.games()], [second[7:], first[7:]])
        self.post(f"{first}/actions", RED_STEP)
        listed = self.games()
        self.assertEqual([game["id"] for game in listed], [first[7:], second[7:]])
        self.assertEqual((listed[0]["turn"], listed[0]["current_player"]), (1, "blue"))
        self.assertEqual(listed[1]["controllers"]["blue"], {"type": "engine", "engine": "greedy"})
        self.assertEqual(len(listed[1]["pieces"]), len(small_setup()["pieces"]))
        self.restart()
        self.assertEqual(self.games(), listed)

    def test_board_labels(self):
        self.post("/games", {}, 201)
        self.post("/games", {"setup_name": "compact-8x8"}, 201)
        self.post("/games", {"setup": small_setup()}, 201)
        self.post("/games", {"setup": small_setup(), "board_name": "mine (edited)"}, 201)
        labels = {game["board"] for game in self.games()}
        self.assertEqual(labels, {"balanced-10x8", "compact-8x8", "Custom board", "mine (edited)"})
        for bad in (5, "x" * 101):
            self.post("/games", {"board_name": bad}, 400)

    def test_delete(self):
        path = self.new_game()
        self.post(f"{path}/actions", RED_STEP)
        self.assertEqual(self.request("DELETE", path, {})[0], 200)
        self.assertEqual(self.request("GET", f"{path}/view")[0], 404)
        self.assertEqual(self.request("DELETE", path, {})[0], 404)
        self.restart()
        self.assertEqual(self.games(), [])
        self.assertEqual(self.request("GET", f"{path}/view")[0], 404)

    def test_other_websites_cannot_create_or_delete(self):
        path = self.new_game()
        for headers in ({}, {**JSON_TYPE, "Origin": "https://example.com"}, {**JSON_TYPE, "Host": "evil.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("DELETE", path, {}, headers)[0], 403)
        status, _ = self.request("POST", "/games", {}, {"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        self.assertEqual(len(self.games()), 1)

    def test_unknown_and_odd_ids(self):
        for game_id in ("missing", "%ED%A0%80", "'%20OR%201=1"):
            with self.subTest(game_id=game_id):
                self.assertEqual(self.request("GET", f"/games/{game_id}/view")[0], 404)

    def test_game_deleted_during_a_search_stays_deleted(self):
        SlowEngine.started, SlowEngine.release = threading.Event(), threading.Event()
        register(SlowEngine)
        self.addCleanup(ENGINES.pop, SlowEngine.name, None)
        path = self.new_game(controllers={"red": {"type": "engine", "engine": SlowEngine.name}})
        result = []
        thread = threading.Thread(target=lambda: result.append(self.request("POST", f"{path}/engine-move", {})))
        thread.start()
        self.assertTrue(SlowEngine.started.wait(5))
        self.assertEqual(self.request("DELETE", path, {})[0], 200)
        SlowEngine.release.set()
        thread.join(5)
        self.assertEqual(result[0][0], 409)
        self.assertEqual(self.games(), [])


class FailureTests(SavedGameCase):
    def test_failed_save_undoes_the_change(self):
        path = self.new_game()
        before = self.view(path)
        for endpoint, body in (
            ("actions", RED_STEP),
            ("playback", {"paused": True}),
            ("controllers", {"controllers": {"blue": GREEDY}}),
            ("engine-move", {"engine": "random"}),
        ):
            with self.subTest(endpoint=endpoint):
                with mock.patch.object(server.STORE, "save", side_effect=StoreError("disk full")):
                    with self.assertLogs("laserchess.server", "ERROR"):
                        self.post(f"{path}/{endpoint}", body, expected=500)
                self.assertEqual(self.view(path), before)
        self.post(f"{path}/actions", RED_STEP)
        self.assert_survives_restart(path)

    def test_failed_undo_keeps_the_move(self):
        path = self.new_game()
        self.post(f"{path}/actions", RED_STEP)
        before = self.view(path)
        with mock.patch.object(server.STORE, "save", side_effect=StoreError("disk full")):
            with self.assertLogs("laserchess.server", "ERROR"):
                self.post(f"{path}/undo", expected=500)
        self.assertEqual(self.view(path), before)

    def test_transaction_is_all_or_nothing(self):
        path = self.new_game()
        game_id = path.split("/")[-1]
        stored = server.STORE.load(game_id)
        with self.assertRaises(StoreError):
            # The moves are written first; then two of them collide.
            server.STORE._db.execute("CREATE UNIQUE INDEX one_record ON moves (record)")
            server.STORE.save(game_id, 1.0, {}, {"changed": True}, [{"same": 1}, {"same": 1}], 0)
        self.assertEqual(server.STORE.load(game_id), stored)

    def test_failed_creation_creates_nothing(self):
        with mock.patch.object(server.STORE, "save", side_effect=StoreError("disk full")):
            with self.assertLogs("laserchess.server", "ERROR"):
                self.post("/games", {}, expected=500)
        self.assertEqual(self.games(), [])

    def test_unreadable_summary_is_listed_and_deletable(self):
        good, bad = self.new_game(), self.new_game()
        self.edit_database("UPDATE games SET summary = '{oops' WHERE id = ?", (bad[7:],))
        self.assertEqual({game["id"]: game.get("unreadable", False) for game in self.games()}, {good[7:]: False, bad[7:]: True})
        self.assertEqual(self.request("DELETE", bad, {})[0], 200)

    def test_damaged_game_is_reported_and_left_alone(self):
        path = self.new_game()
        self.edit_database("UPDATE games SET document = '{oops'")
        self.assertEqual(self.request("GET", f"{path}/view")[0], 500)
        self.assertEqual(len(self.games()), 1)

    def test_different_replay_is_refused_not_overwritten(self):
        path = self.new_game()
        self.post(f"{path}/actions", RED_STEP)
        changed = json.dumps({"action": {**RED_STEP, "x": 1, "y": 1}, "engine": None, "stats": None})
        self.edit_database("UPDATE moves SET record = ?", (changed,))
        with self.assertLogs("laserchess.server", "WARNING"):
            status, data = self.request("GET", f"{path}/view")
        self.assertEqual(status, 500)
        self.assertIn("different position", data["error"])
        self.assertEqual(json.dumps(server.STORE.load(path[7:])[1][0]), changed)

    def test_missing_engine_can_be_replaced(self):
        path = self.new_game(controllers={"red": GREEDY})
        self.restart()
        with mock.patch.dict(ENGINES):
            del ENGINES["greedy"]
            with self.assertLogs("laserchess.server", "WARNING"):
                self.assertEqual(self.view(path)["state"]["controllers"]["red"], GREEDY)
            self.assertIn("not available", self.post(f"{path}/engine-move", expected=400)["error"])
            self.post(f"{path}/controllers", {"controllers": {"red": {"type": "human"}}})
            self.post(f"{path}/actions", RED_STEP)

    def test_engine_that_returns_can_be_selected_again(self):
        path = self.new_game(controllers={"red": GREEDY})
        self.restart()
        with mock.patch.dict(ENGINES):
            del ENGINES["greedy"]
            with self.assertLogs("laserchess.server", "WARNING"):
                self.view(path)
        self.post(f"{path}/controllers", {"controllers": {"red": GREEDY}})
        self.post(f"{path}/engine-move")


class StoreFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "games.sqlite3"

    def test_second_owner_is_refused_with_directions(self):
        store = GameStore(self.path)
        self.addCleanup(store.close)
        store.announce("http://127.0.0.1:8123")
        with self.assertRaisesRegex(StoreBusy, "http://127.0.0.1:8123"):
            GameStore(self.path)

    def test_killed_owner_releases_the_lock_and_loses_nothing(self):
        script = (
            "import sys, time\n"
            "from laserchess.game_store import GameStore\n"
            "store = GameStore(sys.argv[1])\n"
            "store.save('g', 1.0, {'turn': 1}, {'doc': 1}, [{'move': 1}], 0)\n"
            "print('saved', flush=True)\n"
            "time.sleep(60)\n"
        )
        child = subprocess.Popen(
            [sys.executable, "-c", script, str(self.path)], cwd=ROOT, stdout=subprocess.PIPE, text=True
        )
        self.addCleanup(child.stdout.close)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        self.assertEqual(child.stdout.readline().strip(), "saved")
        with self.assertRaises(StoreBusy):
            GameStore(self.path)
        child.kill()
        child.wait()
        store = GameStore(self.path)
        self.addCleanup(store.close)
        self.assertEqual(store.load("g"), ({"doc": 1}, [{"move": 1}]))

    def test_file_that_is_not_a_database_is_left_alone(self):
        self.path.write_bytes(b"not a database, but someone's data" * 100)
        before = self.path.read_bytes()
        with self.assertRaises(StoreError):
            GameStore(self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_newer_format_is_refused(self):
        database = sqlite3.connect(str(self.path))
        database.execute("PRAGMA user_version = 99")
        database.close()
        with self.assertRaisesRegex(StoreError, "newer version"):
            GameStore(self.path)


if __name__ == "__main__":
    unittest.main()
