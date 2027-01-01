"""Standard-library HTTP interface for the Laser Chess engine."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import mimetypes
import time
from copy import deepcopy
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, RLock, Thread
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import accounts, elo, leaderboard, matches, runs, saved_boards, saved_engines, saved_parts
from .accounts import AccountError, LoginFailed, account_key
from .engine import Game, GameError, default_setup
from .engines import Engine, EngineError, create_engine, list_engines, list_evaluators
from .engines.base import EngineTimeout, move_timeout
from .game_store import DEFAULT_PATH, MEMORY, GameStore, StoreError
from .match_client import QUEUE_NAME
from .setup_check import check_setup
from .setups import DEFAULT_SETUP, PIECE_TYPES, SETUPS, get_setup, list_setups

LOG = logging.getLogger("laserchess.server")
GAMES: dict[str, "GameSession"] = {}  # the games in use; STORE has all of them
GAMES_LOCK = RLock()
STORE = GameStore()  # in memory until serve() opens the file
QUEUE: Path | None = None  # where tournaments leave results while no server is running
SERVER_URL: str | None = None  # this server's address, for the tournaments and experiments it starts
QUEUE_LOCK = Lock()
STATS_LOCK = Lock()
STATS_CACHE: dict[tuple, dict[str, Any]] = {}
STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_DELAY_MS = 700
MAX_DELAY_MS = 60_000
MAX_BOARD_NAME = 100


class WriteRefused(Exception):
    """A request to change saved files that may not come from this app's own page."""


class NotAllowed(GameError):
    """The request is for a side that belongs to another player's account."""


def same_account(name: str | None, account: dict[str, str] | None) -> bool:
    return bool(name and account and account_key(name) == account_key(account["name"]))


def submit_match(body: Any) -> tuple[str, bool]:
    """The one way results get onto the leaderboard (games on this server also save theirs with it)."""
    match = matches.normalise_match(body)
    return match["id"], STORE.record_match(match)


def collect_queued_matches() -> None:
    """Add the results that tournaments saved while no server could be reached."""
    if QUEUE is None:
        return
    with QUEUE_LOCK:
        try:
            for path in sorted(QUEUE.glob("*.json")):
                try:
                    submit_match(json.loads(path.read_bytes()))
                except (GameError, ValueError, RecursionError) as error:
                    LOG.warning("Queued match %s is not valid: %s", path, error)
                    path.replace(path.with_suffix(".rejected"))
                    continue
                path.unlink(missing_ok=True)
        except (OSError, StoreError) as error:
            LOG.warning("Queued matches could not all be added: %s", error)


def match_stats(query: dict[str, list[str]]) -> dict[str, Any]:
    """The leaderboard for the filters in a query string."""
    collect_queued_matches()
    wanted = {key: query.get(key, [None])[0] for key in ("board", "source", "run")}
    with STATS_LOCK:
        version = f"{STORE.matches_version()}-{saved_engines.version()}-{STORE.accounts_version()}"
        if query.get("since") == [version]:
            return {"unchanged": True, "version": version, "now": time.time()}
        key = (version, *wanted.values())
        if key not in STATS_CACHE:
            if len(STATS_CACHE) >= 32 or any(cached[0] != version for cached in STATS_CACHE):
                STATS_CACHE.clear()
            known = matches.catalogue(saved_engines.list_saved(), STORE.accounts())
            names = {entry["id"]: entry["name"] for entry in known["engines"]}
            played, engines = STORE.load_matches()
            # Only saved engines and accounts are ranked. Other matches stay stored, and count again if their engine is saved.
            played = [match for match in played if all(side["id"] in names for side in match["engines"])]
            board = leaderboard.compute(played, engines, known["engines"], **wanted, elo_ratings=STORE.load_ratings())
            for row in board["engines"]:
                row["name"] = names[row["id"]]
            STATS_CACHE[key] = {
                **board,
                "defaults": known["defaults"],
                "evaluator_defaults": known["evaluator_defaults"],
            }
        return {**STATS_CACHE[key], "version": version, "now": time.time()}


def delete_matches(body: dict[str, Any]) -> int:
    selected = [key for key in ("id", "run", "engine") if key in body]
    if len(selected) != 1 or not isinstance(body[selected[0]], str):
        raise GameError("Send exactly one of id, run or engine.")
    key, value = selected[0], body[selected[0]]
    played, _ = STORE.load_matches()
    doomed = [
        match["id"]
        for match in played
        if (any(side["id"] == value for side in match["engines"]) if key == "engine" else match[key] == value)
    ]
    return STORE.delete_matches(doomed) if doomed else 0


def board_label(board: Any) -> str:
    """A game's board name. Games on saved boards used to be stored with the whole board instead."""
    return board["name"] if isinstance(board, dict) else board


def position_digest(game: Game) -> str:
    """Identifies a position, to verify that a restored game matches the one saved."""
    pieces = [piece.as_dict() for piece in game.pieces.values()]
    position = [pieces, game.current_player, game.turn, game.winner, game.game_over]
    return hashlib.sha256(json.dumps(position).encode()).hexdigest()[:16]


class GameChanged(Exception):
    """A request was based on a state of the game that is no longer current."""


