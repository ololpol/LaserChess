"""Tournaments keep their results on disk, and stored runs can be uploaded to the leaderboard."""

import contextlib
import io
import json
import unittest
from dataclasses import asdict
from unittest import mock

from laserchess import experiment, matches, saved_engines, tournament, upload
from laserchess.engines import create_engine

from fixtures import small_setup
from test_leaderboard import ServerCase


class UploadCase(ServerCase):
    def setUp(self):
        super().setUp()
        saved_engines.create("alpha", "alphabeta", {"depth": 1})
        saved_engines.create("rnd", "random", {"seed": 1})
        for module, name, folder in ((tournament, "TOURNAMENTS_DIR", "tournaments"),
                                     (experiment, "EXPERIMENTS_DIR", "experiments")):
            patch = mock.patch.object(module, name, self.folder / folder)
            patch.start()
            self.addCleanup(patch.stop)

    def tournament(self, *extra):
        setup_file = self.folder / "board.json"
        setup_file.write_text(json.dumps(small_setup()))
        arguments = ["--engine", "alpha", "rnd", "--openings", "2", "--quiet-limit", "12",
                     "--random-openings", "0", "--setup", str(setup_file), *extra]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(tournament.main(arguments), 0)

    def upload(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            status = upload.main([*arguments, "--server", self.url])
        return status, output.getvalue()

    def recorded(self, run):
        return self.stats(f"?run={run.replace(' ', '%20')}")["totals"]["matches"]


class StoredTournamentTests(UploadCase):
    def test_every_tournament_is_kept(self):
        self.tournament("--no-submit", "--run", "my run: one")
        folder = tournament.TOURNAMENTS_DIR / "my-run-one"
        config = json.loads((folder / "config.json").read_text())
        self.assertEqual((config["kind"], config["run"], config["board_name"]), ("tournament", "my run: one", "board"))
        self.assertEqual(set(config["identities"]), {"alpha", "rnd"})
        lines = [json.loads(line) for line in (folder / "games.jsonl").read_text().splitlines()]
        self.assertEqual(len(lines), 4)
        self.assertEqual(len({line["key"] for line in lines}), 4)
        self.assertEqual(len({line["match_id"] for line in lines}), 4)
        self.assertTrue(all(line["match_id"].startswith("tour:") for line in lines))
        times = [line["finished_at"] for line in lines]
        self.assertEqual(times, sorted(times))
        self.assertIn("Standings", (folder / "report.txt").read_text())

    def test_a_run_name_is_used_once(self):
        self.tournament("--no-submit", "--run", "once")
        with self.assertRaisesRegex(SystemExit, "already stored"):
            self.tournament("--no-submit", "--run", "once")

    def test_default_names_in_the_same_second_do_not_clash(self):
        with mock.patch.object(tournament.time, "strftime", return_value="Tournament now"):
            self.tournament("--no-submit")
            self.tournament("--no-submit")
        runs = sorted(json.loads(path.read_text())["run"] for path in tournament.TOURNAMENTS_DIR.glob("*/config.json"))
        self.assertEqual(runs, ["Tournament now", "Tournament now (2)"])


class UploadTests(UploadCase):
    def test_upload_after_no_submit_and_again(self):
        self.tournament("--no-submit", "--run", "later")
        self.assertEqual(self.recorded("later"), 0)
        status, printed = self.upload("tournament", "later")
        self.assertEqual(status, 0, printed)
        self.assertIn("4 sent to the server", printed)
        self.assertEqual(self.recorded("later"), 4)
        status, printed = self.upload("tournament", "later")
        self.assertIn("4 of them were already recorded", printed)
        self.assertEqual(self.recorded("later"), 4)

    def test_games_sent_while_playing_are_not_doubled(self):
        self.tournament("--server", self.url, "--run", "live")
        self.assertEqual(self.recorded("live"), 4)
        self.assertIn("4 of them were already recorded", self.upload("tournament", "live")[1])
        self.assertEqual(self.recorded("live"), 4)

    def test_uploaded_games_keep_their_order_and_times(self):
        self.tournament("--no-submit", "--run", "timed")
        folder = tournament.TOURNAMENTS_DIR / "timed"
        lines = [json.loads(line) for line in (folder / "games.jsonl").read_text().splitlines()]
        self.upload("tournament", "timed")
        recent = self.stats("?run=timed")["recent"]  # newest first
        self.assertEqual([match["id"] for match in recent], [line["match_id"] for line in reversed(lines)])
        self.assertEqual([match["played"] for match in recent], [line["finished_at"] for line in reversed(lines)])

    def experiment_folder(self, name, with_ids):
        """A small experiment on file; ``with_ids`` False writes lines as they were before ids were kept."""
        folder = experiment.experiment_folder(name)
        folder.mkdir(parents=True)
        entrants = [tournament.Entrant("alpha", "alphabeta", {"depth": 1}), tournament.Entrant("rnd", "random")]
        identities = {e.label: {**matches.participant(create_engine(e.engine, e.options)), "label": e.label}
                      for e in entrants}
        config = {"setup": small_setup(), "identities": identities, "entrants": [asdict(e) for e in entrants]}
        (folder / "config.json").write_text(json.dumps(config))
        run = tournament.Run(folder, config, lambda key, result: experiment.match_id(folder, key, result.seed))
        keys = []
        for n, (first, second) in enumerate([entrants, entrants[::-1]] * 2):
            key = f"1/{n}/{first.label}/{second.label}"
            result = tournament.play_game(small_setup(), first, second, seed=n, opening_index=n)
            if with_ids:
                run.add(key, result)
            else:
                with (folder / "games.jsonl").open("a") as file:
                    file.write(json.dumps({"key": key, **asdict(result)}) + "\n")
            keys.append(key)
        return folder, keys

    def test_experiment_upload_uses_the_ids_it_was_sent_with(self):
        folder, keys = self.experiment_folder("old", with_ids=False)
        status, printed = self.upload("experiment", "old")
        self.assertEqual(status, 0, printed)
        recent = self.stats("?run=Experiment%20old")["recent"]
        seeds = [json.loads(line)["seed"] for line in (folder / "games.jsonl").read_text().splitlines()]
        expected = [experiment.match_id(folder, key, seed) for key, seed in zip(keys, seeds)]
        self.assertEqual([match["id"] for match in reversed(recent)], expected)
        # The leaderboard name works as well as the folder name.
        self.assertIn("already recorded", self.upload("experiment", "Experiment old")[1])

    def test_experiment_with_stored_ids(self):
        self.experiment_folder("new", with_ids=True)
        self.assertIn("4 sent", self.upload("experiment", "new")[1])
        self.assertEqual(self.recorded("Experiment new"), 4)

    def test_list_and_unknown_names(self):
        self.tournament("--no-submit", "--run", "listed")
        self.experiment_folder("exp", with_ids=True)
        printed = self.upload("--list")[1]
        self.assertIn("'listed'", printed)
        self.assertIn("experiment  'exp'", printed)
        with self.assertRaisesRegex(SystemExit, "Stored tournaments: 'listed'"):
            self.upload("tournament", "missing")
        with self.assertRaisesRegex(SystemExit, "Stored experiments: exp"):
            self.upload("experiment", "missing")

    def test_engines_that_are_not_saved_are_pointed_out(self):
        self.tournament("--no-submit", "--run", "gone")
        saved_engines.delete("rnd")
        status, printed = self.upload("tournament", "gone")
        self.assertIn("rnd is not a saved engine now", printed)
        self.assertEqual(status, 0)


if __name__ == "__main__":
    unittest.main()
