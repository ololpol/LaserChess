"""The match result format accepted by ``POST /matches``, and helpers to produce it.

Anything that plays two engines against each other reports in this format. The
web server and the tournament script both go through :func:`normalise_match`.

A side is usually an engine. In games on this server it can also be a player's
account (``{"account": name}``); results for accounts are only accepted from the
server itself, so nobody can submit made-up games for a player.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any
from uuid import uuid4

from .accounts import NAME_PATTERN, participant_id
from .engine import DEFAULT_QUIET_LIMIT, Game, GameError
from .engines import ENGINES, Engine, create_engine
from .setup_check import MAX_SIDE
from .setups import SETUPS, get_setup

MAX_OPTIONS_BYTES = 16_000
MAX_AMOUNT = 1e15
ID_PATTERN = re.compile(r"[A-Za-z0-9._:-]{1,100}")
REASON_PATTERN = re.compile(r"[a-z0-9-]{1,40}")
PERFORMANCE = {
    "moves": "moves the engine chose itself (not random opening moves)",
    "seconds": "total time spent choosing them",
    "nodes": "total nodes searched",
    "node_seconds": "time spent on the moves that reported nodes",
    "depth_total": "sum of the depths reached",
    "depth_moves": "moves that reported a depth",
}


class MatchError(GameError):
    """A submitted match is not in the standard format."""


# ---------------------------------------------------------------- producing


def plain(value: Any) -> Any:
    """``value`` as JSON data with one spelling for each number (2.0 is 2)."""
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return int(value) if value.is_integer() and abs(value) < MAX_AMOUNT else value
    if value is None or isinstance(value, (bool, int, str)):
        return value
    return f"<{type(value).__qualname__}>"  # not repr(), which changes from run to run


def participant(engine: Engine) -> dict[str, Any]:
    """How an engine is named in a match. Call it before the engine plays."""
    identity = engine.identity()
    return {
        "engine": identity["engine"],
        "options": plain(identity.get("options", {})),
        "version": str(identity.get("version", "")),
    }


def empty_performance() -> dict[str, float]:
    return dict.fromkeys(PERFORMANCE, 0)


def add_move(performance: dict[str, float], seconds: float, stats: Any) -> None:
    """Add one engine move to a side's performance totals."""
    performance["moves"] += 1
    performance["seconds"] += seconds

    def amount(key: str) -> float | None:
        value = stats.get(key) if isinstance(stats, dict) else None
        return value if type(value) in (int, float) and 0 < value < MAX_AMOUNT else None

    nodes, depth = amount("nodes"), amount("depth")
    if nodes is not None:
        performance["nodes"] += nodes
        performance["node_seconds"] += seconds
    if depth is not None:
        performance["depth_total"] += depth
        performance["depth_moves"] += 1


def build_match(
    engines: list[dict[str, Any]],
    winner: int | None,
    reason: str,
    turns: int,
    setup: dict[str, Any],
    source: str,
    **extra: Any,
) -> dict[str, Any]:
    """A match in the standard format. ``engines`` is in turn order; ``winner`` indexes it."""
    match = {
        "id": uuid4().hex,
        "engines": engines,
        "winner": winner,
        "reason": reason,
        "turns": turns,
        "board": {"setup": setup},
        "source": source,
        "played_at": time.time(),
    }
    match.update(extra)
    return match


# --------------------------------------------------------------- accepting


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()[:16]


def engine_id(engine: str, options: dict[str, Any], version: str) -> str:
    return _digest([engine, options, version])


