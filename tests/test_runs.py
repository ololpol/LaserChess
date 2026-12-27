"""Starting, following and stopping tournaments and experiments through the web server."""

import contextlib
import io
import json
import time
import unittest
from unittest import mock

from laserchess import experiment, runs, saved_engines, tournament

from fixtures import small_setup
from test_leaderboard import ServerCase

TEXT = {"Content-Type": "text/plain"}


class RunsCase(ServerCase):
    def setUp(self):
        super().setUp()
        for module, name, folder in ((tournament, "TOURNAMENTS_DIR", "tournaments"),
                                     (experiment, "EXPERIMENTS_DIR", "experiments"),
                                     (runs, "LOGS_DIR", "run_logs")):
            patch = mock.patch.object(module, name, self.folder / folder)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.end_processes)
        saved_engines.create("rnd", "random")
        saved_engines.create("grab", "greedy")
        saved_engines.create("deep", "alphabeta", {"depth": 3})

    def end_processes(self):
        for entry in runs.LAUNCHED.values():
            if entry["process"].poll() is None:
                entry["process"].kill()
            entry["process"].wait()
        runs.LAUNCHED.clear()

    def start(self, kind, expected=201, **body):
        status, reply = self.request("POST", f"/runs/{kind}", body)
        self.assertEqual(status, expected, reply)
        return reply

    def detail(self, kind, run_id):
        status, reply = self.request("GET", f"/runs/{kind}/{run_id}")
        self.assertEqual(status, 200, reply)
        return reply

    def wait_for(self, kind, run_id, condition, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            run = self.detail(kind, run_id)
            if condition(run):
                return run
            time.sleep(0.1)
        self.fail(f"gave up waiting; last state: {json.dumps({k: run[k] for k in ('status', 'games', 'output')})}")


class TournamentRunTests(RunsCase):
    def test_start_and_follow_a_tournament(self):
        started = self.start("tournament", name="Web run", engines=["rnd", "grab"], openings=2,
                             board="compact-8x8", jobs=1, submit=False)
        self.assertEqual(started, {"id": "Web-run", "name": "Web run"})
        run = self.wait_for("tournament", "Web-run", lambda run: run["status"] == "finished")
        self.assertEqual((run["games"], run["total"], run["board"]), (4, 4, "compact-8x8"))
        self.assertEqual([row["label"] for row in run["standings"][0]["rows"]][0], "grab")
        self.assertEqual(len(run["recent"]), 4)
        self.assertIn("Standings", run["report"])
        self.assertIn("--no-submit", run["output"])
        self.assertTrue((tournament.TOURNAMENTS_DIR / "Web-run" / "games.jsonl").exists())
        [listed] = self.request("GET", "/runs/tournament")[1]["runs"]
        self.assertEqual((listed["name"], listed["status"], listed["launched_here"]), ("Web run", "finished", True))
        self.assertEqual(self.stats()["totals"]["matches"], 0)  # not sent, as asked

    def test_results_are_sent_when_asked(self):
        with mock.patch("laserchess.server.SERVER_URL", self.url):
            self.start("tournament", name="Sent", engines=["rnd", "grab"], openings=1, jobs=1)
            self.wait_for("tournament", "Sent", lambda run: run["status"] == "finished")
        self.assertEqual(self.stats("?run=Sent")["totals"]["matches"], 2)

    def test_stop_keeps_the_games_played(self):
        self.start("tournament", name="Long", engines=["deep", "grab"], openings=200, jobs=1, submit=False)
        self.wait_for("tournament", "Long", lambda run: run["status"] == "running" and run["games"] >= 1)
        self.assertEqual(self.request("POST", "/runs/tournament/Long/stop", {})[0], 200)
        run = self.wait_for("tournament", "Long", lambda run: run["status"] == "stopped")
        self.assertLess(run["games"], run["total"])
        self.assertIn("stopped after", run["report"])
        # A search cut off by the stop is not recorded as an engine error.
        lines = (tournament.TOURNAMENTS_DIR / "Long" / "games.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), run["games"])
        self.assertFalse([line for line in lines if "engine-error" in line])
        self.assertEqual(runs.LAUNCHED[("tournament", "Long")]["process"].wait(10), 130)
        self.assertEqual(self.request("POST", "/runs/tournament/Long/stop", {})[0], 409)

    def test_requests_are_checked(self):
        self.start("tournament", 400, engines=["rnd"])
        self.start("tournament", 400, engines=["rnd", "missing"])
        self.start("tournament", 400, engines=["rnd", "rnd"])
        self.start("tournament", 400, engines=["rnd", "grab"], openings=0)
        self.start("tournament", 400, engines=["rnd", "grab"], board="nowhere")
        self.start("tournament", 400, engines=["rnd", "grab"], name="--engine")
        status, _ = self.request("POST", "/runs/tournament", {"engines": ["rnd", "grab"]}, headers=TEXT)
        self.assertEqual(status, 403)
        self.assertEqual(self.request("GET", "/runs/tournament/..%2Fsecret")[0], 404)
        self.assertEqual(self.request("GET", "/runs/nothing")[0], 404)

    def test_a_name_is_used_once(self):
        (tournament.TOURNAMENTS_DIR / "Taken").mkdir(parents=True)
        self.start("tournament", 409, name="Taken", engines=["rnd", "grab"])

    def test_runs_from_the_command_line_are_listed(self):
        setup_file = self.folder / "board.json"
        setup_file.write_text(json.dumps(small_setup()))
        with contextlib.redirect_stdout(io.StringIO()):
            tournament.main(["--engine", "rnd", "grab", "--openings", "1", "--setup", str(setup_file),
                             "--no-submit", "--run", "From the shell"])
        [listed] = self.request("GET", "/runs/tournament")[1]["runs"]
        self.assertEqual((listed["name"], listed["status"], listed["launched_here"]), ("From the shell", "finished", False))
        self.assertIsNone(self.detail("tournament", listed["id"])["output"])


class ExperimentRunTests(RunsCase):
    def test_quick_experiment(self):
        self.assertEqual(self.start("experiment", quick=True, name="main", jobs=2)["id"], "quick")
        run = self.wait_for("experiment", "quick", lambda run: run["status"] == "finished", seconds=120)
        self.assertEqual([stage["games"] for stage in run["stages"]], [stage["total"] for stage in run["stages"]])
        self.assertEqual(len(run["standings"]), 2)
        self.assertIn("STAGE 2", run["report"])
        self.assertFalse(run["can_resume"])
        self.assertFalse((experiment.EXPERIMENTS_DIR / "main").exists())
        self.assertEqual(saved_engines.list_saved(), [r for r in saved_engines.list_saved() if not r["name"].startswith("d1")])

    def test_stop_and_resume(self):
        sizes = {"depth": 1, "openings": 1, "finalists": 2, "final_openings": 1, "samples": 1}
        self.start("experiment", name="small", jobs=1, submit=False, **sizes)
        self.wait_for("experiment", "small", lambda run: run["status"] == "running" and run["games"] >= 3)
        self.request("POST", "/runs/experiment/small/stop", {})
        stopped = self.wait_for("experiment", "small", lambda run: run["status"] == "stopped")
        self.assertTrue(stopped["can_resume"])
        self.start("experiment", 409, name="small")  # exists: resume it instead
        self.assertEqual(self.request("POST", "/runs/experiment/small/resume", {})[0], 201)
        run = self.wait_for("experiment", "small", lambda run: run["status"] == "finished", seconds=120)
        self.assertEqual(run["games"], run["total"])
        self.assertIn("3 already played", run["output"].split("=== ")[-1].replace(str(stopped["games"]), "3"))
        self.assertIn("--no-submit", run["output"].split("=== ")[-1])  # resumed with the same choice

    def test_requests_are_checked(self):
        self.start("experiment", 400, name="../up")
        self.start("experiment", 400, name="x", depth=0)
        self.start("experiment", 400, name="x", finalists=1)
        self.start("experiment", 400, name="x", board="my-saved-board")
        self.start("experiment", 409, name="quick")
        self.assertEqual(self.request("POST", "/runs/experiment/none/resume", {})[0], 400)


if __name__ == "__main__":
    unittest.main()