@dataclass
class GameSession:
    """A game plus who controls each side.

    ``controllers`` maps every player to ``{"type": "human"}`` (plus ``account``
    when a logged-in player sits there, and only they may then move for it) or
    ``{"type": "engine", "engine": type, "options": {...}}``, plus ``name`` when
    it is a saved engine (the settings are copied, so the game keeps them even if
    that engine is deleted). Engine instances
    are kept so stateful engines (e.g. seeded RNGs) persist between turns.

    Two counters track changes. ``revision`` changes with anything that makes a
    pending action or engine search stale (an action, undo, pause or controller
    change). ``version`` changes with anything a client should redraw, which
    also includes the playback speed.
    """

    game: Game
    controllers: dict[str, dict[str, Any]]
    engines: dict[str, Engine] = field(default_factory=dict)
    paused: bool = False
    delay_ms: int = DEFAULT_DELAY_MS
    revision: int = 0
    version: int = 0
    board: str = "Custom board"
    created: float = field(default_factory=time.time)
    # The leaderboard match this game is producing. Only a game played from start
    # to end by the same two engines or accounts, without undo or hints, counts.
    match: dict[str, Any] = field(default_factory=lambda: {"eligible": True, "sides": {}, "outcome": None})
    #: ``{"player", "message"}`` while an engine that failed to move is waiting for the user.
    engine_error: dict[str, str] | None = None
    forfeit: str | None = None  # the player whose engine error ended the game

    def __post_init__(self) -> None:
        self.initial = self.game.copy()
        self.saved_moves = 0  # how many of ``played`` the store already has
        self.played: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        # An engine keeps search state on the instance, so it runs one search at a time.
        self.engine_locks = {player: Lock() for player in self.game.players}

    def state(self) -> dict[str, Any]:
        return {
            **self.game.as_dict(),
            "controllers": deepcopy(self.controllers),
            "paused": self.paused,
            "delay_ms": self.delay_ms,
            "revision": self.revision,
            "version": self.version,
            "match_outcome": self.match["outcome"],
            "rated": self.rated(),
            "rating_stakes": self.rating_stakes(),
            "engine_error": self.engine_error,
        }

    def rating_stakes(self) -> dict[str, dict[str, Any]] | None:
        """For a rated game under way: each side's rating now, and how it would change on each result.

        Uses the same rules as when the result is recorded (see ``elo``), with
        the ratings as they are now; other games finishing first can shift them.
        """
        if self.game.game_over or not self.rated():
            return None
        line_up = self.line_up()
        if line_up is None:
            return None
        players = self.game.players
        ids = [
            accounts.participant_id(who["account"]) if "account" in who
            else matches.engine_id(who["engine"], who["options"], who["version"])
            for who in (line_up[player] for player in players)
        ]
        if ids[0] == ids[1]:
            return None  # an engine against itself is not rated
        try:
            current = STORE.ratings_of(ids)
        except StoreError:
            return None
        stakes = {}
        for seat, player in enumerate(players):
            before = current.get(ids[seat], {"rating": elo.BASE_RATING, "games": 0})
            changes = {}
            for result, winner in (("win", seat), ("draw", None), ("loss", 1 - seat)):
                after = elo.updates({"engines": [{"id": ids[0]}, {"id": ids[1]}], "winner": winner}, current)
                changes[result] = round(after[ids[seat]]["rating"] - before["rating"], 1)
            stakes[player] = {"rating": round(before["rating"], 1), "rated_games": int(before["games"]),
                              "provisional": before["games"] < elo.NEW_GAMES, **changes}
        return stakes

    def rateable(self) -> bool:
        """Whether the sides are ones the leaderboard rates: two engines or logged-in players."""
        controllers = [self.controllers[player] for player in self.game.players]
        if len(controllers) != 2:
            return False
        if not all(c["type"] == "engine" or c.get("account") for c in controllers):
            return False
        names = [account_key(c["account"]) for c in controllers if c["type"] == "human"]
        return len(set(names)) == len(names)  # one account on both sides proves nothing

    def rated(self) -> bool:
        """Whether this game will still count on the leaderboard if it is played to the end."""
        return self.match["eligible"] and self.rateable()

    def mark_assisted(self) -> None:
        """An engine helped a player (a hint), so the result says nothing about the player."""
        if self.match["eligible"]:
            self.match["eligible"] = False
            self._changed(stale=False)

    def view(self) -> dict[str, Any]:
        """Everything the web page draws, taken at one moment."""
        game = self.game
        engine_turn = self.controllers[game.current_player]["type"] == "engine"
        return {
            "state": self.state(),
            "actions": [] if engine_turn else game.legal_actions(),
            "history": self.history,
        }

    def check_revision(self, body: dict[str, Any]) -> None:
        if "revision" in body and body["revision"] != self.revision:
            raise GameChanged("The game has changed since this request was prepared.")

    def _changed(self, stale: bool = True, finished: dict[str, Any] | None = None) -> None:
        """Every change ends here, so this is where games are saved."""
        self.version += 1
        if stale:
            self.revision += 1
        try:
            self.save(finished)
        except StoreError:
            # Forget the unsaved change: the next request reloads what was saved.
            GAMES.pop(self.game.id, None)
            raise

    def save(self, finished: dict[str, Any] | None = None) -> None:
        game = self.game
        document = {
            # A state document is also a valid setup, with every default and piece id filled in.
            "setup": {**self.initial.as_dict(), "first_player": self.initial.current_player},
            "controllers": self.controllers,
            "paused": self.paused,
            "delay_ms": self.delay_ms,
            "revision": self.revision,
            "version": self.version,
            "board": self.board,
            "created": self.created,
            "position": position_digest(game),
            "match": self.match,
            "engine_error": self.engine_error,
            "forfeit": self.forfeit,
        }
        summary = {
            "board": self.board,
            "created": self.created,
            "width": game.width,
            "height": game.height,
            "players": game.players,
            "controllers": {
                player: {key: value for key, value in controller.items() if key != "options"}
                for player, controller in self.controllers.items()
            },
            "turn": game.turn,
            "current_player": game.current_player,
            "game_over": game.game_over,
            "winner": game.winner,
            "paused": self.paused,
            # Enough for a thumbnail: where each player's pieces are.
            "pieces": [[piece.x, piece.y, game.players.index(piece.owner)] for piece in game.pieces.values()],
        }
        new_moves = [
            {"action": action, "engine": entry["engine"], "stats": entry["stats"]}
            for action, entry in zip(self.played[self.saved_moves:], self.history[self.saved_moves:])
        ]
        STORE.save(game.id, time.time(), summary, document, new_moves, self.saved_moves, finished)
        self.saved_moves = len(self.played)

    @classmethod
    def restore(cls, game_id: str, document: dict[str, Any], moves: list[dict[str, Any]]) -> "GameSession":
        """Rebuild a saved game exactly, by replaying its moves."""
        game = Game(document["setup"])
        game.id = game_id
        controllers = document["controllers"]
        engines: dict[str, Engine] = {}
        for player, controller in controllers.items():
            if controller["type"] != "engine":
                continue
            try:
                engine = create_engine(controller["engine"], controller["options"])
                if not engine.supports(game):
                    raise EngineError("it does not support this board")
                engine.label = controller.get("name")
                engines[player] = engine
            except Exception as error:
                # The game can still be opened, and the side given to someone else.
                LOG.warning("Game %s: engine for %s is unavailable: %s", game_id, player, error)
        session = cls(
            game,
            controllers,
            engines,
            paused=document["paused"],
            delay_ms=document["delay_ms"],
            revision=document["revision"],
            version=document["version"],
            board=board_label(document["board"]),
            created=document["created"],
            # Games from before matches were recorded only count if they had not started.
            match=document.get("match") or {"eligible": not moves, "sides": {}, "outcome": None},
        )
        cut_short = False
        for move in moves:
            if session.game.end_reason == "insufficient-material":
                # It was played on before the rules called this a draw. Open it as the draw it now is.
                LOG.warning("Game %s is now a draw by insufficient material after %d moves", game_id, session.game.turn)
                cut_short = True
                session.match["eligible"] = False
                break
            session._record(move["action"], move["engine"], move["stats"])
        if cut_short:
            session.saved_moves = len(moves)  # the moves after the draw stay stored
            if position_digest(session.game) != document["position"]:
                session.revision += 1
                session.version += 1
                session.save()  # so that the list of games shows it as finished
            return session
        if document.get("forfeit"):
            session.game.forfeit(document["forfeit"])
            session.forfeit = document["forfeit"]
        session.engine_error = document.get("engine_error")
        if position_digest(session.game) != document["position"]:
            raise StoreError("Replaying the saved moves gives a different position; the rules may have changed.")
        session.saved_moves = len(moves)
        return session

    def play(
        self,
        action: dict[str, Any],
        engine: str | None = None,
        stats: Any = None,
        line_up: dict[str, dict[str, Any]] | None = None,
        seconds: float = 0.0,
    ) -> dict[str, Any]:
        """Apply an action and save it.

        ``line_up`` is given when a configured engine chose the action and
        engines control both sides; it says which engine is playing each.
        """
        mover = self.game.current_player
        result = self._record(action, engine, stats)
        finished = self._update_match(mover, line_up, seconds, stats)
        self._changed(finished=finished)
        result["state"] = self.state()
        return result

    def _update_match(
        self, mover: str, line_up: dict[str, dict[str, Any]] | None, seconds: float, stats: Any
    ) -> dict[str, Any] | None:
        """Follow the engine match in this game, and return it when this move ends it."""
        match = self.match
        if not match["eligible"]:
            return None
        sides = match["sides"]
        if line_up is None or (sides and any(sides[name]["who"] != line_up[name] for name in sides)):
            match["eligible"] = False  # a human moved, or an engine was changed along the way
            return None
        if not sides:
            for name, who in line_up.items():
                sides[name] = {"who": who, "performance": matches.empty_performance()}
        if "account" not in sides[mover]["who"]:
            matches.add_move(sides[mover]["performance"], seconds, stats)

        game = self.game
        if game.game_over:
            reason = game.end_reason
        elif not game.actions_for(game.current_player):
            reason = "no-actions"  # nobody can move on, so engines would be stuck here
        else:
            return None
        if reason == "no-actions":
            self.paused = True
        return self._finish_match(reason)

    def _finish_match(self, reason: str) -> dict[str, Any] | None:
        """The report of the engine match in this game, which ends here."""
        match, game = self.match, self.game
        sides = match["sides"]
        match["eligible"] = False  # one match per game
        order = sorted(game.players, key=lambda name: name != self.initial.current_player)
        try:
            report = matches.build_match(
                [{**sides[name]["who"], "performance": sides[name]["performance"]} for name in order],
                order.index(game.winner) if game.winner else None,
                reason,
                game.turn,
                {**self.initial.as_dict(), "first_player": self.initial.current_player},
                "web",
                id=f"game:{game.id}",
                game_id=game.id,
            )
            report["board"]["name"] = self.board
            finished = matches.normalise_match(report, allow_accounts=True)
        except GameError as error:
            LOG.warning("Game %s is not recorded as a match: %s", game.id, error)
            return None
        match["outcome"] = {"reason": reason, "winner": game.winner}
        return finished

    def line_up(self) -> dict[str, dict[str, Any]] | None:
        """Who is playing each side, if working engines or logged-in players control the game."""
        players = self.game.players
        if not self.rateable():
            return None
        line_up = {}
        for player in players:
            controller = self.controllers[player]
            if controller["type"] == "human":
                line_up[player] = {"account": controller["account"]}
                continue
            engine = self.engines.get(player)
            if engine is None:
                return None
            try:
                line_up[player] = matches.participant(engine)
            except Exception:
                LOG.exception("Cannot identify the engines, so this game will not count as a match")
                return None
            if engine.label:
                line_up[player]["label"] = engine.label
        return line_up

    def fail_engine(self, player: str, message: str) -> None:
        """Pause on an engine that did not move, until the user retries or ends the game."""
        self.engine_error = {"player": player, "message": message}
        self.paused = True
        # A fresh instance: the failed one may be stuck, or still busy in an abandoned search.
        controller = self.controllers[player]
        self.engines.pop(player, None)
        self.engine_locks[player] = Lock()
        try:
            engine = create_engine(controller["engine"], controller["options"])
            if engine.supports(self.game):
                engine.label = controller.get("name")
                self.engines[player] = engine
        except Exception as error:
            LOG.warning("Game %s: engine for %s is unavailable: %s", self.game.id, player, error)
        self._changed()

    def forfeit_engine(self) -> None:
        """End the game as lost by the engine that failed."""
        if self.engine_error is None or self.game.game_over:
            raise GameError("There is no engine error to end this game with.")
        player = self.engine_error["player"]
        finished = None
        match, players = self.match, self.game.players
        if match["eligible"] and self.rateable():
            sides = match["sides"]
            # An engine that cannot be created any more is known from its earlier moves.
            line_up = self.line_up() or {name: sides[name]["who"] for name in sides}
            if set(line_up) == set(players) and all(sides[name]["who"] == line_up[name] for name in sides):
                for name in players:
                    sides.setdefault(name, {"who": line_up[name], "performance": matches.empty_performance()})
                self.game.forfeit(player)
                finished = self._finish_match("engine-error")
        if not self.game.game_over:
            self.game.forfeit(player)
        self.forfeit = player
        self.engine_error = None
        self._changed(finished=finished)

    def _record(self, action: dict[str, Any], engine: str | None, stats: Any) -> dict[str, Any]:
        result = self.game.apply_action(action)
        self.engine_error = None
        resolution = result["resolution"]
        # Keep only what defines the action, as a request body can carry anything else.
        fields = {"move": ("x", "y"), "rotate": ("direction",), "swap": ("target_id",)}[resolution["type"]]
        self.played.append({key: action[key] for key in ("type", "piece_id", *fields)})
        self.history.append(
            {
                "turn": self.game.turn,
                "player": resolution["player"],
                "engine": engine,
                "stats": stats,
                "type": action["type"],
                "direction": action.get("direction"),
                "before": resolution["before"],
                "to": {"x": resolution.get("x"), "y": resolution.get("y")},
                "destroyed": [piece for laser in resolution["lasers"] for piece in laser["removed"]],
                "tiles": resolution.get("tiles", []),
                "game_over": self.game.game_over,
                "winner": self.game.winner,
            }
        )
        return result

    def undo(self, count: Any = None) -> int:
        """Take back ``count`` actions and return how many that was.

        By default this goes back to the latest turn of a human-controlled side,
        so undo against an engine also takes back the engine's reply. If that
        leaves an engine to move, play pauses so the move is not simply replayed.
        """
        if not self.played:
            raise GameError("There is no move to undo.")
        if count is None:
            count = next(
                (
                    back
                    for back, entry in enumerate(reversed(self.history), start=1)
                    if self.controllers[entry["player"]]["type"] == "human"
                ),
                1,
            )
        elif type(count) is not int or not 1 <= count <= len(self.played):
            raise GameError(f"count must be an integer from 1 to {len(self.played)}.")

        # Replaying is exact and avoids keeping a copy of the board for every turn.
        remaining = self.played[:-count]
        game = self.initial.copy()
        for action in remaining[:-1]:
            game.make_move(action)
        if remaining:
            game.apply_action(remaining[-1])  # also restores the detailed last_action
        self.game = game
        self.engine_error = self.forfeit = None
        self.played = remaining
        self.history = self.history[:-count]
        self.saved_moves = min(self.saved_moves, len(self.played))
        self.match["eligible"] = False  # replaying until an engine wins would skew the leaderboard
        if self.controllers[game.current_player]["type"] == "engine":
            self.paused = True
        self._changed()
        return count

    def set_controllers(self, raw_controllers: Any, account: dict[str, str] | None = None) -> None:
        """Change who plays some sides; unlisted sides and unchanged engines are left alone.

        ``account`` is who asks: a side held by an account can only be given up by that account.
        """
        if not isinstance(raw_controllers, dict) or not raw_controllers:
            raise GameError("controllers must be a non-empty object mapping player names to controllers.")
        controllers, engines = resolve_controllers(self.game, raw_controllers, account)
        changed = [
            player
            for player in controllers
            # An engine that could not be restored counts as changed, so it can be replaced.
            if controllers[player] != self.controllers[player] or (player in engines and player not in self.engines)
        ]
        for player in changed:
            holder = self.controllers[player].get("account")
            if holder and not same_account(holder, account):
                raise NotAllowed(f"{player} is played by {holder}; only they can hand it over.")
        if changed and self.match["sides"]:
            self.match["eligible"] = False  # someone else plays on from here
        if self.engine_error and self.engine_error["player"] in changed:
            self.engine_error = None
        for player in changed:
            self.controllers[player] = controllers[player]
            self.engines.pop(player, None)
            self.engine_locks[player] = Lock()
            if player in engines:
                self.engines[player] = engines[player]
        if changed:
            self._changed()

    def set_playback(self, body: dict[str, Any]) -> None:
        paused = body.get("paused", self.paused)
        delay_ms = body.get("delay_ms", self.delay_ms)
        if type(paused) is not bool:
            raise GameError("paused must be a boolean.")
        if type(delay_ms) is not int or not 0 <= delay_ms <= MAX_DELAY_MS:
            raise GameError(f"delay_ms must be an integer from 0 to {MAX_DELAY_MS}.")
        pause_changed = paused != self.paused
        if pause_changed or delay_ms != self.delay_ms:
            self.paused, self.delay_ms = paused, delay_ms
            if not paused:
                self.engine_error = None  # try again
            # A new speed must not throw away a search that is under way.
            self._changed(stale=pause_changed)


