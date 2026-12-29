"""Player accounts, playing a side as an account, and rating games between players and engines."""

import json
import unittest
from http.client import HTTPConnection

from laserchess import accounts, elo, matches, saved_engines

from fixtures import small_setup
from test_leaderboard import JSON_TYPE, ServerCase

RED_WINS = {"type": "move", "piece_id": "red-mirror", "x": 3, "y": 7}  # see small_setup
ALPHA = {"type": "engine", "name": "alpha"}


class Browser:
    """Requests that send the login the server hands out, like a browser tab."""

    def __init__(self, case):
        self.case = case
        self.token = None

    def request(self, method, path, body=None, headers=JSON_TYPE):
        connection = HTTPConnection("127.0.0.1", self.case.httpd.server_address[1], timeout=15)
        headers = dict(headers)
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        self.set_cookie = response.getheader("Set-Cookie")
        result = response.status, json.loads(response.read())
        if "token" in result[1]:
            self.token = result[1]["token"]
        connection.close()
        return result

    def register(self, name, password="correct horse"):
        status, data = self.request("POST", "/account/register", {"name": name, "password": password})
        self.case.assertEqual(status, 201, data)
        return self

    def post(self, path, body=None, expected=200):
        status, data = self.request("POST", path, body or {})
        self.case.assertEqual(status, expected, data)
        return data


class AccountTests(ServerCase):
    def test_register_log_out_and_in(self):
        alice = Browser(self).register("Alice")
        self.assertIsNone(alice.set_cookie)  # a cookie would be shared by every tab
        self.assertEqual(alice.request("GET", "/account"), (200, {"account": {"name": "Alice"}}))
        alice.post("/account/logout")
        alice.token = None
        self.assertEqual(alice.request("GET", "/account")[1], {"account": None})
        # Names ignore capitals, and the account keeps the spelling it was registered with.
        alice.post("/account/login", {"name": "alice", "password": "correct horse"})
        self.assertEqual(alice.request("GET", "/account")[1], {"account": {"name": "Alice"}})

    def test_old_token_stops_working_after_logout(self):
        alice = Browser(self).register("Alice")
        alice.post("/account/logout")
        self.assertEqual(alice.request("GET", "/account")[1], {"account": None})

    def test_tabs_keep_separate_logins(self):
        first, second = Browser(self).register("Alice"), Browser(self).register("Bob")
        self.assertEqual(first.request("GET", "/account")[1], {"account": {"name": "Alice"}})
        self.assertEqual(second.request("GET", "/account")[1], {"account": {"name": "Bob"}})
        second.post("/account/logout")
        self.assertEqual(first.request("GET", "/account")[1], {"account": {"name": "Alice"}})

    def test_a_new_tab_gets_its_own_login(self):
        first = Browser(self).register("Alice")
        second = Browser(self)
        second.token = first.token  # the browser's latest login, which a new tab starts from
        second.post("/account/new-tab", expected=201)
        self.assertNotEqual(second.token, first.token)
        second.post("/account/logout")
        self.assertEqual(first.request("GET", "/account")[1], {"account": {"name": "Alice"}})
        self.assertEqual(second.request("GET", "/account")[1], {"account": None})
        self.assertEqual(second.request("POST", "/account/new-tab", {})[0], 401)

    def test_malformed_logins_are_ignored(self):
        browser = Browser(self)
        for header in ["Bearer", "Bearer nonsense", "Basic abc", "Bearer " + "x" * 500]:
            reply = browser.request("GET", "/account", headers={"Authorization": header})
            self.assertEqual(reply, (200, {"account": None}))

    def test_bad_requests(self):
        browser = Browser(self)
        browser.register("Alice")
        self.assertEqual(browser.request("POST", "/account/register", {"name": "ALICE", "password": "x" * 8})[0], 409)
        self.assertEqual(browser.request("POST", "/account/register", {"name": "Bob", "password": "short"})[0], 400)
        self.assertEqual(browser.request("POST", "/account/register", {"name": "a b", "password": "x" * 8})[0], 400)
        for name, password in [("Alice", "wrong password"), ("Nobody", "correct horse"), (None, None)]:
            self.assertEqual(browser.request("POST", "/account/login", {"name": name, "password": password})[0], 401)

    def test_other_sites_cannot_log_in(self):
        body = {"name": "Alice", "password": "correct horse"}
        plain = Browser(self).request("POST", "/account/register", body, headers={"Content-Type": "text/plain"})
        self.assertEqual(plain[0], 403)
        foreign = {**JSON_TYPE, "Origin": "http://evil.example"}
        self.assertEqual(Browser(self).request("POST", "/account/register", body, headers=foreign)[0], 403)

    def test_passwords_are_not_stored(self):
        Browser(self).register("Alice")
        stored = self.path.read_bytes()
        self.assertNotIn(b"correct horse", stored)

    def test_accounts_and_logins_survive_a_restart(self):
        alice = Browser(self).register("Alice")
        self.restart()
        self.assertEqual(alice.request("GET", "/account")[1], {"account": {"name": "Alice"}})


