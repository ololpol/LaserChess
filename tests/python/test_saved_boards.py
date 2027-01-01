"""Saving named boards: storage, endpoints and the places that accept a board name."""

import contextlib
import io
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from laserchess import saved_boards, saved_engines, server, tournament
from laserchess.saved_boards import BoardConflict, BoardError
from laserchess.setups import DEFAULT_SETUP, SETUPS, get_setup

import fixtures  # noqa: F401  (keeps tournament results out of the project)

JSON_TYPE = {"Content-Type": "application/json"}


class SavedBoardCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / "saved_boards"
        patcher = mock.patch.object(saved_boards, "BOARDS_DIR", self.directory)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.setup_document = get_setup("compact-8x8")


class StorageTests(SavedBoardCase):
    def test_save_list_and_get(self):
        self.assertEqual(saved_boards.list_boards(), [])
        saved = saved_boards.save_board("my-board", self.setup_document, "  Mine ")
        self.assertEqual((saved["name"], saved["description"], saved["width"]), ("my-board", "Mine", 8))
        self.assertEqual(saved["setup"], self.setup_document)
        self.assertEqual(saved_boards.list_boards(), [saved])
        self.assertEqual(saved_boards.get_board("my-board"), saved)

    def test_file_is_plain_json(self):
        saved_boards.save_board("my-board", self.setup_document)
        document = json.loads((self.directory / "my-board.json").read_text())
        self.assertEqual(document, {"description": "", "setup": self.setup_document})
        self.assertEqual([path.name for path in self.directory.iterdir()], ["my-board.json"])

    def test_boards_are_listed_by_name(self):
        for name in ("b", "c", "a"):
            saved_boards.save_board(name, self.setup_document)
        self.assertEqual([board["name"] for board in saved_boards.list_boards()], ["a", "b", "c"])

    def test_unsafe_names_are_refused(self):
        names = ("", "../escape", "a/b", "a\\b", "/tmp/x", ".hidden", "Upper", "two words", "a--b", "-a", "a-",
                 "a\n", "x" * 49, "con", "lpt1", "é", None, 7, ["a"])
        for name in names:
            with self.subTest(name=name):
                with self.assertRaises(BoardError):
                    saved_boards.save_board(name, self.setup_document)
                self.assertIsNone(saved_boards.get_board(name))
                with self.assertRaises(BoardError):
                    saved_boards.delete_board(name, "revision")
        self.assertFalse(self.directory.exists())

    def test_built_in_boards_cannot_be_replaced(self):
        for name in SETUPS:
            with self.subTest(name=name), self.assertRaises(BoardError):
                saved_boards.save_board(name, self.setup_document)

    def test_unplayable_setups_are_refused(self):
        no_king = get_setup("compact-8x8")
        no_king["pieces"] = [piece for piece in no_king["pieces"] if piece["id"] != "blue-king"]
        deep = []
        for _ in range(50):
            deep = [deep]
        bad = (None, {}, no_king, {**self.setup_document, "width": 31},
               {**self.setup_document, "extra": float("nan")}, {**self.setup_document, "extra": deep})
        for setup in bad:
            with self.subTest(setup=str(setup)[:50]), self.assertRaises(BoardError):
                saved_boards.save_board("bad", setup)
        self.assertFalse((self.directory / "bad.json").exists())

    def test_description_is_validated(self):
        for description in (None, 4, "x" * 501):
            with self.subTest(description=str(description)[:10]), self.assertRaises(BoardError):
                saved_boards.save_board("board", self.setup_document, description)

    def test_replacing_needs_the_current_revision(self):
        first = saved_boards.save_board("board", self.setup_document, "first")
        for replace in (None, "stale", True):
            with self.subTest(replace=replace), self.assertRaises(BoardConflict) as caught:
                saved_boards.save_board("board", self.setup_document, "second", replace)
            self.assertEqual(caught.exception.revision, first["revision"])
        second = saved_boards.save_board("board", self.setup_document, "second", first["revision"])
        self.assertNotEqual(second["revision"], first["revision"])
        self.assertEqual(saved_boards.get_board("board")["description"], "second")

    def test_only_one_of_several_simultaneous_saves_wins(self):
        def save(index):
            try:
                saved_boards.save_board("board", self.setup_document, str(index))
            except BoardConflict:
                return False
            return True

        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(save, range(8))), 1)

    def test_failed_write_keeps_the_old_board(self):
        first = saved_boards.save_board("board", self.setup_document, "first")
        with mock.patch.object(saved_boards.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                saved_boards.save_board("board", self.setup_document, "second", first["revision"])
        self.assertEqual(saved_boards.get_board("board"), first)
        self.assertEqual([path.name for path in self.directory.iterdir()], ["board.json"])

    def test_delete_needs_the_current_revision(self):
        saved = saved_boards.save_board("board", self.setup_document)
        with self.assertRaises(BoardConflict):
            saved_boards.delete_board("board", "stale")
        self.assertTrue(saved_boards.delete_board("board", saved["revision"]))
        self.assertFalse(saved_boards.delete_board("board", saved["revision"]))
        self.assertEqual(saved_boards.list_boards(), [])

    def test_unusable_files_do_not_hide_the_others(self):
        saved_boards.save_board("good", self.setup_document)
        contents = {
            "broken": "{oops",
            "not-object": "[]",
            "no-setup": "{}",
            "not-a-game": '{"setup": {"width": 2}}',
            "infinite": json.dumps({"setup": {**self.setup_document, "extra": float("inf")}}),
            "nested": "[" * 100_000,
            "Bad Name": json.dumps({"setup": self.setup_document}),
            DEFAULT_SETUP: json.dumps({"setup": self.setup_document}),
        }
        for stem, text in contents.items():
            (self.directory / f"{stem}.json").write_text(text)
        (self.directory / "binary.json").write_bytes(b"\xff\xfe\x00")
        (self.directory / "folder.json").mkdir()
        with self.assertLogs("laserchess.saved_boards", "WARNING"):
            self.assertEqual([board["name"] for board in saved_boards.list_boards()], ["good"])

    def test_hand_written_file_appears_without_a_restart(self):
        self.directory.mkdir()
        (self.directory / "by-hand.json").write_text(json.dumps({"setup": self.setup_document}))
        self.assertEqual([board["name"] for board in saved_boards.list_boards()], ["by-hand"])


class LeaderboardTests(SavedBoardCase):
    def test_engine_games_on_a_saved_board_are_recorded(self):
        saved_boards.save_board("my-board", self.setup_document)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        httpd.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def request(method, path, body=None):
            connection = HTTPConnection("127.0.0.1", httpd.server_address[1], timeout=20)
            connection.request(method, path, None if body is None else json.dumps(body), JSON_TYPE)
            result = json.loads(connection.getresponse().read())
            connection.close()
            return result

        def listed(game_id):
            return next(game["board"] for game in request("GET", "/games")["games"] if game["id"] == game_id)

        engines = {"red": {"type": "engine", "engine": "greedy", "options": {"seed": 1}},
                   "blue": {"type": "engine", "engine": "random", "options": {"seed": 1}}}
        with mock.patch.object(server, "STORE", server.GameStore()), mock.patch.dict(server.GAMES, clear=True):
            # Started as the New game form does, by the board's name.
            game = request("POST", "/games", {"setup_name": "my-board", "controllers": engines})
            self.assertEqual(listed(game["id"]), "my-board")

            # A game stored before this was fixed, with the whole board as its name, is repaired when opened.
            session = server.GAMES[game["id"]]
            session.board = saved_boards.get_board("my-board")
            session.save()
            server.GAMES.clear()
            self.assertEqual(listed(game["id"]), "my-board")

            while not game["game_over"]:
                game = request("POST", f"/games/{game['id']}/engine-move", {})["state"]
            self.assertIsNotNone(game["match_outcome"])
            [match], _ = server.STORE.load_matches()
            self.assertEqual((match["game_id"], match["board"]["name"]), (game["id"], "compact-8x8"))


class EndpointTests(SavedBoardCase):
    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None, headers=JSON_TYPE):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        connection.request(method, path, None if body is None else json.dumps(body), dict(headers))
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def save(self, headers=JSON_TYPE, **fields):
        return self.request("POST", "/setups", {"name": "my-board", "setup": self.setup_document, **fields}, headers)

    def test_saved_board_is_listed_and_playable_by_name(self):
        status, saved = self.save()
        self.assertEqual(status, 201)
        self.assertTrue(saved["saved"])
        _, listing = self.request("GET", "/setups")
        self.assertEqual(listing["setups"][-1], saved)
        self.assertEqual([entry["saved"] for entry in listing["setups"]], [False] * len(SETUPS) + [True])
        status, game = self.request("POST", "/games", {"setup_name": "my-board"})
        self.assertEqual(status, 201)
        self.assertEqual((game["width"], game["height"]), (8, 8))

    def test_conflict_then_replace(self):
        _, first = self.save()
        status, conflict = self.save(description="new")
        self.assertEqual((status, conflict["revision"]), (409, first["revision"]))
        status, second = self.save(description="new", replace=conflict["revision"])
        self.assertEqual((status, second["description"]), (200, "new"))

    def test_delete(self):
        _, saved = self.save()
        self.assertEqual(self.request("DELETE", "/setups/my-board", {"revision": "stale"})[0], 409)
        self.assertEqual(self.request("DELETE", "/setups/my-board", {"revision": saved["revision"]})[0], 200)
        self.assertEqual(self.request("DELETE", "/setups/my-board", {"revision": saved["revision"]})[0], 404)
        self.assertEqual(self.request("POST", "/games", {"setup_name": "my-board"})[0], 400)
        self.assertEqual(self.request("DELETE", f"/setups/{DEFAULT_SETUP}", {"revision": "x"})[0], 404)

    def test_bad_requests(self):
        self.assertEqual(self.save(name="../../escape")[0], 400)
        self.assertEqual(self.save(name=DEFAULT_SETUP)[0], 400)
        self.assertEqual(self.save(setup={})[0], 400)
        self.assertEqual(self.request("DELETE", "/setups/..%2F..%2Ftodo", {"revision": "x"})[0], 400)
        self.assertEqual(self.request("DELETE", "/games/abc", {})[0], 404)
        for name in ("../../x", 5, ["a"]):
            self.assertEqual(self.request("POST", "/games", {"setup_name": name})[0], 400)

    def test_other_websites_cannot_write(self):
        port = self.httpd.server_address[1]
        cases = {
            "form post": {"Content-Type": "text/plain"},
            "no content type": {},
            "foreign origin": {**JSON_TYPE, "Origin": "https://example.com"},
            "opaque origin": {**JSON_TYPE, "Origin": "null"},
            "other local port": {**JSON_TYPE, "Origin": "http://127.0.0.1:1"},
            "rebound name": {**JSON_TYPE, "Host": f"attacker.example:{port}", "Origin": f"http://attacker.example:{port}"},
        }
        for label, headers in cases.items():
            with self.subTest(label):
                self.assertEqual(self.save(headers=headers)[0], 403)
        self.assertFalse(self.directory.exists())
        _, saved = self.save()
        status, _ = self.request("DELETE", "/setups/my-board", {"revision": saved["revision"]}, cases["foreign origin"])
        self.assertEqual(status, 403)

    def test_own_page_can_write(self):
        port = self.httpd.server_address[1]
        for index, host in enumerate((f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}")):
            with self.subTest(host=host):
                headers = {"Content-Type": "application/json; charset=utf-8", "Host": host, "Origin": f"http://{host}"}
                self.assertEqual(self.save(headers=headers, name=f"board-{index}")[0], 201)

    def test_disk_errors_are_reported(self):
        with mock.patch.object(saved_boards.os, "fsync", side_effect=OSError("disk full")):
            with self.assertLogs("laserchess.server", "ERROR"):
                self.assertEqual(self.save()[0], 500)


class TournamentTests(SavedBoardCase):
    ENGINES = ["--openings", "1", "--quiet-limit", "10", "--no-submit"]

    def setUp(self):
        super().setUp()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        patch = mock.patch.object(saved_engines, "ENGINES_DIR", Path(temporary.name))
        patch.start()
        self.addCleanup(patch.stop)
        saved_engines.create("a", "random")
        saved_engines.create("b", "greedy")

    def test_saved_board_can_be_named(self):
        saved_boards.save_board("my-board", self.setup_document)
        with mock.patch.object(tournament, "play_game", wraps=tournament.play_game) as play:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tournament.main([*self.ENGINES, "--setup", "my-board"]), 0)
        self.assertEqual(play.call_args.args[0], {**self.setup_document, "draw_after_quiet_moves": 10})

    def test_unknown_name_is_explained(self):
        with self.assertRaisesRegex(SystemExit, "neither a board name nor a file"):
            tournament.main([*self.ENGINES, "--setup", "missing"])


if __name__ == "__main__":
    unittest.main()