def create_session(game: Game, raw_controllers: Any, account: dict[str, str] | None = None) -> GameSession:
    """Validate a ``controllers`` request value; unspecified players are human."""
    if raw_controllers is None:
        raw_controllers = {}
    if not isinstance(raw_controllers, dict):
        raise GameError("controllers must be an object mapping player names to controllers.")
    controllers, engines = resolve_controllers(game, raw_controllers, account)
    everyone = {player: controllers.get(player, {"type": "human"}) for player in game.players}
    return GameSession(game, everyone, engines)


def resolve_controllers(
    game: Game, raw_controllers: dict[str, Any], account: dict[str, str] | None = None
) -> tuple[dict[str, dict[str, Any]], dict[str, Engine]]:
    """Validate the listed controllers and create their engines.

    A human side may name an ``account``, but only the account of ``account``, the one asking.
    """
    unknown = set(raw_controllers) - set(game.players)
    if unknown:
        raise GameError(f"controllers names unknown player(s): {', '.join(sorted(map(str, unknown)))}.")
    controllers: dict[str, dict[str, Any]] = {}
    engines: dict[str, Engine] = {}
    for player, spec in raw_controllers.items():
        if not isinstance(spec, dict) or spec.get("type") not in ("human", "engine"):
            raise GameError(f"Controller for {player!r} must have type 'human' or 'engine'.")
        if spec["type"] == "human":
            controllers[player] = {"type": "human"}
            if spec.get("account") is not None:
                if account is None:
                    raise NotAllowed("Log in to play a side as your account.")
                if not isinstance(spec["account"], str) or not same_account(spec["account"], account):
                    raise NotAllowed("You can only put your own account on a side.")
                controllers[player]["account"] = account["name"]
            continue
        engine = requested_engine(spec)
        if not engine.supports(game):
            raise EngineError(f"Engine {engine.label or engine.name!r} does not support this game setup.")
        engines[player] = engine
        controllers[player] = {"type": "engine", "engine": engine.name, "options": dict(engine.options)}
        if engine.label:
            controllers[player]["name"] = engine.label
    return controllers, engines


