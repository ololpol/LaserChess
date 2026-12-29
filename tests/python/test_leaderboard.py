"""Match submission, engine identity and the leaderboard computed from matches."""

import contextlib
import io
import json
import math
import sqlite3
import tempfile
import threading
import types
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from laserchess import elo, leaderboard, match_client, matches, saved_engines, server, tournament
from laserchess.engine import Game, GameError
from laserchess.engines import AlphaBetaEngine, GreedyEngine, RandomEngine
from laserchess.engines.fingerprint import fingerprint
from laserchess.game_store import GameStore, StoreError
from laserchess.setups import get_setup

from fixtures import small_setup

JSON_TYPE = {"Content-Type": "application/json"}
A = {"engine": "alpha", "options": {"depth": 3}}
B = {"engine": "beta", "options": {}}


def match(first=A, second=B, winner=0, **fields):
    return {"engines": [first, second], "winner": winner, "reason": "royal-captured", "turns": 20, **fields}


def standings(*played, **filters):
    normal = [matches.normalise_match(item) for item in played]
    known = {side["id"]: side for item in normal for side in item["engines"]}
    return leaderboard.compute(normal, known, [], **filters, elo_ratings=elo.replay(normal))


def code_of(source):
    """A function defined from ``source``, as if loaded from a file."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "evaluator.py"
        path.write_text(source)
        module = types.ModuleType(f"evaluator_{path.parent.name}")
        module.__file__ = str(path)
        exec(compile(source, str(path), "exec"), module.__dict__)
        return fingerprint(module.score)


class IdentityTests(unittest.TestCase):
    def identity(self, **options):
        return matches.participant(AlphaBetaEngine(**options))

    def test_seed_does_not_separate_engines(self):
        self.assertEqual(matches.participant(RandomEngine(seed=1)), matches.participant(RandomEngine(seed=2)))
        self.assertNotEqual(matches.participant(RandomEngine()), matches.participant(GreedyEngine()))

    def test_options_and_weights_separate_engines(self):
        base = self.identity()
        for options in ({"depth": 3}, {"time_limit": 0.5}, {"evaluator": "material"}, {"evaluator_params": {"mobility": 0.3}}):
            with self.subTest(options=options):
                self.assertNotEqual(self.identity(**options), base)

    def test_spelling_out_a_default_is_the_same_engine(self):
        defaults = self.identity()["options"]["evaluator_params"]
        self.assertEqual(self.identity(evaluator_params={"mobility": defaults["mobility"]}), self.identity())
        self.assertEqual(self.identity(time_limit=2), self.identity(time_limit=2.0))

    def test_changed_default_weight_is_a_new_engine(self):
        from laserchess.engines.evaluation import StandardEvaluator

        before = self.identity()
        with mock.patch.dict(StandardEvaluator.params, {"mobility": 0.77}):
            self.assertNotEqual(self.identity(), before)

    def test_functions_with_the_same_name_are_told_apart(self):
        first = self.identity(evaluator=lambda game, player: 1.0)
        second = self.identity(evaluator=lambda game, player: 2.0)
        self.assertEqual(first["options"], second["options"])
        self.assertNotEqual(first["version"], second["version"])

    def test_closures_are_told_apart(self):
        def weighted(weight):
            def score(game, player):
                return weight

            return score

        self.assertNotEqual(self.identity(evaluator=weighted(1)), self.identity(evaluator=weighted(2)))
        self.assertEqual(self.identity(evaluator=weighted(1)), self.identity(evaluator=weighted(1)))

    def test_identity_is_stable_through_play(self):
        engine = AlphaBetaEngine(depth=1)
        before = matches.participant(engine)
        engine.select(Game(small_setup()))
        self.assertEqual(matches.participant(engine), before)
        self.assertEqual(matches.participant(AlphaBetaEngine(depth=1)), before)

    def test_fingerprint_ignores_comments_docstrings_and_spacing(self):
        plain = "def score(game, player):\n    return 1 + 2\n"
        dressed = 'def score(game, player):\n    """Doc."""\n\n    # why\n    return 1+2  # sum\n'
        self.assertEqual(code_of(plain), code_of(dressed))

    def test_fingerprint_follows_code_helpers_constants_and_indentation(self):
        helper = "W = 2\ndef helper():\n    return 1\ndef score(game, player):\n    for i in range(3):\n        pass\n    return helper() * W\n"
        base = code_of(helper)
        for old, new in (("return helper() * W", "return helper() + W"), ("return 1", "return 5"), ("W = 2", "W = 3"),
                         ("pass\n    return", "pass\n        return")):
            with self.subTest(new=new):
                self.assertNotEqual(code_of(helper.replace(old, new)), base)

    def test_catalogue_lists_saved_engines_and_every_default(self):
        record = {"name": "quick", "engine": "alphabeta", "options": {"depth": 1}}
        known = matches.catalogue([record, {"name": "broken", "error": "no"}])
        [entry] = known["engines"]
        self.assertEqual(entry["name"], "quick")
        self.assertEqual(entry["id"], matches.engine_id(**matches.participant(AlphaBetaEngine(depth=1))))
        self.assertIn("random", known["defaults"])
        self.assertIn("material", known["evaluator_defaults"])


class FormatTests(unittest.TestCase):
    def test_minimal_match(self):
        result = matches.normalise_match(match())
        self.assertEqual((result["source"], result["board"]["name"]), ("api", "Unknown board"))
        self.assertTrue(result["id"])

    def test_invalid_matches_are_refused(self):
        bad = [
            None, [], {}, match(winner=2), match(winner=True), match(winner="red"), match(reason="Bad Reason"),
            match(turns=-1), match(turns=1.5), {**match(), "engines": [A]}, match(first={"options": {}}),
            match(first={**A, "options": []}), match(first={**A, "options": {"x": float("nan")}}),
            match(first={**A, "options": {"x": "y" * 20_000}}), match(first={**A, "performance": {"speed": 1}}),
            match(first={**A, "performance": {"nodes": -1}}), match(first={**A, "performance": {"seconds": float("inf")}}),
            match(id="has space"), match(game_id=5), match(played_at=float("nan")), match(played_at=10**12),
            match(board={"setup": {}}), match(board="x"), match(run=4),
        ]
        for body in bad:
            with self.subTest(body=str(body)[:120]), self.assertRaises(GameError):
                matches.normalise_match(body)

    def test_built_in_board_is_recognised_whatever_it_is_called(self):
        setup = get_setup("compact-8x8")
        for piece in setup["pieces"]:
            piece["id"] = f"renamed-{piece['id']}"
            piece["owner"] = {"red": "amy", "blue": "ben"}[piece["owner"]]
        setup["players"] = ["amy", "ben"]
        board = matches.normalise_match(match(board={"name": "mine", "setup": setup}))["board"]
        self.assertEqual(board["name"], "compact-8x8")

    def test_changed_rules_are_another_board(self):
        original, changed = get_setup("compact-8x8"), get_setup("compact-8x8")
        changed["piece_types"]["king"]["destroy_on_hit"] = [True, True, True, False]
        self.assertNotEqual(matches.board_id(Game(original)), matches.board_id(Game(changed)))

    def test_boards_with_another_quiet_limit_are_kept_apart(self):
        setup = small_setup()
        same = {**setup, "draw_after_quiet_moves": 30}
        other = {**setup, "draw_after_quiet_moves": 50}
        self.assertEqual(matches.board_id(Game(setup)), matches.board_id(Game(same)))
        self.assertNotEqual(matches.board_id(Game(setup)), matches.board_id(Game(other)))


class StandingsTests(unittest.TestCase):
    def row(self, data, engine):
        return next(row for row in data["engines"] if row["engine"] == engine)

    def test_record_and_seats(self):
        data = standings(match(winner=0), match(winner=None), match(first=B, second=A, winner=0))
        alpha = self.row(data, "alpha")
        self.assertEqual((alpha["games"], alpha["wins"], alpha["draws"], alpha["losses"]), (3, 1, 1, 1))
        self.assertEqual((alpha["as_first"], alpha["as_second"]), ([1, 1, 0], [0, 0, 1]))
        self.assertEqual(data["totals"]["first_side"], [2, 1, 0])
        self.assertEqual(alpha["score"], 0.5)

    @staticmethod
    def in_order(*played):
        """Matches with increasing times, so they are replayed in the order given."""
        return [{**item, "played_at": 1_000_000 + n} for n, item in enumerate(played)]

    def test_ratings_are_elo_after_each_match(self):
        data = standings(match(winner=0))
        self.assertEqual((self.row(data, "alpha")["rating"], self.row(data, "beta")["rating"]), (1520, 1480))
        self.assertEqual([row["engine"] for row in data["engines"]], ["alpha", "beta"])
        self.assertEqual((self.row(data, "alpha")["rated_games"], self.row(data, "alpha")["provisional"]), (1, True))

    def test_ratings_depend_on_order(self):
        played = [match(winner=0)] * 6 + [match(winner=1)] * 3
        forward = standings(*self.in_order(*played))
        backward = standings(*self.in_order(*reversed(played)))
        self.assertNotEqual(self.row(forward, "alpha")["rating"], self.row(backward, "alpha")["rating"])

    def test_ratings_cover_every_filter(self):
        played = [match(run="one"), match(run="two", winner=1)]
        self.assertEqual(self.row(standings(*played, run="one"), "alpha")["rated_games"], 2)

    def test_perfect_score_stays_finite(self):
        data = standings(*[match(winner=0)] * 50)
        self.assertLess(self.row(data, "alpha")["rating"], 2400)

    def test_self_play_is_not_rated(self):
        data = standings(match(first=A, second=A, winner=0))
        alpha = self.row(data, "alpha")
        self.assertEqual((alpha["games"], alpha["self_play"], alpha["rating"]), (0, 1, None))
        self.assertEqual(data["pairs"], [])
        self.assertEqual(data["totals"]["matches"], 1)

    def test_filters(self):
        played = [match(run="one", board={"name": "x"}), match(run="two", source="tournament", board={"name": "y"})]
        self.assertEqual(standings(*played)["totals"]["matches"], 2)
        self.assertEqual(standings(*played, run="one")["totals"]["matches"], 1)
        self.assertEqual(standings(*played, source="tournament")["totals"]["matches"], 1)
        board = matches.normalise_match(played[1])["board"]["id"]
        filtered = standings(*played, board=board)
        self.assertEqual((filtered["totals"]["matches"], filtered["totals"]["all_matches"]), (1, 2))
        self.assertEqual(len(filtered["filters"]["run"]), 2)

    def test_performance_averages(self):
        speed = {"moves": 10, "seconds": 5, "nodes": 8000, "node_seconds": 4, "depth_total": 45, "depth_moves": 9}
        alpha = self.row(standings(match(first={**A, "performance": speed})), "alpha")
        self.assertEqual((alpha["seconds_per_move"], alpha["nodes_per_second"], alpha["average_depth"]), (0.5, 2000, 5))

    def test_interval_narrows_with_games(self):
        few, many = leaderboard.wilson(5, 10), leaderboard.wilson(500, 1000)
        self.assertGreater(few[1] - few[0], 4 * (many[1] - many[0]))
        self.assertIsNone(leaderboard.wilson(0, 0))


class ServerCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "games.sqlite3"
        self.addCleanup(setattr, server, "STORE", server.STORE)
        self.addCleanup(setattr, server, "QUEUE", server.QUEUE)
        self.addCleanup(server.GAMES.clear)
        server.GAMES.clear()
        server.STORE = GameStore(self.path)
        patch = mock.patch.object(saved_engines, "ENGINES_DIR", self.folder / "saved_engines")
        patch.start()
        self.addCleanup(patch.stop)
        server.QUEUE = self.folder / match_client.QUEUE_NAME
        self.addCleanup(lambda: server.STORE.close())
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.RequestHandlerClass.log_message = lambda *args: None
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def restart(self):
        server.STORE.close()
        server.GAMES.clear()
        server.STORE = GameStore(self.path)

    def request(self, method, path, body=None, headers=JSON_TYPE):
        connection = HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=15)
        connection.request(method, path, None if body is None else json.dumps(body), dict(headers))
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def stats(self, query=""):
        status, data = self.request("GET", f"/matches/stats{query}")
        self.assertEqual(status, 200, data)
        return data


def saved_match(winner=0, **fields):
    """A match between the types that EndpointTests saves."""
    return match(first={"engine": "random", "version": matches.participant(RandomEngine())["version"]},
                 second={"engine": "greedy", "version": matches.participant(GreedyEngine())["version"]},
                 winner=winner, **fields)


class EndpointTests(ServerCase):
    def setUp(self):
        super().setUp()
        saved_engines.create("first", "random")
        saved_engines.create("second", "greedy")

    def test_submit_updates_the_leaderboard(self):
        self.assertEqual(self.stats()["totals"]["matches"], 0)
        status, reply = self.request("POST", "/matches", saved_match())
        self.assertEqual((status, reply["recorded"]), (201, True))
        data = self.stats()
        self.assertEqual(data["totals"]["matches"], 1)
        self.assertEqual(data["engines"][0]["engine"], "random")
        self.assertEqual(self.request("GET", "/matches")[1], {"matches": 1})

    def test_resubmitting_is_harmless(self):
        self.assertEqual(self.request("POST", "/matches", saved_match(id="one"))[0], 201)
        self.assertEqual(self.request("POST", "/matches", saved_match(id="one"))[0], 200)
        self.assertEqual(self.stats()["totals"]["matches"], 1)

    def test_invalid_and_foreign_submissions_are_refused(self):
        self.assertEqual(self.request("POST", "/matches", {"winner": 0})[0], 400)
        for headers in ({}, {**JSON_TYPE, "Origin": "https://example.com"}, {**JSON_TYPE, "Host": "evil.example"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("POST", "/matches", saved_match(), headers)[0], 403)
                self.assertEqual(self.request("DELETE", "/matches", {"run": "x"}, headers)[0], 403)
        self.assertEqual(self.stats()["totals"]["matches"], 0)

    def test_unchanged_until_something_is_added(self):
        version = self.stats()["version"]
        self.assertTrue(self.stats(f"?since={version}")["unchanged"])
        self.request("POST", "/matches", saved_match())
        self.assertNotIn("unchanged", self.stats(f"?since={version}"))

    def test_every_saved_engine_is_listed_before_any_match(self):
        self.assertEqual({row["name"] for row in self.stats()["engines"]}, {"first", "second"})

    def test_matches_survive_a_restart(self):
        self.request("POST", "/matches", saved_match())
        before = self.stats()
        self.restart()
        after = self.stats()
        for key in ("engines", "pairs", "totals", "recent"):
            self.assertEqual(after[key], before[key])

    def test_delete(self):
        for run in ("keep", "drop", "drop"):
            self.request("POST", "/matches", saved_match(run=run))
        self.assertEqual(self.request("DELETE", "/matches", {"run": "drop"})[1], {"deleted": 2})
        self.assertEqual(self.stats()["totals"]["matches"], 1)
        engine = self.stats()["engines"][0]["id"]
        self.assertEqual(self.request("DELETE", "/matches", {"engine": engine})[1], {"deleted": 1})
        for body in ({}, {"run": "a", "engine": "b"}, {"run": 5}):
            self.assertEqual(self.request("DELETE", "/matches", body)[0], 400)

    def test_older_database_gains_the_tables(self):
        server.STORE.close()
        database = sqlite3.connect(str(self.path))
        database.execute("DROP TABLE matches")
        database.execute("DROP TABLE participants")
        database.commit()
        database.close()
        server.STORE = GameStore(self.path)
        self.assertEqual(self.request("POST", "/matches", saved_match())[0], 201)

    def test_queued_results_are_collected(self):
        server.QUEUE.mkdir()
        (server.QUEUE / "1.json").write_text(json.dumps(saved_match(id="queued")))
        (server.QUEUE / "2.json").write_text("{broken")
        with self.assertLogs("laserchess.server", "WARNING"):
            self.assertEqual(self.stats()["totals"]["matches"], 1)
        self.assertEqual([path.name for path in server.QUEUE.iterdir()], ["2.rejected"])


class WebGameTests(ServerCase):
    RANDOM = {"type": "engine", "name": "rnd"}
    ALPHA = {"type": "engine", "name": "alpha"}

    def setUp(self):
        super().setUp()
        saved_engines.create("alpha", "alphabeta", {"depth": 1})
        saved_engines.create("rnd", "random", {"seed": 1})
        saved_engines.create("grabber", "greedy")

    def game(self, setup=None, **controllers):
        status, game = self.request("POST", "/games", {"setup": setup or small_setup(), "controllers": controllers})
        self.assertEqual(status, 201, game)
        return f"/games/{game['id']}"

    def move(self, path, body=None):
        status, data = self.request("POST", f"{path}/engine-move", body or {})
        self.assertEqual(status, 200, data)
        return data["state"]

    def play_out(self, path):
        for _ in range(40):
            if self.move(path)["game_over"]:
                return
        self.fail("the game did not end")

    @staticmethod
    def shuttle():
        """Two one-move pieces that can only step back and forth, so positions repeat."""
        return {
            "width": 2,
            "height": 2,
            "players": ["a", "b"],
            "piece_types": {"walker": {"moves": [[1, 0], [-1, 0]]}},
            "pieces": [{"kind": "walker", "owner": "a", "x": 0, "y": 0}, {"kind": "walker", "owner": "b", "x": 0, "y": 1}],
        }

    def test_won_game_is_recorded_once(self):
        path = self.game(red=self.ALPHA, blue=self.RANDOM)
        state = self.move(path)
        self.assertEqual(state["match_outcome"], {"reason": "royal-captured", "winner": "red"})
        data = self.stats()
        self.assertEqual(data["totals"]["matches"], 1)
        [recent] = data["recent"]
        self.assertEqual((recent["winner"], recent["source"], recent["game_id"]), (0, "web", path.split("/")[-1]))
        self.assertEqual(data["engines"][0]["options"]["evaluator"], "standard")
        self.assertGreater(data["engines"][0]["seconds_per_move"], 0)

    def test_repetition_ends_the_game_and_is_recorded(self):
        walker = {"type": "engine", "name": "grabber"}
        path = self.game(self.shuttle(), a=walker, b=self.RANDOM)
        states = [self.move(path) for _ in range(8)]
        self.assertFalse(any(state["game_over"] for state in states[:-1]))
        self.assertEqual((states[-1]["game_over"], states[-1]["winner"]), (True, None))
        self.assertEqual(states[-1]["match_outcome"]["reason"], "repetition")
        self.assertEqual(self.stats()["totals"]["draws"], 1)
        self.assertEqual(self.request("POST", f"{path}/engine-move", {})[0], 400)

    def test_quiet_limit_ends_the_game(self):
        setup = {**self.shuttle(), "draw_after_quiet_moves": 3}
        path = self.game(setup, a=self.RANDOM, b=self.RANDOM)
        for _ in range(3):
            state = self.move(path)
        self.assertEqual((state["game_over"], state["match_outcome"]["reason"]), (True, "move-limit"))

    def test_match_in_progress_survives_a_restart(self):
        path = self.game(self.shuttle(), a={"type": "engine", "name": "grabber"}, b=self.RANDOM)
        for _ in range(5):
            self.move(path)
        self.restart()
        for _ in range(3):
            state = self.move(path)
        self.assertEqual(state["match_outcome"]["reason"], "repetition")
        self.assertEqual(self.stats()["recent"][0]["turns"], 8)

    def test_first_player_need_not_be_listed_first(self):
        setup = {**small_setup(), "players": ["blue", "red"], "first_player": "red"}
        self.move(self.game(setup, red=self.ALPHA, blue=self.RANDOM))
        self.assertEqual(self.stats()["recent"][0]["winner"], 0)

    def test_human_game_is_not_recorded(self):
        path = self.game(red=self.ALPHA)
        self.assertTrue(self.move(path)["game_over"])
        self.assertEqual(self.stats()["totals"]["matches"], 0)

    def test_explicit_engine_is_not_recorded(self):
        path = self.game(red=self.ALPHA, blue=self.RANDOM)
        self.move(path, {"engine": "alphabeta", "options": {"depth": 1}})
        self.assertEqual(self.stats()["totals"]["matches"], 0)

    def test_undo_takes_a_game_out(self):
        path = self.game(self.shuttle(), a=self.RANDOM, b=self.RANDOM)
        self.move(path)
        self.request("POST", f"{path}/undo", {})
        self.play_out(path)
        self.assertEqual(self.stats()["totals"]["matches"], 0)

    def test_changing_engines_takes_a_game_out(self):
        path = self.game(self.shuttle(), a=self.RANDOM, b=self.RANDOM)
        self.move(path)
        self.request("POST", f"{path}/controllers", {"controllers": {"b": {"type": "engine", "name": "grabber"}}})
        self.play_out(path)
        self.assertEqual(self.stats()["totals"]["matches"], 0)

    def test_choosing_engines_before_the_first_move_counts(self):
        path = self.game()
        self.request("POST", f"{path}/controllers", {"controllers": {"red": self.ALPHA, "blue": self.RANDOM}})
        self.move(path)
        self.assertEqual(self.stats()["totals"]["matches"], 1)

    def test_move_and_match_are_saved_together(self):
        path = self.game(red=self.ALPHA, blue=self.RANDOM)
        with mock.patch.object(server.STORE, "_insert_match", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertLogs("laserchess.server", "ERROR"):
                self.assertEqual(self.request("POST", f"{path}/engine-move", {})[0], 500)
        self.assertEqual(self.request("GET", path)[1]["turn"], 0)
        self.move(path)
        self.assertEqual(self.stats()["totals"]["matches"], 1)

    def test_deleting_the_game_keeps_the_match(self):
        path = self.game(red=self.ALPHA, blue=self.RANDOM)
        self.move(path)
        self.request("DELETE", path, {})
        self.assertEqual(self.stats()["totals"]["matches"], 1)


class TournamentTests(ServerCase):
    def setUp(self):
        super().setUp()
        saved_engines.create("alpha", "alphabeta", {"depth": 1})
        saved_engines.create("rnd", "random", {"seed": 1})

    def play(self, *extra, setup=None):
        setup_file = self.folder / "board.json"
        setup_file.write_text(json.dumps(setup or small_setup()))
        arguments = [
            "--engine", "alpha", "rnd",
            "--openings", "2", "--quiet-limit", "12", "--random-openings", "0", "--setup", str(setup_file), *extra,
        ]
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            self.assertEqual(tournament.main(arguments), 0)
        return output.getvalue()

    def test_games_are_submitted(self):
        printed = self.play("--server", self.url, "--run", "trial")
        self.assertIn("4 sent to the server", printed)
        data = self.stats("?run=trial&source=tournament")
        self.assertEqual(data["totals"]["matches"], 4)
        self.assertEqual({row["label"] for row in data["engines"] if row["games"]}, {"alpha", "rnd"})
        self.assertEqual(data["recent"][0]["board"]["name"], "board")

    def test_parallel_games_are_submitted(self):
        self.play("--server", self.url, "--jobs", "2")
        self.assertEqual(self.stats()["totals"]["matches"], 4)

    def test_tournament_and_web_agree_on_identity(self):
        self.play("--server", self.url)
        ids = {row["id"] for row in self.stats()["engines"] if row["games"]}
        self.assertEqual(ids, {
            matches.engine_id(**matches.participant(AlphaBetaEngine(depth=1))),
            matches.engine_id(**matches.participant(RandomEngine())),
        })

    def test_results_wait_when_there_is_no_server(self):
        with mock.patch.object(match_client, "DEFAULT_PATH", self.folder / "games.sqlite3"):
            self.assertIn("4 queued", self.play())
        self.assertEqual(len(list(server.QUEUE.glob("*.json"))), 4)
        self.assertEqual(self.stats()["totals"]["matches"], 4)
        self.assertEqual(list(server.QUEUE.glob("*.json")), [])

    def test_announced_server_is_found(self):
        (self.folder / "server.json").write_text(json.dumps({"pid": 1, "url": self.url}))
        with mock.patch.object(match_client, "DEFAULT_PATH", self.folder / "games.sqlite3"):
            self.assertIn("4 sent", self.play())

    def test_no_submit_never_contacts_a_server(self):
        with mock.patch.object(tournament, "MatchReporter", side_effect=AssertionError("contacted")):
            self.assertNotIn("Leaderboard", self.play("--no-submit"))

    def test_reporter_survives_a_failing_server(self):
        reporter = match_client.MatchReporter(self.url, self.folder)
        with mock.patch.object(server, "submit_match", side_effect=StoreError("disk full")):
            with contextlib.redirect_stderr(io.StringIO()), self.assertLogs("laserchess.server", "ERROR"):
                reporter.submit(match())
                reporter.submit(match())  # queued without waiting for the server again
        self.assertEqual((reporter.sent, reporter.queued), (0, 2))

    def test_refused_result_is_not_queued(self):
        reporter = match_client.MatchReporter(self.url, self.folder)
        with contextlib.redirect_stderr(io.StringIO()):
            reporter.submit(match(winner=7))
        self.assertEqual((reporter.lost, reporter.queued), (1, 0))

    def test_first_mover_is_seat_zero(self):
        setup = {**small_setup(), "players": ["blue", "red"], "first_player": "red"}
        result = tournament.play_game(
            setup,
            tournament.Entrant("alpha", "alphabeta", {"depth": 1}),
            tournament.Entrant("rnd", "random"),
            
        )
        self.assertEqual((result.winner, result.winner_seat), ("alpha", 0))


if __name__ == "__main__":
    unittest.main()
