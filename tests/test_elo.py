"""Elo ratings: the rules, and keeping them as matches are recorded, deleted and replayed."""

import random
import sqlite3
import unittest

from laserchess import elo, saved_engines, server
from laserchess.game_store import GameStore

from test_leaderboard import ServerCase, saved_match


def stored(first, second, winner, played, identifier):
    return {"engines": [{"id": first}, {"id": second}], "winner": winner, "played": played, "id": identifier}


class RuleTests(unittest.TestCase):
    def test_win_draw_and_loss_between_equals(self):
        self.assertEqual(elo.updates(stored("a", "b", 0, 0, "m"), {}),
                         {"a": {"rating": 1520, "games": 1}, "b": {"rating": 1480, "games": 1}})
        self.assertEqual(elo.updates(stored("a", "b", None, 0, "m"), {}),
                         {"a": {"rating": 1500, "games": 1}, "b": {"rating": 1500, "games": 1}})

    def test_an_upset_moves_ratings_more(self):
        current = {"a": {"rating": 1700, "games": 30}, "b": {"rating": 1500, "games": 30}}
        expected_win = elo.updates(stored("a", "b", 0, 0, "m"), current)["a"]["rating"] - 1700
        upset = 1700 - elo.updates(stored("a", "b", 1, 0, "m"), current)["a"]["rating"]
        self.assertAlmostEqual(expected_win, 20 * (1 - 1 / (1 + 10 ** (-200 / 400))))
        self.assertGreater(upset, 3 * expected_win)

    def test_each_side_uses_its_own_k(self):
        current = {"old": {"rating": 1500, "games": elo.NEW_GAMES}}
        change = elo.updates(stored("old", "new", 0, 0, "m"), current)
        self.assertEqual((change["old"]["rating"], change["new"]["rating"]), (1510, 1480))

    def test_self_play_is_not_rated(self):
        self.assertEqual(elo.updates(stored("a", "a", 0, 0, "m"), {}), {})

    def test_replay_order_is_by_time_then_id(self):
        played = [stored("a", "b", n % 2, when, f"id-{n:02}") for n, when in enumerate([5, 5, 5, 1, 9, 5, 1] * 3)]
        first = elo.replay(played)
        for seed in range(20):
            shuffled = played[:]
            random.Random(seed).shuffle(shuffled)
            self.assertEqual(elo.replay(shuffled), first)


class StoredRatingTests(ServerCase):
    def setUp(self):
        super().setUp()
        saved_engines.create("first", "random")
        saved_engines.create("second", "greedy")

    def ratings(self):
        return {row["name"]: row["rating"] for row in self.stats()["engines"]}

    def submit(self, **fields):
        status, reply = self.request("POST", "/matches", saved_match(**fields))
        self.assertEqual(status, 201, reply)

    def test_each_match_updates_the_ratings(self):
        self.submit(winner=0)
        self.assertEqual(self.ratings(), {"first": 1520, "second": 1480})
        self.submit(winner=0)
        self.assertEqual(self.ratings()["first"], round(1520 + 40 * (1 - elo.expected(1520, 1480)), 1))
        self.request("POST", "/matches", saved_match(winner=1, id="same"))
        before = self.ratings()
        self.request("POST", "/matches", saved_match(winner=1, id="same"))  # already recorded: no effect
        self.assertEqual(self.ratings(), before)

    def test_deleting_keeps_ratings_until_they_are_recomputed(self):
        self.submit(winner=0, run="keep", played_at=1)
        self.submit(winner=0, run="drop", played_at=2)
        before = self.ratings()
        self.request("DELETE", "/matches", {"run": "drop"})
        self.assertEqual(self.ratings(), before)
        status, reply = self.request("POST", "/ratings/recompute", {})
        self.assertEqual((status, reply), (200, {"matches": 1, "rated": 2}))
        self.assertEqual(self.ratings(), {"first": 1520, "second": 1480})

    def test_recompute_replays_by_date_not_arrival(self):
        self.submit(winner=1, played_at=200)
        self.submit(winner=0, played_at=100)  # arrives later, but was played earlier
        arrival = self.ratings()
        self.request("POST", "/ratings/recompute", {})
        self.assertNotEqual(self.ratings(), arrival)
        by_date = self.ratings()
        self.request("POST", "/ratings/recompute", {})
        self.assertEqual(self.ratings(), by_date)

    def test_matches_at_the_same_moment_replay_identically(self):
        results = [(f"m{n}", n % 3 % 2 if n % 3 != 2 else None) for n in range(12)]
        outcomes = []
        for seed in range(3):
            self.request("DELETE", "/matches", {"engine": self.stats()["engines"][0]["id"]})
            order = results[:]
            random.Random(seed).shuffle(order)
            for identifier, winner in order:
                self.submit(winner=winner, played_at=1000, id=identifier)
            self.request("POST", "/ratings/recompute", {})
            outcomes.append(self.ratings())
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0], outcomes[2])

    def test_other_sites_cannot_recompute(self):
        self.assertEqual(self.request("POST", "/ratings/recompute", {}, headers={"Content-Type": "text/plain"})[0], 403)

    def test_ratings_survive_a_restart(self):
        self.submit(winner=0)
        self.restart()
        self.assertEqual(self.ratings(), {"first": 1520, "second": 1480})

    def test_older_database_gets_ratings_from_its_matches(self):
        self.submit(winner=0, played_at=1)
        self.submit(winner=None, played_at=2)
        expected = self.ratings()
        server.STORE.close()
        database = sqlite3.connect(str(self.path))
        database.execute("DROP TABLE ratings")
        database.commit()
        database.close()
        server.STORE = GameStore(self.path)
        self.assertEqual(self.ratings(), expected)


if __name__ == "__main__":
    unittest.main()