def board_id(game: Game) -> str:
    """Identifies the rules and layout, whatever the pieces and players are called."""
    first = game.players.index(game.current_player)
    order = game.players[first:] + game.players[:first]
    state = game.as_dict()
    rules = {}
    if game.draw_after_quiet_moves != DEFAULT_QUIET_LIMIT:
        rules["draw_after_quiet_moves"] = game.draw_after_quiet_moves  # results are not comparable
    if not game.insufficient_material_draw:
        rules["insufficient_material_draw"] = False
    # A tile without functions is just the restriction in its allowed_owners, however that is written.
    for space in state["spaces"]:
        if "tile" in space and not state["tile_types"][space["tile"]]["functions"]:
            del space["tile"]
    tiles = {}
    for name in {space["tile"] for space in state["spaces"] if "tile" in space}:
        tile = state["tile_types"][name]
        functions = [
            {**function, "if": {key: sorted(order.index(game.players[seat]) for seat in value) if key == "players" else value
                                for key, value in function["if"].items()}}
            for function in tile["functions"]
        ]
        tiles[name] = {"one_player": tile["one_player"], "functions": functions}  # not how it looks
    if tiles:
        rules["tiles"] = tiles
    for kind in state["piece_types"].values():
        kind.pop("symbol", None)
    return _digest({
        **rules,
        "size": [game.width, game.height],
        "players": len(order),
        "types": state["piece_types"],
        "royal": sorted(game.royal_piece_types),
        "pieces": sorted([p.kind, order.index(p.owner), p.x, p.y, p.orientation] for p in game.pieces.values()),
        "spaces": [
            {**space, "allowed_owners": sorted(order.index(owner) for owner in space["allowed_owners"])
             if space["allowed_owners"] else None}
            for space in state["spaces"]
        ],
    })


_BUILT_IN: dict[str, str] = {}


def _built_in_boards() -> dict[str, str]:
    if not _BUILT_IN:
        _BUILT_IN.update({board_id(Game(get_setup(name))): name for name in SETUPS})
    return _BUILT_IN


def _text(value: Any, label: str, limit: int, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str) or len(value) > limit:
        raise MatchError(f"{label} must be text of at most {limit} characters.")
    return value.strip() or default


