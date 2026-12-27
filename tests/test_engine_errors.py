"""What happens when an engine fails to give a move, and evaluator validation."""

import contextlib
import io
import json
import time
import unittest
from unittest import mock

from laserchess import saved_engines, server, tournament
from laserchess.engine import Game, GameError
from laserchess.engines import ENGINES, Engine, EngineError, create_engine, register

from fixtures import small_setup
from test_leaderboard import ServerCase


class Flaky(Engine):
    """Raises, cheats, stalls or plays, as told."""

    name = "test-flaky"
    options = {"mode": "raise"}
    broken = True

    def choose_action(self, game):
        mode = self.options["mode"] if Flaky.broken else "play"
        if mode == "raise":
            raise RuntimeError("boom")
        if mode == "cheat":
            return {"type": "pass"}
        if mode == "stall":
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                try:
                    time.sleep(0.01)
                except Exception:
                    pass
        return game.legal_actions()[0]


def setUpModule():
    register(Flaky)


def tearDownModule():
    ENGINES.pop(Flaky.name, None)


class ForfeitTests(unittest.TestCase):
    def test_other_player_wins(self):
        game = Game(small_setup())
        game.forfeit("red")
        self.assertEqual((game.game_over, game.winner, game.end_reason), (True, "blue", "engine-error"))
        with self.assertRaises(GameError):
            game.forfeit("blue")


class TournamentTests(unittest.TestCase):
    def play(self, mode, timeout=None):
        return tournament.play_game(
            small_setup(),
            tournament.Entrant("bad", "test-flaky", {"mode": mode}),
            tournament.Entrant("good", "random"),
            timeout=timeout,
        )

    def test_failing_engine_loses(self):
        for mode, timeout in (("raise", None), ("cheat", None), ("stall", 0.1)):
            with self.subTest(mode=mode):
                result = self.play(mode, timeout)
                self.assertEqual((result.winner, result.winner_seat, result.reason), ("good", 1, "engine-error"))
                self.assertIn("bad", result.error)

    def test_engine_that_cannot_be_built_loses(self):
        result = self.play(mode=5)
        self.assertEqual((result.winner, result.reason), ("good", "engine-error"))

    def test_repeating_a_game_repeats_the_random_choices(self):
        def play(seed):
            entrants = tournament.Entrant("a", "random"), tournament.Entrant("b", "random")
            result = tournament.play_game(small_setup(), *entrants, seed=seed)
            return result.winner, result.turns

        self.assertEqual(play(1), play(1))
        self.assertGreater(len({play(seed) for seed in range(8)}), 1)


class ServerTests(ServerCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(setattr, Flaky, "broken", True)
        saved_engines.create("bad", "test-flaky")
        saved_engines.create("good", "random")

    def game(self):
        controllers = {"red": {"type": "engine", "name": "bad"}, "blue": {"type": "engine", "name": "good"}}
        status, game = self.request("POST", "/games", {"setup": small_setup(), "controllers": controllers})
        self.assertEqual(status, 201, game)
        return f"/games/{game['id']}"

    def fail_turn(self, path):
        with self.assertLogs("laserchess.server", "ERROR"):
            self.assertEqual(self.request("POST", f"{path}/engine-move", {})[0], 500)
        state = self.request("GET", path)[1]
        self.assertEqual((state["paused"], state["game_over"], state["engine_error"]["player"]), (True, False, "red"))

    def test_try_again(self):
        path = self.game()
        self.fail_turn(path)
        self.restart()
        self.assertIsNotNone(self.request("GET", path)[1]["engine_error"])
        _, data = self.request("POST", f"{path}/playback", {"paused": False})
        self.assertIsNone(data["state"]["engine_error"])
        Flaky.broken = False
        status, data = self.request("POST", f"{path}/engine-move", {})
        self.assertEqual((status, data["state"]["turn"], data["state"]["engine_error"]), (200, 1, None))

    def test_end_as_engine_loss(self):
        path = self.game()
        self.assertEqual(self.request("POST", f"{path}/forfeit", {})[0], 400)  # nothing has failed
        self.fail_turn(path)
        status, data = self.request("POST", f"{path}/forfeit", {})
        self.assertEqual(status, 200, data)
        state = data["state"]
        self.assertEqual((state["winner"], state["end_reason"]), ("blue", "engine-error"))
        self.assertEqual(state["match_outcome"]["reason"], "engine-error")
        self.restart()
        self.assertEqual(self.request("GET", path)[1]["end_reason"], "engine-error")
        self.assertEqual(self.stats()["recent"][0]["winner"], 1)

    def test_slow_engine_is_given_up_on(self):
        saved_engines.delete("bad")
        saved_engines.create("bad", "test-flaky", {"mode": "stall"})
        path = self.game()
        with mock.patch.object(server, "move_timeout", return_value=0.1):
            self.fail_turn(path)
        self.assertIn("no answer", self.request("GET", path)[1]["engine_error"]["message"])

    def test_a_failing_hint_does_not_stop_the_game(self):
        _, game = self.request("POST", "/games", {"setup": small_setup()})
        with self.assertLogs("laserchess.server", "ERROR"):
            status, _ = self.request("POST", f"/games/{game['id']}/engine-move", {"name": "bad", "apply": False})
        self.assertEqual(status, 500)
        self.assertIsNone(self.request("GET", f"/games/{game['id']}")[1]["engine_error"])


class ValidationTests(ServerCase):
    def test_bad_evaluator_settings_stop_creation(self):
        for params in (
            {"mobility": float("nan")}, {"material": float("inf")}, {"material": "1"}, {"nope": 1},
            {"royal_value": -1}, {"piece_values": {"king": "x"}}, {"piece_values": {"king": True}},
            {"piece_values": {"mirror": -2}}, {"piece_values": {"kingg": 5}}, {"piece_values": []},
        ):
            with self.subTest(params=params), self.assertRaises(EngineError):
                saved_engines.create("x", "alphabeta", {"evaluator_params": params})
        self.assertEqual(saved_engines.list_saved(), [])
        status, data = self.request("POST", "/engines", {"engine": "alphabeta",
                                    "options": {"evaluator_params": {"piece_values": {"kingg": 5}}}})
        self.assertEqual(status, 400)
        self.assertIn("kingg", data["error"])
        saved_engines.create("ok", "alphabeta", {"evaluator_params": {"piece_values": {"mirror": 2}, "coverage": -1}})

    def test_time_limit_must_be_finite(self):
        for value in (float("nan"), float("inf")):
            with self.assertRaises(EngineError):
                create_engine("alphabeta", {"time_limit": value})


if __name__ == "__main__":
    unittest.main()
