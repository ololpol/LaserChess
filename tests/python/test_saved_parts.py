"""The library of custom pieces and tiles: storage and endpoints."""

import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from laserchess import saved_parts, server
from laserchess.engine import GameError
from laserchess.saved_boards import BoardConflict

PIECE = {"moves": [[0, 1]], "fire": True, "fire_directions": [0, 2], "destroy_on_hit": [True, False, True, False]}
TILE = {"one_player": True, "functions": [{"on": "enter", "if": {}, "do": [{"effect": "turn", "by": 1}]}]}
JSON_TYPE = {"Content-Type": "application/json"}


class PartCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        folders = {"pieces": self.root / "saved_pieces", "tiles": self.root / "saved_tiles"}
        patcher = mock.patch.object(saved_parts, "DIRECTORIES", folders)
        patcher.start()
        self.addCleanup(patcher.stop)


class StorageTests(PartCase):
    def test_save_and_list(self):
        self.assertEqual(saved_parts.list_parts(), {"pieces": [], "tiles": []})
        piece = saved_parts.save_part("pieces", "twin_cannon", PIECE, " Two ways ", True)
        tile = saved_parts.save_part("tiles", "spinner", TILE)
        self.assertEqual((piece["definition"], piece["description"], piece["royal"]), (PIECE, "Two ways", True))
        self.assertEqual(saved_parts.list_parts(), {"pieces": [piece], "tiles": [tile]})

    def test_refused(self):
        cases = [
            ("pieces", "mirror", PIECE, "", False), ("pieces", "../x", PIECE, "", False), ("pieces", "My piece", PIECE, "", False),
            ("pieces", "con", PIECE, "", False), ("pieces", "x", None, "", False), ("pieces", "x", {"fire": 1}, "", False),
            ("pieces", "x", PIECE, 3, False), ("pieces", "x", PIECE, "", "yes"), ("pieces", "x", {"extra": float("nan")}, "", False),
            ("tiles", "x", {"functions": [{"on": "enter", "do": []}]}, "", False), ("tiles", None, TILE, "", False),
            ("tiles", "restricted", TILE, "", False),
            ("pieces", "x", {"extra": "x" * 200_000}, "", False),
        ]
        for case in cases:
            with self.subTest(case=str(case)[:80]), self.assertRaises(GameError):
                saved_parts.save_part(*case)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_tiles_can_turn_pieces_into_saved_ones(self):
        forge = {"functions": [{"on": "enter", "do": [{"effect": "transform", "into": "twin_cannon"}]}]}
        with self.assertRaises(GameError):
            saved_parts.save_part("tiles", "forge", forge)
        piece = saved_parts.save_part("pieces", "twin_cannon", PIECE)
        saved_parts.save_part("tiles", "forge", forge)
        saved_parts.delete_part("pieces", "twin_cannon", piece["revision"])
        with self.assertLogs("laserchess.saved_parts", "WARNING"):
            self.assertEqual(saved_parts.list_parts()["tiles"], [])

    def test_replacing_and_deleting_need_the_current_revision(self):
        first = saved_parts.save_part("tiles", "spinner", TILE)
        with self.assertRaises(BoardConflict):
            saved_parts.save_part("tiles", "spinner", {})
        second = saved_parts.save_part("tiles", "spinner", {}, replace=first["revision"])
        with self.assertRaises(BoardConflict):
            saved_parts.delete_part("tiles", "spinner", first["revision"])
        self.assertTrue(saved_parts.delete_part("tiles", "spinner", second["revision"]))
        self.assertFalse(saved_parts.delete_part("tiles", "spinner", second["revision"]))

    def test_unusable_files_do_not_hide_the_others(self):
        good = saved_parts.save_part("pieces", "good", PIECE)
        folder = self.root / "saved_pieces"
        for name, text in {"broken": "{", "list": "[]", "empty": "{}", "Bad Name": "{}", "mirror": json.dumps({"definition": PIECE})}.items():
            (folder / f"{name}.json").write_text(text)
        with self.assertLogs("laserchess.saved_parts", "WARNING"):
            self.assertEqual(saved_parts.list_parts()["pieces"], [good])


class EndpointTests(PartCase):
    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None, headers=JSON_TYPE):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=5)
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        content = response.read()
        connection.close()
        return response.status, content

    def test_save_list_replace_and_delete(self):
        for kind, definition in (("pieces", PIECE), ("tiles", TILE)):
            with self.subTest(kind=kind):
                body = {"name": "part", "definition": definition}
                status, content = self.request("POST", f"/{kind}", body)
                self.assertEqual(status, 201)
                revision = json.loads(content)["revision"]
                status, content = self.request("POST", f"/{kind}", body)
                self.assertEqual((status, json.loads(content)["revision"]), (409, revision))
                self.assertEqual(self.request("POST", f"/{kind}", {**body, "replace": revision})[0], 200)
                listed = json.loads(self.request("GET", "/parts")[1])
                self.assertEqual([part["name"] for part in listed[kind]], ["part"])
                self.assertIn("mirror", listed["built_in_pieces"])
                self.assertEqual(self.request("DELETE", f"/{kind}/part", {"revision": "old"})[0], 409)
                self.assertEqual(self.request("DELETE", f"/{kind}/part", {"revision": revision})[0], 200)
                self.assertEqual(self.request("DELETE", f"/{kind}/part", {"revision": revision})[0], 404)

    def test_other_sites_cannot_write(self):
        body = {"name": "part", "definition": PIECE}
        for headers in ({"Content-Type": "text/plain"}, {**JSON_TYPE, "Origin": "http://evil.example"}, {**JSON_TYPE, "Host": "evil.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("POST", "/pieces", body, headers)[0], 403)
        self.assertEqual(self.request("POST", "/pieces", {**body, "definition": 3})[0], 400)

    def test_creator_files_are_served(self):
        for path in ("/creator", "/creator.js", "/creator-model.js", "/creator.css", "/tiles.js"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path)[0], 200)


if __name__ == "__main__":
    unittest.main()