def _amount(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not 0 <= value <= MAX_AMOUNT:
        raise MatchError(f"{label} must be a number from 0 to {MAX_AMOUNT:g}.")
    return value


def _account(value: dict[str, Any], label: str) -> dict[str, Any]:
    name = value["account"]
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise MatchError(f"{label}.account must be an account name.")
    if set(value) - {"account", "label", "performance"}:
        raise MatchError(f"{label} is an account, so it has no engine settings.")
    return {
        "id": participant_id(name),
        "account": name,
        "label": name,
        "performance": empty_performance(),  # people are not timed or searched
    }


def _engine(value: Any, label: str, allow_accounts: bool = False) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise MatchError(f"{label} must be an object.")
    if "account" in value:
        if not allow_accounts:
            raise MatchError("Results for player accounts can only come from games on this server.")
        return _account(value, label)
    name = _text(value.get("engine"), f"{label}.engine", 80)
    if not name:
        raise MatchError(f"{label}.engine must name the engine.")
    options = value.get("options", {})
    if not isinstance(options, dict):
        raise MatchError(f"{label}.options must be an object.")
    try:
        if len(json.dumps(options, allow_nan=False)) > MAX_OPTIONS_BYTES:
            raise MatchError(f"{label}.options is too large.")
        options = plain(options)
    except (ValueError, TypeError, RecursionError) as error:
        if isinstance(error, MatchError):
            raise
        raise MatchError(f"{label}.options must be plain JSON.") from error
    version = _text(value.get("version"), f"{label}.version", 80)
    given = value.get("performance", {})
    if not isinstance(given, dict) or set(given) - set(PERFORMANCE):
        raise MatchError(f"{label}.performance may only contain: {', '.join(PERFORMANCE)}.")
    return {
        "id": engine_id(name, options, version),
        "engine": name,
        "options": options,
        "version": version,
        "label": _text(value.get("label"), f"{label}.label", 80),
        "performance": {key: _amount(given.get(key, 0), f"{label}.performance.{key}") for key in PERFORMANCE},
    }


def _board(value: Any) -> dict[str, str]:
    if value is None:
        return {"id": "unknown", "name": "Unknown board"}
    if not isinstance(value, dict):
        raise MatchError("board must be an object.")
    name = _text(value.get("name"), "board.name", 100)
    if value.get("setup") is None:
        return {"id": _digest(["named", name]) if name else "unknown", "name": name or "Unknown board"}
    try:
        game = Game(value["setup"])
        if len(game.players) != 2:
            raise MatchError("A match needs a two-player board.")
        if max(game.width, game.height) > MAX_SIDE:
            raise MatchError(f"board.setup may be at most {MAX_SIDE}x{MAX_SIDE}.")
        identifier = board_id(game)
    except RecursionError as error:
        raise MatchError("board.setup is nested too deeply.") from error
    return {"id": identifier, "name": _built_in_boards().get(identifier) or name or f"Custom board {identifier[:6]}"}


def normalise_match(body: Any, allow_accounts: bool = False) -> dict[str, Any]:
    """Validate a match in the standard format and return the form that is stored.

    ``allow_accounts`` is for games played on this server, whose sides may be players' accounts.
    """
    if not isinstance(body, dict):
        raise MatchError("A match must be a JSON object.")
    missing = [key for key in ("engines", "winner", "reason", "turns") if key not in body]
    if missing:
        raise MatchError(f"A match needs: {', '.join(missing)}.")
    engines = body["engines"]
    if not isinstance(engines, list) or len(engines) != 2:
        raise MatchError("engines must list the two engines, the one that moved first coming first.")
    winner = body["winner"]
    if winner is not None and (type(winner) is not int or winner not in (0, 1)):
        raise MatchError("winner must be 0 (first engine), 1 (second engine) or null (draw).")
    reason = body["reason"]
    if not isinstance(reason, str) or not REASON_PATTERN.fullmatch(reason):
        raise MatchError("reason must be a short lowercase word such as royal-captured or repetition.")
    turns = body["turns"]
    if type(turns) is not int or not 0 <= turns <= 1_000_000:
        raise MatchError("turns must be a whole number.")
    identifiers = {"id": body.get("id"), "game_id": body.get("game_id")}
    for key, value in identifiers.items():
        if value is not None and (not isinstance(value, str) or not ID_PATTERN.fullmatch(value)):
            raise MatchError(f"{key} may use up to 100 letters, digits and . _ : -")
    now = time.time()
    played = body.get("played_at", now)
    if type(played) not in (int, float) or not 0 <= played <= now + 86_400:
        raise MatchError("played_at must be a Unix time in seconds.")
    source = _text(body.get("source"), "source", 30, "api")
    return {
        "id": identifiers["id"] or uuid4().hex,
        "game_id": identifiers["game_id"],
        "played": played,
        "engines": [_engine(value, f"engines[{index}]", allow_accounts) for index, value in enumerate(engines)],
        "winner": winner,
        "reason": reason,
        "turns": turns,
        "board": _board(body.get("board")),
        "source": source,
        "run": _text(body.get("run"), "run", 100, "Web games" if source == "web" else "No run name"),
    }


def catalogue(stored: list[dict[str, Any]] | None = None, accounts: list[dict[str, str]] = ()) -> dict[str, Any]:
    """The saved engines in ``stored`` and the ``accounts`` as leaderboard entries, and every type's default settings.

    It also builds every registered engine once, which makes the server identify
    the code as it was when loaded.
    """
    defaults, evaluator_defaults = {}, {}
    for name, cls in sorted(ENGINES.items()):
        defaults[name] = plain({key: value for key, value in cls.options.items() if key not in cls.irrelevant_options})
        try:
            evaluators = cls.option_choices().get("evaluator") or [None]
        except Exception:
            evaluators = [None]
        for evaluator in evaluators:
            try:
                identity = participant(cls() if evaluator is None else cls(evaluator=evaluator))
            except Exception:
                continue  # needs options to be created, so there are no defaults to show
            if evaluator is not None:
                evaluator_defaults[evaluator] = identity["options"].get("evaluator_params", {})
    engines = []
    for record in stored or []:
        if "error" in record:
            continue
        identity = participant(create_engine(record["engine"], record["options"]))
        engines.append({**identity, "id": engine_id(**identity), "name": record["name"]})
    for account in accounts:
        engines.append({"id": participant_id(account["name"]), "account": account["name"], "name": account["name"]})
    return {"engines": engines, "defaults": defaults, "evaluator_defaults": evaluator_defaults}