class PlayersCase(ServerCase):
    def setUp(self):
        super().setUp()
        saved_engines.create("alpha", "alphabeta", {"depth": 1})
        self.alice = Browser(self).register("Alice")
        self.bob = Browser(self).register("Bob")

    def game(self, browser, **controllers):
        return "/games/" + browser.post("/games", {"setup": small_setup(), "controllers": controllers}, 201)["id"]


class SeatTests(PlayersCase):
    def test_only_the_account_moves_for_its_side(self):
        path = self.game(self.alice, red={"type": "human", "account": "alice"})
        state = self.alice.request("GET", path)[1]
        self.assertEqual(state["controllers"]["red"], {"type": "human", "account": "Alice"})
        self.bob.post(f"{path}/actions", RED_WINS, expected=403)
        Browser(self).post(f"{path}/actions", RED_WINS, expected=403)
        self.bob.post(f"{path}/engine-move", {"engine": "random"}, expected=403)
        self.assertTrue(self.alice.post(f"{path}/actions", RED_WINS)["state"]["game_over"])

    def test_sides_can_only_be_taken_by_their_own_account(self):
        body = {"setup": small_setup(), "controllers": {"red": {"type": "human", "account": "Bob"}}}
        self.alice.post("/games", body, expected=403)
        Browser(self).post("/games", body, expected=403)
        path = self.game(self.alice)
        self.bob.post(f"{path}/controllers", {"controllers": {"red": {"type": "human", "account": "Bob"}}})
        self.alice.post(f"{path}/controllers", {"controllers": {"red": {"type": "human"}}}, expected=403)
        self.bob.post(f"{path}/controllers", {"controllers": {"red": {"type": "human"}}})

    def test_only_seated_players_undo(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"}, blue={"type": "human"})
        self.alice.post(f"{path}/actions", {"type": "rotate", "piece_id": "red-mirror", "direction": "cw"})
        self.bob.post(f"{path}/undo", expected=403)
        self.alice.post(f"{path}/undo")


class RatedGameTests(PlayersCase):
    def stats(self):
        data = super().stats()
        return {row["name"]: row for row in data["engines"]}, data

    def test_player_beating_an_engine_is_rated(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"}, blue=ALPHA)
        self.assertTrue(self.alice.request("GET", path)[1]["rated"])
        state = self.alice.post(f"{path}/actions", RED_WINS)["state"]
        self.assertEqual(state["match_outcome"], {"reason": "royal-captured", "winner": "red"})
        rows, data = self.stats()
        self.assertEqual((rows["Alice"]["wins"], rows["Alice"]["account"]), (1, "Alice"))
        self.assertEqual(rows["alpha"]["losses"], 1)
        self.assertGreater(rows["Alice"]["rating"], rows["alpha"]["rating"])
        self.assertIsNone(rows["Alice"]["seconds_per_move"])  # people are not timed
        self.assertEqual(data["recent"][0]["engines"][0]["label"], "Alice")

    def test_engine_beating_a_player_is_rated(self):
        path = self.game(self.alice, red=ALPHA, blue={"type": "human", "account": "Alice"})
        self.assertTrue(self.alice.post(f"{path}/engine-move")["state"]["game_over"])
        rows, _ = self.stats()
        self.assertEqual((rows["alpha"]["wins"], rows["Alice"]["losses"]), (1, 1))

    def test_two_players_are_rated(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"})
        self.bob.post(f"{path}/controllers", {"controllers": {"blue": {"type": "human", "account": "Bob"}}})
        self.alice.post(f"{path}/actions", RED_WINS)
        rows, _ = self.stats()
        self.assertEqual((rows["Alice"]["wins"], rows["Bob"]["losses"]), (1, 1))

    def test_one_person_in_two_tabs_as_two_accounts_is_rated(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"})
        self.bob.post(f"{path}/controllers", {"controllers": {"blue": {"type": "human", "account": "Bob"}}})
        self.alice.post(f"{path}/actions", {"type": "rotate", "piece_id": "red-mirror", "direction": "cw"})
        self.alice.post(f"{path}/actions", {"type": "rotate", "piece_id": "blue-mirror", "direction": "cw"}, 403)
        self.bob.post(f"{path}/actions", {"type": "rotate", "piece_id": "blue-mirror", "direction": "cw"})
        self.assertTrue(self.alice.request("GET", path)[1]["rated"])

    def test_rating_stakes_are_shown_while_a_rated_game_is_on(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"}, blue=ALPHA)
        stakes = self.alice.request("GET", path)[1]["rating_stakes"]
        self.assertEqual(stakes["red"], {"rating": 1500, "rated_games": 0, "provisional": True,
                                         "win": 20, "draw": 0, "loss": -20})
        self.assertEqual(stakes["blue"]["win"], 20)
        state = self.alice.post(f"{path}/actions", RED_WINS)["state"]
        self.assertIsNone(state["rating_stakes"])  # over
        # The result moved the ratings exactly as the stakes said.
        rows, _ = self.stats()
        self.assertEqual((rows["Alice"]["rating"], rows["alpha"]["rating"]), (1520, 1480))
        # A rematch starts from the new ratings: the stronger side now has less to win.
        rematch = self.game(self.alice, red={"type": "human", "account": "Alice"}, blue=ALPHA)
        stakes = self.alice.request("GET", rematch)[1]["rating_stakes"]
        self.assertEqual(stakes["red"]["rating"], 1520)
        self.assertAlmostEqual(stakes["red"]["win"], round(40 * (1 - elo.expected(1520, 1480)), 1))
        self.assertLess(stakes["red"]["win"], -stakes["red"]["loss"])
        self.assertLess(stakes["red"]["draw"], 0)
        self.assertGreater(stakes["blue"]["draw"], 0)

    def test_no_stakes_in_unrated_games(self):
        path = self.game(self.alice, red={"type": "human"}, blue=ALPHA)
        self.assertIsNone(self.alice.request("GET", path)[1]["rating_stakes"])
        mirror = self.game(self.alice, red=ALPHA, blue=ALPHA)
        self.assertIsNone(self.alice.request("GET", mirror)[1]["rating_stakes"])

    def test_unrated_games(self):
        cases = {
            "anonymous player": dict(red={"type": "human"}, blue=ALPHA),
            "one account on both sides": dict(red={"type": "human", "account": "Alice"},
                                              blue={"type": "human", "account": "Alice"}),
        }
        for label, controllers in cases.items():
            with self.subTest(label):
                path = self.game(self.alice, **controllers)
                self.assertFalse(self.alice.request("GET", path)[1]["rated"])
                self.alice.post(f"{path}/actions", RED_WINS)
        self.assertEqual(self.stats()[1]["totals"]["matches"], 0)

    def test_a_hint_for_the_player_on_move_makes_it_unrated(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"}, blue=ALPHA)
        self.bob.post(f"{path}/engine-move", {"name": "alpha", "apply": False})  # someone else's hint
        self.assertTrue(self.alice.request("GET", path)[1]["rated"])
        self.alice.post(f"{path}/engine-move", {"name": "alpha", "apply": False})
        self.assertFalse(self.alice.request("GET", path)[1]["rated"])
        self.alice.post(f"{path}/actions", RED_WINS)
        self.assertEqual(self.stats()[1]["totals"]["matches"], 0)

    def test_changing_a_player_along_the_way_makes_it_unrated(self):
        path = self.game(self.alice, red={"type": "human", "account": "Alice"}, blue={"type": "human", "account": "Alice"})
        self.alice.post(f"{path}/controllers", {"controllers": {"blue": {"type": "human"}}})
        self.bob.post(f"{path}/controllers", {"controllers": {"blue": {"type": "human", "account": "Bob"}}})
        self.assertTrue(self.alice.request("GET", path)[1]["rated"])  # no move yet, so this still counts
        self.alice.post(f"{path}/actions", {"type": "rotate", "piece_id": "red-mirror", "direction": "cw"})
        self.bob.post(f"{path}/controllers", {"controllers": {"blue": ALPHA}})
        self.assertFalse(self.alice.request("GET", path)[1]["rated"])

    def test_results_for_accounts_cannot_be_submitted(self):
        version = matches.participant(saved_engines.build(saved_engines.get("alpha")))["version"]
        body = {"engines": [{"account": "Alice"}, {"engine": "alphabeta", "options": {"depth": 1}, "version": version}],
                "winner": 0, "reason": "royal-captured", "turns": 1}
        status, data = self.request("POST", "/matches", body)
        self.assertEqual(status, 400, data)
        self.assertIn("accounts", data["error"])

    def test_account_ids_never_look_like_engine_ids(self):
        self.assertEqual(accounts.participant_id("Alice"), "account:alice")


if __name__ == "__main__":
    unittest.main()