def select_in_time(engine: Engine, game: Game, seconds: float) -> dict[str, Any]:
    """``engine.select(game)``, giving up after ``seconds``.

    A thread cannot be stopped, so a search that is given up on runs on unused.
    """
    outcome: list[tuple[bool, Any]] = []

    def search() -> None:
        try:
            outcome.append((True, engine.select(game)))
        except BaseException as error:  # raised again in the waiting thread
            outcome.append((False, error))

    thread = Thread(target=search, daemon=True)
    thread.start()
    thread.join(seconds)
    if not outcome:
        raise EngineTimeout(f"no answer within {seconds:g} s")
    succeeded, result = outcome[0]
    if not succeeded:
        raise result
    return result


def requested_engine(spec: dict[str, Any]) -> Engine:
    """The engine a request asks for: a saved one by ``name``, or a type with ``options``."""
    if "name" not in spec:
        return create_engine(spec.get("engine"), spec.get("options"))
    if "engine" in spec or "options" in spec:
        raise EngineError("Send either name, or engine and options, not both.")
    return saved_engines.build(saved_engines.get(spec["name"]))


def check_seat(session: GameSession, player: str, account: dict[str, str] | None) -> None:
    """Refuse to move for a side that another account holds."""
    holder = session.controllers[player].get("account")
    if holder and not same_account(holder, account):
        raise NotAllowed(f"It is {holder}'s turn; log in as {holder} to move.")


