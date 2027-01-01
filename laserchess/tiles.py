"""Tile types: named kinds of square, with functions that change the game.

A setup's ``tile_types`` maps a name to a definition, and a space names the one
it has with ``"tile"``. A definition holds:

* ``one_player``: whether each such tile belongs to one player, the one in the
  space's ``allowed_owners``, and only their pieces may enter. Otherwise both may.
* ``functions``: a list of ``{"on", "if", "do"}``. ``on`` is ``"enter"`` or
  ``"leave"``, ``if`` holds conditions on the piece and the tile's location (all
  must hold; none means always), and ``do`` lists effects, carried out in order.
* ``symbol`` and ``color``: how it is drawn.

Functions are data rather than code, so a board from someone else cannot run
anything, and a search can take every effect back. This module reads and checks
them; :class:`~laserchess.engine.Game` carries them out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Collection, Iterable

from .errors import GameError

TRIGGERS = ("enter", "leave")
TARGETS = ("piece", "adjacent", "row", "column")
WHOSE = ("any", "own", "enemy")
#: Each effect, with the settings it takes besides ``effect``.
EFFECTS: dict[str, tuple[str, ...]] = {
    "turn": ("by", "to", "target", "whose"),
    "destroy": ("target", "whose"),
    "switch_side": ("target", "whose"),
    "transform": ("into", "target", "whose"),
    "move": ("by", "relative_to", "to"),
    "extra_turn": (),
    "win": (),
}
CONDITIONS = ("kinds", "orientations", "players", "columns", "rows")
MAX_FUNCTIONS = 20
MAX_EFFECTS = 10
MAX_SYMBOL = 2
DEFAULT_COLOR = "#8f6fd6"
#: The tile of a space that only has ``allowed_owners`` with one player. The pages offer it on every board
#: (static/tiles.js has the same definition).
RESTRICTED = "restricted"
BUILT_IN_TILES: dict[str, dict[str, Any]] = {
    RESTRICTED: {"one_player": True, "functions": [], "symbol": "▣", "color": "#6f7f8f"},
}
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class Effect:
    kind: str
    target: str = "piece"
    whose: str = "any"
    by: int | tuple[int, int] | None = None
    to: int | str | tuple[int, int] | None = None
    relative_to: str = "board"
    into: str | None = None

    def as_dict(self) -> dict[str, Any]:
        document: dict[str, Any] = {"effect": self.kind}
        for name in ("by", "to"):
            value = getattr(self, name)
            if value is not None:
                document[name] = list(value) if isinstance(value, tuple) else value
        if self.kind == "move" and self.by is not None:
            document["relative_to"] = self.relative_to
        if self.into is not None:
            document["into"] = self.into
        if "target" in EFFECTS[self.kind]:
            document["target"] = self.target
            if self.target != "piece":
                document["whose"] = self.whose
        return document


@dataclass(frozen=True)
class TileFunction:
    on: str
    effects: tuple[Effect, ...]
    # Conditions; None means any.
    kinds: frozenset[str] | None = None
    orientations: frozenset[int] | None = None
    players: frozenset[int] | None = None  # positions in the setup's list of players
    columns: tuple[int, int] | None = None  # first and last, both included
    rows: tuple[int, int] | None = None

    def applies(self, on: str, kind: str, orientation: int, player: int, x: int, y: int) -> bool:
        return (
            self.on == on
            and (self.kinds is None or kind in self.kinds)
            and (self.orientations is None or orientation in self.orientations)
            and (self.players is None or player in self.players)
            and (self.columns is None or self.columns[0] <= x <= self.columns[1])
            and (self.rows is None or self.rows[0] <= y <= self.rows[1])
        )

    def as_dict(self) -> dict[str, Any]:
        conditions: dict[str, Any] = {}
        for name in CONDITIONS:
            value = getattr(self, name)
            if value is not None:
                conditions[name] = sorted(value) if isinstance(value, frozenset) else list(value)
        return {"on": self.on, "if": conditions, "do": [effect.as_dict() for effect in self.effects]}


@dataclass(frozen=True)
class TileType:
    name: str
    one_player: bool = False
    functions: tuple[TileFunction, ...] = ()
    symbol: str = ""
    color: str = DEFAULT_COLOR

    def as_dict(self) -> dict[str, Any]:
        return {
            "one_player": self.one_player,
            "functions": [function.as_dict() for function in self.functions],
            "symbol": self.symbol,
            "color": self.color,
        }


#: A kind of piece that may exist: the position of its owner in the list of players, and its type.
PieceState = tuple[int, str]


@dataclass(frozen=True)
class Visit:
    """What may run when a piece moves onto, or away from, a tile on the board."""

    functions: tuple[TileFunction, ...]
    players: frozenset[int] | None  # who can set it off; None means anyone


def board_visits(placed: Iterable[tuple[TileType, int, int, int | None]]) -> tuple[Visit, ...]:
    """The different visits that the ``placed`` tiles allow, given as (type, x, y, position of its one player)."""
    visits = {}
    for tile, x, y, seat in placed:
        for on in TRIGGERS:
            functions = tuple(
                function
                for function in tile.functions
                if function.on == on
                and (function.columns is None or function.columns[0] <= x <= function.columns[1])
                and (function.rows is None or function.rows[0] <= y <= function.rows[1])
            )
            if functions:
                # A piece that changed sides on a one-player tile can still leave it.
                players = None if seat is None or on == "leave" else frozenset((seat,))
                visits[Visit(functions, players)] = None
    return tuple(visits)


def can_be_decided(
    states: Iterable[PieceState], visits: tuple[Visit, ...], firing: Collection[str], player_count: int
) -> bool:
    """Whether tiles can still win the game, destroy a piece or make one that fires, with these pieces.

    Follows every piece that the tiles could make of the pieces there are, and
    of those in turn. It never overlooks a possibility, but counts some that
    cannot really happen: it does not ask whether a piece can get to a tile, or
    face the right way there.
    """

    def changed(effect: Effect, state: PieceState) -> PieceState:
        if effect.kind == "transform":
            return state[0], effect.into
        return ((state[0] + 1) % player_count, state[1]) if effect.kind == "switch_side" else state

    known = set(states)
    while True:
        found = set(known)
        for visit in visits:
            for seat, kind in known:
                if visit.players is not None and seat not in visit.players:
                    continue
                visitor, others = {(seat, kind)}, set(known)
                for function in visit.functions:
                    if (function.kinds is not None and kind not in function.kinds) or (
                        function.players is not None and seat not in function.players
                    ):
                        continue
                    for effect in function.effects:
                        if effect.kind in ("win", "destroy"):
                            return True
                        if effect.target == "piece":
                            visitor |= {changed(effect, state) for state in visitor}
                        else:
                            others |= {
                                changed(effect, state)
                                for state in others
                                if effect.whose == "any" or (state[0] == seat) == (effect.whose == "own")
                            }
                found |= visitor | others
        if any(kind in firing for _, kind in found):
            return True
        if found == known:
            return False
        known = found


def parse_symbol(value: Any, label: str) -> str:
    if not isinstance(value, str) or len(value) > MAX_SYMBOL:
        raise GameError(f"{label}.symbol must be text of at most {MAX_SYMBOL} characters.")
    return value


def parse_tile_types(value: Any, piece_types: Collection[str], player_count: int) -> dict[str, TileType]:
    if not isinstance(value, dict):
        raise GameError("tile_types must be an object.")
    return {name: _tile_type(name, definition, piece_types, player_count) for name, definition in value.items()}


def restricted_tile(tile_types: dict[str, TileType]) -> TileType | None:
    """The tile type for a space that just names its one player, or None if the board uses the name for something else."""
    tile = tile_types.get(RESTRICTED)
    if tile is None:
        return _tile_type(RESTRICTED, BUILT_IN_TILES[RESTRICTED], (), 1)
    return tile if tile.one_player and not tile.functions else None


def _known(value: dict[str, Any], allowed: Collection[str], label: str) -> None:
    # A misspelt condition would otherwise be ignored, and the function always run.
    unknown = set(value) - set(allowed)
    if unknown:
        raise GameError(f"{label} has unknown settings: {', '.join(sorted(map(str, unknown)))}.")


def _tile_type(name: Any, definition: Any, piece_types: Collection[str], player_count: int) -> TileType:
    if not isinstance(name, str) or not name or not isinstance(definition, dict):
        raise GameError("Each tile type must have a name and object definition.")
    label = f"tile_types.{name}"
    _known(definition, ("one_player", "functions", "symbol", "color"), label)
    one_player = definition.get("one_player", False)
    if type(one_player) is not bool:
        raise GameError(f"{label}.one_player must be a boolean.")
    color = definition.get("color", DEFAULT_COLOR)
    if not isinstance(color, str) or not _COLOR.fullmatch(color):
        raise GameError(f"{label}.color must be a colour such as {DEFAULT_COLOR}.")
    functions = definition.get("functions", [])
    if not isinstance(functions, list) or len(functions) > MAX_FUNCTIONS:
        raise GameError(f"{label}.functions must be a list of at most {MAX_FUNCTIONS} functions.")
    return TileType(
        name=name,
        one_player=one_player,
        functions=tuple(
            _function(function, f"{label}.functions[{index}]", piece_types, player_count)
            for index, function in enumerate(functions)
        ),
        symbol=parse_symbol(definition.get("symbol", ""), label),
        color=color.lower(),
    )


def _function(value: Any, label: str, piece_types: Collection[str], player_count: int) -> TileFunction:
    if not isinstance(value, dict):
        raise GameError(f"{label} must be an object.")
    _known(value, ("on", "if", "do"), label)
    if value.get("on") not in TRIGGERS:
        raise GameError(f'{label}.on must be "enter" or "leave".')
    effects = value.get("do")
    if not isinstance(effects, list) or not 1 <= len(effects) <= MAX_EFFECTS:
        raise GameError(f"{label}.do must list from 1 to {MAX_EFFECTS} effects.")
    conditions = value.get("if", {})
    if not isinstance(conditions, dict):
        raise GameError(f"{label}.if must be an object.")
    _known(conditions, CONDITIONS, f"{label}.if")

    kinds = conditions.get("kinds")
    # A type this board does not have is fine: no piece matches it. That lets a tile be used on many boards.
    if kinds is not None and (
        not isinstance(kinds, list) or not kinds or any(not isinstance(kind, str) or not kind for kind in kinds)
    ):
        raise GameError(f"{label}.if.kinds must list piece types.")

    def numbers(name: str, count: int, meaning: str) -> frozenset[int] | None:
        chosen = conditions.get(name)
        if chosen is None:
            return None
        if not isinstance(chosen, list) or not chosen or any(
            type(item) is not int or not 0 <= item < count for item in chosen
        ):
            raise GameError(f"{label}.if.{name} must list {meaning}, from 0 to {count - 1}.")
        return frozenset(chosen)

    def span(name: str) -> tuple[int, int] | None:
        chosen = conditions.get(name)
        if chosen is None:
            return None
        if not _pair(chosen) or not 0 <= chosen[0] <= chosen[1]:
            raise GameError(f"{label}.if.{name} must be the first and last one, such as [0, 3].")
        return chosen[0], chosen[1]

    return TileFunction(
        on=value["on"],
        effects=tuple(_effect(effect, f"{label}.do[{index}]", piece_types) for index, effect in enumerate(effects)),
        kinds=frozenset(kinds) if kinds is not None else None,
        orientations=numbers("orientations", 4, "directions"),
        players=numbers("players", player_count, "positions in the list of players"),
        columns=span("columns"),
        rows=span("rows"),
    )


def _pair(value: Any) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(type(item) is int for item in value)


def _effect(value: Any, label: str, piece_types: Collection[str]) -> Effect:
    if not isinstance(value, dict) or not isinstance(value.get("effect"), str) or value["effect"] not in EFFECTS:
        raise GameError(f"{label}.effect must be one of: {', '.join(EFFECTS)}.")
    kind = value["effect"]
    _known(value, ("effect", *EFFECTS[kind]), label)
    target, whose = value.get("target", "piece"), value.get("whose", "any")
    if target not in TARGETS:
        raise GameError(f"{label}.target must be one of: {', '.join(TARGETS)}.")
    if whose not in WHOSE:
        raise GameError(f"{label}.whose must be one of: {', '.join(WHOSE)}.")
    by, to, relative_to, into = value.get("by"), value.get("to"), value.get("relative_to", "board"), None
    if kind in ("turn", "move") and (by is None) == (to is None):
        raise GameError(f"{label} needs either by or to.")
    if kind == "turn":
        if by is not None and (type(by) is not int or by not in (1, 2, 3)):
            raise GameError(f"{label}.by must be 1, 2 or 3 quarter turns clockwise.")
        if to is not None and (type(to) is not int or to not in range(4)):
            raise GameError(f"{label}.to must be a direction from 0 to 3.")
    elif kind == "move":
        if relative_to not in ("board", "piece"):
            raise GameError(f'{label}.relative_to must be "board" or "piece".')
        if by is not None:
            if not _pair(by) or by == [0, 0]:
                raise GameError(f"{label}.by must be a non-zero [dx, dy] pair.")
            by = tuple(by)
        elif _pair(to) and min(to) >= 0:
            to = tuple(to)
        elif to not in ("opposite", "next_tile"):
            raise GameError(f'{label}.to must be an [x, y] square, "opposite" or "next_tile".')
    elif kind == "transform":
        into = value.get("into")
        if not isinstance(into, str) or into not in piece_types:
            raise GameError(f"{label}.into must be a configured piece type, not {into!r}.")
    return Effect(kind, target, whose if target != "piece" else "any", by, to, relative_to if by else "board", into)
