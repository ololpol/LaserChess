"""Engines saved as files: the store, the engine files' command line and the API."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from laserchess import saved_engines, server
from laserchess.engines import EngineError

from fixtures import small_setup
from test_leaderboard import ServerCase, match

ROOT = Path(__file__).resolve().parent.parent


class CommandLineTests(unittest.TestCase):
    def run_file(self, directory, *command):
        # The engines folder is redirected so that running the real files leaves the project alone.
        code = (
            "import runpy, sys\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from laserchess import saved_engines\n"
            f"saved_engines.ENGINES_DIR = Path({directory!r})\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )
        return subprocess.run([sys.executable, "-c", code, *command], cwd=ROOT, capture_output=True, text=True)

    def test_each_engine_file_creates_an_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            for file, arguments, expected in (
                ("random_mover", ["--seed", "7"], {"seed": 7}),
                ("greedy", ["--name", "grab"], {"seed": None}),
                ("alphabeta", ["--depth", "3", "--time-limit", "0.5", "--evaluator", "material"],
                 {"depth": 3, "time_limit": 0.5, "evaluator": "material", "evaluator_params": {}, "seed": None}),
            ):
                result = self.run_file(directory, f"laserchess/engines/{file}.py", *arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                name = result.stdout.split("'")[1]
                self.assertEqual(json.loads((Path(directory) / f"{name}.json").read_text())["options"], expected)

    def test_module_form_shows_help_without_warnings(self):
        result = subprocess.run([sys.executable, "-m", "laserchess.engines.alphabeta", "--help"],
                                cwd=ROOT, capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("--evaluator-params", result.stdout)


class ApiTests(ServerCase):
    def create(self, name="quick", engine="alphabeta", options=None):
        return self.request("POST", "/engines", {"name": name, "engine": engine, "options": options or {"depth": 1}})

    def test_create_list_and_delete(self):
        status, record = self.create()
        self.assertEqual((status, record["name"], record["options"]["depth"]), (201, "quick", 1))
        self.assertTrue((saved_engines.ENGINES_DIR / "quick.json").is_file())
        self.assertEqual([item["name"] for item in self.request("GET", "/engines")[1]["saved"]], ["quick"])
        self.assertEqual(self.request("DELETE", "/engines/quick", {})[0], 200)
        self.assertEqual(self.request("DELETE", "/engines/quick", {})[0], 404)

    def test_refused(self):
        self.create()
        self.assertEqual(self.create(options={"depth": 2})[0], 409)  # name taken
        self.assertEqual(self.create(name="other")[0], 409)  # the same engine
        for name, engine, options in (("../x", "random", {}), ("x", "missing", {}), ("x", "random", {"depth": 1})):
            self.assertEqual(self.create(name, engine, options or {"bad": 1})[0], 400)
        foreign = {"Content-Type": "application/json", "Origin": "http://example.com"}
        self.assertEqual(self.request("POST", "/engines", {"engine": "random"}, foreign)[0], 403)

    def test_leaderboard_ranks_only_saved_engines_by_name(self):
        self.create()
        self.request("POST", "/matches", match())  # between engines that are not saved
        data = self.stats()
        self.assertEqual((data["totals"]["all_matches"], [row["name"] for row in data["engines"]]), (0, ["quick"]))
        self.create("dice", "random", {"seed": 1})
        self.assertEqual(sorted(row["name"] for row in self.stats()["engines"]), ["dice", "quick"])

    def test_game_keeps_its_engine_after_deletion(self):
        self.create()
        controllers = {"red": {"type": "engine", "name": "quick"}}
        status, game = self.request("POST", "/games", {"setup": small_setup(), "controllers": controllers})
        self.assertEqual((status, game["controllers"]["red"]["name"]), (201, "quick"))
        self.request("DELETE", "/engines/quick", {})
        self.restart()
        status, data = self.request("POST", f"/games/{game['id']}/engine-move", {})
        self.assertEqual((status, data["engine"]), (200, "quick"))
        self.assertEqual(self.request("POST", "/games", {"controllers": controllers})[0], 400)
        with self.assertRaises(EngineError):
            saved_engines.get("quick")


if __name__ == "__main__":
    unittest.main()