def find_session(game_id: str) -> GameSession | None:
    """The game with this id, loading it from the store if needed. Call with GAMES_LOCK held."""
    session = GAMES.get(game_id)
    if session is not None:
        return session
    stored = STORE.load(game_id)
    if stored is None:
        return None
    try:
        session = GameSession.restore(game_id, *stored)
    except Exception as error:
        LOG.warning("Saved game %s cannot be restored: %s", game_id, error)
        raise StoreError(f"This saved game cannot be opened ({error}). It has been left unchanged.") from error
    GAMES[game_id] = session
    return session


def delete_game(game_id: str) -> bool:
    with GAMES_LOCK:
        found = STORE.delete(game_id)
        GAMES.pop(game_id, None)
        return found


class Handler(BaseHTTPRequestHandler):
    server_version = "LaserChess/1.0"

    def _send(self, status: int, body: dict) -> None:
        encoded = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 1_000_000:
                raise GameError("Request body must be between 1 byte and 1 MB.")
            value = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError) as error:
            raise GameError("Request body must contain valid JSON.") from error
        if not isinstance(value, dict):
            raise GameError("Request body must be a JSON object.")
        return value

    def _check_may_write(self) -> None:
        """Keep other websites open in the browser from writing or deleting files.

        A JSON content type makes browsers ask permission before a cross-site
        request, which this server never grants. Requiring a local name or an IP
        address as the host defeats DNS rebinding.
        """
        try:
            host = urlsplit(f"//{self.headers.get('Host', '')}").hostname or ""
            if host != "localhost":
                ipaddress.ip_address(host)
        except ValueError:
            raise WriteRefused("Saved data can only be changed through localhost or an IP address.") from None
        origin = self.headers.get("Origin")
        if origin is not None and origin != f"http://{self.headers.get('Host')}":
            raise WriteRefused("Saved data cannot be changed from another site.")
        if self.headers.get_content_type() != "application/json":
            raise WriteRefused("Send application/json to change saved data.")

    def _login_token(self) -> str | None:
        """The login token in ``Authorization: Bearer <token>``.

        Not a cookie: a browser shares cookies between its tabs, while each tab
        here keeps its own login, so two tabs can play as two accounts.
        """
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        return token.strip() or None if scheme.lower() == "bearer" else None

    def _account(self) -> dict[str, str] | None:
        """The logged-in account making this request, if any.

        Other sites cannot act for an account: the token is only in this
        origin's page storage, and browsers do not send an Authorization
        header across sites without a permission request this server never grants.
        """
        return accounts.logged_in(STORE, self._login_token())

    def _account_request(self, action: str) -> None:
        """Register, log in or log out."""
        body = self._body()  # read it even if refused, or the client may not get the response
        try:
            self._check_may_write()
            if action == "logout":
                accounts.end_login(STORE, self._login_token())
                self._send(200, {"account": None})
                return
            if action == "register":
                account = accounts.register(STORE, body.get("name"), body.get("password"))
            elif action == "new-tab":
                # A separate login for the same account, so each tab can log out on its own.
                account = self._account()
                if account is None:
                    raise LoginFailed("This login has ended. Log in again.")
            else:
                account = accounts.authenticate(STORE, body.get("name"), body.get("password"))
            token, seconds = accounts.start_login(STORE, account["name"])
            reply = {"account": account, "token": token, "expires_in": seconds}
            self._send(201 if action in ("register", "new-tab") else 200, reply)
        except WriteRefused as error:
            self._send(403, {"error": str(error)})
        except LoginFailed as error:
            self._send(401, {"error": str(error)})
        except AccountError as error:
            self._send(409 if "taken" in str(error) else 400, {"error": str(error)})
        except StoreError as error:
            LOG.error("%s", error)
            self._send(500, {"error": str(error)})

    def _route(self) -> tuple[str, str | None]:
        parts = [unquote(part) for part in urlsplit(self.path).path.split("/") if part]
        if len(parts) < 2 or parts[0] != "games":
            raise GameError("Unknown endpoint.")
        return parts[1], parts[2] if len(parts) > 2 else None

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        static_files = {
            "/": "index.html",
            "/index.html": "index.html",
            "/editor": "editor.html",
            "/creator": "creator.html",
            "/creator.js": "creator.js",
            "/creator.css": "creator.css",
            "/creator-model.js": "creator-model.js",
            "/tiles.js": "tiles.js",
            "/app.js": "app.js",
            "/account.js": "account.js",
            "/panels.js": "panels.js",
            "/pieces.js": "pieces.js",
            "/setup-form.js": "setup-form.js",
            "/editor-model.js": "editor-model.js",
            "/editor.js": "editor.js",
            "/board-library.js": "board-library.js",
            "/game-list.js": "game-list.js",
            "/engine-builder": "engines.html",
            "/engines.js": "engines.js",
            "/leaderboard": "leaderboard.html",
            "/tournaments": "tournaments.html",
            "/experiments": "experiments.html",
            "/runs.js": "runs.js",
            "/runs.css": "runs.css",
            "/leaderboard.js": "leaderboard.js",
            "/leaderboard-model.js": "leaderboard-model.js",
            "/leaderboard.css": "leaderboard.css",
            "/editor.css": "editor.css",
            "/styles.css": "styles.css",
        }
        if path in static_files:
            file_path = STATIC_DIR / static_files[path]
            try:
                content = file_path.read_bytes()
            except OSError:
                LOG.exception("Unable to read frontend file %s", file_path)
                self._send(500, {"error": "Frontend file could not be loaded."})
                return
            content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if path.rstrip("/") == "/engines":
            try:
                saved = saved_engines.list_saved()
            except OSError:
                LOG.exception("Unable to list saved engines")
                saved = []
            self._send(200, {"engines": list_engines(), "evaluators": list_evaluators(), "saved": saved})
            return
        if path.rstrip("/") == "/setups":
            setups = [{**info, "saved": False, "setup": get_setup(info["name"])} for info in list_setups()]
            try:
                setups += [{**board, "saved": True} for board in saved_boards.list_boards()]
            except OSError:
                LOG.exception("Unable to list saved boards")
            self._send(200, {"default": DEFAULT_SETUP, "setups": setups})
            return
        if path.rstrip("/") == "/parts":
            try:
                saved = saved_parts.list_parts()
            except OSError:
                LOG.exception("Unable to list saved pieces and tiles")
                saved = {"pieces": [], "tiles": []}
            self._send(200, {**saved, "built_in_pieces": PIECE_TYPES, "built_in_royal": ["king"]})
            return
        if path.rstrip("/") == "/default-setup":
            self._send(200, {"setup": default_setup()})
            return
        if path.startswith("/runs/"):
            self._runs_get([unquote(part) for part in path.split("/") if part][1:])
            return
        try:
            if path.rstrip("/") == "/account":
                self._send(200, {"account": self._account()})
                return
            if path.rstrip("/") == "/matches":
                self._send(200, {"matches": STORE.count_matches()})
                return
            if path.rstrip("/") == "/matches/stats":
                self._send(200, match_stats(parse_qs(urlsplit(self.path).query)))
                return
            if path.rstrip("/") == "/games":
                games = [
                    {**game, "board": board_label(game["board"])} if "board" in game else game
                    for game in STORE.summaries()
                ]
                self._send(200, {"games": games, "now": time.time()})
                return
            game_id, subresource = self._route()
            with GAMES_LOCK:
                session = find_session(game_id)
                if session is None:
                    self._send(404, {"error": "Game not found."})
                    return
                if subresource is None:
                    self._send(200, session.state())
                elif subresource == "actions":
                    self._send(200, {"actions": session.game.legal_actions()})
                elif subresource == "view":
                    since = parse_qs(urlsplit(self.path).query).get("since")
                    if since == [str(session.version)]:
                        self._send(200, {"unchanged": True, "version": session.version})
                    else:
                        self._send(200, session.view())
                else:
                    self._send(404, {"error": "Resource not found."})
        except StoreError as error:
            self._send(500, {"error": str(error)})
        except GameError as error:
            self._send(404, {"error": str(error)})

    def do_POST(self) -> None:
        try:
            path = urlsplit(self.path).path.rstrip("/")
            if path == "/games":
                body = self._body()
                # Games are kept on disk, so other websites must not be able to create them.
                if self.headers.get("Sec-Fetch-Site") == "cross-site":
                    raise WriteRefused("Games cannot be created from another site.")
                board = body.get("board_name", body.get("setup_name"))
                if board is None:
                    board = "Custom board" if "setup" in body else DEFAULT_SETUP
                if not isinstance(board, str) or len(board) > MAX_BOARD_NAME:
                    raise GameError(f"board_name must be text of at most {MAX_BOARD_NAME} characters.")
                if "setup_name" in body:
                    if "setup" in body:
                        raise GameError("Send either setup or setup_name, not both.")
                    name = body["setup_name"]
                    if not isinstance(name, str):
                        raise GameError("setup_name must be text.")
                    if name in SETUPS:
                        setup = get_setup(name)
                    elif saved := saved_boards.get_board(name):
                        setup = saved["setup"]
                    else:
                        raise GameError(
                            f"Unknown setup_name {name!r}. Built-in boards: {', '.join(SETUPS)}; "
                            "GET /setups also lists saved boards."
                        )
                else:
                    setup = body.get("setup", default_setup())
                game = Game(setup)
                session = create_session(game, body.get("controllers"), self._account())
                session.board = board
                with GAMES_LOCK:
                    session.save()
                    GAMES[game.id] = session
                self._send(201, session.state())
                return

            if path.startswith("/runs/"):
                self._runs_post([unquote(part) for part in path.split("/") if part][1:])
                return
            if path in ("/account/register", "/account/login", "/account/logout", "/account/new-tab"):
                self._account_request(path.rsplit("/", 1)[1])
                return
            if path == "/setups":
                self._save_board()
                return
            if path in ("/pieces", "/tiles"):
                self._save_part(path[1:])
                return
            if path == "/engines":
                self._create_engine()
                return
            if path == "/matches":
                body = self._body()
                self._check_may_write()
                identifier, added = submit_match(body)
                self._send(201 if added else 200, {"id": identifier, "recorded": added})
                return
            if path == "/ratings/recompute":
                self._body()
                self._check_may_write()
                self._send(200, STORE.recompute_ratings())
                return
            if path == "/setups/check":
                self._send(200, check_setup(self._body().get("setup")))
                return

            game_id, subresource = self._route()
            if subresource == "engine-move":
                self._engine_move(game_id)
                return
            if subresource not in ("actions", "undo", "controllers", "playback", "forfeit"):
                self._send(404, {"error": "Unknown endpoint."})
                return
            body = self._body()
            account = self._account()
            with GAMES_LOCK:
                session = find_session(game_id)
                if session is None:
                    self._send(404, {"error": "Game not found."})
                    return
                session.check_revision(body)
                body.pop("revision", None)
                if subresource == "undo":
                    seated = [c["account"] for c in session.controllers.values() if c.get("account")]
                    if seated and not any(same_account(name, account) for name in seated):
                        raise NotAllowed(f"Only {' or '.join(seated)} can take back moves in this game.")
                    undone = session.undo(body.get("count"))
                    result = {"undone": undone, "state": session.state()}
                elif subresource == "controllers":
                    session.set_controllers(body.get("controllers"), account)
                    result = {"state": session.state()}
                elif subresource == "forfeit":
                    session.forfeit_engine()
                    result = {"state": session.state()}
                elif subresource == "playback":
                    session.set_playback(body)
                    result = {"state": session.state()}
                else:
                    player = session.game.current_player
                    if session.controllers[player]["type"] == "engine":
                        raise GameError(f"{player} is controlled by an engine; use engine-move.")
                    check_seat(session, player, account)
                    result = session.play(body, line_up=session.line_up())
            self._send(200, result)
        except GameChanged as error:
            self._send(409, {"error": str(error)})
        except (WriteRefused, NotAllowed) as error:
            self._send(403, {"error": str(error)})
        except StoreError as error:
            LOG.error("%s", error)
            self._send(500, {"error": str(error)})
        except GameError as error:
            self._send(400, {"error": str(error)})

    def _runs_get(self, parts: list[str]) -> None:
        """GET /runs/<kind>: the runs and what a new one can be; GET /runs/<kind>/<id>: one run."""
        try:
            if len(parts) == 1:
                self._send(200, {"runs": runs.list_runs(parts[0]), "options": runs.options(parts[0]), "now": time.time()})
            elif len(parts) == 2:
                self._send(200, {**runs.detail(*parts), "now": time.time()})
            else:
                self._send(404, {"error": "Unknown endpoint."})
        except runs.RunError as error:
            self._send(404, {"error": str(error)})

    def _runs_post(self, parts: list[str]) -> None:
        """Start (POST /runs/<kind>), stop or resume (POST /runs/<kind>/<id>/stop or /resume) a run.

        These start and stop processes, so they get the same protection as changing saved files.
        """
        body = self._body()  # read it even if refused, or the client may not get the response
        try:
            self._check_may_write()
            if len(parts) == 1 and parts[0] == "tournament":
                self._send(201, runs.start_tournament(body, SERVER_URL))
            elif len(parts) == 1 and parts[0] == "experiment":
                self._send(201, runs.start_experiment(body, SERVER_URL))
            elif len(parts) == 3 and parts[2] == "stop":
                runs.stop(parts[0], parts[1])
                self._send(200, {"stopping": parts[1]})
            elif len(parts) == 3 and parts[2] == "resume" and parts[0] == "experiment":
                self._send(201, runs.resume_experiment(parts[1], body, SERVER_URL))
            else:
                self._send(404, {"error": "Unknown endpoint."})
        except WriteRefused as error:
            self._send(403, {"error": str(error)})
        except runs.RunConflict as error:
            self._send(409, {"error": str(error)})
        except OSError:
            LOG.exception("Unable to start or stop a run")
            self._send(500, {"error": "The run could not be started or stopped; see the server's output."})

    def _save_board(self) -> None:
        body = self._body()  # read it even if refused, or the client may not get the response
        try:
            self._check_may_write()
            board = saved_boards.save_board(
                body.get("name"), body.get("setup"), body.get("description", ""), body.get("replace")
            )
            self._send(200 if body.get("replace") else 201, {**board, "saved": True})
        except WriteRefused as error:
            self._send(403, {"error": str(error)})
        except saved_boards.BoardConflict as error:
            self._send(409, {"error": str(error), "revision": error.revision})
        except OSError:
            LOG.exception("Unable to save a board")
            self._send(500, {"error": f"The board could not be written to {saved_boards.BOARDS_DIR}."})

    def _save_part(self, kind: str) -> None:
        """Save a custom piece or tile."""
        body = self._body()  # read it even if refused, or the client may not get the response
        try:
            self._check_may_write()
            part = saved_parts.save_part(
                kind, body.get("name"), body.get("definition"), body.get("description", ""),
                body.get("royal", False), body.get("replace"),
            )
            self._send(200 if body.get("replace") else 201, part)
        except WriteRefused as error:
            self._send(403, {"error": str(error)})
        except saved_boards.BoardConflict as error:
            self._send(409, {"error": str(error), "revision": error.revision})
        except OSError:
            LOG.exception("Unable to save a %s", kind[:-1])
            self._send(500, {"error": f"It could not be written to {saved_parts.DIRECTORIES[kind]}."})

    def _create_engine(self) -> None:
        body = self._body()  # read it even if refused, or the client may not get the response
        try:
            self._check_may_write()
            self._send(201, saved_engines.create(body.get("name"), body.get("engine"), body.get("options")))
        except saved_engines.EngineExists as error:
            self._send(409, {"error": str(error)})
        except OSError:
            LOG.exception("Unable to save an engine")
            self._send(500, {"error": f"The engine could not be written to {saved_engines.ENGINES_DIR}."})

    def do_DELETE(self) -> None:
        try:
            parts = [unquote(part) for part in urlsplit(self.path).path.split("/") if part]
            if parts == ["matches"]:
                body = self._body()
                self._check_may_write()
                self._send(200, {"deleted": delete_matches(body)})
                return
            if len(parts) != 2 or parts[0] not in ("setups", "games", "engines", "pieces", "tiles"):
                self._send(404, {"error": "Unknown endpoint."})
                return
            body = self._body()
            self._check_may_write()
            collection, key = parts
            if collection == "games":
                deleted = delete_game(key)
            elif collection == "engines":
                deleted = saved_engines.delete(key)
            elif collection in ("pieces", "tiles"):
                deleted = saved_parts.delete_part(collection, key, body.get("revision"))
            else:
                deleted = saved_boards.delete_board(key, body.get("revision"))
            if deleted:
                self._send(200, {"deleted": key})
            elif collection == "games":
                self._send(404, {"error": "Game not found."})
            elif collection == "engines":
                self._send(404, {"error": "There is no saved engine with that name."})
            else:
                kind = "board" if collection == "setups" else collection[:-1]
                self._send(404, {"error": f"There is no saved {kind} with that name."})
        except StoreError as error:
            LOG.error("%s", error)
            self._send(500, {"error": str(error)})
        except WriteRefused as error:
            self._send(403, {"error": str(error)})
        except saved_boards.BoardConflict as error:
            self._send(409, {"error": str(error), "revision": error.revision})
        except GameError as error:
            self._send(400, {"error": str(error)})
        except OSError:
            LOG.exception("Unable to delete a file")
            self._send(500, {"error": "The file could not be deleted."})

    def _engine_move(self, game_id: str) -> None:
        """Ask an engine for the current player's action and (by default) apply it.

        Without an ``engine`` in the body, the engine configured for the current
        player is used. The engine searches a snapshot without holding the
        registry lock, so a slow engine does not block other games. If the game
        changed meanwhile (including undo, pause and controller changes), the
        request fails with 409 instead of applying a stale action.
        """
        body = self._body()
        apply = body.get("apply", True)
        if type(apply) is not bool:
            raise GameError("apply must be a boolean.")
        account = self._account()
        with GAMES_LOCK:
            session = find_session(game_id)
            if session is None:
                self._send(404, {"error": "Game not found."})
                return
            session.check_revision(body)
            holder = session.controllers[session.game.current_player].get("account")
            if apply:
                check_seat(session, session.game.current_player, account)
            elif same_account(holder, account):
                session.mark_assisted()  # a hint for the player on move
            revision = session.revision
            snapshot = session.game.copy()
            configured = session.engines.get(snapshot.current_player)
            engine_lock = session.engine_locks[snapshot.current_player]
        player = snapshot.current_player
        playable = not snapshot.game_over and bool(snapshot.legal_actions())
        explicit = "name" in body or "engine" in body or "options" in body
        controller = session.controllers[player]
        # Only a failure to take its own turn holds the game up; a hint or a one-off does not.
        own_turn = apply and not explicit and controller["type"] == "engine" and playable

        def record_failure(message: str) -> None:
            with GAMES_LOCK:
                if own_turn and session.revision == revision and GAMES.get(game_id) is session:
                    session.fail_engine(player, message)

        if explicit:
            engine = requested_engine({key: body[key] for key in ("name", "engine", "options") if key in body})
            engine_lock = Lock()  # a fresh instance, so there is nothing to wait for
        elif configured is not None:
            engine = configured
        elif controller["type"] == "engine":
            name = controller.get("name") or controller["engine"]
            message = (
                f"The {name} engine configured for {player} is not available. "
                "Use Change under Players to choose who plays this side."
            )
            record_failure(message)
            raise EngineError(message)
        else:
            raise EngineError(f"{player} is not controlled by an engine; specify one with 'engine'.")
        line_up = None
        if apply and engine is configured:
            with GAMES_LOCK:
                line_up = session.line_up()
        try:
            with engine_lock:
                # Not the session of record any more if the game was deleted or a save failed.
                if session.revision != revision or GAMES.get(game_id) is not session:
                    raise GameChanged("The game changed while the engine was waiting to think.")
                started = time.monotonic()
                action = select_in_time(engine, snapshot, move_timeout(engine.options))
                seconds = time.monotonic() - started
                # Copy before the next search overwrites it; browsers cannot parse NaN or Infinity.
                stats = json.loads(json.dumps(engine.stats), parse_constant=str)
        except GameChanged:
            raise
        except GameError as error:
            record_failure(str(error))
            raise
        except (Exception, EngineTimeout) as error:
            LOG.exception("Engine %r failed", engine.name)
            message = f"Engine {engine.label or engine.name!r} failed while choosing an action"
            message += f": {error}." if isinstance(error, EngineTimeout) else "."
            record_failure(message)
            self._send(500, {"error": message})
            return
        shown = engine.label or engine.name
        response: dict = {"engine": shown, "player": snapshot.current_player, "action": action}
        if stats is not None:
            response["stats"] = stats
        if apply:
            with GAMES_LOCK:
                if session.revision != revision or GAMES.get(game_id) is not session:
                    raise GameChanged("The game changed while the engine was thinking.")
                response.update(session.play(action, shown, stats, line_up, seconds))
        self._send(200, response)

    def log_message(self, format: str, *args: object) -> None:
        LOG.info("%s - %s", self.address_string(), format % args)


