"""Server support for the board editor, and tracing of the dense boards it can build."""

import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from laserchess import server
from laserchess.engine import Game
from laserchess.setup_check import MAX_SIDE, check_setup
from laserchess.setups import PIECE_TYPES, SETUPS, get_setup


def board(*pieces, players=("red", "blue"), **extra):
    return {
        "width": 5,
        "height": 5,
        "players": list(players),
        "piece_types": PIECE_TYPES,
        "royal_piece_types": ["king"],
        "pieces": [
            {"id": f"p{index}", "owner": owner, "kind": kind, "x": x, "y": y, "orientation": orientation}
            for index, (owner, kind, x, y, orientation) in enumerate(pieces)
        ],
        **extra,
    }


RED = (("red", "king", 2, 4, 0), ("red", "laser", 0, 4, 0))
BLUE = (("blue", "king", 2, 0, 0), ("blue", "laser", 4, 0, 2))


class CheckSetupTests(unittest.TestCase):
    def test_named_boards_are_clean(self):
        for name in SETUPS:
            with self.subTest(name=name):
                report = check_setup(get_setup(name))
                self.assertEqual((report["valid"], report["problems"], report["warnings"]), (True, [], []))

    def test_minimal_board_is_playable(self):
        report = check_setup(board(*RED, *BLUE))
        self.assertEqual((report["valid"], report["problems"], report["warnings"]), (True, [], []))
        self.assertEqual(len(report["beams"]), 2)

    def test_missing_king_prevents_starting(self):
        report = check_setup(board(*RED, BLUE[1]))
        self.assertTrue(report["valid"])
        self.assertIn("blue has no king, so the game would be over before it starts.", report["problems"])

    def test_player_without_pieces_prevents_starting(self):
        self.assertIn("blue has no pieces.", check_setup(board(*RED))["problems"])

    def test_empty_board_can_be_edited_but_not_started(self):
        report = check_setup(board())
        self.assertTrue(report["valid"])
        self.assertTrue(report["problems"])

    def test_first_player_must_have_an_action(self):
        types = {**PIECE_TYPES, "king": {"moves": []}, "laser": {"moves": [], "fire": True}}
        report = check_setup(board(*RED, *BLUE, piece_types=types))
        self.assertIn("red has no piece that can move or turn.", report["problems"])
        self.assertIn("blue has no piece that can move or turn.", report["warnings"])

    def test_missing_king_with_three_players_is_a_warning(self):
        report = check_setup(board(*RED, *BLUE, ("green", "mirror", 2, 2, 0), players=("red", "blue", "green")))
        self.assertEqual(report["problems"], [])
        self.assertIn("green has no king, so does not count towards winning.", report["warnings"])

    def test_likely_mistakes_are_warnings(self):
        cases = {
            "red has no laser.": board(RED[0], *BLUE),
            "red's laser at (0, 4) points off the board.": board(RED[0], ("red", "laser", 0, 4, 2), *BLUE),
            "red's laser already hits the blue mirror at (0, 2).": board(*RED, *BLUE, ("blue", "mirror", 0, 2, 2)),
            "No piece type is royal, so nobody can win.": board(*RED, *BLUE, royal_piece_types=[]),
        }
        for message, setup in cases.items():
            with self.subTest(message=message):
                report = check_setup(setup)
                self.assertEqual(report["problems"], [])
                self.assertIn(message, report["warnings"])

    def test_setups_that_cannot_be_loaded_are_invalid(self):
        overlapping = board(*RED, *BLUE, ("red", "mirror", 2, 4, 0))
        for setup in (None, [], {}, overlapping, board(width=MAX_SIDE + 1), board(height=10**9)):
            with self.subTest(setup=str(setup)[:40]):
                report = check_setup(setup)
                self.assertFalse(report["valid"])
                self.assertTrue(report["problems"])


class DenseBoardTests(unittest.TestCase):
    @staticmethod
    def splitter_board(side):
        pieces = [("red", "laser", 0, 0, 1)] + [
            ("red", "splitter", x, y, (x * 7 + y * 3 + x * y) % 2) for y in range(side) for x in range(1, side + 1)
        ]
        return board(*pieces, width=side + 1, height=side)

    def test_tracing_does_not_branch_exponentially(self):
        game = Game(self.splitter_board(5))
        paths, _, _ = game._trace(game.pieces["p0"])
        # At most one branch per ray state; following every route separately gave 26,433.
        self.assertLessEqual(len(paths), 4 * game.width * game.height)

    def test_preview_lists_shared_stretches_once(self):
        game = Game(self.splitter_board(5))
        paths, _, _ = game._trace(game.pieces["p0"])
        [preview] = game.preview_lasers()
        self.assertEqual(len(preview["paths"]), len(paths))
        self.assertLess(sum(len(branch["path"]) for branch in preview["paths"]), sum(len(path) for path, _, _ in paths))
        for branch in preview["paths"]:
            cells = [branch["start"], *branch["path"]]
            for before, after in zip(cells, cells[1:]):
                self.assertEqual(abs(before["x"] - after["x"]) + abs(before["y"] - after["y"]), 1)

    def test_preview_changes_nothing(self):
        game = Game(board(*RED, *BLUE, ("blue", "mirror", 0, 2, 2)))
        before = game.as_dict()
        self.assertEqual(game.preview_lasers()[0]["removed"][0]["id"], "p4")
        self.assertEqual(game.as_dict(), before)


class EditorEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.httpd.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def request(self, method, path, body=None):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        connection.request(method, path, None if body is None else json.dumps(body))
        response = connection.getresponse()
        result = response.status, response.getheader("Content-Type"), response.read()
        connection.close()
        return result

    def test_editor_files_are_served(self):
        for path, content_type in (
            ("/editor", "text/html"),
            ("/editor?setup=compact-8x8", "text/html"),
            ("/editor.css", "text/css"),
            ("/editor.js", "javascript"),
            ("/editor-model.js", "javascript"),
            ("/setup-form.js", "javascript"),
        ):
            with self.subTest(path=path):
                status, received, _ = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(content_type, received)

    def test_check_endpoint_creates_no_game(self):
        games = len(server.GAMES)
        status, _, body = self.request("POST", "/setups/check", {"setup": board(*RED, *BLUE)})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["valid"])
        self.assertEqual(len(server.GAMES), games)

    def test_check_endpoint_reports_a_missing_setup(self):
        status, _, body = self.request("POST", "/setups/check", {})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["valid"])


if __name__ == "__main__":
    unittest.main()