def serve(host: str = "127.0.0.1", port: int = 8000, games_path: Path | str = DEFAULT_PATH) -> None:
    """Run the HTTP server until interrupted, keeping games in ``games_path``.

    Raises StoreBusy if another server is using that file.
    """
    global STORE, QUEUE, SERVER_URL
    logging.basicConfig(level=logging.INFO)
    with ThreadingHTTPServer((host, port), Handler) as server:
        store = GameStore(games_path)
        with GAMES_LOCK:
            STORE = store
            QUEUE = None if games_path == MEMORY else Path(games_path).parent / QUEUE_NAME
            if games_path != MEMORY:
                runs.LOGS_DIR = Path(games_path).parent / "run_logs"
            GAMES.clear()
        matches.catalogue()  # fingerprint the engines' code as loaded, before anyone edits the files
        collect_queued_matches()
        url = f"http://{host}:{server.server_address[1]}"
        store.announce(url)
        SERVER_URL = url
        LOG.info("Listening on %s (%d saved games in %s)", url, len(store.summaries()), games_path)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            LOG.info("Shutting down.")
        finally:
            with GAMES_LOCK:  # let a change that is being saved finish
                store.close()


if __name__ == "__main__":
    for i in range(8000, 8100):
        try:
            serve(port=i)
            break
        except StoreError as error:
            # Another port would not help: the saved games are the problem.
            raise SystemExit(str(error)) from None
        except OSError as error:
            LOG.warning("Port %d unavailable: %s", i, error)
